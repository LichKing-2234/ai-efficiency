"""Run a small, predeclared set of changes in disposable copies of the real CLI."""
import ast
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .common import (ROOT, UNAVAILABLE, Blocked, canonical, decode, fingerprint, require,
                     response_bytes, tool_files, tool_version, version_result)


@dataclass(frozen=True)
class Mutation:
    module: str
    function: str
    before: str
    after: str
    assertion: str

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
by_resource = {}
def trace(frame, event, arg):
    global hits
    if frame.f_code.co_filename != str(path) or frame.f_code.co_name != function:
        return None
    if event == "line" and frame.f_lineno == int(line):
        state = frame.f_locals
        if module == "resources":
            relevant = state["scope"] == "Container" and state["ratio"] is not None
            if relevant:
                key = state["key"]
                by_resource[key] = by_resource.get(key, 0) + 1
        else:
            relevant = state["self"].position == 1
        if relevant:
            hits += 1
    return trace
sys.settrace(trace)
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    sys.settrace(None)
    loaded = Path(sys.modules["delivery." + module].__file__)
    evidence = [str(loaded), hashlib.sha256(loaded.read_bytes()).hexdigest(), hits, by_resource]
    os.write(int(sink), json.dumps(evidence, ensure_ascii=False, separators=(",", ":")).encode())
"""


def fixed_rejections():
    """Reason-only wire templates declared directly by the pinned tool, without inferring arguments."""
    reasons = {UNAVAILABLE}
    for path in tool_files():
        if path.suffix == ".json":
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(node, ast.Call) or node.keywords or not isinstance(node.func, ast.Name):
                continue
            if len(node.args) != {"require": 2, "Blocked": 1}.get(node.func.id):
                continue
            reason = node.args[-1]
            if isinstance(reason, ast.Constant) and type(reason.value) is str:
                reasons.add(reason.value)
    return reasons


class Copy:
    def __init__(self, directory, change=None, *, material=None):
        self.material = set() if material is None else material
        self.root = directory / "delivery"
        self.root.mkdir()
        self.cli = directory / "ae-delivery"
        for file in tool_files():
            shutil.copyfile(file, self.cli if file.name == self.cli.name else self.root / file.name)
        require(tool_version(self.root) == tool_version(), "copy-mismatch")
        if change:
            _, changed = self.site(change)
            (self.root / (change.module + ".py")).write_text(changed)
        self.tool = tool_version(self.root)
        require((self.tool != tool_version()) == bool(change), "mutation-unchanged")
        self.remember_response(version_result(self.tool), True)
        if not change:
            for reason in fixed_rejections():
                self.remember_response({"reason": reason}, False)

    def remember_response(self, result, ok):
        raw = response_bytes(result, ok)
        self.remember(raw, raw.removesuffix(b"\n"))

    def bind(self, record):
        """Retain a generated proof even when only an aggregate will be published."""
        identity = fingerprint(record)
        self.material.add(identity)
        return identity

    def remember(self, *records):
        """Index whole trial artifacts. Individual input fields can also be ordinary business facts."""
        for record in records:
            if isinstance(record, bytes) and record:
                self.material.add("sha256:" + hashlib.sha256(record).hexdigest())
            elif record:
                self.bind(record)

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
                                        env={"HOME": str(cwd), "PATH": os.devnull}, capture_output=True,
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
            _, _, hits, by_resource = decode(trace)
            require(trace == canonical([str(module), source, hits, by_resource])
                    and type(hits) is int and hits > 0,
                    "mutation-not-exercised")
            coverage = {"source": "sha256:" + source, "function": watch.function,
                        "line": line, "hits": hits}
            if watch.module == "resources":
                coverage["by_resource"] = by_resource
        self.remember(args, result.stdout, trace, coverage)
        return data, coverage


def experiment(subject, criteria, fixtures, *, material=None):
    from .trials import observe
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
        original = Copy(Path(private).resolve(), material=material)
        original.remember(inputs, *inputs)
        require(original.tool == subject["tool"], "tool-mismatch")
        for item in criteria["requirements"].values():
            for case in item["positive"] + item["negative"]:
                controls[case] = observe(original, inputs, subject, criteria, case, targets.get(case))
        require(tool_version(original.root) == original.tool, "trial-source-changed")
    for name, changes in criteria["mutations"].items():
        change = MUTATIONS[name]
        with tempfile.TemporaryDirectory() as private:
            mutant = Copy(Path(private).resolve(), change, material=material)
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
