"""Replay the frozen suite, never a directory of result filenames."""
import time
from collections import Counter

from .common import (MAX_AGE, Blocked, acceptance_artifact, digest, fields, fingerprint,
                     identifier, observation, require, reserved)
from .journal import nonce
from .provenance import check_continuity, frozen_start
from .resources import verify_admission


class Progress:
    def __init__(self, order, journal):
        self.order, self.journal = order, journal
        self.binding = fingerprint(order)
        self.artifact = acceptance_artifact(order)
        self.steps = [(case["id"], step) for case in order["cases"] for step in case["steps"]]
        self.position = self.failures = self.withheld = 0
        self.completed = {}
        self.instances = {}
        self.evidence = reserved(order)
        self.tokens = set()
        self.instance = self.pending = self.stop = self.challenge = None
        self.attempt = self.conflict = None
        self.rejected = 0
        self.admission = None
        self.denials = 0
        self.results = {}
        self.approved = {}
        self.written = set()
        self.awaiting_claim = False
        self.since = 0
        events = iter(journal.events)
        self.start = None
        if journal.events[0]["action"] == "start":
            self.start = frozen_start(order, journal)
            next(events)
            self.evidence.add(self.start["comparison"]["managed_image"])
            self.record(self.start["evidence"])
        plan = next(events, None)
        require(plan is not None, "plan-required")
        require(plan["action"] == "plan", "missing-plan")
        self.plan = plan
        self.evidence.add(fingerprint(plan))
        data = fields(plan["data"], "order baseline run")
        require(data["order"] == self.binding, "order-changed")
        digest(data["run"])
        self.baseline = data["baseline"]
        require((self.baseline is None) == (self.start is None), "start-required")
        if self.baseline is not None:
            fields(self.baseline, "comparison resources live export observed_at")
            check_continuity(self.start, self.baseline["comparison"])
            self.record(self.baseline["live"])
            self.record(self.baseline["export"])
        for event in events:
            self.apply(event["action"], event["data"], event["at"])

    def record(self, value):
        require(digest(value) not in self.evidence and value not in self.tokens, "reused-evidence")
        self.evidence.add(value)

    def use(self, receipt):
        fields(receipt, "id order suite environment fixture evidence " + " ".join(self.artifact),
               "platform")
        key = identifier(receipt["id"])
        expected = {"order": self.binding, **self.artifact}
        if "platform" in receipt:
            expected.setdefault("platform", self.order["target"]["platform"])
        expected.update({k: self.order[k] for k in ("suite", "environment", "fixture")})
        require(all(receipt[k] == value for k, value in expected.items()), "non-equivalent-instance")
        if key in self.instances:
            require(receipt == self.instances[key], "instance-drift")
        else:
            self.record(receipt["evidence"])
            self.instances[key] = receipt
        self.instance = key

    def current(self):
        require(self.position < len(self.steps), "suite-complete")
        case, step = self.steps[self.position]
        info = {"case": case, "step": step["id"], "expect": step["expect"], "mode": step["mode"]}
        if (case, step["id"]) in self.approved:
            info["approved_instance"] = self.approved[case, step["id"]]
        return info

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
        require(current.get("approved_instance", self.instance) == self.instance, "wrong-step-instance")
        require(previous in (None, self.instance), "resume-required")
        self.pending = dict(current, token=data["token"], instance=self.instance)
        self.awaiting_claim = False

    @staticmethod
    def validate_result(data):
        fields(data, "token case step instance evidence outcome actual")
        digest(data["token"])
        digest(data["evidence"])
        if data["outcome"] == "observed":
            observation(data["actual"])
        else:
            require(data["outcome"] in ("failed", "unknown", "withheld") and data["actual"] is None,
                    "invalid-outcome")

    def submit(self, data):
        self.validate_result(data)
        previous = self.results.get(data["token"])
        if previous:
            require(previous != data, "duplicate-finish")
            # A contradiction must survive this failing command, even when
            # another claim is pending or merge has already issued a challenge.
            self.change("conflict", data)
            raise Blocked("receipt-conflict", head=self.journal.head)
        self.change("finish", data)

    def finish(self, data):
        self.validate_result(data)
        require(self.pending is not None and all(data[k] == self.pending[k]
                for k in ("token", "case", "step", "instance")), "wrong-or-finished-claim")
        self.record(data["evidence"])
        self.results[data["token"]] = data
        outcome, actual = data["outcome"], data["actual"]
        if outcome == "observed":
            outcome = "passed" if actual == self.pending["expect"] else "failed"
        if outcome == "passed":
            case = self.pending["case"]
            if self.pending["mode"] == "write":
                self.written.add(case)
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
        require(previous == self.instance or current["case"] not in self.written,
                "write-state-not-transferable")
        proof = data["proof"]
        if self.stop is None:
            boundary = self.position and self.steps[self.position - 1][0] != current["case"]
            returning = current.get("approved_instance") == self.instance
            require(proof is None and previous and previous != self.instance
                    and (returning or boundary), "not-case-boundary")
            return
        require(current["mode"] == "read" and self.stop["outcome"] in ("failed", "withheld"),
                "non-replayable")
        require(proof is not None, "independent-proof-required")
        # The whole statement comes from the independent reviewer. Its order
        # digest covers the exact candidate, suite and ordered steps, while the
        # single-use claim token identifies this particular stop within the run.
        fields(proof, "source order token instance decision checks evidence")
        require(proof["source"] == "independent-review", "independent-proof-required")
        require(proof["order"] == self.binding, "wrong-approval-order")
        require(proof["token"] == self.stop["token"] and proof["instance"] == self.instance,
                "wrong-resume-proof")
        self.record(proof["evidence"])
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
            self.approved[pair] = self.instance
        if not withheld and previous != self.instance:
            # A retry can delegate exactly one step. Keep existing approvals,
            # and return any unassigned remainder of this case to its owner.
            for case, step in self.steps[self.position + 1:]:
                if case != current["case"]:
                    break
                self.approved.setdefault((case, step["id"]), previous)
        self.stop = None

    def summary(self):
        counts = Counter(self.completed.values())
        target = self.order["target"]["platform"]
        return {"planned": len(self.order["cases"]), "completed": len(self.completed),
                "target_platform": target, "acceptance_platform": self.artifact.get("platform", target),
                "acceptance_image": self.artifact["image"], "target_business_verified": False,
                "admission": self.admission, "rejected_admissions": self.denials,
                "completed_steps": self.position, "failed_attempts": self.failures,
                "withheld": self.withheld, "by_instance": dict(counts),
                "conflict": self.conflict is not None, "rejected_reviews": self.rejected,
                "coverage": fingerprint(list(self.completed)), "offline": self.baseline is None}

    def apply(self, action, data, at):
        require(self.conflict is None, "receipt-conflict")
        if action in ("admission", "admission-rejected"):
            require(self.baseline is not None, "offline-plan")
            if action == "admission":
                reference = verify_admission(self.order, self.plan, data, at)
                self.record(reference)
                self.admission = {"review": "dry-run-only", "evidence": reference,
                                  "observed_at": data["observed_at"], "pull_verified": False,
                                  "readiness_verified": False}
            else:
                fields(data, "reason evidence")
                identifier(data["reason"])
                if data["evidence"] is not None:
                    self.evidence.add(digest(data["evidence"]))
                self.admission = None
                self.denials += 1
            self.challenge = None
            return
        if action == "conflict":
            self.validate_result(data)
            original = self.results.get(data["token"])
            require(original and all(data[k] == original[k] for k in ("instance", "case", "step")),
                    "wrong-or-finished-claim")
            require(data != original, "duplicate-finish")
            self.conflict = data
            self.challenge = None
            return
        if action in ("claim", "finish", "resume"):
            getattr(self, action)(data)
            return
        require(action in ("merge", "consume", "collected", "verified", "rejected"), "unknown-event")
        require(self.position == len(self.steps) and not self.stop and not self.pending and
                list(self.completed) == [c["id"] for c in self.order["cases"]], "incomplete-suite")
        extra = {"consume": " live export", "collected": " export", "rejected": " reason"}
        fields(data, "challenge" + extra.get(action, ""))
        challenge = digest(data["challenge"])
        if action == "merge":
            require(challenge not in self.tokens, "duplicate-challenge")
            self.tokens.add(challenge)
            if self.attempt is not None:
                self.rejected += 1  # An interrupted review consumed its evidence.
                self.attempt = None
            self.challenge, self.since = challenge, at
        elif action == "consume":
            require(self.challenge == challenge and self.baseline is not None, "already-consumed")
            self.challenge = None
            self.attempt = {"challenge": challenge, "reused": False}
            self.reserve_receipt("live", data["live"])
            self.reserve_receipt("export", data["export"])
        else:
            require(self.attempt and self.attempt["challenge"] == challenge, "invalid-review")
            if action == "collected":
                require(self.attempt["export"] is None, "already-collected")
                self.reserve_receipt("export", digest(data["export"]))
                return
            if action == "verified":
                require(self.admission is not None, "admission-required")
                require(self.attempt["live"] and self.attempt["export"], "incomplete-review")
                require(not self.attempt["reused"], "reused-evidence")
                require(0 <= at - self.since <= MAX_AGE, "expired-challenge")
            else:
                identifier(data["reason"])
                self.rejected += 1
            self.attempt = None

    def reserve_receipt(self, name, value):
        # Record both identifiers before checking freshness or comparing facts.
        # A bad or duplicate first input must not make the other one reusable.
        if value is not None:
            if digest(value) in self.evidence or value in self.tokens:
                self.attempt["reused"] = True
            self.evidence.add(value)
        self.attempt[name] = value

    def change(self, action, data):
        at = int(time.time())
        self.apply(action, data, at)
        self.journal.append(action, data, at)

    def take(self, instance, write_case, write_step):
        current = self.current()
        write = write_case is not None or write_step is not None
        if write:
            require((write_case, write_step) == (current["case"], current["step"]),
                    "wrong-write-step")
        self.change("claim", {"token": nonce(), "case": current["case"], "step": current["step"],
                              "instance": instance, "write": write})
        return dict(self.pending, head=self.journal.head)
