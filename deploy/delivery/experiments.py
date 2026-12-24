"""Run a small, predeclared set of changes in disposable copies of the real CLI."""
import ast
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .acceptance import Progress
from .common import (PLATFORMS, PROJECTIONS, REVIEW_ROLES, ROOT, UNAVAILABLE, Blocked, canonical,
                     decode, envelope_fields, fingerprint, invalid_fields, proof_rows,
                     record_digests, require, response_bytes, sha256, tool_files, tool_version, version_result)
from .provenance import CONTINUITY_FIELDS, GraphFailure
from .quantities import RESOURCES
from .resources import QUOTA, resource_records


@dataclass(frozen=True)
class Mutation:
    module: str
    function: str
    before: str
    after: str
    assertion: str

    @property
    def required_fields(self):
        return "stop effects completed_steps" if self.assertion == "stop" else self.assertion

    def locate(self, source):
        require(source.count(self.before) == 1, "mutation-site-not-unique")
        changed = source.replace(self.before, self.after)
        require(source != changed and changed.count(self.after) == 1, "mutation-unchanged")
        line = source.count("\n", 0, source.index(self.before)) + 1
        try:
            trees = [ast.parse(text) for text in (source, changed)]
            for tree in trees:
                compile(tree, self.module, "exec")
                sites = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                         and node.name == self.function and node.lineno < line <= node.end_lineno]
                require(len(sites) == 1, "mutation-wrong-function")
        except SyntaxError:
            raise Blocked("mutation-invalid-source") from None
        require(ast.dump(trees[0]) != ast.dump(trees[1]), "mutation-unchanged")
        return line, changed


RATIO = "limit > req * ratio"
MUTATIONS = {
    "skip-cpu": Mutation("resources", "evaluate_limits", RATIO,
                         '(key != "cpu" and limit > req * ratio)', "violations"),
    "first-ratio-only": Mutation("resources", "evaluate_limits", RATIO,
                                 "(rule is rules[0] and limit > req * ratio)", "violations"),
    "reject-equality": Mutation("resources", "evaluate_limits", RATIO,
                                "limit >= req * ratio", "violations"),
    "first-keys-only": Mutation("resources", "evaluate_limits", RATIO,
                                '(key in rules[0].get("maxLimitRequestRatio", {}) and limit > req * ratio)',
                                "violations"),
    "one-per-resource": Mutation("resources", "evaluate_limits", RATIO,
                                 '(not any(v["resource"] == key for v in violations) and limit > req * ratio)',
                                 "violations"),
    "last-only": Mutation("acceptance", "finish", 'actual == self.pending["expect"]',
                          'self.position < len(self.steps) - 1 or actual == self.pending["expect"]',
                          "stop"),
    "early-progress": Mutation("acceptance", "summary", '"completed_steps": self.position,',
                               '"completed_steps": self.position + int(self.position == 1),',
                               "completed_steps"),
}

# Trace only the selected CLI invocation. Use a fresh -IBS process and a separate
# channel, so a traceback or an ordinary CLI failure cannot count as coverage.
TRACE = r"""
import hashlib, json, os, runpy, sys
from pathlib import Path
sink, module, function, line = sys.argv[1:5]
sys.argv = sys.argv[5:]
path = Path(sys.argv[0]).parent / "delivery" / (module + ".py")
hits = 0
conditions = set()
def trace(frame, event, arg):
    global hits
    if frame.f_code.co_filename != str(path) or frame.f_code.co_name != function:
        return None
    if event == "line" and frame.f_lineno == int(line):
        state = frame.f_locals
        if module == "resources":
            if state["scope"] == "Container" and state["ratio"] is not None:
                # A loop inside the expression can revisit this line. Equal
                # rule dictionaries still occupy distinct slots in the input.
                slot = next(i for i, rule in enumerate(state["rules"]) if rule is state["rule"])
                conditions.add((state["index"], state["key"], slot, str(state["ratio"])))
        elif state["self"].position == 1:
            hits += 1
    return trace
sys.settrace(trace)
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    sys.settrace(None)
    loaded = Path(sys.modules["delivery." + module].__file__)
    if module == "resources":
        hits = len(conditions)
    evidence = [str(loaded), hashlib.sha256(loaded.read_bytes()).hexdigest(), hits, sorted(conditions)]
    os.write(int(sink), json.dumps(evidence, ensure_ascii=False, separators=(",", ":")).encode())
"""


def declared_text(node):
    """Only closed string declarations. Never evaluate tool code or infer variable values."""
    if isinstance(node, ast.Constant) and type(node.value) is str:
        return {node.value}
    if isinstance(node, ast.IfExp):
        return declared_text(node.body) | declared_text(node.orelse)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return {a + b for a in declared_text(node.left) for b in declared_text(node.right)}
    return set()


def fixed_details(module, keywords):
    """Expand only the closed field domains used by the corresponding validators."""
    if all(kw.arg and isinstance(kw.value, ast.Constant) for kw in keywords):
        yield {kw.arg: kw.value.value for kw in keywords}
        return
    if not all(isinstance(kw.value, ast.Name) for kw in keywords):
        return
    keys = {kw.arg for kw in keywords}
    if module == "provenance" and keys == {"field"}:
        for field in CONTINUITY_FIELDS:
            yield {"field": field}
    elif module == "resources" and keys == {"projection"}:
        for projection in PROJECTIONS:
            yield {"projection": projection}
    elif module == "quantities" and keys == {"resource"}:
        for resource in RESOURCES:
            yield {"resource": resource}
    elif module == "resources" and keys == {"resource", "side"}:
        for side, resource in set(QUOTA.values()):
            if side != "count":
                yield {"resource": resource, "side": side}


@lru_cache(maxsize=1)
def fixed_rejections():
    """Serialize only fixed refusal shapes and closed fields from the pinned validators."""
    replies = {response_bytes({"reason": UNAVAILABLE}, False)}
    for failure in GraphFailure:
        replies.add(response_bytes(failure.response(), False))
        # Keep the reason-only declarations already reserved by v1. The Git
        # helper's default was never a standalone literal in that index.
        if failure is not GraphFailure.UNAVAILABLE:
            replies.add(response_bytes({"reason": failure.value}, False))
    required = {" ".join(keys) for keys in (PLATFORMS, PROJECTIONS, REVIEW_ROLES)}
    required.update(Progress.REVIEW_FIELDS.values())
    required.update(change.required_fields for change in MUTATIONS.values())
    for path in tool_files():
        if path.suffix in (".json", ".sql"):
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif (path.stem == "acceptance" and isinstance(node.func, ast.Attribute)
                  and node.func.attr == "issue"):
                name = "issue"  # Progress.issue passes its second argument through to require.
            else:
                continue
            if name == "fields":
                required.update(declared_text(node.args[1]))
            elif name == "envelope":
                required.update(envelope_fields(extra) for extra in declared_text(node.args[2]))
            elif len(node.args) == {"require": 2, "Blocked": 1, "issue": 2}.get(name):
                for reason in declared_text(node.args[-1]):
                    for details in fixed_details(path.stem, node.keywords):
                        replies.add(response_bytes(dict(details, reason=reason), False))
    replies.update(response_bytes(invalid_fields(keys), False) for keys in required)
    return frozenset(replies)


class ResponseIndex:
    """Match complete records within one run, keeping tool attribution separate."""
    def __init__(self, tool):
        self.lines = {}
        self.fixed = set()
        self.record(response_bytes(version_result(tool), True)[:-1], self.fixed)
        for raw in fixed_rejections():
            self.record(raw[:-1], self.fixed)

    def record(self, body, source=None):
        # The CLI writes canonical JSON followed by exactly one LF. A supplied
        # review record establishes equivalence, never tool provenance.
        identity, line = record_digests(body)
        self.lines[line] = identity
        if source is not None:
            source.update((identity, line))
        return identity

    def identities(self, values):
        return {self.lines.get(value, value) for value in values}


class Copy:
    def __init__(self, directory, change=None, *, material=None, responses=None, frames=None):
        self.frames = frames
        self.material = set() if material is None else material
        self.root = directory / "delivery"
        self.root.mkdir()
        self.cli = directory / "ae-delivery"
        for file in tool_files():
            target = directory / file.relative_to(ROOT.parent)
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(file, target)
        require(tool_version(self.root) == tool_version(), "copy-mismatch")
        if change:
            _, changed = self.site(change)
            (self.root / (change.module + ".py")).write_text(changed)
        self.tool = tool_version(self.root)
        require((self.tool != tool_version()) == bool(change), "mutation-unchanged")
        self.responses = responses or ResponseIndex(self.tool)
        if change:
            self.responses.record(response_bytes(version_result(self.tool), True)[:-1], self.material)
        else:
            self.material.update(self.responses.fixed)

    def retain(self, raw):
        identity = sha256(raw)
        self.material.add(identity)
        # A trial writes canonical records, raw journal bytes and head
        # digests. Only complete record bodies have a second wire spelling.
        if self.frames is not None and raw.startswith((b"{", b"[")) and b"\n" not in raw:
            self.frames.add(sha256(raw + b"\n"))
        return identity

    def bind(self, record):
        """Retain a generated proof even when only an aggregate will be published."""
        return self.retain(canonical(record))

    def remember(self, *records):
        """Index whole trial artifacts. Individual input fields can also be ordinary business facts."""
        for record in records:
            if isinstance(record, bytes) and record:
                self.retain(record)
            elif record:
                self.bind(record)

    def project(self, *records):
        """Export both encodings of complete subrecords to flow, without claiming scalar leaves."""
        if self.frames is not None:
            for value in records:
                if value:
                    self.frames.update(record_digests(canonical(value)))

    def site(self, change):
        return change.locate((ROOT / (change.module + ".py")).read_text())

    def invoke(self, cwd, args, watch=None):
        command = [sys.executable, "-IBS"]
        if watch:
            line, _ = self.site(watch)
            module = self.root / (watch.module + ".py")
            require(module.is_file() and not module.is_symlink(), "mutation-not-loaded")
            source = hashlib.sha256(module.read_bytes()).hexdigest()
        # The observer uses a separate descriptor, leaving no allowed file
        # outside the journal that a trial could overwrite or substitute.
        with tempfile.TemporaryFile() as sink:
            if watch:
                command.extend(["-c", TRACE, str(sink.fileno()), watch.module, watch.function, str(line)])
            try:
                result = subprocess.run([*command, self.cli, *args], cwd=cwd, stdin=subprocess.DEVNULL,
                                        env={"HOME": str(cwd), "PATH": os.devnull, "GIT_ALLOW_PROTOCOL": "",
                                             "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                                             "GIT_TERMINAL_PROMPT": "0"}, capture_output=True,
                                        pass_fds=(sink.fileno(),) if watch else (), timeout=10)
            except subprocess.TimeoutExpired:
                raise Blocked("trial-timeout") from None
            sink.seek(0)
            trace = sink.read()
        require(not result.stderr and result.returncode in (0, 1), "trial-execution-error")
        data = decode(result.stdout)
        require(type(data) is dict and result.stdout == canonical(data) + b"\n"
                and data.get("ok") is (result.returncode == 0)
                and data.get("deployment_authorized") is False, "invalid-trial-response")
        coverage = None
        if watch:
            require(trace, "mutation-not-exercised")
            _, _, hits, conditions = decode(trace)
            require(trace == canonical([str(module), source, hits, conditions])
                    and type(hits) is int and hits > 0,
                    "mutation-not-exercised")
            coverage = {"source": "sha256:" + source, "function": watch.function,
                        "line": line, "hits": hits}
            if watch.module == "resources":
                coverage["conditions"] = conditions
        self.responses.record(result.stdout[:-1], self.material)
        self.remember(args, trace, coverage)
        return data, coverage


def experiment(subject, criteria, fixtures, *, material=None, responses=None, frames=None):
    from .trials import observe
    responses = responses or ResponseIndex(subject["tool"])
    # Each targeted case has one probe in the unmodified group. All controls
    # must complete before ANY changed copy is executed.
    targets = {}
    for name, cases in criteria["mutations"].items():
        change = MUTATIONS[name]
        for case in cases:
            other = targets.setdefault(case, change)
            require((other.module, other.function, other.before)
                    == (change.module, change.function, change.before), "ambiguous-control-site")
    order = fixtures.order(subject["tool"], subject["commit"])
    order.update(suite=subject["criteria"], fixture=criteria["fixtures"],
                 environment=fingerprint(subject))
    inputs = (order, fixtures.snapshot(order["target"]))
    controls, kills = {}, {}
    with tempfile.TemporaryDirectory() as private:
        original = Copy(Path(private).resolve(), material=material, responses=responses, frames=frames)
        original.remember(inputs, *inputs)
        original.project(order["target"], order["admission"], *proof_rows(order["cases"]),
                         *resource_records(order["probe"]), *resource_records(inputs[1]))
        for sample in order["cases"]:
            original.project(*proof_rows(sample["steps"]))
        require(original.tool == subject["tool"], "tool-mismatch")
        for item in criteria["requirements"].values():
            for case in item["positive"] + item["negative"]:
                controls[case] = observe(original, inputs, subject, criteria, case, targets.get(case))
        require(tool_version(original.root) == original.tool, "trial-source-changed")
    for name, changes in criteria["mutations"].items():
        change = MUTATIONS[name]
        with tempfile.TemporaryDirectory() as private:
            mutant = Copy(Path(private).resolve(), change, material=material, responses=responses, frames=frames)
            kills[name] = {}
            for case, difference in changes.items():
                control = controls[case]
                observed = observe(mutant, inputs, subject, criteria, case, change, difference)
                before, after = control["coverage"], observed["coverage"]
                require(control["input"] == observed["input"] and before["source"] != after["source"]
                        and (before["function"], before["line"]) == (after["function"], after["line"]),
                        "mutation-not-isolated")
                require(canonical(control["actual"][change.assertion]) !=
                        canonical(observed["actual"][change.assertion]), "mutant-survived")
                kills[name][case] = observed
            require(tool_version(mutant.root) == mutant.tool, "trial-source-changed")
    return {"scope": "tool", "controls": controls, "killed": kills,
            "binding": fingerprint([subject, controls, kills])}
