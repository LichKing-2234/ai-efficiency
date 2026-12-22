"""Independent oracles for real CLI responses and the files each command changes."""
import copy
import os
import stat
import tempfile
import time
from collections import Counter
from fractions import Fraction
from pathlib import Path

from .common import Blocked, canonical, digest, fingerprint, require
from .journal import locked
from .resources import resource_records


def exact(actual, expected, reason):
    # In particular, JSON false is not the integer zero.
    require(canonical(actual) == canonical(expected), reason)


def inventory(*roots, allowed=None):
    """Snapshot both private roots, including the directories themselves. Never follow links."""
    entries = {}

    def visit(path):
        require(allowed is None or path in allowed, "unexpected-side-effect")
        info = path.lstat()
        identity = (info.st_dev, info.st_ino, info.st_uid, info.st_gid)
        require(info.st_uid == os.getuid(), "unexpected-side-effect")
        if stat.S_ISDIR(info.st_mode):
            entries[path] = (identity, info.st_mode, (info.st_nlink, info.st_ctime_ns, info.st_mtime_ns))
            for child in path.iterdir():
                visit(child)
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unexpected-side-effect")
            contents = (info.st_ctime_ns, info.st_mtime_ns, path.read_bytes())
            entries[path] = (identity, info.st_mode, contents)

    try:
        for root in roots:
            visit(root)
    except OSError:
        raise Blocked("unexpected-side-effect") from None
    return entries


def check_files(before, roots, state, append):
    # Only the first append creates the state directory. Later appends retain
    # its identity, extend the same events file and atomically replace head.
    journal = {state: stat.S_IFDIR | 0o700, state / "events": stat.S_IFREG | 0o600,
               state / "head": stat.S_IFREG | 0o600} if append else {}
    after = inventory(*roots, allowed=before.keys() | journal.keys())
    if append and state not in before:
        # Adding the directory changes its parent's link count and timestamps.
        require(state.parent in after and before.pop(state.parent)[:2] == after.pop(state.parent)[:2],
                "unexpected-side-effect")
    written = []
    for path, mode in journal.items():
        require(path in after and after[path][1] == mode, "unexpected-side-effect")
        current = after.pop(path)
        if stat.S_ISREG(mode):
            # Use the bytes already sampled in inventory, without reopening the file.
            written.append(current[2][-1])
        if path in before:
            same = before.pop(path)[0] == current[0]
            require(same == (path != state / "head"), "unexpected-side-effect")
    require(before == after, "unexpected-side-effect")
    return written


class Trial:
    def __init__(self, root, program, watch):
        self.root, self.program, self.watch = root, program, watch
        self.events, self.commands = [], []
        self.coverage = self.head = None
        self.nonces = set()

    def put(self, name, value):
        path = self.root / name
        raw = canonical(value)
        path.write_bytes(raw)
        self.program.remember(raw)
        path.chmod(0o600)

    def call(self, command, *options, append=None, probe=False):
        args = [command, "--order", "order"]
        if command != "resources":
            args.extend(["--state", "state"])
        roots = self.program.cli.parent, self.root.parent
        before = inventory(*roots)
        start = int(time.time())
        data, coverage = self.program.invoke(self.root, [*args, *options],
                                             self.watch if probe else None)
        end = int(time.time())
        state = self.root / "state"
        written = check_files(before, roots, state, append)
        self.program.remember(*written)
        if coverage:
            self.coverage = coverage
        if self.events or append:
            with locked(state) as journal:
                if append:
                    require(len(journal.events) == len(self.events) + 1, "wrong-history")
                    event = journal.events[-1]
                    require(event["action"] == append, "wrong-event")
                    require(start <= event["at"] <= end and
                            (not self.events or self.events[-1]["at"] <= event["at"]),
                            "wrong-event-time")
                    self.events.append(event)
                    self.program.remember(self.events, event, event["data"])
                exact(journal.events, self.events, "wrong-history")
                self.head = journal.head
        self.commands.append({"command": command, "reason": data.get("reason"),
                              "rc": 0 if data["ok"] else 1, "response": self.program.bind(data),
                              "head": self.head})
        self.program.remember(self.commands[-1], self.commands)
        return data

    def check(self, response, body, reason=None):
        expected = dict(body, ok=reason is None, deployment_authorized=False)
        if reason is not None:
            expected["reason"] = reason
        exact(response, expected, "unexpected-" + self.commands[-1]["command"])
        self.program.remember(body)

    def event(self, data, issued=None):
        actual = self.events[-1]["data"]
        if issued:
            nonce = digest(actual[issued])
            require(nonce not in self.nonces, "duplicate-issuance")
            self.nonces.add(nonce)
            data = dict(data, **{issued: nonce})
        exact(actual, data, "wrong-event-data")
        if issued:
            return data[issued]


def violation_details(probe, items):
    """Expand the default bound or an explicit [resource, bound], preserving multiplicity."""
    require(type(items) is list, "invalid-violations")
    result = []
    for item in items:
        if type(item) is str:
            item = [item, probe["violation"]["bound"]]
        require(type(item) is list and len(item) == 2 and item[0] in ("cpu", "memory")
                and type(item[1]) is str and item[1], "invalid-violations")
        result.append(dict(probe["violation"], resource=item[0], bound=item[1]))
    return result


def resources(trial, order, export, spec, case, control):
    amounts = {"requests": spec["requests"], "limits": case["limits"]}
    order["probe"]["spec"]["containers"][0]["resources"] = amounts
    order["reserve"] = {}
    source = export["limits"]["items"][0]
    rules = case.get("rules", {"bounds": spec["maximum"]})
    items, applied = [], []
    for name, maximum in sorted(rules.items()):
        rule = {"type": "Container", "maxLimitRequestRatio": maximum}
        items.append(dict(source, metadata=dict(source["metadata"], name=name), spec={"limits": [rule]}))
        applied.append([name, None, rule])
        trial.program.remember(rule, items[-1], applied[-1])
    export["limits"]["items"] = items
    export["quotas"]["items"] = []
    trial.program.remember(order["probe"], export["limits"], items)
    trial.program.project(*resource_records(order["probe"]), *resource_records(export))
    trial.put("order", order)
    trial.put("export", export)
    response = trial.call("resources", "--export", "export", probe=True)
    usage = dict(amounts, ratios=case["ratios"])
    report = {"containers": [usage], "pod": usage, "quota_usage": amounts, "quotas": [],
              "snapshot": trial.program.bind(applied), "order": fingerprint(order)}
    trial.program.remember(usage, report["containers"], report)
    trial.program.project(*resource_records(report))

    def expected(sample):
        violations = violation_details(spec, sample["violations"])
        trial.program.project(*(row for row in sample["violations"] if type(row) is list), violations, *violations)
        return dict(report, violations=violations), spec["reason"] if violations else None

    if case != control:
        original, reason = expected(control)
        unchanged = dict(original, ok=reason is None, deployment_authorized=False)
        if reason:
            unchanged["reason"] = reason
        require(canonical(response) != canonical(unchanged), "mutant-survived")
        trial.program.remember(unchanged)
    trial.check(response, *expected(case))
    if trial.coverage:
        # Verify each decision before projecting to the v1 per-resource counts.
        expected_hits = sorted([0, key, slot, str(Fraction(bound))]
                               for slot, name in enumerate(sorted(rules))
                               for key, bound in rules[name].items())
        conditions = trial.coverage.pop("conditions", None)
        exact(conditions, expected_hits, "mutation-not-exercised")
        require(trial.coverage["hits"] == len(expected_hits), "mutation-not-exercised")
        trial.coverage["by_resource"] = dict(Counter(key for _, key, _, _ in conditions))
        trial.program.remember(conditions, trial.coverage)
        # A single checked hit (container, resource, rule, bound) is a
        # complete judgment even though the public report only gives counts.
        trial.program.project(*conditions)
    return {"violations": response["violations"], "ratios": response["containers"][0]["ratios"],
            "reason": response.get("reason")}


def views(trial, order, spec, case):
    steps = [{"id": item["id"], "expect": fingerprint(item["expect"]), "mode": "read"}
             for item in spec["steps"]]
    order["cases"] = [{"id": "view", "steps": steps}]
    trial.program.remember(order["cases"], *order["cases"], steps, *steps)
    trial.put("order", order)
    binding = fingerprint(order)
    reasons = spec["reasons"]
    plan = trial.call("plan", "--offline", append="plan")
    trial.event({"order": binding, "baseline": None}, "run")
    trial.check(plan, {"order": binding, "head": trial.head, "baseline": None, "offline": True,
                       "rejected_plans": 0, "admission_after": None, "planned": 1,
                       "probe": trial.program.bind(order["probe"]), "projections_frozen": True})
    instance = {k: order[k] for k in ("image", "suite", "environment", "fixture")}
    instance.update(order=binding, id="viewer", evidence=trial.program.bind(["instance", binding]))
    trial.put("instance", instance)
    platform = order["target"]["platform"]
    summary = {"planned": 1, "completed": 0, "target_platform": platform,
               "acceptance_platform": platform, "acceptance_image": order["image"],
               "target_business_verified": False, "admission": None, "rejected_admissions": 0,
               "admission_after": None, "rejected_plans": 0, "completed_steps": 0,
               "failed_attempts": 0, "withheld": 0, "by_instance": {}, "conflict": False,
               "rejected_reviews": 0, "coverage": fingerprint([]), "offline": True}

    trial.program.remember(summary)

    def step(index):
        item = {"case": "view", "step": steps[index]["id"], "mode": "read",
                "expect": steps[index]["expect"]}
        trial.program.remember(item)
        return item

    counts, stopped = [], None
    for i, count in enumerate(case["completed_steps"]):
        claim = trial.call("claim", "--instance", "instance", append="claim")
        token = trial.event({"case": "view", "step": steps[i]["id"], "instance": instance,
                             "write": False}, "token")
        held = dict(step(i), instance="viewer", token=token)
        trial.check(claim, dict(held, head=trial.head))
        # The observation comes only from the input trace, never claim.expect.
        view = case["observed"][i]
        result = {"token": token, "case": "view", "step": steps[i]["id"], "instance": "viewer",
                  "actual": fingerprint(view), "outcome": "observed",
                  "evidence": trial.program.bind([token, view])}
        trial.put("result", result)
        # Probe the first progress report or the second (transient) view, even
        # though the CLI also replays earlier results when it opens the state.
        target = 0 if trial.watch and trial.watch.function == "summary" else 1
        finish = trial.call("finish", "--result", "result", append="finish", probe=i == target)
        trial.event(result)
        summary["completed_steps"] = count
        if case["stop"] and i == len(case["completed_steps"]) - 1:
            stopped = dict(held, outcome=case["stop"])
            summary["failed_attempts"] += 1
        elif i + 1 == len(steps):
            summary.update(completed=1, coverage=fingerprint(["view"]), by_instance={"viewer": 1})
        trial.program.remember(summary, held, stopped)
        body = dict(summary, head=trial.head)
        trial.check(finish, dict(body, stopped=stopped) if stopped else body,
                    reasons["finish"] if stopped else None)
        status = trial.call("status")
        following = None if stopped or i + 1 == len(steps) else step(i + 1)
        trial.check(status, dict(body, pending=None, stopped=stopped, next=following))
        counts.append(status["completed_steps"])
    if stopped:
        trial.check(trial.call("claim", "--instance", "instance"), {}, reasons["claim"])
        trial.check(trial.call("merge"), {}, reasons["merge"])
        trial.check(trial.call("status"), dict(body, pending=None, stopped=stopped, next=None))
    else:
        merged = trial.call("merge", append="merge")
        challenge = trial.event({}, "challenge")
        trial.check(merged, dict(summary, challenge=challenge, head=trial.head))
        trial.check(trial.call("gate", "--repo", "unused", "--live", "unused",
                               "--export", "unused"), {}, reasons["gate"])
    return {"completed_steps": counts, "stop": (status["stopped"] or {}).get("outcome"),
            "completed": status["completed"],
            "observations": [e["data"]["actual"] for e in trial.events if e["action"] == "finish"]}


def observe(program, inputs, subject, criteria, name, watch, difference=None):
    order, export = copy.deepcopy(inputs)
    order["tool"] = program.tool
    is_probe = name in criteria["probe"]["cases"]
    spec = criteria["probe" if is_probe else "views"]
    control = spec["cases"][name]
    case = dict(control, **(difference or {}))
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve() / "trial"
        root.mkdir(mode=0o700)
        trial = Trial(root, program, watch)
        try:
            if is_probe:
                actual = resources(trial, order, export, spec, case, control)
            else:
                actual = views(trial, order, spec, case)
            program.remember(case, actual)
            actual["effects"] = [event["action"] for event in trial.events]
            exact(actual["effects"], spec["effects"] if is_probe else case["effects"],
                  "unexpected-effects")
            require(not watch or trial.coverage, "mutation-not-exercised")
        except Blocked as error:
            raise Blocked(error.reason, sample=name, mutation=difference is not None,
                          executed=len(trial.commands)) from None
        # Only the tool fingerprint varies between the two copies. Generated
        # tokens are checked within each run against the corresponding journal.
        normalized = [dict(order, tool=subject["tool"]), export if is_probe else case["observed"]]
        return {"input": program.bind(normalized), "actual": actual, "coverage": trial.coverage,
                "tool": program.tool, "assertion": watch.assertion if watch else None,
                "calls": [[c["command"], c["rc"], c["reason"]] for c in trial.commands],
                "evidence": program.bind([subject, program.tool, name, trial.commands])}
