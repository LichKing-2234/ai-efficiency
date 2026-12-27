"""One anonymous owner, its observer and an independently held route. No real effects."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_supervised
from delivery import goal, goal_access, goal_route, goal_segment as segment, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, wire
from delivery.journal import locked
from delivery.private_order import put
from intake import batch, seed, supervised

START = test_supervised.sample.START


class Route(unittest.TestCase):
    def proof(self, raw):
        key = sha256(raw)
        put(self.t.proofs / key[7:], raw)
        return key

    def proofs(self, fields, label):
        return {k: self.proof(wire([label, k])) for k in fields.split()}

    def capture(self, role, at):
        who = self.c[role]
        run = self.t.mail.run if role == "owner" else dict(id="run_upstream", consumer_generation=7)
        reply = SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=dict(run=run))))
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=who), \
                patch.object(orca, "invoke", return_value=reply) as cmd, \
                patch.object(goal_route.time, "time_ns", return_value=at*1_000_000):
            raw = goal_route.capture(self.c, self.t.home, until=self.expiry)
            self.assertEqual(cmd.call_args.args[2], ["orchestration", "run-current", "--environment",
                                                     "local", "--from", who, "--json", "--full"])
            return raw

    def setUp(self):
        x = self.x = test_supervised.Delegated()
        self.addCleanup(x.doCleanups)

        def route(t):
            test_supervised.Delegated.setup_seat(x, t)
            self.t, self.c, self.expiry = t, t.config, START + 3_000_000
            raw = wire(dict(kind="local-observer-bot-question", goal=self.c["goal"], target=self.c["target"],
                            holder=h(x.holder), observer=h(x.seat), at=START+3, until=self.expiry,
                            sender=dict.fromkeys(("owner", "origin"), x.seat["handle"]),
                            permission=self.proof(b"synthetic permission"), bots=self.proofs("owner origin", "bots"),
                            owner=frame(self.capture("owner", START+1)),
                            origin=frame(self.capture("origin", START+2))))
            self.c["origin_route"] = goal_route.mapping(self.c, raw)
            self.proof(raw)

        x.setup_seat = route
        x.setUp()
        self.actions = self.t.home / "continuity/events"

    def limited(self):
        x, t = self.x, self.t
        claim = t.fragments["goal-fact-" + x.ref[7:]]
        observation = goal_access.project(self.c, claim, *x.workers["ctx_1"], t.now-1, x.batch["through"])
        t.fragments["goal-observation-" + sha256(observation)[7:]] = observation
        x.batch["observations"] = [sha256(observation)]
        row = frame(claim)
        work = wire(dict(goal=self.c["goal"], target=self.c["target"], holder=h(x.holder),
                         run=self.c["run"], generation=self.c["generation"], role="verification",
                         identity=frame(observation)["observation"]["identity"], action="business-progress",
                         source=self.proof(b"synthetic progress output"),
                         **{k: row[k] for k in ("taskId", "dispatchId", "session", "stage", "next", "at", "until")}))
        recovery = dict(at=row["at"], claim=x.ref, observation=sha256(observation),
                        role="verification", proof=self.proof(work))
        epoch = dict(run="run_previous", generation=2, unissued=self.proof(b"no previous grant"))
        x.batch["segment"] = dict(recovery=recovery, epochs=[epoch], proofs=self.proofs(segment.BOUNDARY_PROOFS, "cut"))

    def observer(self):
        return goal.Goal(self.t.home, self.t.source["anchor"])

    def position(self):
        with self.x.observer():
            return self.observer().segment_status()

    def publish(self, *, at=None, until=None, head=None, cursor=None, ruling=None, label=None):
        t = self.t
        at, until = at or t.now, until or t.now + 3000
        if self.b.boundary:
            self.review = self.proofs(segment.CURRENT_PROOFS, label or at)
            if ruling:
                self.review["coverage"] = self.proof(ruling)
            raw = segment.review(self.c, self.b.manifest, head=head or self.b.head, cursor=cursor or sha256(self.b.manifest),
                                 at=at, until=until, proofs=self.review)
        else:
            raw = wire(dict(checked=at, label=label))
        name, lease = goal_route.lease(self.c, self.capture("owner", at), self.capture("origin", at),
                                       at=at, until=until, permission=self.proof(raw))
        self.path = t.home.parent / name
        self.store(lease)
        return lease

    def store(self, raw):
        if self.path.exists():
            self.path.write_bytes(raw)  # Only the fake custodian updates this private test fixture.
        else:
            put(self.path, raw)

    def prefix(self, action="route-seen"):
        with locked(self.actions.parent) as log:
            names = [e["action"] for e in log.events]
            self.assertEqual(names[0], "entrusted")
            self.assertIn(action, names)
            self.assertEqual(names.count("handover"), 1)
            imported, = (e for e in log.events if e["action"] == "handover")
            self.assertEqual(h(imported), self.x.receipt["head"])
            self.assertGreater(names.index("handover"), names.index(action))

    def check_actual_import_cutoff(self):
        x, t = self.x, self.t
        # An independent projection at the same instant has a shorter
        # freshness limit than both the manifest and the other reading.
        original = t.fragments["goal-fact-" + x.ref[7:]]
        raw = goal_access.project(self.c, original, *x.workers["ctx_1"], t.now, t.now+1)
        t.fragments["goal-observation-" + sha256(raw)[7:]] = raw
        x.batch["observations"].append(sha256(raw))
        self.b = x.stage()
        self.assertEqual(self.b.checked_at, t.now)
        self.assertGreater(self.b.through, t.now+1)
        self.publish()
        t.now += 1
        with x.observer(), self.assertRaisesRegex(Blocked, "stale-goal-batch"):
            supervised.import_bound(t.trust)
        with locked(self.actions.parent) as log:
            self.assertNotIn("handover", [row["action"] for row in log.events])

    def test_expanded_original_does_not_change_the_import_scope(self):
        before = self.x.read()
        self.t.fragments["handoff-window"] = wire(self.t.mail.expanded_mail(self.t.now))
        self.assertEqual(self.x.read(), before)
        self.limited()
        limited = self.x.read()
        self.assertIsNotNone(limited.boundary)
        self.assertEqual(limited.received, before.received)
        self.assertEqual(limited.deliveries, before.deliveries)
        self.t.fragments.pop("handoff-window")
        with self.assertRaisesRegex(Blocked, "truncated-native-handoff"):
            self.x.read()
        self.assertFalse(self.actions.exists())

    def test_full_import_rechecks_freshness_after_preparation(self):
        self.check_actual_import_cutoff()

    def test_limited_import_rechecks_freshness_after_preparation(self):
        self.limited()
        self.check_actual_import_cutoff()

    def test_first_import_after_witness_interruption_preserves_the_original_holder(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        snapshot = goal.Goal.route_snapshot

        def interrupt(ctx, log):
            snapshot(ctx, log)
            raise InterruptedError("lost before durable handover")

        with x.observer(), patch.object(goal.Goal, "route_snapshot", interrupt), self.assertRaises(InterruptedError):
            supervised.import_bound(t.trust)
        before = self.actions.read_bytes()
        self.assertEqual([frame(line)["action"] for line in before.splitlines(keepends=True)],
                         ["entrusted", "route-seen"])
        with self.assertRaisesRegex(Blocked, "recover-original-handover"):
            x.read()
        with self.assertRaises(Blocked):
            x.gate("resume")
        x.accept()
        self.prefix()
        self.assertTrue(self.actions.read_bytes().startswith(before))
        self.assertTrue(x.tick("entrusted")["covered"])
        self.assertTrue(x.gate("entrusted")["available"])
        pin = frame(t.fragments["goal-checkpoint"])
        with patch.dict(t.fragments, {"goal-checkpoint": wire(dict(pin, imported=h(frame(before.splitlines(
                keepends=True)[1]))))}), self.assertRaisesRegex(Blocked, supervised.STALE):
            x.gate("entrusted")

    def test_route_conflict_cannot_be_erased_by_representing_either_lease(self):
        x, t = self.x, self.t
        self.b = x.stage()
        old = self.publish(until=t.now+1)
        t.now += 1
        with x.observer(), self.assertRaisesRegex(Blocked, "expired-goal-route"):
            supervised.import_bound(t.trust)
        other = self.publish(at=frame(old)["at"], label="contradiction")
        for raw in (other, old, other):
            self.store(raw)
            with x.observer(), self.assertRaisesRegex(Blocked, "conflicting-goal-route"):
                supervised.import_bound(t.trust)
        t.now += 1
        self.publish()
        x.accept()
        self.prefix("route-conflict")
        x.tick("resume")
        self.assertTrue(x.gate("resume")["available"])
        self.store(old)
        with self.assertRaisesRegex(Blocked, "stale-goal-route"):
            x.gate("resume")

    def test_revocation_before_import_cannot_be_replaced_by_a_new_lease(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        self.store(wire(dict(anchor=self.b.anchor, revoked_at=t.now, proof=self.proof(b"already withdrawn"))))
        with x.observer(), self.assertRaisesRegex(Blocked, "revoked-goal-route"):
            supervised.import_bound(t.trust)
        before = self.actions.read_bytes()
        pending = ["route-revocation-pending"] if hasattr(goal_route, "withdrawals") else []
        self.assertEqual([frame(line)["action"] for line in before.splitlines(keepends=True)],
                         ["entrusted", *pending, "route-revoked"])
        t.now += 1
        self.publish()
        with x.observer(), self.assertRaisesRegex(Blocked, "revoked-goal-route"):
            supervised.import_bound(t.trust)
        self.assertEqual(self.actions.read_bytes(), before)

    def test_only_route_events_may_precede_the_handover(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        with x.observer(), patch.object(goal.Goal, "route_snapshot", side_effect=InterruptedError), \
                self.assertRaises(InterruptedError):
            supervised.import_bound(t.trust)
        with locked(self.actions.parent) as log:
            log.append("facts", {}, at=t.now)
        with x.observer(), self.assertRaisesRegex(Blocked, "wrong-goal-history"):
            supervised.import_bound(t.trust)

    def test_duplicate_handover_cannot_be_used_as_an_import_or_checkpoint(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        x.accept()
        x.tick("resume")
        with locked(self.actions.parent) as log:
            original, = [e for e in log.events if e["action"] == "handover"]
            log.append("handover", original["data"], at=t.now)
        with x.observer(), self.assertRaisesRegex(Blocked, "wrong-goal-history"):
            supervised.import_bound(t.trust)
        with self.assertRaisesRegex(Blocked, "wrong-goal-history"):
            x.gate("resume")

    def test_live_revocation_does_not_reopen_a_previous_head_or_reassign_the_observer(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        x.accept()
        x.tick("resume")
        self.assertTrue(x.gate("resume")["available"])
        self.store(wire(dict(anchor=self.b.anchor, revoked_at=t.now, proof=self.proof(b"withdrawn"))))
        with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
            x.gate("resume")
        with x.observer():
            observer = self.observer()
            with observer.journal() as log, self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                observer.route_snapshot(log)
        t.now += 1
        self.publish()
        x.tick("resume")
        reason = "revoked-goal-route" if hasattr(goal_route, "withdrawals") else "unconfirmed-goal-revocation"
        with self.assertRaisesRegex(Blocked, reason):
            x.gate("resume")
        self.assertEqual(self.b.holder, x.receipt["holder"])

    def test_full_history_cannot_renew_from_a_new_route_without_a_witness_and_tick(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish(until=t.now+2)
        x.accept()
        x.tick("resume")
        self.assertTrue(x.gate("resume")["available"])
        before = self.actions.read_bytes()
        t.now += 2
        with self.assertRaises(Blocked):
            x.gate("resume")
        self.publish()
        with self.assertRaises(Blocked):
            x.gate("resume")
        self.assertEqual(before, self.actions.read_bytes())
        with x.observer():
            owner = self.observer()
            with owner.journal() as log:
                owner.route_snapshot(log)
        with self.assertRaises(Blocked):
            x.gate("resume")
        x.tick("resume")
        self.assertTrue(x.gate("resume")["available"])
        self.assertTrue(self.actions.read_bytes().startswith(before))

    def test_segment_needs_external_boundary_and_review_before_current_intake(self):
        x, t = self.x, self.t
        self.limited()
        selected = x.batch["segment"]
        with patch.dict(selected["proofs"], waits=h("missing")), self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            x.read()
        with patch.dict(selected, epochs=[]), self.assertRaisesRegex(Blocked, "missing-goal-retirement"):
            x.read()
        with patch.dict(selected["recovery"], proof=selected["proofs"]["work"]), self.assertRaises(Blocked):
            x.read()
        self.assertFalse(self.actions.exists())
        code, check = x.read(cli=True)
        self.assertEqual(code, 0, check)
        self.assertTrue(check["limited_history"])
        self.assertFalse(check["admitted"] or check["can_return"] or check["imported"])
        self.assertFalse(self.actions.exists())
        self.b = x.stage()
        self.assertEqual(frame(self.b.manifest)["version"], 2)
        self.assertFalse(self.b.missed)
        with x.observer(), self.assertRaisesRegex(Blocked, "missing-goal-route-proof"):
            supervised.import_bound(t.trust)
        self.publish(until=t.now+3)
        x.accept()
        self.prefix()
        self.assertTrue(x.receipt["segment"]["pending"])
        with x.observer():
            code, raw = test_cli.invoke([str(seed.ENTRY), "import-batch", "--trust", str(t.trust)])
            self.assertEqual(code, 0, raw)
            reply = frame(raw)
            self.assertTrue(reply["limited_history"] and reply["imported"])
            self.assertFalse(reply["admitted"] or reply["can_return"])
            self.assertNotIn(self.b.anchor.encode(), raw)
        expected = [self.c["received_at"], START+1_900_000]
        for event in ("entrusted", "resume", "before-return"):
            state = x.tick(event)
            self.assertEqual(state["segment"]["unverified"], expected)
            self.assertFalse(state["segment"]["pending"])
            self.assertEqual(t.watch().observe(event)["segment"], state["segment"])
            self.assertTrue(x.gate(event)["available"])
            t.now += 1
        with self.assertRaises(Blocked):
            x.gate("before-return")
        self.assertTrue(x.tick("resume")["segment"]["pending"])
        x.accept()  # Import replay returns the original receipt, no permission.
        with self.assertRaises(Blocked):
            x.gate("resume")
        self.publish(cursor=self.position()["cursor"])
        self.assertFalse(x.tick("resume")["segment"]["pending"])
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(t.fragments, {"goal-batch": wire({k: v for k, v in x.batch.items() if k != "segment"})}), \
                self.assertRaisesRegex(Blocked, supervised.STALE):
            x.gate("resume")

    def test_unknown_before_cut_requires_original_result_and_a_current_review(self):
        x, t = self.x, self.t
        self.limited()
        first = self.c["received_at"] + 999
        key = h([self.c["goal"], "owner", first])
        raw = wire(dict(goal=self.c["goal"], level="owner", key=key, gap_since=first, issued_at=first+900000,
                        request="req_earlier", status="unknown", proof=self.proof(b"old attempt")))
        ref = sha256(raw)
        t.fragments["goal-attempt-" + ref[7:]] = raw
        x.batch["attempts"] = [ref]
        with self.assertRaises(Blocked):
            x.read()  # An attempt cannot disappear into an unissued epoch.
        epoch = dict(run="run_previous", generation=2, retired_at=first+900001, attempts=[ref],
                     **self.proofs("grant send reopen recover", "retired"))
        x.batch["segment"]["epochs"] = [epoch]
        self.b = x.stage()
        self.publish()
        x.accept()
        original = x.tick("resume")
        self.assertTrue(original["unresolved"])
        self.assertFalse(original["missed"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        item = t.record("notice-result", request="req_earlier", ref=ref, status="accepted", message="msg_earlier")
        reread = x.tick("resume", [item])
        self.assertFalse(reread["unresolved"])
        self.assertTrue(reread["segment"]["pending"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        self.publish(cursor=self.position()["cursor"])
        x.accept()
        state = x.tick("resume", [item])
        self.assertEqual(state["notices"][key]["status"], "accepted")
        self.assertIn("unknown", state["notices"][key])
        self.assertEqual(state["segment"]["unverified"], original["segment"]["unverified"])
        self.assertTrue(x.gate("resume")["available"])
        with locked(self.actions.parent) as log:
            self.assertFalse(any(e["action"] in ("issue", "submitted") for e in log.events))

    def begin(self):
        self.limited()
        self.b = self.x.stage()
        self.publish()
        self.x.accept()
        self.x.tick("resume")
        self.assertTrue(self.x.gate("resume")["available"])
        self.t.now += 1

    def test_limited_review_cannot_replace_a_cleared_workers_missing_source(self):
        x, t = self.x, self.t
        other = x.worker(2, 1_900_100, stage="other")
        self.begin()
        row, show = x.workers["ctx_2"]
        test_supervised.sample.Continuity.exit(x, 2, 1_999_999)
        row.update(dispatch_id=None, assignee_handle=None, completed_at=test_supervised.sample.iso(START+2_000_000))
        show["worker"].update(state="settled", stage="succeeded")
        with patch.object(x, "dispatch", side_effect=Blocked("original-missing")):
            pending = supervised.observe_bound(t.trust, other)
        self.assertEqual(frame(pending)["observation"]["state"], "unlinked")
        x.tick("resume", [x.observed(pending)])
        x.accept()
        t.now += 1
        self.publish(cursor=self.position()["cursor"])
        current = x.tick("resume")
        self.assertIn(other, current["pending_coverage"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        linked = supervised.observe_bound(t.trust, other)
        self.assertIn("linkage", frame(linked)["observation"])
        x.tick("resume", [x.observed(linked)])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        self.publish(cursor=self.position()["cursor"])
        restored = x.tick("resume")
        self.assertFalse(restored.get("pending_coverage"))
        self.assertEqual(restored["active"], [x.ref])
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(row, completed_at=show["dispatch"]["completedAt"]), self.assertRaises(Blocked):
            x.gate("resume")

    def held_input(self):
        x, t = self.x, self.t
        item = t.record("stage-done", stage="other")
        path = t.proofs / frame(item[1])["proof"][7:]
        # Only the source page is missing. Keep its unchanged bytes.
        path.rename(path.with_suffix(".held"))
        try:
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                x.tick("resume", [item])
        finally:
            path.with_suffix(".held").rename(path)
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            x.gate("resume")
        self.assertEqual(self.position()["pending_inputs"], [item[0]])
        return item

    def test_missing_page_reopen_and_new_cursor_do_not_refresh_old_approval(self):
        self.begin()
        x, t = self.x, self.t
        item = self.held_input()
        x.accept()
        state = x.tick("resume")
        self.assertEqual(state["segment"]["pending_inputs"], [item[0]])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        state = x.tick("resume", [item, item])
        self.assertFalse(state["segment"]["pending_inputs"])
        self.assertTrue(state["segment"]["pending"])
        with self.assertRaises(Blocked):
            x.gate("resume")
        t.now += 1
        self.publish(cursor=self.position()["cursor"])
        self.assertTrue(x.tick("before-return")["can_return"])
        self.assertTrue(x.gate("before-return")["available"])
        with locked(self.actions.parent) as log:
            self.assertEqual(len(goal.history(log, "segment-input")), 1)
            self.assertEqual(len(goal.history(log, "issue")), 0)

    def test_segment_reconciled_retires_old_and_stale_views_even_on_reopen(self):
        self.begin()
        x, t = self.x, self.t
        item = self.held_input()
        cursor = self.position()["cursor"]
        old, stale, new = map(h, ("review during hold", "superseded", "separate ruling"))
        t.now += 1
        self.publish(head=old, cursor=cursor)
        self.assertTrue(x.tick("resume")["segment"]["pending"])
        t.now += 1
        self.publish(head=stale, cursor=cursor, at=t.now-2)
        self.assertTrue(x.tick("resume")["segment"]["pending"])
        with locked(self.actions.parent) as log:
            self.assertEqual(len(goal.history(log, "route-stale")), 1)
        t.now += 1
        disposition = segment.reconciliation(self.c, self.b.manifest, head=new, cursor=cursor, at=t.now,
                                             excluded={item[0]: self.proof(b"independent exclusion")})
        self.publish(head=new, cursor=cursor, ruling=disposition)
        with x.observer():
            status = self.observer().reconcile_segment()
        self.assertEqual(set(status["retired_heads"]), {self.b.head, old, stale})
        self.assertFalse(status["pending_inputs"])
        x.accept()
        for head in (old, stale, self.b.head):
            t.now += 1
            self.publish(head=head, cursor=status["cursor"])
            self.assertTrue(x.tick("resume")["segment"]["pending"])
            with self.assertRaises(Blocked):
                x.gate("resume")
        t.now += 1
        self.publish(head=h("review after ruling"), cursor=status["cursor"])
        state = x.tick("resume")
        self.assertFalse(state["segment"]["pending"])
        self.assertEqual(t.watch().observe("resume")["segment"], state["segment"])
        self.assertTrue(x.gate("resume")["available"])
        with self.assertRaisesRegex(Blocked, "excluded-goal-input"):
            x.tick("resume", [item])

    def test_expiry_during_live_recheck_and_torn_history_never_reenroll(self):
        x, t = self.x, self.t
        self.b = x.stage()
        due = t.now+2
        self.publish(until=due)
        x.accept()
        x.tick("resume")
        before = self.actions.read_bytes()
        t.now += 1
        self.assertEqual(x.gate("resume")["next_at"], due)
        original = supervised.current_steps

        def late(*args, **kwargs):
            result = original(*args, **kwargs)
            t.now += 1
            return result

        with patch.object(supervised, "current_steps", late), self.assertRaisesRegex(Blocked, supervised.STALE):
            x.gate("resume")
        with self.assertRaises(Blocked):
            x.gate("resume")
        for leaf in ("enrolled", "continuity"):
            path = t.home / leaf
            path.rename(path.with_suffix(".held"))
            try:
                with x.observer(), self.assertRaisesRegex(Blocked, "missing-goal-history"):
                    supervised.import_bound(t.trust)
                with self.assertRaises(Blocked):
                    x.gate("resume")
                self.assertFalse(path.exists())
            finally:
                path.with_suffix(".held").rename(path)
        self.assertEqual(before, self.actions.read_bytes())

    def test_confirmed_holder_forbids_reinitialization_and_wrong_root(self):
        x, t = self.x, self.t
        self.b = x.stage()
        self.publish()
        x.accept()
        x.tick("resume")
        before = self.actions.read_bytes()
        self.limited()
        with self.assertRaisesRegex(Blocked, "recover-original-handover"):
            x.read()
        with self.assertRaises(Blocked):
            x.gate("resume")
        other = t.root / "second"
        other.mkdir(mode=0o700)
        for name in ("original", "mandate.json"):
            put(other / name, (t.home / name).read_bytes())
        ref = frame(t.fragments["goal-import"])
        with patch.dict(t.fragments, {"goal-import": wire(dict(ref, root=str(other)))}), x.observer(), \
                self.assertRaisesRegex(Blocked, "wrong-goal-mandate"):
            supervised.import_bound(t.trust)
        self.assertFalse((other / "continuity").exists())
        self.assertEqual(self.actions.read_bytes(), before)
