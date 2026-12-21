"""Independent oracles for real CLI responses and the files each command changes."""
import copy
import tempfile
from pathlib import Path

from .common import Blocked, canonical, digest, fingerprint, require
from .journal import locked


def exact(actual, expected, reason):
    # In particular, JSON false is not the integer zero.
    require(canonical(actual) == canonical(expected), reason)


class Trial:
    def __init__(self, root, program, watch):
        self.root, self.program, self.watch = root, program, watch
        self.inputs, self.events, self.commands = {}, [], []
        self.coverage = self.head = None
        self.nonces = set()

    def put(self, name, value):
        self.inputs[name] = canonical(value)
        (self.root / name).write_bytes(self.inputs[name])

    def call(self, command, *options, append=None, probe=False):
        args = [command, "--order", "order"]
        if command != "resources":
            args.extend(["--state", "state"])
        data, coverage = self.program.invoke(self.root, [*args, *options],
                                             self.watch if probe else None)
        if coverage:
            self.coverage = coverage
        expected = set(self.inputs)
        if self.events or append:
            expected.add("state")
        require({p.name for p in self.root.iterdir()} == expected and all(
            not (self.root / k).is_symlink() and (self.root / k).read_bytes() == v
            for k, v in self.inputs.items()), "unexpected-side-effect")
        if "state" in expected:
            with locked(self.root / "state") as journal:
                if append:
                    event = journal.events[-1]
                    require(event["action"] == append, "wrong-event")
                    self.events.append(event)
                exact(journal.events, self.events, "wrong-history")
                self.head = journal.head
        self.commands.append({"command": command, "reason": data.get("reason"),
                              "rc": 0 if data["ok"] else 1, "response": fingerprint(data),
                              "head": self.head})
        return data

    def check(self, response, body, reason=None):
        expected = dict(body, ok=reason is None, deployment_authorized=False)
        if reason is not None:
            expected["reason"] = reason
        exact(response, expected, "unexpected-" + self.commands[-1]["command"])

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


def resources(trial, order, export, spec, case, control):
    amounts = {"requests": spec["requests"], "limits": case["limits"]}
    order["probe"]["spec"]["containers"][0]["resources"] = amounts
    order["reserve"] = {}
    rule = {"type": "Container", "maxLimitRequestRatio": spec["maximum"]}
    export["limits"]["items"][0]["spec"]["limits"] = [rule]
    export["quotas"]["items"] = []
    trial.put("order", order)
    trial.put("export", export)
    response = trial.call("resources", "--export", "export", probe=True)
    usage = dict(amounts, ratios=case["ratios"])
    report = {"containers": [usage], "pod": usage, "quota_usage": amounts, "quotas": [],
              "snapshot": fingerprint([["bounds", None, rule]]), "order": fingerprint(order)}

    def expected(sample):
        violations = [dict(spec["violation"], resource=k) for k in sample["violations"]]
        return dict(report, violations=violations), spec["reason"] if violations else None

    if case != control:
        original, reason = expected(control)
        unchanged = dict(original, ok=reason is None, deployment_authorized=False)
        if reason:
            unchanged["reason"] = reason
        require(canonical(response) != canonical(unchanged), "mutant-survived")
    trial.check(response, *expected(case))
    return {"violations": response["violations"], "ratios": response["containers"][0]["ratios"],
            "reason": response.get("reason")}


def views(trial, order, spec, case):
    steps = [{"id": item["id"], "expect": fingerprint(item["expect"]), "mode": "read"}
             for item in spec["steps"]]
    order["cases"] = [{"id": "view", "steps": steps}]
    trial.put("order", order)
    binding = fingerprint(order)
    reasons = spec["reasons"]
    plan = trial.call("plan", "--offline", append="plan")
    trial.event({"order": binding, "baseline": None}, "run")
    trial.check(plan, {"order": binding, "head": trial.head, "baseline": None, "offline": True,
                       "rejected_plans": 0, "admission_after": None, "planned": 1,
                       "probe": fingerprint(order["probe"]), "projections_frozen": True})
    instance = {k: order[k] for k in ("image", "suite", "environment", "fixture")}
    instance.update(order=binding, id="viewer", evidence=fingerprint(["instance", binding]))
    trial.put("instance", instance)
    platform = order["target"]["platform"]
    summary = {"planned": 1, "completed": 0, "target_platform": platform,
               "acceptance_platform": platform, "acceptance_image": order["image"],
               "target_business_verified": False, "admission": None, "rejected_admissions": 0,
               "admission_after": None, "rejected_plans": 0, "completed_steps": 0,
               "failed_attempts": 0, "withheld": 0, "by_instance": {}, "conflict": False,
               "rejected_reviews": 0, "coverage": fingerprint([]), "offline": True}

    def step(index):
        return {"case": "view", "step": steps[index]["id"], "mode": "read",
                "expect": steps[index]["expect"]}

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
                  "evidence": fingerprint([token, view])}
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
        root.mkdir()
        trial = Trial(root, program, watch)
        try:
            if is_probe:
                actual = resources(trial, order, export, spec, case, control)
            else:
                actual = views(trial, order, spec, case)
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
        return {"input": fingerprint(normalized), "actual": actual, "coverage": trial.coverage,
                "tool": program.tool, "assertion": watch.assertion if watch else None,
                "calls": [[c["command"], c["rc"], c["reason"]] for c in trial.commands],
                "evidence": fingerprint([subject, program.tool, name, trial.commands])}
