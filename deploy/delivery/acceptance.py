"""Replay the frozen suite, never a directory of result filenames."""
from collections import Counter

from .common import digest, fields, fingerprint, identifier, observation, require, reserved
from .journal import nonce


class Progress:
    def __init__(self, order, journal):
        self.order, self.journal = order, journal
        self.binding = fingerprint(order)
        self.steps = [(case["id"], step) for case in order["cases"] for step in case["steps"]]
        self.position = self.failures = self.withheld = 0
        self.completed = {}
        self.instances = {}
        self.evidence = reserved(order)
        self.tokens = set()
        self.instance = self.pending = self.stop = self.challenge = None
        self.consumed = None
        self.awaiting_claim = False
        self.since = 0
        plan, *events = journal.events
        require(plan["action"] == "plan", "missing-plan")
        data = fields(plan["data"], "order baseline run")
        require(data["order"] == self.binding, "order-changed")
        digest(data["run"])
        self.baseline = data["baseline"]
        if self.baseline is not None:
            fields(self.baseline, "comparison resources live export observed_at")
            self.record(self.baseline["live"])
            self.record(self.baseline["export"])
        for event in events:
            self.apply(event["action"], event["data"], event["at"])

    def record(self, value):
        require(digest(value) not in self.evidence and value not in self.tokens, "reused-evidence")
        self.evidence.add(value)

    def use(self, receipt):
        fields(receipt, "id order image suite environment fixture evidence")
        key = identifier(receipt["id"])
        require(receipt["order"] == self.binding and
                all(receipt[k] == self.order[k] for k in ("image", "suite", "environment", "fixture")),
                "non-equivalent-instance")
        if key in self.instances:
            require(receipt == self.instances[key], "instance-drift")
        else:
            self.record(receipt["evidence"])
            self.instances[key] = receipt
        self.instance = key

    def current(self):
        require(self.position < len(self.steps), "suite-complete")
        case, step = self.steps[self.position]
        return {"case": case, "step": step["id"], "expect": step["expect"], "mode": step["mode"]}

    def claim(self, data):
        fields(data, "token case step instance write")
        require(self.pending is None and self.stop is None, "unsettled-step")
        current = self.current()
        require(all(data[k] == current[k] for k in ("case", "step")), "out-of-order")
        require(data["write"] is (current["mode"] == "write"), "explicit-write-required")
        require(digest(data["token"]) not in self.tokens, "duplicate-claim")
        self.tokens.add(data["token"])
        previous = self.instance
        self.use(data["instance"])
        require(previous in (None, self.instance), "resume-required")
        self.pending = dict(current, token=data["token"], instance=self.instance)
        self.awaiting_claim = False

    def finish(self, data):
        fields(data, "token case step instance evidence outcome actual")
        require(self.pending is not None and all(data[k] == self.pending[k]
                for k in ("token", "case", "step", "instance")), "wrong-or-finished-claim")
        self.record(data["evidence"])
        outcome, actual = data["outcome"], data["actual"]
        if outcome == "observed":
            outcome = "passed" if observation(actual) == self.pending["expect"] else "failed"
        else:
            require(outcome in ("failed", "unknown", "withheld") and actual is None,
                    "invalid-outcome")
        if outcome == "passed":
            case = self.pending["case"]
            self.position += 1
            if self.position == len(self.steps) or self.steps[self.position][0] != case:
                require(case not in self.completed, "duplicate-completion")
                self.completed[case] = self.instance
        else:
            self.failures += outcome == "failed"
            self.withheld += outcome == "withheld"
            self.stop = dict(self.pending, outcome=outcome)
        self.pending = None

    def resume(self, data):
        fields(data, "instance proof")
        require(self.pending is None, "in-progress")
        require(not self.awaiting_claim, "handoff-already-bound")
        self.awaiting_claim = True
        current = self.current()
        previous = self.instance
        self.use(data["instance"])
        proof = data["proof"]
        if self.stop is None:
            require(proof is None and previous and previous != self.instance and self.position
                    and self.steps[self.position - 1][0] != current["case"], "not-case-boundary")
            return
        require(current["mode"] == "read" and self.stop["outcome"] in ("failed", "withheld"),
                "non-replayable")
        require(proof is not None, "independent-proof-required")
        fields(proof, "token instance decision approval checks")
        require(proof["token"] == self.stop["token"] and proof["instance"] == self.instance,
                "wrong-resume-proof")
        self.record(proof["approval"])
        # A withheld batch needs independent non-dispatch evidence for *each*
        # remaining read in this case. A known failed read is a different decision.
        withheld = self.stop["outcome"] == "withheld"
        decision = "not-sent" if withheld else "retry-failed-read"
        require(proof["decision"] == decision, "wrong-decision")
        expected = []
        for case, step in self.steps[self.position:]:
            if case != current["case"]:
                break
            require(step["mode"] == "read", "non-replayable")
            expected.append((case, step["id"]))
            if not withheld:
                break
        checks = proof["checks"]
        require(type(checks) is list and len(checks) == len(expected), "incomplete-proof")
        for check, pair in zip(checks, expected):
            fields(check, "case step evidence")
            require((check["case"], check["step"]) == pair, "wrong-check")
            self.record(check["evidence"])
        self.stop = None

    def summary(self):
        counts = Counter(self.completed.values())
        return {"planned": len(self.order["cases"]), "completed": len(self.completed),
                "completed_steps": self.position, "failed_attempts": self.failures,
                "withheld": self.withheld, "by_instance": dict(counts),
                "coverage": fingerprint(list(self.completed)), "offline": self.baseline is None}

    def apply(self, action, data, at):
        if action in ("claim", "finish", "resume"):
            getattr(self, action)(data)
            return
        require(action in ("merge", "consume", "verified"), "unknown-event")
        require(self.position == len(self.steps) and not self.stop and not self.pending and
                list(self.completed) == [c["id"] for c in self.order["cases"]], "incomplete-suite")
        fields(data, "challenge live export" if action == "verified" else "challenge")
        challenge = digest(data["challenge"])
        if action == "merge":
            require(challenge not in self.tokens, "duplicate-challenge")
            self.tokens.add(challenge)
            self.consumed = None
            self.challenge, self.since = challenge, at
        elif action == "consume":
            require(self.challenge == challenge, "already-consumed")
            self.consumed, self.challenge = challenge, None
        else:
            require(self.consumed == challenge and self.baseline is not None, "invalid-review")
            self.record(data["live"])
            self.record(data["export"])
            self.consumed = None

    def change(self, action, data):
        self.apply(action, data, 0)
        self.journal.append(action, data)

    def take(self, instance, write_case, write_step):
        current = self.current()
        write = write_case is not None or write_step is not None
        if write:
            require((write_case, write_step) == (current["case"], current["step"]),
                    "wrong-write-step")
        self.change("claim", {"token": nonce(), "case": current["case"], "step": current["step"],
                              "instance": instance, "write": write})
        return dict(self.pending, head=self.journal.head)
