"""Replay the frozen suite, never a directory of result filenames."""
from collections import Counter

from .common import (MAX_AGE, Blocked, acceptance_artifact, digest, fields, fingerprint,
                     identifier, observation, require, reserved, source_evidence)
from .journal import nonce
from .provenance import check_continuity, frozen_start
from .resources import verify_admission


class Progress:
    def __init__(self, order, journal, *, planning=False):
        self.order, self.journal = order, journal
        self.binding = fingerprint(order)
        self.artifact = acceptance_artifact(order)
        self.steps = [(case["id"], step) for case in order["cases"] for step in case["steps"]]
        self.position = self.failures = self.withheld = 0
        self.completed = {}
        self.instances = {}
        self.plan = self.baseline = None
        self.instance = self.pending = self.stop = self.challenge = None
        self.attempt = self.conflict = None
        self.rejected = self.rejected_plans = 0
        self.admission = self.admitting = None
        self.admission_after = None
        self.denials = 0
        self.results = {}
        self.approved = {}
        self.written = set()
        self.awaiting_claim = False
        self.since = 0
        events = iter(journal.events)
        self.start = None
        # The links already contain every prior head. Include the last head
        # too, so replay enforces the same exclusions as the next live write.
        internal = {event["previous"] for event in journal.events}
        internal.add(journal.head)
        if journal.events and journal.events[0]["action"] == "start":
            self.start = frozen_start(order, journal)
            next(events)
            internal.add(digest(self.start["run"]))
            internal.update(self.start["comparison"].values())
        # Facts may recur as facts. External evidence is single-use. Keep
        # retained originals apart from unsuccessful attempts so a fact
        # discovered later can invalidate a dependency without tainting retries.
        reserved_ids = reserved(order, internal)
        self.originals = set(source_evidence(order))
        self.facts = reserved_ids - self.originals
        self.spent = self.originals.copy()
        if self.start:
            self.record(self.start["evidence"])
        for event in events:
            self.apply(event)
        if self.admitting is not None:
            self.deny_admission(self.admitting["at"])  # Interrupted after reservation.
        if planning:
            require(self.plan is None, "state-already-planned")
        else:
            require(self.plan is not None, "plan-required")

    def install(self, plan):
        require(self.plan is None, "state-already-planned")
        data = fields(plan["data"], "order baseline run")
        require(data["order"] == self.binding, "order-changed")
        self.issue(data["run"], "reused-evidence")
        baseline = data["baseline"]
        require((baseline is None) == (self.start is None), "start-required")
        if baseline is not None:
            fields(baseline, "comparison resources live export observed_at")
            retained = self.check_attempt(baseline["resources"]["snapshot"])
            require(all(baseline[k] == self.attempt[k] for k in ("live", "export")),
                    "wrong-plan-evidence")
            check_continuity(self.start, baseline["comparison"])
            require("previous_release" in self.order and
                    baseline["comparison"]["previous_release"] == fingerprint(self.order["previous_release"]),
                    "previous-release-required")
            self.facts.add(digest(baseline["resources"]["snapshot"]))
            self.originals = retained
            self.admission_after = plan["at"]
            self.attempt = None
        self.plan, self.baseline = plan, baseline

    def issue(self, value, reason):
        require(digest(value) not in self.facts and value not in self.spent, reason)
        self.facts.add(value)

    def register(self, data):
        # Only the selected digest sets are written before evaluation. Replay
        # keeps them even after rejection or a crash between journal entries.
        for refs, known in ((data["facts"], self.facts), (data.get("sources", []), self.spent)):
            require(type(refs) is list and refs == sorted({digest(v) for v in refs}),
                    "invalid-receipt-references")
            known.update(refs)

    def spend(self, value):
        """Reserve even a rejected reference, reporting whether it was unavailable."""
        if type(value) is list:
            # A list denotes a malformed submission, never a valid receipt.
            self.spent.update(digest(ref) for ref in value)
            return True
        if value is None:
            return False
        reused = digest(value) in self.facts or value in self.spent
        self.spent.add(value)
        return reused

    def record(self, value):
        require(not self.spend(digest(value)), "reused-evidence")
        self.originals.add(value)

    def use(self, receipt):
        fields(receipt, "id order suite environment fixture evidence " +
               ("platform image commit index build" if "platform" in self.artifact else "image"), "platform")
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
        self.issue(data["token"], "duplicate-claim")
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
        if type(data["actual"]) is str:
            self.facts.add(data["actual"])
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
                self.facts.add(fingerprint(list(self.completed)))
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
                "admission_after": self.admission_after, "rejected_plans": self.rejected_plans,
                "completed_steps": self.position, "failed_attempts": self.failures,
                "withheld": self.withheld, "by_instance": dict(counts),
                "conflict": self.conflict is not None, "rejected_reviews": self.rejected,
                "coverage": fingerprint(list(self.completed)), "offline": self.baseline is None}

    def deny_admission(self, at):
        # A bad timestamp in the input cannot move this local cutoff forward
        # or backward. A receipt from the same whole second is ambiguous.
        self.admission_after = max(self.admission_after, self.admitting["at"], at)
        self.admitting = None
        self.denials += 1

    def review_admission(self, action, data, at):
        require(self.baseline is not None, "offline-plan")
        if action == "admission-submitted":
            self.register(fields(data, "evidence facts"))
            self.admission = self.challenge = None
            self.admitting = {"at": at, "evidence": data["evidence"],
                              "reused": self.spend(data["evidence"])}
            return
        require(self.admitting is not None, "missing-admission-attempt")
        if action == "admission-rejected":
            identifier(fields(data, "reason")["reason"])
            self.deny_admission(at)
            return
        reference = verify_admission(self.order, self.plan, data, at)
        require(reference == self.admitting["evidence"] and not self.admitting["reused"],
                "reused-evidence")
        require(data["observed_at"] <= self.admitting["at"] <= at, "stale-or-future-evidence")
        require(data["observed_at"] > self.admission_after, "admission-not-newer")
        self.admission = {"review": "dry-run-only", "evidence": reference,
                          "observed_at": data["observed_at"], "pull_verified": False,
                          "readiness_verified": False}
        self.admitting = None

    def apply(self, event):
        action, data, at = event["action"], event["data"], event["at"]
        require(self.conflict is None, "receipt-conflict")
        if self.admitting and action not in ("admission", "admission-rejected"):
            self.deny_admission(self.admitting["at"])
        if action == "plan":
            self.install(event)
            return
        if self.plan is None:
            require(self.start and action in ("consume", "collected", "rejected"), "plan-required")
            self.review(action, data, at)
            return
        if action in ("admission-submitted", "admission", "admission-rejected"):
            self.review_admission(action, data, at)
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
        require(action in self.REVIEW_FIELDS, "unknown-event")
        self.require_complete()
        self.review(action, data, at)

    def require_complete(self):
        require(self.position == len(self.steps) and not self.stop and not self.pending and
                list(self.completed) == [c["id"] for c in self.order["cases"]], "incomplete-suite")

    def check_attempt(self, snapshot=None):
        require(self.attempt and self.attempt["live"] and self.attempt["export"], "incomplete-review")
        require(not self.attempt["reused"], "reused-evidence")
        return self.check_evidence((self.attempt["live"], self.attempt["export"]), snapshot)

    def check_evidence(self, additional=(), snapshot=None, *, facts=()):
        """Return the supporting originals after checking journal and caller-supplied facts."""
        required = self.originals.union(additional)
        if self.admission:
            required.add(self.admission["evidence"])
        require(snapshot not in required and required.isdisjoint(self.facts)
                and required.isdisjoint(facts), "reused-evidence")
        return required

    REVIEW_FIELDS = {"consume": "challenge order live export facts sources", "collected": "challenge export",
                     "rejected": "challenge reason snapshot", "merge": "challenge", "verified": "challenge"}

    def review(self, action, data, at):
        fields(data, self.REVIEW_FIELDS[action])
        challenge = digest(data["challenge"])
        if action == "merge":
            self.issue(challenge, "duplicate-challenge")
            if self.attempt is not None:
                self.rejected += 1  # An interrupted review consumed its evidence.
                self.attempt = None
            self.challenge, self.since = challenge, at
        elif action == "consume":
            require(data["order"] == self.binding, "order-changed")
            if self.plan is None:
                require(challenge == self.order["start"], "wrong-challenge")
                if self.attempt is not None:
                    self.rejected_plans += 1  # A previous plan attempt was interrupted.
            else:
                require(self.challenge == challenge and self.baseline is not None, "already-consumed")
                self.challenge = None
            self.attempt = {"challenge": challenge, "reused": False}
            self.register(data)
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
                retained = self.check_attempt()
                require(0 <= at - self.since <= MAX_AGE, "expired-challenge")
                # The verified round depended on both inputs and its admission.
                # Replaced or unsuccessful inputs alone stay in spent.
                self.originals = retained
            else:
                identifier(data["reason"])
                # A denied policy can differ from the eventual baseline. Its
                # fingerprint is still an internal reference after recovery.
                if data["snapshot"] is not None:
                    self.facts.add(digest(data["snapshot"]))
                if self.plan is None:
                    self.rejected_plans += 1
                else:
                    self.rejected += 1
            self.attempt = None

    def reserve_receipt(self, name, value):
        # Record both identifiers before checking freshness or comparing facts.
        # A bad or duplicate first input must not make the other one reusable.
        if self.spend(value):
            self.attempt["reused"] = True
        self.attempt[name] = value

    def change(self, action, data):
        self.journal.append(action, data, validate=self.apply)
        self.facts.add(self.journal.head)

    def take(self, instance, write_case, write_step):
        current = self.current()
        write = write_case is not None or write_step is not None
        if write:
            require((write_case, write_step) == (current["case"], current["step"]),
                    "wrong-write-step")
        self.change("claim", {"token": nonce(), "case": current["case"], "step": current["step"],
                              "instance": instance, "write": write})
        return dict(self.pending, head=self.journal.head)
