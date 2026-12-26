"""Synthetic native ports. No live mailbox, owner process, Run or order."""
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_delivery_goal as sample
from delivery import goal, goal_access as access, goal_direct as direct, native_process, orca
from delivery.common import Blocked, canonical, sha256
from delivery.flow import frame, wire

START, actor, iso = sample.START, sample.actor, sample.iso


def repeat_member(packet, obj, key, *values):
    """Repeat a member only in the selected object, never in a pending question or payload."""
    raw, original = wire(packet), canonical(obj)
    assert key in obj and raw.count(original) == 1
    members = (canonical(k) + b":" + canonical(value) for k in sorted(obj)
               for value in (values if k == key else (obj[k],)))
    return raw.replace(original, b"{" + b",".join(members) + b"}")


class Ports(unittest.TestCase):
    def setUp(self):
        self.g = sample.Continuity()
        self.addCleanup(self.g.doCleanups)
        self.g.setUp()
        self.c = self.g.config

    def pin(self):
        self.g.anchor = sample.store(self.g.root / "mandate.json", wire(self.c), replace=True)

    def delegate(self, mode="original"):
        seats = {}
        self.c["owner"] = self.c["coordinator"]
        for i, role in enumerate(("observer", "owner", "origin") if mode == "receipt-test" else ("observer",), 1):
            self.g.worker(i)
            task, show = self.g.workers["ctx_%d" % i]
            seats[role] = access.seat(self.c, role, actor(i + 10), dict(id="run_sample", consumer_generation=1),
                                     task, show)
        self.c["supervision"] = dict(mode=mode, at=START, until=START + 3_000_000, seats=seats,
                                      **{k: self.c[k] for k in ("goal", "target", "coordinator")})
        self.pin()
        os.environ["ORCA_AGENT_SESSION_ID"] = actor(11)
        return seats

    def evidence(self, raw, **values):
        path = self.g.root / "proofs" / sha256(raw)[7:]
        if not path.exists():
            sample.store(path, raw)
        body = wire(dict(goal=self.c["goal"], proof=sha256(raw), **values))
        return sha256(body), body

    def goal(self):
        return goal.Goal(self.g.root, self.g.anchor)

    def test_delegated_caller_checks_self_not_coordinator(self):
        self.delegate()
        result = self.g.check(1_800_000)
        self.assertEqual(result["issued"], ["owner", "origin"])
        self.assertEqual(result["foreground"], [])
        self.assertEqual([a[a.index("--to") + 1] for a in self.g.sent], ["run:run_sample", actor(3)])
        for args in self.g.sent:
            self.assertEqual(args[args.index("--from") + 1], actor(11))
            self.assertEqual(args[args.index("--delivery") + 1], "immediate")
            self.assertNotIn("--item", args)
        self.assertEqual({v for v, _, _ in self.g.calls}, {"send", "worker-show", "dispatch-show"})

    def test_worker_listener_never_consumes_coordinator_mail(self):
        self.delegate()
        self.g.listen = lambda delay: dict(messages=[dict(type="question")])
        self.assertEqual(self.g.check(1, wait_ms=500)["wake"], "unread")
        args, = [args for verb, args, _ in self.g.calls if verb == "check"]
        self.assertEqual(args[:4], ("--dispatch", "ctx_1", "--peek", "--wait"))
        self.assertNotIn("--run", args)

    def test_refuse_impersonation_unapproved_replacement_and_expiry(self):
        self.delegate()
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(1)), self.assertRaises(Blocked):
            self.g.check(900000)
        with patch.dict(self.g.workers["ctx_1"][0], created_by_run_generation=2), self.assertRaisesRegex(
                Blocked, "wrong-goal-membership"):
            self.g.check(900000)
        show = self.g.workers["ctx_1"][1]
        for area, key, wrong in (("dispatch", "runId", "run_other"), ("dispatch", "taskId", "task_2"),
                                 ("dispatch", "assigneeHandle", "structworker_other"),
                                 ("dispatch", "processIncarnation", "structured:other"),
                                 ("dispatch", "capabilityRevokedAt", iso(START + 5)),
                                 ("observation", "addressable", False),
                                 ("terminalResource", "ownerDispatchId", "ctx_2")):
            with self.subTest(key=key), patch.dict(show[area], {key: wrong}), self.assertRaises(Blocked):
                self.g.check(900000)
        with self.assertRaisesRegex(Blocked, "wrong-goal-delegation"):
            self.g.check(3_000_000)
        self.assertFalse(self.g.sent)

    def test_wrong_generation_role_or_recipient_cannot_be_used(self):
        seats = self.delegate("receipt-test")
        for key, value in (("generation", 2), ("role", "owner"), ("session", actor(1)),
                           ("dispatchId", "ctx_1"), ("taskId", "task_2")):
            with self.subTest(key=key), patch.dict(seats["origin"], {key: value}), self.assertRaises(Blocked):
                self.pin()
                self.g.check(900000)
        self.assertFalse(self.g.sent)

    def test_delegate_only_uses_minimal_coordinator_evidence(self):
        self.delegate()
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]

        def projection(at, until):
            raw = access.project(self.c, work[1], task, show, START + at, START + until)
            self.assertNotIn(task["spec"].encode(), raw)
            return self.evidence(raw, kind="observed", by=actor(1), at=START + at, ref=work[0])
        active = projection(1, 10)
        self.assertTrue(self.g.check(1, originals=[active, work])["can_return"])
        state = self.g.check(1, originals=[projection(1, 200)])
        self.assertEqual(state["next_at"], START + 10)
        self.assertTrue(self.g.check(10)["indeterminate"])
        self.g.exit(8, 150)
        end = projection(200, 220)
        self.assertEqual(self.g.check(200, originals=[end, active])["gap_since"], START + 150)
        self.g.assert_deadlines(150)
        for verb, args, _ in self.g.calls:
            self.assertIn(verb, ("dispatch-show", "worker-show", "send"))
            if verb == "dispatch-show":
                self.assertEqual(args, ("--task", "task_1"))
            if verb == "worker-show":
                self.assertEqual(args, ("--dispatch", "ctx_1"))

    def test_delegate_and_wrong_projection_cannot_be_work(self):
        self.delegate()
        work = self.g.worker(1)
        with self.assertRaisesRegex(Blocked, "supervision-is-not-work"):
            self.g.check(0, originals=[work])
        other = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]
        raw = access.project(self.c, other[1], task, show, START, START + 10)
        for by, bad in ((actor(11), raw), (actor(1), wire(dict(frame(raw), generation=2)))):
            bad = self.evidence(bad, kind="observed", at=START, ref=other[0], by=by)
            with self.assertRaises(Blocked):
                self.g.check(1, originals=[other, bad])
        self.assertEqual(self.g.events("facts"), [])

    def exit_correction(self, *, revoked=False, fresh_until=2_500_000):
        self.delegate()
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]

        def project(at):
            raw = access.project(self.c, work[1], task, show, START + at, START + fresh_until)
            return self.evidence(raw, kind="observed", ref=work[0], at=START + at, by=actor(1))

        self.assertTrue(self.g.check(1, originals=[work, project(1)])["covered"])

        def end(at):
            if revoked:
                show["dispatch"]["capabilityRevokedAt"] = iso(START + at)
            else:
                self.g.exit(8, at)

        end(500)
        first = project(510)
        end(200)
        return first, project(600)

    def test_ended_projection_freshness_does_not_retime_the_live_deadline(self):
        first, earlier = self.exit_correction(fresh_until=1000)
        self.g.check(510, originals=[first])
        state = self.g.check(610, originals=[earlier])
        self.assertEqual(state["next_at"], START + 900200)
        self.g.assert_deadlines(200)

    def test_earlier_revocation_retimes_the_same_gap(self):
        first, earlier = self.exit_correction(revoked=True)
        self.assertEqual(self.g.check(510, originals=[first])["gap_since"], START + 500)
        self.assertEqual(self.g.check(610, originals=[earlier, first])["gap_since"], START + 200)
        self.g.assert_deadlines(200)

    def test_batched_revocation_cannot_hide_a_later_permanent_exit(self):
        first, earlier = self.exit_correction(revoked=True)
        ref = frame(first[1])["ref"]
        work = self.g.events("facts")[0][ref]
        self.g.exit(8, 550)
        task, show = self.g.workers["ctx_8"]
        raw = access.project(self.c, wire(work), task, show, START + 650, START + 2_500_000)
        end = self.evidence(raw, kind="observed", ref=ref, at=START + 650, by=actor(1))
        state = self.g.check(700, originals=[end, earlier, first])
        self.assertEqual(state["gap_since"], START + 200)
        renewal = self.g.worker(8, 710)
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            self.g.check(711, originals=[renewal])
        self.g.assert_deadlines(200)

    def test_earlier_exit_retimes_live_gap_across_batches_and_restart(self):
        for batch in ("same", "reverse", "split", "earlier-first"):
            with self.subTest(batch=batch):
                port = Ports()
                port.setUp()
                try:
                    first, earlier = port.exit_correction()
                    if batch == "split":
                        self.assertEqual(port.g.check(510, originals=[first])["gap_since"], START + 500)
                    if batch == "earlier-first":
                        port.g.check(600, originals=[earlier])
                    records = [first, earlier] if batch == "same" else [earlier, first, earlier]
                    state = port.g.check(900199, originals=records)
                    self.assertEqual((state["gap_since"], state["next_at"]), (START + 200, START + 900200))
                    port.g.assert_deadlines(200)
                    self.assertFalse(port.g.check(1800500, originals=records)["issued"])
                finally:
                    port.doCleanups()

    def test_earlier_exit_crosses_both_levels_and_does_not_replay(self):
        first, earlier = self.exit_correction()
        self.g.check(510, originals=[first])
        self.assertEqual(self.g.check(1800200, originals=[earlier])["issued"], ["owner", "origin"])
        self.assertFalse(self.g.check(1800500, originals=[first, earlier])["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_earlier_exit_keeps_spent_level_and_closed_audit(self):
        first, earlier = self.exit_correction()
        self.assertEqual(self.g.check(900500, originals=[first])["issued"], ["owner"])
        attempt, = self.g.events("issue")
        self.assertEqual(self.g.check(1800200, originals=[earlier])["issued"], ["origin"])
        self.assertEqual(self.g.events("issue")[0], attempt)
        close = self.g.record("cancelled", 1800300, target=self.c["target"])
        state = self.g.check(1800300, originals=[close])
        self.assertEqual((state["missed"], len(self.g.sent)), ([], 2))
        self.assertEqual(self.g.check(1900000, originals=[earlier]), state)

    def test_earlier_exit_at_closure_never_sends_overdue_notice(self):
        first, earlier = self.exit_correction()
        self.g.check(510, originals=[first])
        close = self.g.record("entity-accepted", 1800200, target=self.c["target"])
        state = self.g.check(1800500, originals=[earlier, close])
        self.assertEqual([m["level"] for m in state["missed"]], ["owner"])
        self.assertEqual(self.g.check(1900000, originals=[earlier, first]), state)
        self.assertFalse(self.g.sent)

    def test_observer_cannot_become_verifier_before_or_after_open(self):
        del self.c["verifier"]
        self.delegate()
        with patch.dict(self.c, verifier=actor(11)), self.assertRaises(Blocked):
            self.pin()
            self.g.check(0)
        self.pin()
        self.g.check(0)
        bind = self.g.record("verifier-bound", 1, session=actor(11), by=actor(3))
        accept = self.g.record("entity-accepted", 2, by=actor(11), target=self.c["target"])
        for items in ([bind], [bind, accept], [accept, bind, bind]):
            with self.assertRaisesRegex(Blocked, "non-independent-goal-receipt"):
                self.g.check(3, originals=items)
            self.assertFalse(self.g.events("facts"))
        good = self.g.record("verifier-bound", 4, session=actor(4), by=actor(3))
        self.g.check(4, originals=[good, good])
        with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.g.check(5, originals=[accept])
        real = self.g.record("entity-accepted", 6, target=self.c["target"])
        state = self.g.check(6, originals=[real])
        self.assertEqual(state["original"], real[0])
        self.assertEqual(self.g.check(7, originals=[bind, accept]), state)
        self.assertFalse(self.g.sent)

    def mail(self, n):
        sent = self.g.sent[n - 1]
        grant = self.c["supervision"]
        sender = grant["seats"]["observer"]["handle"] if grant["mode"] == "receipt-test" else actor(11)
        return dict(run_id="run_sample", type="question", id="msg_sample%d" % n,
                    created_at=iso(self.g.now), from_handle=sender, to_handle=sent[sent.index("--to") + 1],
                    subject=sent[sent.index("--subject") + 1], body=sent[sent.index("--body") + 1])

    def test_isolated_receipts_require_exact_native_handles_on_both_levels(self):
        seats = self.delegate("receipt-test")
        self.g.check(1800000)
        sender = seats["observer"]
        for n, role in enumerate(("owner", "origin"), 1):
            row = self.mail(n)
            own = seats[role]
            other = seats["origin" if role == "owner" else "owner"]
            self.assertEqual((row["from_handle"], row["to_handle"]),
                             (sender["handle"], "dispatch:" + own["dispatchId"]))
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=own["session"]):
                for other_row in (dict(row, to_handle=other["session"]),
                                  dict(row, id="msg_other", messageId=row["id"])):
                    self.g.received[:] = [row, other_row]
                    with self.assertRaisesRegex(Blocked, "missing-or-conflicting-goal-message"):
                        self.goal().receive(row["id"])
                    self.assertEqual(len(self.g.events("received")), n - 1)
                for source, target in (
                    (sender["session"], row["to_handle"]),
                    ("dispatch:" + sender["dispatchId"], row["to_handle"]),
                    (sender["handle"], own["handle"]),
                    (sender["handle"], own["session"]),
                    (sender["session"], own["handle"]),
                    (other["handle"], row["to_handle"]),
                    (sender["handle"], "dispatch:" + other["dispatchId"]),
                    (row["to_handle"], sender["handle"]),
                ):
                    alias = dict(row, from_handle=source, to_handle=target)
                    self.g.received[:] = [alias]
                    with self.subTest(role=role, source=source, target=target):
                        with self.assertRaisesRegex(Blocked, "wrong-goal-message"):
                            self.goal().receive(row["id"])
                        with self.assertRaisesRegex(Blocked, "unverified-goal-message"):
                            self.goal().handle(row["id"])
                        self.assertEqual(len(self.g.events("received")), n - 1)
                self.g.received[:] = [row]
                self.assertFalse(self.goal().receive(row["id"])["duplicate"])
                self.assertTrue(self.goal().receive(row["id"])["duplicate"])
                self.assertFalse(self.goal().handle(row["id"])["duplicate"])
        self.assertEqual(len(self.g.events("received")), 2)
        self.assertEqual(len(self.g.events("handled")), 2)
        self.assertEqual(len(self.g.sent), 2)

    def test_two_test_seats_receive_and_process_once_even_on_reopen(self):
        self.delegate("receipt-test")
        result = self.g.check(1_800_000)
        self.assertEqual({n["status"] for n in result["notices"].values()}, {"accepted"})
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.events("handled"))
        for n, level in enumerate(("owner", "origin"), 1):
            args = self.g.sent[n - 1]
            self.assertEqual(args[args.index("--delivery") + 1], "immediate")
            self.assertEqual(args[args.index("--run") + 1], "run_sample")
            row = self.mail(n)
            self.assertEqual(row["to_handle"], "dispatch:ctx_%d" % (n + 1))
            self.assertIn(level, row["body"])
            self.g.listen = lambda delay: dict(messages=[])
            self.g.received[:] = [row]
            original = self.g.native

            def only_mine(ctx, verb, *args, **kwargs):
                if verb == "check":
                    self.assertEqual(args, ("--dispatch", "ctx_%d" % (n + 1), "--all", "--types", "question"))
                    return dict(messages=self.g.received)
                self.assertIn(verb, ("dispatch-show", "worker-show"))
                self.assertEqual(args[1], ("ctx_%d" if verb == "worker-show" else "task_%d") % (n + 1))
                return original(ctx, verb, *args, **kwargs)
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(n + 11)), patch.object(
                    self.g, "native", side_effect=only_mine):
                with self.assertRaisesRegex(Blocked, "unverified-goal-message"):
                    self.goal().handle(row["id"])
                for duplicate in (False, True):
                    receipt = self.goal().receive(row["id"])
                    self.assertEqual((receipt["level"], receipt["duplicate"]), (level, duplicate))
                    self.assertEqual(self.goal().handle(row["id"])["duplicate"], duplicate)
        self.assertEqual(len(self.g.events("received")), 2)
        self.assertEqual(len(self.g.events("handled")), 2)
        self.assertEqual(self.g.check(1_800_001)["issued"], [])
        self.assertEqual(len(self.g.sent), 2)

    def test_reject_wrong_or_ambiguous_message(self):
        self.delegate("receipt-test")
        self.g.check(900000)
        actual = self.mail(1)
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(12)):
            for change in (dict(id="msg_drift"), dict(run_id="run_other"), dict(from_handle=actor(1)),
                           dict(status="rejected"),
                           dict(to_handle="dispatch:ctx_3"), dict(body=actual["body"].replace("owner", "origin")),
                           dict(created_at=iso(self.g.now - 1)), dict(created_at=iso(self.g.now + 1)),
                           dict(body=actual["body"][:-2]), dict(type="status"), dict(subject="different")):
                self.g.received[:] = [dict(actual, **change)]
                with self.subTest(change=change), self.assertRaises(Blocked):
                    self.goal().receive(actual["id"])
            self.g.received[:] = [actual, actual]
            with self.assertRaises(Blocked):
                self.goal().receive(actual["id"])
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.events("handled"))

    def test_busy_unknown_and_late_cancellation_cannot_turn_into_success(self):
        self.delegate("receipt-test")
        calls = []

        def send(ctx, name, args, **kwargs):
            if args[1] == "send":
                calls.append(args)
                if len(calls) == 1:
                    return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, error=dict(code="recipient_busy"))))
                raise Blocked("native-read-unavailable")
            return self.g.invoke(ctx, name, args, **kwargs)
        with patch.object(orca, "invoke", side_effect=send):
            first = self.g.check(1_800_000)
            self.assertEqual(len(first["rejected"]), 1)
            self.assertEqual(len(first["unresolved"]), 1)
            self.assertFalse(self.g.check(1_800_001)["issued"])
            cancel = self.g.record("cancelled", 1_800_002, target=self.c["target"])
            closed = self.g.check(2_000_000, originals=[cancel])
            self.assertEqual(closed["notices"], first["notices"])
            self.assertEqual(closed["unresolved"], first["unresolved"])
            self.assertEqual(len(calls), 2)
            self.assertEqual([a[a.index("--to") + 1] for a in calls], ["dispatch:ctx_2", "dispatch:ctx_3"])
            self.assertFalse(self.g.events("receipt"))
            self.assertFalse(any(v == "inbox" for v, _, _ in self.g.calls))

    def test_terminal_missed_deadlines_exclude_simultaneous_cancellation(self):
        self.g.check(0)
        close = self.g.record("cancelled", 1_800_000, target=self.c["target"])
        result = self.g.check(2_000_000, originals=[close])
        self.assertEqual(result["missed"], [dict(level="owner", gap_since=START, due_at=START + 900000,
                                                ended_at=START + 1_800_000)])
        self.assertEqual(self.g.check(3_000_000)["missed"], result["missed"])
        self.assertFalse(self.g.sent)

    def history_case(self, close_kind, elapsed, batches, *, loss=False, send_first=False):
        self.delegate()
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]

        def observe(at):
            raw = access.project(self.c, work[1], task, show, START + at, START + 2_500_000)
            return self.evidence(raw, kind="observed", ref=work[0], at=START + at, by=actor(1))

        active = observe(1)
        self.assertTrue(self.g.check(1, originals=[work, active])["covered"])
        end = 150
        if loss:
            show["dispatch"]["capabilityRevokedAt"] = iso(START + end)
        else:
            self.g.exit(8, end)
        exited = observe(200)
        if send_first:
            fired = self.g.check(end + 900000, originals=[exited])
            self.assertEqual(fired["issued"], ["owner"])
        closed = end + elapsed
        close = self.g.record(close_kind, closed, target=self.c["target"])
        variants = {
            "before": [(200, [exited]), (closed, [close])],
            "same": [(closed, [exited, close])],
            "reverse": [(closed, [close, exited])],
            "duplicates": [(closed, [active, close, exited, close, exited])],
            "after": [(closed, [close]), (closed + 1, [exited, exited])],
        }
        for ms, events in variants[batches]:
            state = self.g.check(ms, originals=events)
            self.assertFalse(state["issued"])
        expected = [dict(level=level, gap_since=START + end, due_at=START + end + offset,
                         ended_at=START + closed) for level, offset in goal.native.LEVELS
                    if offset < elapsed and not (send_first and level == "owner")]
        self.assertEqual((state["closed"], state["at"], state["original"], state["missed"]),
                         (close_kind, START + closed, close[0], expected))
        reopened = self.g.check(2_000_000, originals=[exited, close, active])
        self.assertEqual(reopened, state)
        self.assertEqual(len(self.g.sent), int(send_first))
        self.assertEqual(len(self.g.events("issue")), int(send_first))

    def test_exit_and_closure_batching_leave_the_same_audit(self):
        for kind in ("cancelled", "entity-accepted"):
            for batch in ("before", "same", "reverse", "duplicates", "after"):
                with self.subTest(kind=kind, batch=batch):
                    fixture = Ports()
                    fixture.setUp()
                    try:
                        fixture.history_case(kind, 1_800_001, batch)
                    finally:
                        fixture.doCleanups()

    def test_missed_only_strictly_before_closure_including_same_second(self):
        for delay in (899999, 900000, 900001, 1799999, 1800000, 1800001):
            with self.subTest(delay=delay):
                fixture = Ports()
                fixture.setUp()
                try:
                    fixture.history_case("cancelled", delay, "reverse")
                finally:
                    fixture.doCleanups()

    def test_lost_contact_with_delayed_proof_after_acceptance(self):
        self.history_case("entity-accepted", 1_800_001, "after", loss=True)

    def test_closure_after_issued_owner_only_records_missed_origin(self):
        self.history_case("cancelled", 1_800_001, "duplicates", send_first=True)

    def test_closing_audit_retains_rejection_and_unknown_without_retry(self):
        for rejected in (True, False):
            with self.subTest(rejected=rejected):
                fixture = Ports()
                fixture.setUp()
                try:
                    def failed(ctx, name, args, **kwargs):
                        if args[1] != "send":
                            return fixture.g.invoke(ctx, name, args, **kwargs)
                        fixture.g.sent.append(args)
                        if rejected:
                            return SimpleNamespace(returncode=1, stdout=wire(dict(
                                ok=False, error=dict(code="recipient_busy"))))
                        raise Blocked("native-read-unavailable")

                    with patch.object(orca, "invoke", side_effect=failed):
                        fixture.history_case("entity-accepted", 1_800_001, "same", send_first=True)
                        result = fixture.g.check(2_000_001)
                    self.assertEqual(len(result["rejected"]), int(rejected))
                    self.assertEqual(len(result["unresolved"]), int(not rejected))
                    self.assertEqual(len(fixture.g.sent), 1)
                    self.assertFalse(fixture.g.events("receipt"))
                finally:
                    fixture.doCleanups()

    def test_late_projection_preserves_closure_and_checks_source_and_effective_cutoff(self):
        self.delegate()
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]

        def projection(ms, by=actor(1)):
            raw = access.project(self.c, work[1], task, show, START + ms, START + 2_500_000)
            return self.evidence(raw, kind="observed", ref=work[0], by=by, at=START + ms)

        self.g.check(1, originals=[work, projection(1)])
        close = self.g.record("cancelled", 1_800_151, target=self.c["target"])
        original = self.g.check(1_800_151, originals=[close])
        self.assertFalse(original["missed"])
        self.g.exit(8, 1_800_152)
        with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
            self.g.check(1_800_153, originals=[projection(1_800_153)])
        self.g.exit(8, 150)
        with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.g.check(1_800_154, originals=[projection(1_800_154, by=actor(11))])
        with patch.dict(show["worker"]["startOptions"]["runtime"], model="changed"):
            with self.assertRaisesRegex(Blocked, "changed-goal-dispatch"):
                self.g.check(1_800_155, originals=[projection(1_800_155)])
        self.assertEqual(self.g.check(1_800_156), original)
        final = self.g.check(1_800_157, originals=[projection(1_800_157)])
        self.assertEqual([m["level"] for m in final["missed"]], ["owner", "origin"])
        self.assertEqual(final["original"], original["original"])
        self.assertFalse(self.g.sent)

    def test_native_question_projection_does_not_need_sender_pane_or_request_id(self):
        seats = self.delegate("receipt-test")
        # The terminal handle and session UUID are independent identifiers.
        task, show = self.g.workers["ctx_1"]
        handle = "structworker_" + actor(91).split(":")[1]
        task["assignee_handle"] = show["dispatch"]["assigneeHandle"] = handle
        show["worker"]["agentTerminalHandle"] = show["terminalResource"]["terminalHandle"] = handle
        seats["observer"] = access.seat(self.c, "observer", actor(11), dict(id="run_sample", consumer_generation=1),
                                        task, show)
        self.pin()

        def send(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                response = dict(messageId="msg_sample%d" % len(self.g.sent))
                if len(self.g.sent) == 2:
                    response["warning"] = "synthetic warning"
                return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=response)))
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=send):
            state = self.g.check(1_800_000)
        self.assertEqual([n["status"] for n in state["notices"].values()], ["accepted", "accepted"])
        self.assertFalse(self.g.events("received"))
        clock = iso(self.g.now).split(".")[0].replace("T", " ")
        for n, role in enumerate(("owner", "origin"), 1):
            message = dict(self.mail(n), from_handle=seats["observer"]["handle"],
                           created_at=clock, delivered_at=clock, delivery_contract=None,
                           priority="normal" if n == 1 else "high", thread_id=None, payload="{}" if n == 1 else None)
            seat = seats[role]
            self.assertEqual(message["to_handle"], "dispatch:" + seat["dispatchId"])
            self.g.received[:] = [message]
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=seat["session"]):
                with patch.dict(self.g.workers[seat["dispatchId"]][1]["terminalResource"],
                                ownerDispatchId="ctx_replaced"), self.assertRaises(Blocked):
                    self.goal().receive(message["id"])
                with patch.dict(message, from_handle=seat["handle"]), self.assertRaises(Blocked):
                    self.goal().receive(message["id"])
                with patch.dict(message, from_handle="structworker_" + actor(11).split(":")[1]), self.assertRaises(Blocked):
                    self.goal().receive(message["id"])
                result = self.goal().receive(message["id"])
                self.assertEqual((result["level"], result["clock"], result["duplicate"]), (role, clock, False))
                self.assertEqual(len(self.g.events("handled")), n - 1)
                self.assertFalse(self.goal().handle(message["id"])["duplicate"])
                self.assertTrue(self.goal().handle(message["id"])["duplicate"])
        self.assertEqual(len(self.g.events("received")), 2)
        self.assertEqual(len(self.g.events("handled")), 2)
        self.assertFalse(any(v in ("inbox", "request-show") for v, _, _ in self.g.calls))

    def test_already_enqueued_cannot_be_retracted_after_cancel(self):
        self.delegate("receipt-test")
        cancel = self.g.record("cancelled", 900000, target=self.c["target"])
        invoke = self.g.native

        def after_enqueue(ctx, verb, *args, **kwargs):
            result = invoke(ctx, verb, *args, **kwargs)
            if verb == "send":
                with self.assertRaisesRegex(Blocked, "goal-busy"):
                    self.g.check(900000, originals=[cancel])
            return result
        with patch.object(self.g, "native", side_effect=after_enqueue):
            self.g.check(900000)
        state = self.g.check(900000, originals=[cancel])
        self.assertEqual(state["closed"], "cancelled")
        self.assertEqual([n["status"] for n in state["notices"].values()], ["accepted"])
        self.assertFalse(self.g.check(1_900_000)["issued"])
        self.assertEqual(len(self.g.sent), 1)

    def test_concurrent_cancel_before_adapter_handoff_suppresses_both_levels(self):
        self.delegate("receipt-test")
        cancel = self.g.record("cancelled", 1_800_000, target=self.c["target"])

        def adapter(ctx, name, args, **kwargs):
            if args[1] == "send":
                with self.assertRaisesRegex(Blocked, "goal-busy"):
                    self.g.check(1_800_000, originals=[cancel])
                kwargs["issue"]()  # final hook before subprocess.run
                self.fail("send after cancellation")
            return self.g.invoke(ctx, name, args, **kwargs)
        with patch.object(orca, "invoke", side_effect=adapter):
            state = self.g.check(1_800_000)
        self.assertEqual(state["closed"], "cancelled")
        self.assertEqual([n["status"] for n in state["notices"].values()], ["suppressed"])
        self.assertEqual([n["level"] for n in state["missed"]], ["owner"])
        self.assertFalse(self.g.check(1_800_001)["issued"])
        self.assertFalse(self.g.sent)

    def test_untrusted_cancel_cannot_suppress_at_contention(self):
        self.delegate("receipt-test")
        bad = self.g.record("cancelled", 1, target=self.c["target"], by=actor(11))
        self.g.check(1)
        with self.goal().journal(), self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.g.check(1, originals=[bad])
        self.assertFalse(self.goal().cancel.exists())
        self.assertEqual(self.g.check(900000)["issued"], ["owner"])

    def test_ambiguous_result_can_be_resolved_by_only_the_exact_receiver(self):
        self.delegate("receipt-test")

        def ambiguous(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, error=dict(code="busy"),
                                                      result=dict(messageId="msg_sample1"))))
            return self.g.invoke(ctx, name, args, **kwargs)
        with patch.object(orca, "invoke", side_effect=ambiguous):
            result = self.g.check(900000)
        self.assertEqual(len(result["unresolved"]), 1)
        self.assertFalse(result["rejected"])
        actual = self.mail(1)
        self.g.received[:] = [actual]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(12)):
            with patch.dict(actual, id="msg_unrelated"), self.assertRaises(Blocked):
                self.goal().receive("msg_unrelated")
            self.assertFalse(self.g.events("received"))
            self.goal().receive(actual["id"])
        cancel = self.g.record("cancelled", 900001, target=self.c["target"])
        self.assertFalse(self.g.check(900001, originals=[cancel])["unresolved"])
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(12)):
            self.assertEqual(self.goal().handle(actual["id"])["event"], "closed-no-action")
        self.assertEqual(len(self.g.sent), 1)

    def prepare_direct(self, until=1000):
        self.c["direct"] = dict(stage="check", next="inspect", until=START + until, subject=dict(
            commit="1" * 40, tree="2" * 40, tool=sample.sha("tool"), criteria=sample.sha("criteria")))
        self.pin()
        child = Mock(spec=subprocess.Popen)
        child.pid = 777
        child.args = direct.command(self.c)
        child.poll.return_value = None
        return child

    def ps(self, child, **values):
        row = f"{os.getuid()} Tue Nov 14 22:13:20 2023 S {' '.join(child.args)}\n"
        fields = dict(returncode=0, stdout=row.encode(), stderr=b"")
        return SimpleNamespace(**dict(fields, **values))

    def owner_original(self, child):
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(2)), patch.object(
                direct.time, "time_ns", return_value=START * 1_000_000):
            raw = direct.capture(self.c, child)
        return self.evidence(raw, kind="direct", at=START, stage="check", next="inspect", by=actor(3),
                             until=self.c["direct"]["until"])

    def owner_exit(self, child, work, ms, code=0):
        start = (self.g.root / "proofs" / frame(work[1])["proof"][7:]).read_bytes()
        child.poll.return_value = code
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(2)), patch.object(
                direct.time, "time_ns", return_value=(START + ms) * 1_000_000):
            raw = direct.finish(self.c, child, start)
        return self.evidence(raw, kind="released", ref=work[0], reason="failed" if code else "exited",
                             at=START + ms, by=actor(2))

    def test_direct_owner_no_subdispatch_exact_deadline_and_restart(self):
        child = self.prepare_direct()
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)) as ps:
            work = self.owner_original(child)
            self.assertTrue(self.g.check(0, originals=[work])["covered"])
            self.assertTrue(self.g.check(999)["can_return"])
            self.assertEqual(self.g.check(1000)["gap_since"], START + 1000)
            self.g.assert_deadlines(1000)
            for args, _ in ps.call_args_list:
                self.assertEqual(args[0][:4], ["/bin/ps", "-ww", "-p", "777"])
        self.assertFalse(any(v == "worker-show" for v, _, _ in self.g.calls))

    def test_direct_loss_and_late_exit_keep_the_original_end(self):
        child = self.prepare_direct()
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)) as ps:
            work = self.owner_original(child)
            self.g.check(0, originals=[work])
            ps.side_effect = OSError("unavailable")
            self.assertTrue(self.g.check(100)["indeterminate"])
            ps.side_effect = None
            ps.return_value = self.ps(child, returncode=1, stdout=b"")
            self.assertEqual(self.g.check(200)["gap_since"], START + 200)
            ps.return_value = self.ps(child)
            self.assertFalse(self.g.check(300)["covered"])
            end = self.owner_exit(child, work, 150)
            self.assertEqual(self.g.check(400, originals=[end])["gap_since"], START + 150)
            self.g.assert_deadlines(150)

    def test_direct_late_paired_exit_never_requires_a_live_process_again(self):
        child = self.prepare_direct()
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)):
            work = self.owner_original(child)
        fake = self.g.record("released", 100, ref=work[0], reason="exited")
        with self.assertRaisesRegex(Blocked, "wrong-direct-exit"):
            self.g.check(200, originals=[work, fake])
        end = self.owner_exit(child, work, 150, code=1)
        with patch.object(direct, "inspect", side_effect=AssertionError("no live process")):
            self.assertEqual(self.g.check(1200, originals=[end, work])["gap_since"], START + 150)
            self.g.assert_deadlines(150)

    def test_expiry_during_caller_read_does_not_allow_a_write(self):
        self.delegate()
        original = self.g.native

        def crossing(ctx, verb, *args, **kwargs):
            result = original(ctx, verb, *args, **kwargs)
            if verb == "worker-show":
                self.g.now = START + 3_000_000
            return result
        with patch.object(self.g, "native", side_effect=crossing), self.assertRaisesRegex(
                Blocked, "expired-goal-delegation"):
            self.g.check(2_999_999)
        self.assertFalse(self.g.sent)

    def test_direct_must_be_the_approved_owner_action(self):
        child = self.prepare_direct()
        with self.assertRaisesRegex(Blocked, "wrong-direct-owner"):
            direct.capture(self.c, child)
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)) as ps:
            work = self.owner_original(child)
            for change in (dict(by=actor(2)), dict(next="elsewhere"), dict(until=START + 3000)):
                raw = wire(dict(frame(work[1]), **change))
                with self.assertRaises(Blocked):
                    self.g.check(0, originals=[(sha256(raw), raw)])
            with self.assertRaises(Blocked):
                self.g.check(0, originals=[self.g.record("direct", by=actor(3), stage="check", next="inspect",
                                                          until=START + 1000)])
            child.args[2:] = ["monitor", "status"]
            with self.assertRaisesRegex(Blocked, "wrong-direct-owner"):
                self.owner_original(child)
            ps.return_value = self.ps(child)
            self.assertFalse(self.g.check(0, originals=[work])["can_return"])
            self.assertEqual(self.g.check(900000)["issued"], ["owner"])

    def test_owner_is_coordinator_but_only_scoped_process_counts(self):
        self.delegate()
        child = self.prepare_direct()
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)):
            with self.assertRaisesRegex(Blocked, "wrong-direct-owner"):
                direct.capture(self.c, child)  # supervised observer
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.c["owner"]), patch.object(
                    direct.time, "time_ns", return_value=START * 1_000_000):
                expected = child.args
                child.args = [*expected[:-1], sample.sha("other-scope")]
                with self.assertRaisesRegex(Blocked, "wrong-direct-owner"):
                    direct.capture(self.c, child)
                child.args = expected
                raw = direct.capture(self.c, child)
            fields = dict(kind="direct", at=START, stage="check", next="inspect", until=START + 1000)
            with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
                self.g.check(0, originals=[self.evidence(raw, by=self.c["owner"], **fields)])
            with self.assertRaises(Blocked):
                self.g.check(0, originals=[self.evidence(wire(dict(status="active")), by=actor(3), **fields)])
            work = self.evidence(raw, by=self.c["origin"], **fields)
            self.assertTrue(self.g.check(1, originals=[work])["covered"])
            self.assertEqual(self.g.check(1000)["gap_since"], START + 1000)
            self.assertFalse(self.g.sent)

    def test_direct_pid_reuse_and_stopped_process_never_renew(self):
        child = self.prepare_direct()
        with patch.object(direct.subprocess, "run", return_value=self.ps(child)) as ps:
            work = self.owner_original(child)
            self.g.check(0, originals=[work])
            ps.return_value = self.ps(child, stdout=self.ps(child).stdout.replace(b"22:13:20", b"22:13:21"))
            self.assertEqual(self.g.check(250)["gap_since"], START + 250)
            ps.return_value = self.ps(child)
            self.assertFalse(self.g.check(300)["can_return"])
            ps.return_value = self.ps(child, stdout=self.ps(child).stdout.replace(b" S ", b" T "))
            with self.assertRaisesRegex(Blocked, "direct-process-changed"):
                direct.inspect(child.pid, child.args)

    def test_queued_message_is_not_receipt_and_reused_id_is_unknown(self):
        self.delegate("receipt-test")

        def duplicate(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                return SimpleNamespace(returncode=0, stdout=wire(dict(
                    ok=True, result=dict(messageId="msg_once", status="queued"))))
            return self.g.invoke(ctx, name, args, **kwargs)
        with patch.object(orca, "invoke", side_effect=duplicate):
            result = self.g.check(1_800_000)
            self.assertFalse(self.g.check(1_800_001)["issued"])
        notices = {n["level"]: n for n in result["notices"].values()}
        self.assertEqual(notices["owner"]["status"], "queued")
        self.assertEqual(notices["origin"]["status"], "unknown")
        self.assertEqual(notices["origin"]["unknown"]["reason"], "reused-message")
        self.assertEqual(notices["owner"]["due_at"], START + 900000)
        self.assertEqual(len(self.g.sent), 2)
        self.assertFalse(self.g.events("received"))

    def test_full_send_reply_is_not_a_receiver_acknowledgement(self):
        self.delegate("receipt-test")

        def send(ctx, name, args, **kwargs):
            if args[1] != "send":
                return self.g.invoke(ctx, name, args, **kwargs)
            self.assertEqual(args[-2:], ["--json", "--full"])
            self.g.sent.append(args)
            result = dict(message=self.mail(len(self.g.sent)),
                          mutation=dict(requestId="req_sample%d" % len(self.g.sent)))
            if len(self.g.sent) == 2:
                result.update(messageId="msg_sample2", requestId="req_sample2", status="queued")
            return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

        with patch.object(orca, "invoke", side_effect=send):
            state = self.g.check(1800000)
        self.assertEqual([n["status"] for n in state["notices"].values()], ["accepted", "queued"])
        self.assertEqual([r["message"] for r in self.g.events("receipt")], ["msg_sample1", "msg_sample2"])
        self.assertEqual([r["request"] for r in self.g.events("receipt")], ["req_sample1", "req_sample2"])
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.events("handled"))
        self.g.received[:] = [self.mail(1)]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(12)):
            self.assertFalse(self.goal().receive("msg_sample1")["duplicate"])
            self.assertFalse(self.goal().handle("msg_sample1")["duplicate"])
        reopened = self.g.check(1800001)
        self.assertEqual([n["status"] for n in reopened["notices"].values()], ["handled", "queued"])
        self.assertFalse(reopened["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_native_send_echoes_only_compare_at_command_and_message_boundaries(self):
        native = goal.native
        attempt = dict(level="owner", key=sample.sha("attempt"), plan=dict(available=[], blocked={}, recovery=None),
                       goal=self.c["goal"], to=self.c["owner"])
        subject, body = native.notice(attempt)
        row = dict(id="msg_one", from_handle=self.c["coordinator"], to_handle=attempt["to"], type="question",
                   run_id=self.c["run"], subject=subject, body=body, created_at=iso(START),
                   delivered_at=None, delivery_contract="current_delivery")
        different = dict(id="msg_else", request_id="req_else", from_handle=actor(7), error="quoted")

        def parse(reply):
            return native.send_bytes(wire(reply), mapped=False, binding=(self.c, attempt))

        for location in ("top", "result", "mutation", "result.mutation"):
            data = dict(ok=True, result=dict(message=row, mutation=dict(requestId="req_one", replayed=False)),
                        mutation={}, metadata=dict(message=different), warning=different, id="trace")
            data["result"].update(messageId=row["id"], pending_ask=different)
            part = {"top": data, "result": data["result"], "mutation": data["mutation"],
                    "result.mutation": data["result"]["mutation"]}[location]
            part.update(message=dict(row, message_id=row["id"], request_id="req_one", payload=different),
                        messageId="msg_one", requestId="req_one", error=None)
            good = parse(data)
            self.assertEqual((good["message"], good["request"]), ("msg_one", "req_one"))
            for change in (dict(id="msg_other"), dict(message_id=False), dict(requestId="req_else"),
                           dict(from_handle=actor(5)), dict(to_handle=actor(6)), dict(run_id="run_other"),
                           dict(type="status"), dict(subject="other"), dict(body="other"), dict(error="denied"),
                           dict(ok=False), dict(replayed=True), dict(accepted=False), dict(rejected=True)):
                with self.subTest(location=location, change=change), patch.dict(part["message"], change):
                    with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                        parse(data)
                    if "requestId" in change:
                        self.assertIsNone(caught.exception.details.get("request"))
            for change in (dict(message_id="msg_other"), dict(request_id="req_other"), dict(runId="run_other"),
                           dict(fromHandle=actor(7)), dict(toHandle=actor(8)), dict(error=dict(code="busy"))):
                with self.subTest(location=location, change=change), patch.dict(part, change):
                    with self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                        parse(data)
        # Additional identities cannot supply a missing primary field or a lookup capability.
        echo_only = dict(ok=True, message=row, mutation=dict(requestId="req_one"), result={})
        with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
            parse(echo_only)
        self.assertIsNone(caught.exception.details.get("request"))
        echo_only["result"]["messageId"] = row["id"]
        self.assertIsNone(parse(echo_only)["request"])

    def test_partial_envelope_collects_independent_facts_before_any_verdict(self):
        send = goal.native.send_bytes
        msg = dict(id="msg_one", created_at=iso(START), from_handle="structworker_sample")
        bad = (None, "", False, 1, [], "invalid")
        # Only structural validity changes. Neither order nor one bad container
        # can hide the remaining command or its direct message fields.
        for layer in ("result", "mutation", "result.mutation", "message", "result.message"):
            for value in bad:
                for conflict in ("request", "message", "sender", None):
                    with self.subTest(layer=layer, value=value, conflict=conflict):
                        data = dict(ok=True, requestId="req_one", result=dict(message=dict(msg)),
                                    mutation={}, message=dict(msg))
                        parent = data["result"] if "." in layer else data
                        parent[layer.split(".")[-1]] = value
                        survivor = data["result"]["message"] if layer == "message" else data["message"]
                        survivor.update(request_id="req_else" if conflict == "request" else "req_one")
                        data.update(message_id="msg_else" if conflict == "message" else msg["id"],
                                    fromHandle="structworker_else" if conflict == "sender" else msg["from_handle"])
                        with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                            send(wire(data), mapped=False)
                        d = caught.exception.details
                        self.assertEqual(d["source"], sha256(wire(data)))
                        self.assertEqual(bool(d.get("conflict")), conflict is not None)
                        self.assertEqual(d.get("request"), None if conflict == "request" else "req_one")
                        self.assertEqual(d.get("message"), None if conflict == "message" else "msg_one")
                        self.assertEqual(d["echoes"]["created_at"], msg["created_at"])
                        self.assertEqual(d["echoes"].get("from_handle"),
                                         None if conflict == "sender" else msg["from_handle"])

    def test_partial_identifiers_do_not_erase_siblings_or_authorize_alias_lookups(self):
        for invalid in (None, "", False, 1, [], {}, " "):
            for field in ("id", "requestId", "to_handle"):
                if field == "to_handle" and type(invalid) is str:
                    continue
                msg = dict(id="msg_one", requestId="req_one", created_at=iso(START))
                msg[field] = invalid
                data = dict(ok=False, result=dict(message=msg, error="busy", mutation=None))
                with self.subTest(field=field, invalid=invalid), self.assertRaises(Blocked) as caught:
                    goal.native.send_bytes(wire(data), mapped=False, failed=True)
                d = caught.exception.details
                self.assertEqual(caught.exception.reason, "goal-notice-unknown")
                self.assertTrue(d.get("conflict"))
                self.assertIsNone(d.get("request"))
                self.assertEqual(d.get("message"), None if field == "id" else "msg_one")
                self.assertEqual(d["echoes"].get("request"), None if field == "requestId" else "req_one")
                self.assertEqual(d["echoes"]["created_at"], msg["created_at"])
        # A supplementary request is a constraint, never permission to query it.
        for mutation in (None, {}, {"requestId": "req_one"}):
            data = dict(ok=True, result=dict(message=dict(id="msg_one", requestId="req_one")),
                        mutation=mutation)
            if mutation is None:
                with self.assertRaises(Blocked) as caught:
                    goal.native.send_bytes(wire(data), mapped=False)
                data = caught.exception.details
            else:
                data = goal.native.send_bytes(wire(data), mapped=False)
            self.assertIsNone(data.get("request"))
            self.assertEqual(data["echoes"]["request"], "req_one")
            with self.assertRaises(Blocked):
                goal.native.check_mail(dict(id="msg_one", request_id="req_else"), [data])
            goal.native.check_mail(dict(id="msg_one"), [data])

    def test_rejected_json_can_only_constrain_a_later_original(self):
        # Duplicate keys and non-integer numbers fail the strict wire reader.
        # A second, lossy dict decode must not choose which request was sent.
        for extra in (b'"mutation":1.5', b'"mutation":null,"mutation":{}',
                      b'"requestId":"req_one","requestId":"req_other"'):
            raw = (b'{"ok":true,"requestId":"req_one","result":{"message":{"id":"msg_one",'
                   b'"request_id":"req_other"},' + extra + b'}}')
            with self.subTest(extra=extra), self.assertRaises(Blocked) as caught:
                goal.native.send_bytes(raw, mapped=False)
            self.assertTrue(caught.exception.details.get("conflict"))
            self.assertEqual(caught.exception.details.get("message"), "msg_one")
            self.assertIsNone(caught.exception.details.get("request"))
        for raw in (b'', b'{"result":', b'not a json response', b'[]'):
            with self.subTest(raw=raw), self.assertRaises(Blocked) as caught:
                goal.native.send_bytes(raw, mapped=False)
            self.assertEqual(caught.exception.details.get("source"), sha256(raw))
            self.assertFalse(any(caught.exception.details.get(k) for k in ("message", "request", "conflict")))

    def test_partial_stream_compares_only_complete_members_on_the_original_paths(self):
        head = (b' {"requestId":"req_one","metadata":{"message":{"id":"msg_else"}},'
                b'"res\\u0075lt":{"message":{"payload":"\\"requestId\\":\\"req_other\\"",'
                b'"id":"msg_one","request_id":"req_')
        for tail, conflict in ((b'oth', False), (b'one","body":"unfinished', False),
                               (b'other"', True), (b'other"},"mutation":', True),
                               (b'other"},"warning":"\\', True), (b'other"}}}\xff', True),
                               (b'other"}}}\ntrailing', True)):
            with self.subTest(tail=tail), self.assertRaises(Blocked) as caught:
                goal.native.send_bytes(head + tail, mapped=False)
            d = caught.exception.details
            self.assertEqual((d["message"], d["request"], bool(d.get("conflict"))), ("msg_one", None, conflict))
            if not conflict:
                self.assertEqual(d["echoes"]["request"], "req_one")

    def test_partial_stream_stops_at_the_same_number_boundary_as_the_wire_reader(self):
        prefix = b'{"ok":true,"requestId":"req_one","result":{"messageId":"msg_one",'
        tail = b',"message":{"id":"msg_else","requestId":"req_else"}}}'
        for value in (b'?', b'NaN', b'Infinity', b'-Infinity', b'1.5', b'1e999', b'-1E-5', b'[0,1.0]'):
            for field in (b'"extra":' + value, b'"mutation":{"extra":' + value + b'}'):
                with self.subTest(field=field), self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                    goal.native.send_bytes(prefix + field + tail, mapped=False)
                details = caught.exception.details
                self.assertEqual((details.get("message"), details.get("request"), details.get("echoes")),
                                 ("msg_one", None, {"request": "req_one"}))
                self.assertFalse(details.get("conflict"))
        for field, conflict in ((b'"mutation":{"extra":0,}', False), (b'"extra":-123', True),
                                (b'"extra":"NaN"', True), (b'"mutation":{}', True)):
            with self.subTest(field=field), self.assertRaises(Blocked) as caught:
                goal.native.send_bytes(prefix + field + tail, mapped=False)
            self.assertEqual(bool(caught.exception.details.get("conflict")), conflict)

    def test_partial_timeout_stdout_constrains_but_never_decides_a_send(self):
        for case in ("conflict", "complete", "denied", "bad-number"):
            with self.subTest(case=case):
                p = Ports()
                p.setUp()
                self.addCleanup(p.doCleanups)
                seats = p.delegate("receipt-test")
                data = dict(ok=True, result=dict(message=dict(id="msg_sample1")))
                if case == "conflict":
                    data.update(requestId="req_original")
                    data["result"].update(mutation=None, message=dict(id="msg_sample1", request_id="req_other"))
                if case == "denied":
                    data = dict(ok=False, error=dict(code="busy"))
                raw = wire(data)
                if case == "bad-number":
                    raw = b'{"result":{"messageId":"msg_sample1","other":1.5,"message":{"id":"msg_other"}}}'

                def timeout(ctx, name, args, **kw):
                    if args[1] != "send":
                        return p.g.invoke(ctx, name, args, **kw)
                    p.g.sent.append(args)
                    error = subprocess.TimeoutExpired(["fixture"], 30, output=raw)
                    with patch.object(native_process, "program", return_value="fixture"), \
                            patch.object(subprocess, "run", side_effect=error):
                        return native_process.invoke(ctx, name, args, **kw)

                with patch.object(orca, "invoke", side_effect=timeout):
                    key, = p.g.check(900000)["unresolved"]
                    unknown, = p.g.events("unknown")
                    self.assertEqual(unknown["source"], sha256(raw))
                    self.assertEqual(unknown["reason"] == "conflicting-identifiers", case == "conflict")
                    self.assertFalse(p.g.events("rejected") or p.g.events("receipt"))
                    p.g.received[:] = [p.mail(1)]
                    with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=seats["owner"]["session"]):
                        if case == "conflict":
                            with self.assertRaises(Blocked):
                                p.goal().receive("msg_sample1")
                        elif case in ("complete", "bad-number"):
                            self.assertFalse(p.goal().receive("msg_sample1")["duplicate"])
                    self.assertEqual(p.g.check(900001)["unresolved"],
                                     [] if case in ("complete", "bad-number") else [key])
                    self.assertEqual(len(p.g.sent), 1)

    def test_partial_first_id_cannot_confirm_another_attempt(self):
        seats = self.delegate("receipt-test")

        def same(ctx, name, args, **kw):
            if args[1] != "send":
                return self.g.invoke(ctx, name, args, **kw)
            self.g.sent.append(args)
            result = dict(messageId="msg_sample1")
            if len(self.g.sent) == 1:
                result["mutation"] = None
            return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

        with patch.object(orca, "invoke", side_effect=same):
            self.g.check(900000)
            state = self.g.check(1800000)
            self.assertEqual(len(state["unresolved"]), 2)
            self.assertEqual([u["message"] for u in self.g.events("unknown")], ["msg_sample1"] * 2)
            self.assertEqual(self.g.events("unknown")[-1]["reason"], "reused-message")
            self.g.received[:] = [dict(self.mail(2), id="msg_sample1")]
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=seats["origin"]["session"]), self.assertRaises(Blocked):
                self.goal().receive("msg_sample1")
            first = dict(self.mail(1), created_at=iso(START + 900000))
            self.g.received[:] = [first]
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=seats["owner"]["session"]):
                self.assertFalse(self.goal().receive("msg_sample1")["duplicate"])
            self.assertEqual(len(self.g.check(1800001)["unresolved"]), 1)
            self.assertEqual(len(self.g.sent), 2)

    def test_ambiguous_full_send_never_retries_or_downgrades_to_refusal(self):
        full = dict(id="msg_one")
        for rc, ok, result, *lookups in (
                (0, True, dict(messageId="msg_other", message=full)),
                (0, True, dict(message=full, requestId="req_one", mutation=dict(requestId="req_two"))),
                (0, True, dict(message=full, mutation=dict(requestId=""))),
                (0, True, dict(message=full, mutation=dict(requestId=1))),
                (0, True, dict(message=full, mutation="req_one")),
                (0, True, dict(messageId="msg_one", message={})),
                (0, True, dict(messageId="msg_one", message="msg_one")),
                (0, True, dict(message=dict(id=""))),
                (0, True, dict(message=full, error="invalid")),
                (0, True, dict(message=full, mutation=dict(requestId="req_one", error=dict(code="busy"))), "req_one"),
                (0, True, dict(message=full, mutation=dict(error={}))),
                (0, True, dict(message=full, mutation=dict(ok=False))),
                (0, True, dict(message=full, mutation=dict(status="rejected"))),
                (0, True, dict(message=full, mutation=dict(replayed=1))),
                (0, True, dict(message=full, mutation=dict(requestId="req_one", request_id="req_two"))),
                (0, True, dict(message=full, mutation=dict(messageId="msg_else"))),
                (0, True, dict(message=dict(full, error="denied"))),
                (0, True, dict(messageId="msg_one", mutation=dict(accepted=False))),
                (0, True, dict(messageId="msg_one", rejected=0)),
                (0, True, dict(message=full, queued=1)),
                (0, True, dict(message=full, delivered="yes")),
                (0, True, dict(message=full, accepted=False)),
                (0, True, dict(message=full, status="queued", queued=False)),
                (0, True, dict(message=full, status="queued", mutation=dict(queued=False))),
                (0, True, dict(message=full, delivered=False, mutation=dict(delivered=True))),
                (0, True, {}),
                (1, False, dict(message=full, error="recipient_busy")),
                (1, False, dict(error="recipient_busy", mutation=dict(error="unknown"))),
                (1, False, dict(error="recipient_busy", mutation=dict(accepted=True))),
                (1, False, dict(error="recipient_busy", mutation=dict(status="accepted"))),
                (1, False, dict(error="recipient_busy", mutation=dict(messageId="msg_one"))),
                (1, True, dict(message=full))):
            with self.subTest(rc=rc, ok=ok, result=result):
                port = Ports()
                port.setUp()
                try:
                    port.delegate("receipt-test")
                    raw = wire(dict(ok=ok, result=result))
                    queries = []

                    def send(ctx, name, args, **kwargs):
                        if args[1] == "request-show":
                            self.assertEqual(args[4], "--request")
                            queries.append(args[5])
                            query = dict(requestId=args[5], state="completed")
                            return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=query)))
                        if args[1] != "send":
                            return port.g.invoke(ctx, name, args, **kwargs)
                        port.g.sent.append(args)
                        return SimpleNamespace(returncode=rc, stdout=raw)

                    with patch.object(orca, "invoke", side_effect=send):
                        state = port.g.check(900000)
                    self.assertEqual(len(state["unresolved"]), 1)
                    self.assertEqual(port.g.events("unknown")[0]["source"], sha256(raw))
                    self.assertFalse(state["rejected"])
                    self.assertFalse(port.g.events("receipt"))
                    with patch.object(orca, "invoke", side_effect=send):
                        reopened = port.g.check(900001)
                    self.assertEqual(state["unresolved"], reopened["unresolved"])
                    self.assertEqual(queries, lookups)
                    self.assertFalse(port.g.events("receipt") or port.g.events("received"))
                    self.assertFalse(reopened["issued"])
                    self.assertEqual(len(port.g.sent), 1)
                finally:
                    port.doCleanups()

    def test_send_status_across_direct_fields_does_not_hide_a_mixed_result(self):
        for location in ("top", "result", "mutation", "result.mutation"):
            data = dict(ok=True, result=dict(messageId="msg_one", mutation=dict(requestId="req_one")),
                        mutation={}, metadata=dict(status="rejected"))
            part = {"top": data, "result": data["result"], "mutation": data["mutation"],
                    "result.mutation": data["result"]["mutation"]}[location]
            part["message"] = dict(id="msg_one", payload=dict(status="rejected"))
            for obj in (part, part["message"]):
                for status in ("rejected", "failed", "recipient_busy", False, {}, ["queued"]):
                    with self.subTest(location=location, status=status), patch.dict(obj, status=status):
                        with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                            goal.native.send_bytes(wire(data), mapped=False)
                        self.assertEqual((caught.exception.details["request"], caught.exception.details["message"]),
                                         ("req_one", "msg_one"))
                with patch.dict(obj, status="queued"):
                    self.assertTrue(goal.native.send_bytes(wire(data), mapped=False)["queued"])
                    with patch.dict(data, queued=False), self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                        goal.native.send_bytes(wire(data), mapped=False)
                    with patch.dict(data["result"]["mutation"], delivered=False), patch.dict(obj, status="delivered"):
                        with self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                            goal.native.send_bytes(wire(data), mapped=False)
                self.assertFalse(goal.native.send_bytes(wire(data), mapped=False)["queued"])

    def test_unambiguous_refusal_needs_a_failed_exit_and_no_message(self):
        for data in (dict(status="Recipient-Busy"), dict(mutation=dict(error=dict(code="recipient_busy"))),
                     dict(mutation=dict(status="recipient_busy"))):
            raw = wire(dict(ok=False, result=data))
            with self.subTest(data=data), self.assertRaisesRegex(Blocked, "goal-notice-rejected") as caught:
                goal.native.send_result(SimpleNamespace(returncode=1, stdout=raw))
            self.assertEqual(caught.exception.details["reason_code"], "recipient_busy")
            with self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                goal.native.send_result(SimpleNamespace(returncode=0, stdout=raw))

    def test_clean_process_reopens_during_failed_read_and_late_completion(self):
        self.g.check(0, originals=[self.g.worker(1)])
        child = """
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from delivery import goal, orca
from delivery.flow import frame, wire
root = Path(sys.argv[2])
now = int(sys.argv[4])
goal.now_ms = lambda: now
task,show = frame((root / "work").read_bytes())["originals"]
def invoke(ctx, name, args, **kw):
    verb = args[1]
    if verb == "run-current":
        data = dict(run=dict(id="run_sample", consumer_generation=1))
    elif verb == "task-list":
        if sys.argv[5] == "offline":
            raise OSError("no observation")
        data = dict(runId="run_sample",tasks=[task])
    elif verb == "worker-show":
        data = show
    elif verb == "send":
        with (root / "effects").open("a") as out:
            out.write(str(now) + "\\n")
        data = dict(messageId="msg_" + str(now))
    else:
        assert verb == "inbox"
        data = dict(messages=[])
    return SimpleNamespace(returncode=0,stdout=wire(dict(ok=True,result=data)))
orca.invoke = invoke
result = goal.Goal(root,sys.argv[3]).check("resume")
sys.stdout.buffer.write(wire(dict(issued=result["issued"])))
"""
        self.g.exit(1, 150)
        sample.store(self.g.root / "work", wire(dict(originals=self.g.workers["ctx_1"])))
        for ms, expect in ((100, []), (200, []), (900100, []), (900150, ["owner"]),
                           (1800100, []), (1800150, ["origin"]), (1800150, [])):
            result = subprocess.run([sys.executable, "-IBS", "-c", child, str(sample.DEPLOY), str(self.g.root),
                                     self.g.anchor, str(START + ms), "offline" if ms == 100 else "online"],
                                    env=dict(HOME=str(self.g.root), ORCA_AGENT_SESSION_ID=actor(1)),
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(frame(result.stdout)["issued"], expect)
        self.assertEqual((self.g.root / "effects").read_text().splitlines(),
                         [str(START + 900150), str(START + 1800150)])
