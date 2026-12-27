"""Adversarial original-domain lookups with the pinned, unchanged supervisor."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_supervised
from delivery import goal, goal_access, goal_coverage as coverage, goal_handover, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, wire
from delivery.journal import locked
from delivery.private_order import put
from intake import batch, supervised

sample = test_supervised.sample


class History(unittest.TestCase):
    def setUp(self):
        x = self.x = test_supervised.Delegated()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.t, self.other = x.t, x.worker(2, 1000, stage="other")
        self.claim = x.t.fragments["goal-fact-"+self.other[7:]]
        self.index, self.show = x.workers["ctx_2"]
        self.d = self.show["dispatch"]

    def exit(self, *, clear=True):
        sample.Continuity.exit(self.x, 2, 5011)
        self.d["capabilityRevokedAt"] = sample.iso(sample.START+5010)
        self.index["completed_at"] = sample.iso(sample.START+5012)
        self.show["worker"].update(stage="succeeded", state="settled")
        self.assertEqual(self.show["observation"]["status"], "live")
        if clear:
            self.index.update(dispatch_id=None, assignee_handle=None)

    def check(self, raw):
        return self.x.tick("resume", [self.x.observed(raw)])

    def reread(self):
        return supervised.observe_bound(self.t.trust, self.other)

    def test_cleared_first_batch_requires_two_authenticated_reads(self):
        x = self.x
        self.exit()
        row, show = self.index, self.show
        unchanged = wire(row)
        for lost in ("dispatch-show", "worker-show"):
            def native(ctx, verb, *args, **kwargs):
                if verb == lost and args[-1] in ("task_2", "ctx_2"):
                    raise Blocked("native-read-unavailable")
                return x.native(ctx, verb, *args, **kwargs)
            with self.subTest(lost=lost), patch.object(orca, "call", side_effect=native), self.assertRaises(Blocked):
                x.read()
        for name, value in (("task_id", "task_1"), ("consumer_generation", True), ("run_id", "run_elsewhere"),
                            ("creator_orca_session_id", sample.actor(2)), ("assignee_orca_session_id", sample.actor(1)),
                            ("assignee_handle", x.seat["handle"]), ("process_incarnation", "structured:invalid"),
                            ("completed_at", row["completed_at"]), ("capability_revoked_at", None),
                            ("dispatched_at", sample.iso(sample.START)), ("error", "inconsistent")):
            invalid = dict(x.dispatch(show), **{name: value})
            with self.subTest(name=name), patch.object(x, "dispatch", return_value=invalid), \
                    self.assertRaisesRegex(Blocked, "goal-link-unresolved"):
                x.read()
        with patch.dict(self.d, status="dispatched", completedAt=None, capabilityRevokedAt=None), \
                self.assertRaisesRegex(Blocked, "goal-link-unresolved"):
            x.read()
        self.assertFalse((self.t.home / "continuity").exists())
        full = x.stage()
        x.accept()
        for event in ("entrusted", "before-return", "resume"):
            state = x.tick(event)
            self.assertEqual(state["active"], [x.ref])
            self.assertTrue(x.gate(event)["available"])
            projection = self.reread()
            self.assertEqual(frame(projection)["observation"]["task_status"], "completed")
            self.assertEqual(frame(projection)["observation"]["linkage"]["dispatch"], h(x.dispatch(show)))
            with patch.dict(row, completed_at=self.d["completedAt"]), self.assertRaisesRegex(Blocked, batch.DRIFT):
                x.gate(event)
            for key in ("completedAt", "capabilityRevokedAt"):
                with patch.dict(self.d, {key: row["completed_at"]}), self.assertRaises(Blocked):
                    x.gate(event)
            self.assertEqual(wire(row), unchanged)
        self.assertEqual(len(full.terminal_sources), 1)

    def test_dispatch_only_original_pins_the_dispatch_but_does_not_supply_a_task_clock(self):
        x, t = self.x, self.t
        x.stage()
        x.accept()
        x.tick("resume")
        self.exit(clear=False)
        t.now += 1
        with patch.dict(self.index, status="dispatched", completed_at=None):
            raw = self.reread()
        observation = frame(raw)["observation"]
        self.assertNotIn("task_status", observation)
        self.assertNotIn("task-ended", observation["also"])
        self.assertEqual(self.check(raw)["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])
        for change in (dict(completedAt=sample.iso(sample.START+5010)),
                       dict(capabilityRevokedAt=sample.iso(sample.START+5009))):
            with self.subTest(change=change), patch.dict(self.d, change), self.assertRaisesRegex(Blocked, batch.DRIFT):
                x.gate("resume")
        with patch.dict(self.index, status="failed", completed_at=sample.iso(sample.START+5015)):
            self.assertTrue(x.gate("resume")["available"])
        self.assertNotIn("task_status", frame(raw)["observation"])

    def test_status_without_a_task_clock_survives_reopen_and_independent_clock_arrival(self):
        x, t = self.x, self.t
        x.stage()
        x.accept()
        x.tick("resume")
        self.exit()
        original, self.index["completed_at"] = self.index["completed_at"], None
        t.now += 1
        partial = self.reread()
        obs = frame(partial)["observation"]
        self.assertEqual(obs["task_status"], "completed")
        self.assertNotIn("task-ended", obs["also"])
        self.assertEqual(self.check(partial)["active"], [x.ref])
        x.accept()
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(self.index, status="failed"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.gate("resume")
        self.index["completed_at"] = original
        t.now += 1
        self.assertEqual(self.check(self.reread())["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(self.index, completed_at=None), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.gate("resume")

    def test_status_only_original_never_fills_a_missing_first_batch_clock(self):
        x = self.x
        self.exit()
        original, self.index["completed_at"] = self.index["completed_at"], None
        old = goal_access.project(x.config, self.claim, self.index, self.show, self.t.now-1, self.t.now+1,
                                  dispatch=x.dispatch(self.show))
        self.assertNotIn("task-ended", frame(old)["observation"]["also"])
        self.t.fragments["goal-observation-"+sha256(old)[7:]] = old
        x.batch["observations"] = [sha256(old)]
        with self.assertRaisesRegex(Blocked, batch.INVALID):
            x.read()
        self.index["completed_at"] = original
        with patch.dict(self.index, status="failed"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.read()
        self.assertIn(old, x.stage().observations)
        x.accept()
        self.assertEqual(x.tick("resume")["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])

    def test_unlinked_is_only_a_hold_and_later_proof_must_match_the_original_index(self):
        x, t = self.x, self.t
        b = x.stage()
        x.accept()
        self.assertEqual(set(x.tick("entrusted")["active"]), {x.ref, self.other})
        before = (t.home / "continuity/events").read_bytes()
        self.exit()
        with patch.object(x, "dispatch", side_effect=Blocked("missing-native-proof")):
            with self.assertRaisesRegex(Blocked, "goal-link-unresolved"):
                x.gate("entrusted")
            raw = self.reread()
        self.assertEqual((t.home / "continuity/events").read_bytes(), before)
        observation = frame(raw)["observation"]
        self.assertEqual(observation["state"], "unlinked")
        self.assertEqual(observation["task_clock"], self.index["completed_at"])
        self.assertNotIn("identity", observation)
        missing = self.check(raw)
        self.assertEqual(missing["pending_coverage"], [self.other])
        self.assertNotIn(self.other, missing["active"])
        self.assertIn(x.ref, missing["active"])
        stale = next(row for row in b.observations if frame(row)["ref"] == self.other)
        registered = self.check(stale)
        self.assertTrue(registered["indeterminate"])
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            x.gate("resume")
        with patch.dict(self.index, completed_at=self.d["completedAt"]), \
                self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            self.check(self.reread())
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        corrected = self.check(self.reread())
        self.assertFalse(corrected.get("pending_coverage"))
        # All fields are now independently frozen. The inadmissible change
        # cannot replace them, nor erase the rejected presentation.
        self.assertFalse(corrected.get("pending_inputs"))
        self.assertTrue(x.gate("resume")["available"])
        with locked(t.home / "continuity") as log:
            self.assertGreater(len(goal.history(log, "segment-input")), len(goal.history(log, "facts"))-1)

    def test_reopen_after_same_index_dispatch_corroboration(self):
        x, t = self.x, self.t
        x.stage()
        x.accept()
        x.tick("entrusted")
        self.exit()
        with patch.object(x, "dispatch", side_effect=Blocked("missing")):
            pending = self.reread()
        self.check(pending)
        t.now += 1
        x.accept()
        self.assertEqual(x.tick("resume")["pending_coverage"], [self.other])
        t.fragments["goal-batch"] = wire(dict(x.batch, pending=[sha256(pending)]))
        confirmed = self.reread()
        self.assertEqual(self.check(confirmed)["active"], [x.ref])
        with self.assertRaises(Blocked):
            x.gate("resume")  # The source is still holding delivery independently.
        t.fragments["goal-batch"] = wire(x.batch)
        self.assertTrue(x.gate("resume")["available"])
        self.assertEqual(x.tick("before-return")["active"], [x.ref])
        self.assertTrue(x.gate("before-return")["available"])
        with locked(t.home / "continuity") as log:
            self.assertEqual(goal.history(log, "issue"), [])

    def test_status_challenge_needs_later_linked_index_not_merely_a_new_head(self):
        x, t = self.x, self.t
        self.exit(clear=False)
        x.stage()
        x.accept()
        x.tick("resume")
        t.now += 1
        with patch.dict(self.index, dispatch_id=None, assignee_handle=None, status="failed"):
            change = self.reread()
            with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                self.check(change)
        self.assertTrue(self.check(self.reread())["pending_inputs"])
        t.now += 1
        self.assertTrue(self.check(self.reread())["pending_inputs"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        self.index.update(dispatch_id=None, assignee_handle=None)
        self.assertFalse(self.check(self.reread()).get("pending_inputs"))
        self.assertTrue(x.gate("resume")["available"])
        self.assertEqual(frame(change)["observation"]["task_status"], "failed")

    def test_malformed_task_history_cannot_issue_a_projection_or_hijack_a_different_task(self):
        x, t = self.x, self.t
        x.stage()
        x.accept()
        x.tick("resume")
        self.exit()
        with patch.dict(self.index), self.assertRaises(Blocked):
            del self.index["dispatch_id"]
            self.reread()
        for change in (dict(assignee_handle=x.seat["handle"]), dict(dispatch_id="ctx_1"),
                       dict(created_by_run_generation=99), dict(spec="alias"), dict(truncated=True)):
            with self.subTest(change=change), patch.dict(self.index, change), self.assertRaises(Blocked):
                self.reread()
        with patch.dict(x.workers, duplicate=(self.index.copy(), self.show)), self.assertRaises(Blocked):
            self.reread()
        with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
            supervised.observe_bound(t.trust, h("not an assignment"))
        with x.observer(), self.assertRaises(Blocked):
            self.reread()
        with locked(t.home / "continuity") as log:
            self.assertFalse(goal.history(log, "segment-input"))

    def test_confirmed_exit_cannot_be_extended_by_late_registration_or_a_fresh_head(self):
        x, t = self.x, self.t
        self.exit()
        b = x.stage()
        x.accept()
        x.tick("resume")
        claim = frame(self.claim)
        t.now += 1
        impossible = t.record("assigned", **{k: claim[k] for k in (*coverage.IDENTITY, "until")})
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            x.tick("resume", [impossible])
        x.accept()
        original = x.tick("resume")
        key, = original["pending_dispatches"]
        self.assertIn(x.ref, original["active"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        proof = b"anonymous independent review of the confirmed exit"
        put(t.proofs / sha256(proof)[7:], proof)
        review = goal_handover.dispatch_review(x.config, b.manifest, ref=key, at=t.now, proof=sha256(proof))
        put(t.proofs / sha256(review)[7:], review)
        verified = wire(dict(kind="dispatch-reviewed", ref=key, proof=sha256(review), goal=x.config["goal"],
                             by=x.config["owner"], at=t.now))
        self.assertFalse(x.tick("native", [(sha256(verified), verified)]).get("pending_dispatches"))
        self.assertEqual(x.tick("resume")["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])
        with locked(t.home / "continuity") as log:
            self.assertFalse(any(impossible[0] in group for group in goal.history(log, "facts")))
            self.assertFalse(goal.history(log, "issue"))


class WakeFixture:
    def setUp(self):
        x = self.x = test_supervised.Delegated()
        self.addCleanup(x.doCleanups)
        x.setup_seat = self.setup_seat
        x.setUp()
        for raw in self.records:
            x.batch["originals"].append(sha256(raw))
            self.t.fragments["goal-fact-" + sha256(raw)[7:]] = raw
        self.present(self.raw)

    def proof(self, raw):
        put(self.t.proofs / sha256(raw)[7:], raw)
        return sha256(raw)

    def record(self, kind, ms, **kwargs):
        data = dict(kind=kind, by=kwargs.pop("by", self.c["owner"]), goal=self.c["goal"],
                    at=sample.START+ms, **kwargs)
        return wire(dict(data, proof=self.proof(b"test evidence " + wire(data))))

    def setup_seat(self, t):
        x = self.x
        test_supervised.Delegated.setup_seat(x, t)
        self.t, self.c = t, t.config
        c = self.c
        c["stages"]["prior"] = dict(next="read", needs=[])
        domain = ({k: c[k] for k in coverage.DOMAIN} if self.local
                  else dict(run="run_foreign", generation=2, coordinator=sample.actor(6)))
        context = dict(target=c["target"], holder=h(x.holder), **domain)
        f = SimpleNamespace(config=c, workers={}, record=self.record)
        work = frame(sample.Continuity.worker(f, 8, 500, stage="other"))
        self.row, self.show = f.workers["ctx_8"]
        self.row.update(run_id=domain["run"], created_by_run_generation=domain["generation"])
        self.show["dispatch"].update(runId=domain["run"])
        fields = {k: work[k] for k in (*coverage.IDENTITY, "until")}
        grant = wire(dict(goal=c["goal"], role="review", at=work["at"], **fields, **context,
                          proof=self.proof(b"independent old scope")))
        if self.local:
            self.claim = self.record("assigned", 500, **fields)
            x.workers["ctx_8"] = self.row, self.show
        else:
            self.claim = self.record("assigned", 500, coverage=sha256(grant), **fields)
            c["coverage"] = coverage.pin(c, work=(grant,))
        resolver = fields["session"]
        block = self.record("blocked", 400, stage="prior", reason="dependency", resolver=resolver, condition="report")
        wait = frame(self.record("historical-wait", 500, **context, blocker=sha256(block), stage="prior",
                                 session=resolver, trigger="worker_done", until=sample.START+6000,
                                 woke_at=sample.START+5500))
        sample.Continuity.exit(f, 8, 5120)
        self.row.update(completed_at=sample.iso(sample.START+5121))
        self.show["dispatch"].update(capabilityRevokedAt=sample.iso(sample.START+5119))
        self.show["worker"].update(state="settled", stage="succeeded")
        self.dispatch = dict(x.dispatch(self.show), creator_orca_session_id=domain["coordinator"],
                             run_id=domain["run"], consumer_generation=domain["generation"])
        message = wire(dict(type="worker_done", id="msg_resolved", run_id=domain["run"],
                            to_handle="run:"+domain["run"], from_handle=self.row["assignee_handle"],
                            created_at=sample.iso(sample.START+5400),
                            payload=dict(taskId=self.row["id"], dispatchId=self.row["dispatch_id"], outcome="succeeded")))
        self.row.update(dispatch_id=None, assignee_handle=None)
        run = dict(id=domain["run"], consumer_generation=domain["generation"])
        self.wake = coverage.wakeup(c, wait, run, message, task=self.row, show=self.show, dispatch=self.dispatch)
        waiting = wire(dict(wait, wake=self.proof(self.wake)))
        c["coverage"] = coverage.pin(c, work=() if self.local else (grant,), waits=(waiting,))
        self.records = [self.claim, block, waiting, self.record("released", 5501, reason="resolved", ref=sha256(waiting)),
                        self.record("released", 5502, by=resolver, reason="resolved", ref=sha256(block))]
        self.raw = self.project()

    def project(self):
        return goal_access.project(self.c, self.claim, self.row, self.show, sample.START+6000,
                                   sample.START+7000, dispatch=self.dispatch)

    def present(self, raw):
        self.t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.x.batch["observations"] = [sha256(raw)]


class HistoricalWake(WakeFixture, unittest.TestCase):
    local = False

    def test_original_listener_clocks_and_status_bind_the_foreign_task_without_reading_its_run(self):
        x, t = self.x, self.t
        terminal = frame(self.wake)["terminal"]
        self.assertEqual(terminal["task_status"], self.row["status"])
        self.assertEqual(terminal["also"]["task-ended"], self.row["completed_at"])
        self.assertEqual(terminal["clock"], self.dispatch["completed_at"])
        self.assertEqual(terminal["also"]["lost"], self.dispatch["capability_revoked_at"])
        with patch.dict(x.batch, observations=[]), self.assertRaises(Blocked):
            x.read()
        for change in (dict(status="failed"), dict(completed_at=terminal["clock"])):
            with patch.dict(self.row, change):
                self.present(self.project())
                with self.assertRaises(Blocked):
                    x.read()
        self.present(self.raw)
        with patch.object(orca, "call", side_effect=x.native) as calls:
            x.stage()
            x.accept()
            state = x.tick("resume")
            self.assertEqual(state["active"], [x.ref])
            self.assertTrue(x.gate("resume")["available"])
            with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
                supervised.observe_bound(t.trust, sha256(self.claim))
            for read in calls.call_args_list:
                self.assertFalse(set(read.args[2:]) & {"ctx_8", "task_8", "run_foreign"})
        t.now += 1
        with patch.dict(self.row, status="failed"), self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
            x.tick("resume", [x.observed(self.project())])
        self.assertTrue(x.tick("resume")["pending_inputs"])
        with self.assertRaises(Blocked):
            x.gate("resume")


class LocalWake(WakeFixture, unittest.TestCase):
    local = True

    def test_cleared_listener_and_later_correlated_local_projection(self):
        x = self.x
        self.assertNotIn("linkage", frame(self.wake)["terminal"])
        # The listener has the original cleared Task. Its reduction does not
        # carry the two command receipts of the separate work observation.
        self.assertIn("linkage", frame(self.raw)["observation"])
        x.stage()
        x.accept()
        self.assertEqual(x.tick("resume")["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(self.row, status="failed"), self.assertRaises(Blocked):
            x.gate("resume")
        with patch.dict(self.row, completed_at=self.dispatch["completed_at"]), self.assertRaises(Blocked):
            x.gate("resume")
        self.assertTrue(x.gate("resume")["available"])
