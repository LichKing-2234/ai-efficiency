"""Cross-check announcements, original clocks and read envelopes using only synthetic native ports."""
import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_handover as handover
import test_delivery_goal_ports as ports
import test_delivery_goal_route as routes
import test_delivery_goal_segment as segment
from test_delivery_goal_closing import fixture
from test_delivery_goal_reads import change_read
from test_delivery_goal_signals import lost
from delivery import goal, goal_route as route, orca
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire

START = sample.START


@contextmanager
def routed(cls):
    with fixture(cls) as setup:
        if isinstance(setup, segment.Limited):
            setup.build()
            setup.accept()
            yield setup.r, setup.review
        else:
            setup.h.accept()
            yield setup, lambda *args: None


def unconfirmed(f, review, role="owner"):
    """Lose the local copy after a complete native return, before a receipt."""
    if role == "origin":
        review(900200, "owner")
        f.g.check(900200)
        with f.as_role("owner"):
            f.read("owner")
            f.watch().handle(f.rows["owner"]["id"])
    tick = 900200 if role == "owner" else 1800200
    review(tick, role)
    with patch.object(route, "retain", side_effect=OSError("copy unavailable")):
        key, = f.g.check(tick)["unresolved"]
    attempt = f.g.events("issue")[-1]
    f.assertEqual(f.g.events("return-seen")[-1]["key"], key)
    f.assertEqual(f.g.events("unknown")[-1]["request"], "req_" + role)
    return attempt, f.results[role], tick


class OriginalReturn(unittest.TestCase):
    def test_delegated_work_does_not_revive_a_terminal_task_on_a_later_live_display(self):
        for mode in ("original", "receipt-test"):
            with self.subTest(mode=mode), fixture(ports.Ports) as p:
                p.delegate(mode)
                g = p.g
                initial = g.worker(8)
                task, show = g.workers["ctx_8"]

                def project(claim, ms):
                    raw = goal.access.project(p.c, claim[1], task, show, START+ms, START+2500000)
                    return p.evidence(raw, kind="observed", by=p.c["coordinator"], at=START+ms, ref=claim[0])

                inputs = [initial, project(initial, 100)]
                if mode == "receipt-test":
                    with self.assertRaisesRegex(Blocked, "invalid-receipt-probe"):
                        g.check(100, originals=inputs)
                    self.assertFalse(g.events("facts") or g.sent)
                    continue
                self.assertTrue(g.check(100, originals=inputs)["covered"])
                task["status"] = "completed"
                # A linked Task without any cutoff cannot yield a positive projection.
                with self.assertRaisesRegex(Blocked, "goal-exit-clock-unavailable"):
                    project(initial, 101)
                show["dispatch"]["capabilityRevokedAt"] = sample.iso(START+102)
                self.assertEqual(g.check(103, originals=[project(initial, 103)])["gap_since"], START+102)
                row = frame(initial[1])
                claim = g.record("assigned", 105, **{k: row[k] for k in (
                    "stage", "next", "session", "taskId", "dispatchId", "spec", "until")})
                task["status"] = "dispatched"
                show["dispatch"]["capabilityRevokedAt"] = None
                g.check(106, originals=[claim, project(claim, 106)])
                state = g.check(901000)
                self.assertTrue(state["indeterminate"])
                self.assertFalse(state["active"] or state["can_return"] or g.sent)
                peer = g.worker(9, 901001)
                task, show = g.workers["ctx_9"]
                state = g.check(901002, originals=[peer, project(peer, 901002)])
                self.assertEqual(state["active"], [peer[0]])
                self.assertTrue(state["can_return"])

    def test_explicit_custody_cannot_change_a_direct_clock_or_rewrite_either_level(self):
        for cls in (routes.Routed, segment.Limited):
            for stage in ("sent", "received", "handled", "closed", "both", "origin"):
                with self.subTest(mode=cls, stage=stage), routed(cls) as (f, review):
                    g = f.g
                    review(900200, "owner")
                    self.assertEqual(g.check(900200)["issued"], ["owner"])
                    if stage != "sent":
                        with f.as_role("owner"):
                            f.read("owner")
                            if stage != "received":
                                f.watch().handle(f.rows["owner"]["id"])
                    if stage in ("both", "origin"):
                        review(1800200, "origin")
                        self.assertEqual(g.check(1800200)["issued"], ["origin"])
                    if stage == "closed":
                        close = g.record("cancelled", 900201, target=f.c["target"])
                        self.assertTrue(g.check(900201, originals=(close,))["closed"])
                    events = {name: g.events(name) for name in ("issue", "receipt", "received", "handled")}
                    pos = int(stage == "origin")
                    attempt, receipt = events["issue"][pos], events["receipt"][pos]
                    key, role = attempt["key"], attempt["level"]
                    at, raw = receipt["observed"], f.results[role]
                    self.assertEqual(receipt["via"], "send")
                    cursor = f.watch().segment_status()["cursor"] if cls is segment.Limited else None
                    g.now += 1
                    path = f.record(attempt, raw, at=at+1)
                    for _ in range(2):
                        with self.assertRaisesRegex(Blocked, "conflicting-goal-receipt"):
                            f.watch().recover(key)
                    dispute, = g.events("unknown")
                    self.assertEqual((dispute["key"], dispute["source"], dispute["observed"], dispute["custody"]),
                                     (key, sha256(raw), at+1, sha256(path.read_bytes())))
                    self.assertEqual(dispute["reason"], "conflicting-delivery")
                    if cursor:
                        self.assertNotEqual(cursor, f.watch().segment_status()["cursor"])
                    f.record(attempt, raw, at=at)
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    with f.as_role(role):
                        if stage in ("handled", "closed", "both"):
                            self.assertTrue(f.read(role)["duplicate"])
                            self.assertTrue(f.watch().handle(receipt["message"])["duplicate"])
                        else:
                            with self.assertRaises(Blocked):
                                f.read(role)
                            with self.assertRaises(Blocked):
                                f.watch().handle(receipt["message"])
                    if stage != "closed":
                        review(1800202, "origin" if len(g.sent) == 1 else None)
                    state = g.check(1800202)
                    self.assertEqual((state["unresolved"], state["notices"][key]["status"]), ([key], "unknown"))
                    self.assertFalse(state["issued"])
                    for other in events["receipt"]:
                        if other["key"] != key:
                            self.assertNotEqual(state["notices"][other["key"]]["status"], "unknown")
                    self.assertEqual(g.events("unknown"), [dispute])
                    self.assertEqual(len(g.sent), len(events["issue"]))
                    self.assertNotIn("request-show", f.calls)
                    self.assertEqual({name: g.events(name) for name in events}, events)

    def test_direct_success_has_no_required_attachment_and_does_not_search_for_one(self):
        for cls in (routes.Routed, segment.Limited):
            with self.subTest(mode=cls), routed(cls) as (f, review):
                g = f.g
                review(900200, "owner")
                g.check(900200)
                attempt, = g.events("issue")
                key, raw, at = attempt["key"], f.results["owner"], g.now
                g.now += 2
                self.assertTrue(f.watch().recover(key)["duplicate"])
                for changes in (dict(anchor=sample.sha("else")), dict(attempt=sample.sha("else")),
                                dict(proof=sample.sha("absent")), dict(returncode=1), dict(at=g.now+1)):
                    f.record(attempt, raw, **dict({"at": at+1}, **changes))
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                f.record(attempt, b" " + raw, at=at+1)
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                f.record(attempt, raw, at=at)
                self.assertTrue(f.watch().recover(key)["duplicate"])
                # No implicit search by the recipient, ordinary check or next send.
                f.record(attempt, raw, at=at+1)
                with patch.object(route, "external", wraps=route.external) as read:
                    with f.as_role("owner"):
                        f.read("owner")
                        f.watch().handle(f.rows["owner"]["id"])
                    review(1800200, "origin")
                    state = g.check(1800200)
                    self.assertEqual((state["unresolved"], state["issued"]), ([], ["origin"]))
                    self.assertFalse(any(call.args[1].startswith("goal-return-") for call in read.call_args_list))
                self.assertFalse(g.events("unknown"))
                self.assertEqual(len(g.sent), 2)

    def test_legacy_direct_receipt_pins_bytes_and_clock_and_still_needs_current_authority(self):
        with routed(routes.Routed) as (f, review):
            g = f.g
            f.after = lambda: setattr(g, "now", g.now + 2)
            with patch.object(goal, "pin_return", return_value=True):
                g.check(900200)
            self.assertFalse(g.events("return-seen"))
            attempt, = g.events("issue")
            receipt, = g.events("receipt")
            key = attempt["key"]
            f.record(attempt, f.results["owner"], at=receipt["observed"]-1)
            f.publish(900203, START+900204)
            g.now = START+900204
            with patch.object(route, "external", wraps=route.external) as read:
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                self.assertFalse(any(call.args[1].startswith("goal-return-") for call in read.call_args_list))
            self.assertFalse(g.events("unknown"))
            g.now += 1
            f.publish(900205, f.until)
            with self.assertRaisesRegex(Blocked, "conflicting-goal-receipt"):
                f.watch().recover(key)
            self.assertEqual(g.events("unknown")[-1]["observed"], receipt["observed"]-1)
            self.assertEqual(g.check(1800200)["unresolved"], [key])
            self.assertEqual(len(g.sent), 1)

    def test_same_stdout_different_original_millisecond_survives_reopen_on_both_levels(self):
        for cls in (routes.Routed, segment.Limited):
            for role in ("owner", "origin"):
                with self.subTest(mode=cls, role=role), routed(cls) as (f, review):
                    attempt, raw, tick = unconfirmed(f, review, role)
                    g, key = f.g, attempt["key"]
                    at = g.now
                    # A first, independent query is allowed. A later conflict cannot erase that read.
                    g.check(tick + 1)
                    self.assertEqual((f.calls.count("request-show"), len(g.events("request-status"))), (1, 1))
                    before = f.watch().segment_status()["cursor"] if cls is segment.Limited else None
                    path = f.record(attempt, raw, at=at + 1)
                    for _ in range(2):
                        with self.assertRaisesRegex(Blocked, "conflicting-goal-receipt"):
                            f.watch().recover(key)
                    self.assertEqual(len(g.events("unknown")), 2)
                    prior, changed = g.events("unknown")
                    self.assertEqual((prior["observed"], changed["observed"], changed["custody"], changed["reason"]),
                                     (at, at+1, sha256(path.read_bytes()), "conflicting-delivery"))
                    if before:
                        self.assertNotEqual(before, f.watch().segment_status()["cursor"])
                    f.record(attempt, raw, at=at)
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    for elapsed in (tick + 2, 1800203):
                        review(elapsed, "origin" if elapsed == 1800203 and role == "owner" else None)
                        state = g.check(elapsed)
                        self.assertEqual((state["unresolved"], state["issued"], state["wake"]),
                                         ([key], [], "read-original"))
                    with f.as_role(role):
                        with self.assertRaises(Blocked):
                            f.read(role)
                        with self.assertRaises(Blocked):
                            f.watch().handle(f.rows[role]["id"])
                    self.assertEqual((f.calls.count("request-show"), len(g.events("request-status"))), (1, 1))
                    self.assertEqual(len(g.sent), 1 if role == "owner" else 2)
                    self.assertFalse([r for r in g.events("receipt") if r["key"] == key])

    def test_unknown_command_without_a_success_pin_still_owns_its_observation_clock(self):
        with routed(routes.Routed) as (f, review):
            def incomplete(role, data):
                data["status"] = None
                return routes.response(data)

            f.reply = incomplete
            key, = f.g.check(900200)["unresolved"]
            self.assertFalse(f.g.events("return-seen"))
            issue, = f.g.events("issue")
            # Exact command bytes, even though they could not prove success.
            packet = frame(f.results["owner"])
            packet["result"]["status"] = None
            f.g.now += 1
            f.record(issue, wire(packet), at=f.g.now)
            with self.assertRaises(Blocked):
                f.watch().recover(key)
            self.assertEqual(f.g.check(1800200)["unresolved"], [key])
            self.assertNotIn("request-show", f.calls)
            self.assertEqual(len(f.g.sent), 1)

    def test_unattributed_and_missing_comparisons_do_not_taint_the_first_result(self):
        with routed(routes.Routed) as (f, review):
            attempt, raw, tick = unconfirmed(f, review)
            key = attempt["key"]
            f.g.now += 1
            for fields in (dict(anchor=sample.sha("else")), dict(attempt=sample.sha("else")),
                           dict(proof=sample.sha("unavailable")), dict(returncode=1), dict(at=f.g.now+1)):
                f.record(attempt, raw, **dict({"at": f.g.now}, **fields))
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
            f.record(attempt, b" " + raw, at=f.g.now)
            with self.assertRaises(Blocked):
                f.watch().recover(key)
            self.assertEqual(len(f.g.events("unknown")), 1)
            for elapsed in (tick + 2, tick + 3):
                self.assertEqual(f.g.check(elapsed)["unresolved"], [key])
            self.assertEqual((f.calls.count("request-show"), len(f.g.events("request-status"))), (2, 1))
            f.record(attempt, raw)
            self.assertFalse(f.watch().recover(key)["duplicate"])
            self.assertTrue(f.watch().recover(key)["duplicate"])
            self.assertEqual(f.g.check(1800200)["issued"], ["origin"])

    def test_changed_clock_after_recovery_cannot_be_hidden_by_the_original_receipt(self):
        for stage in ("receipt", "received", "handled"):
            with self.subTest(stage=stage), routed(routes.Routed) as (f, review):
                attempt, raw, tick = unconfirmed(f, review)
                g, key = f.g, attempt["key"]
                f.record(attempt, raw)
                original = f.watch().recover(key)
                mid = original["message"]
                with f.as_role("owner"):
                    if stage != "receipt":
                        f.read("owner")
                    if stage == "handled":
                        f.watch().handle(mid)
                g.now += 1
                f.record(attempt, raw, at=g.now)
                self.assertEqual(g.check(tick+1)["unresolved"], [key])
                f.record(attempt, raw)
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                with f.as_role("owner"):
                    if stage == "handled":
                        self.assertTrue(f.watch().handle(mid)["duplicate"])
                        self.assertTrue(f.read("owner")["duplicate"])
                    else:
                        with self.assertRaises(Blocked):
                            f.read("owner")
                        with self.assertRaises(Blocked):
                            f.watch().handle(mid)
                state = g.check(1800200)
                self.assertEqual((state["unresolved"], state["issued"], len(g.sent)), ([key], [], 1))
                self.assertEqual(state["notices"][key]["status"], "unknown")
                self.assertEqual(len(g.events("receipt")), 1)
                self.assertEqual(len(g.events("handled")), int(stage == "handled"))
                close = g.record("cancelled", 1800201, target=f.c["target"])
                self.assertEqual(g.check(1800201, originals=(close,))["unresolved"], [key])
                self.assertNotIn("request-show", f.calls)

    def test_an_earlier_clock_also_conflicts_on_a_legacy_receipt_without_a_return_pin(self):
        with fixture(routes.Routed) as f:
            key, attempt = lost(f, prefix=lambda raw: raw)
            f.g.now += 2
            saved = f.results["owner"]
            f.record(attempt, saved, at=f.g.now)
            # Simulate the old successful sequence, which predated return-seen.
            with patch.object(goal, "pin_return", return_value=True):
                f.watch().recover(key)
            self.assertFalse(f.g.events("return-seen"))
            f.record(attempt, saved, at=f.g.now-1)
            with self.assertRaises(Blocked):
                f.watch().recover(key)
            self.assertEqual(f.g.events("unknown")[-1]["reason"], "conflicting-delivery")
            f.record(attempt, saved, at=f.g.now)
            self.assertEqual(f.g.check(1800200)["unresolved"], [key])
            self.assertEqual(len(f.g.sent), 1)
            self.assertNotIn("request-show", f.calls)


class RouteRevocation(unittest.TestCase):
    def declare(self, f, path, raw=b"independent withdrawal", **changes):
        statement = dict(anchor=f.g.anchor, revoked_at=f.g.now, proof=sha256(raw))
        statement.update(changes)
        sample.store(path, wire(statement), replace=True)
        return statement

    def test_before_first_batch_and_on_reopen_only_the_original_can_confirm(self):
        for cls in (routes.Routed, segment.Limited):
            with self.subTest(mode=cls), fixture(cls) as setup:
                if cls is segment.Limited:
                    setup.build()
                    f, path, accept = setup.r, setup.lease, setup.accept
                else:
                    f, path, accept = setup, setup.control, setup.h.accept
                g, old = f.g, path.read_bytes()
                g.now = START + 1000
                claim = self.declare(f, path)
                for _ in range(2):
                    with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                        accept()
                sample.store(path, old, replace=True)
                proof = g.root / "proofs" / claim["proof"][7:]
                sample.store(proof, b"different original")
                with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                    accept()
                self.assertEqual(g.events("route-revocation-pending"), [claim])
                self.assertFalse(g.events("route-revoked") or g.events("handover"))
                sample.store(proof, b"independent withdrawal", replace=True)
                with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                    accept()
                # Neither losing the proof afterwards nor a lease can roll back a confirmed withdrawal.
                proof.unlink()
                with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                    accept()
                self.assertEqual(g.events("route-revoked"), [claim])
                self.assertFalse(g.events("handover") or g.sent)

    def test_pending_withdrawal_blocks_recovery_and_queries_even_on_a_fresh_lease(self):
        for cls in (routes.Routed, segment.Limited):
            with self.subTest(mode=cls), fixture(cls) as setup:
                limited = setup if cls is segment.Limited else None
                f = setup.r if limited else setup
                key, attempt = lost(f, prefix=lambda raw: raw, limited=limited)
                g = f.g
                f.record(attempt, f.results["owner"])
                path = setup.lease if limited else f.control
                claim = self.declare(f, path)
                with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                    f.watch().recover(key)
                if limited:
                    limited.review(1800200, "origin")
                else:
                    f.publish(1800200, f.until)
                state = g.check(1800200)
                self.assertEqual((state["issued"], state["unresolved"], len(g.sent)), ([], [key], 1))
                self.assertFalse(g.events("route-revoked") or g.events("receipt"))
                self.assertNotIn("request-show", f.calls)
                self.assertEqual(g.events("route-revocation-pending"), [claim])
                # Another independently complete declaration can terminate the route.
                raw = b"later verified withdrawal"
                f.h.proof(raw)
                later = self.declare(f, path, raw)
                with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                    f.watch().recover(key)
                self.assertEqual(g.events("route-revoked"), [later])

    def test_wrong_anchor_and_impossible_time_cannot_claim_the_route(self):
        with routed(routes.Routed) as (f, review):
            g = f.g
            g.now = START + 900200
            for change in (dict(anchor=sample.sha("else")), dict(revoked_at=START),
                           dict(revoked_at=g.now+1), dict(revoked_at=True), dict(proof="not a digest")):
                self.declare(f, f.control, **change)
                with self.assertRaises(Blocked):
                    g.check(900200)
            self.assertFalse(g.events("route-revocation-pending") or g.events("route-revoked") or g.sent)
            sample.store(f.control, f.lease, replace=True)
            self.assertEqual(g.check(900201)["issued"], ["owner"])

    def test_pending_survives_interruption_and_prevents_processing_or_new_receipt(self):
        with fixture(routes.Routed) as f:
            f.launch()
            with f.as_role("owner"):
                row = f.read("owner")
            original = b"independent withdrawal"
            f.h.proof(original)
            claim = self.declare(f, f.control, original)
            append = goal.append

            def interrupt(log, action, data, **kw):
                append(log, action, data, **kw)
                if action == "route-revocation-pending":
                    raise InterruptedError

            with f.as_role("owner"), patch.object(goal, "append", side_effect=interrupt):
                with self.assertRaises(InterruptedError):
                    f.watch().handle(row["message"])
            self.assertFalse(f.g.events("route-revoked"))
            sample.store(f.control, f.lease, replace=True)
            with f.as_role("origin"), self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                f.read("origin")
            self.assertEqual(f.g.events("route-revoked"), [claim])
            self.assertEqual(len(f.g.events("received")), 1)
            self.assertFalse(f.g.events("handled"))

    def test_an_older_standalone_mark_never_reopens_or_invents_the_missing_proof(self):
        with routed(routes.Routed) as (f, review):
            # Reproduce a pre-upgrade mark on a new synthetic ledger.
            claim = dict(anchor=f.g.anchor, revoked_at=f.g.now, proof=sha256(b"original"))
            with f.watch().journal() as log:
                goal.append(log, "route-revoked", claim)
            with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                f.g.check(900200)
            f.h.proof(b"original")
            with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                f.g.check(900201)
            (f.g.root / "proofs" / claim["proof"][7:]).unlink()
            with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                f.g.check(900202)
            self.assertEqual(f.g.events("route-revoked"), [claim])
            self.assertEqual(f.g.events("route-revocation-verified"), [claim])
            self.assertFalse(f.g.sent)

    def test_unreadable_original_cannot_be_cured_by_switching_lease_copies(self):
        with routed(routes.Routed) as (f, review):
            f.g.now = START + 900200
            raw = b"independent withdrawal"
            f.h.proof(raw)
            claim = self.declare(f, f.control, raw)
            read = goal.verify_proof

            def unavailable(ctx, row):
                if row == claim:
                    raise OSError("temporarily unavailable")
                return read(ctx, row)

            with patch.object(goal, "verify_proof", side_effect=unavailable):
                with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                    f.g.check(900200)
                original = f.lease
                f.publish(100, f.until-1)
                for copy in (f.lease, original):
                    sample.store(f.control, copy, replace=True)
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-route"):
                        f.g.check(900201)
                f.publish(900202, f.until)
                with self.assertRaisesRegex(Blocked, "unconfirmed-goal-revocation"):
                    f.g.check(900202)
            self.assertEqual(len(f.g.events("route-conflict")), 1)
            self.assertFalse(f.g.events("route-revoked") or f.g.events("issue"))
            with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                f.g.check(900203)
            self.assertEqual(f.g.events("route-revoked"), [claim])
            self.assertFalse(f.g.sent)


class ReadSignals(unittest.TestCase):
    def test_proved_early_return_uses_the_listener_clock_before_relocking(self):
        with fixture(handover.Handover) as h:
            h.seal(h.wait())
            h.accept()

            def peek(ctx, name, args, **kw):
                if args[1] != "check":
                    return h.g.invoke(ctx, name, args, **kw)
                if "--wait" in args:
                    h.g.now += 1
                return routes.response(dict(messages=[]))

            tick = goal.Goal.tick

            def relock(self, event, originals, checked, error):
                if error:
                    h.g.now += 100
                return tick(self, event, originals, checked, error)

            with patch.object(orca, "invoke", side_effect=peek), patch.object(goal.Goal, "tick", relock):
                state = h.g.check(1001, wait_ms=500)
            self.assertEqual((state["wake"], state["gap_since"]), ("listener-unavailable", START + 1002))
            self.assertFalse(state["indeterminate"] or state["covered"])
            self.assertEqual(h.g.check(1103)["gap_since"], START + 1002)

    def test_an_inconclusive_wait_neither_ends_a_claim_nor_hides_independent_work(self):
        for independent in (False, True):
            with self.subTest(independent=independent), fixture() as g:
                if independent:
                    g.config["stages"]["audit"] = dict(needs=[], next="verify")
                    g.anchor = sample.store(g.root / "mandate.json", wire(g.config), replace=True)
                block = g.record("blocked", stage="check", reason="dependency",
                                 resolver=sample.actor(11), condition="obtain-source")
                wait = g.worker(1, blocker=block[0])
                work = [g.worker(2, stage="audit")] if independent else []
                with patch.object(g, "listen", side_effect=Blocked("unavailable")):
                    state = g.check(0, originals=[wait, block, *work], wait_ms=500)
                self.assertEqual((state["wake"], state["gap_since"]), ("listener-unavailable", None))
                self.assertEqual((state["active"], state["waiting"]), ([r[0] for r in work], {}))
                self.assertEqual((state["indeterminate"], state["covered"]), (not independent, independent))
                self.assertEqual(state["issued"], ["blocked"] if independent else [])
                self.assertEqual(g.check(10)["waiting"], {block[0]: wait[0]})
                self.assertFalse(g.check(900000)["issued"])
                self.assertEqual(len(g.sent), int(independent))

    def test_only_the_command_copies_must_agree(self):
        message = dict(status="failed", queued=True, delivered=False, payload=dict(rejected=True))
        for first, other in ((dict(queued=True), dict(queued=False)),
                             (dict(delivered=False), dict(delivered=True)),
                             (dict(delivered=True), dict(queued=True)),
                             (dict(queued=False), dict(status="queued")),
                             (dict(status="delivered"), dict(delivered=False)),
                             (dict(queued=True), dict(delivered_at=sample.iso(START))),
                             (dict(delivered=True), dict(deliveredAt=None)),
                             (dict(queued=1), dict(queued=True)), (dict(delivered=None), {})):
            for a, b in ((0, 3), (2, 1), (3, 2), (1, 0)):
                with self.subTest(first=first, other=other, paths=(a, b)):
                    reply = dict(ok=True, mutation={}, result=dict(messages=[message], mutation={}))
                    parts = orca.command_parts(reply)
                    parts[a].update(first)
                    parts[b].update(other)
                    with self.assertRaises(Blocked):
                        list(orca.raw_messages(wire(reply)))
        valid = dict(ok=True, delivered=True, mutation=dict(queued=False), metadata=dict(queued=True),
                     result=dict(messages=[message], mutation=dict(delivered=True, status="delivered")))
        self.assertEqual([item for item, _ in orca.raw_messages(wire(valid))], [message])

    def test_holder_probe_and_wait_distinguish_read_failure_from_an_actual_end(self):
        for waiting in (False, True):
            with self.subTest(waiting=waiting), fixture(handover.Handover) as h:
                block, wait = h.wait()
                h.seal([block, wait])
                h.accept()
                peeks = []

                def peek(ctx, name, args, **kw):
                    if args[1] != "check":
                        return h.g.invoke(ctx, name, args, **kw)
                    peeks.append("--wait" in args)
                    reply = dict(ok=True, result=dict(messages=[]))
                    if flag and waiting == peeks[-1]:
                        reply[flag] = True
                        reply["result"]["mutation"] = {flag: False}
                    return SimpleNamespace(returncode=0, stdout=wire(reply))

                for n, flag in enumerate(("queued", "delivered", "accepted")):
                    peeks.clear()
                    with patch.object(orca, "invoke", side_effect=peek):
                        bad = h.g.check(1001 + 2*n, "before-return", wait_ms=500 if waiting else 0)
                    self.assertEqual(peeks, [False, True] if waiting else [False])
                    self.assertEqual(bad["wake"], "listener-unavailable" if waiting else "read-original")
                    self.assertTrue(bad["indeterminate"])
                    self.assertFalse(bad["covered"] or bad["can_return"] or bad["waiting"] or bad["gap_since"])
                    self.assertEqual(h.g.events("observation")[-1]["state"], "unknown")
                    flag = None
                    with patch.object(orca, "invoke", side_effect=peek):
                        restored = h.g.check(1002 + 2*n)
                    self.assertEqual((restored["can_return"], restored["waiting"]), (True, {block[0]: wait[0]}))
                self.assertEqual(h.g.check(2000)["gap_since"], START + 2000)
                self.assertFalse(h.g.sent)

    def test_mixed_request_show_is_an_actual_read_without_a_status_or_cursor_change(self):
        with fixture(segment.Limited) as run:
            key, _ = lost(run.r, prefix=lambda raw: raw, limited=run)
            run.review(900201)
            cursor = run.watch().segment_status()["cursor"]

            def mixed(body, n):
                body["result"] = dict(requestId="req_owner", state="completed", queued=False)
                body["mutation"] = dict(queued=n == 1)

            with change_read("request-show", mixed) as calls:
                for n in (1, 2, 3):
                    state = run.g.check(900200+n)
                    self.assertEqual(calls, [["--request", "req_owner"]] * n)
                    self.assertEqual(len(run.g.events("request-status")), int(n > 1))
                    self.assertEqual(state["segment"]["cursor"] == cursor, n == 1)
                    self.assertEqual(state["unresolved"], [key])
            self.assertEqual(len(run.g.sent), 1)

    def test_inconsistent_command_flags_block_identity_and_the_mail_read_separately(self):
        def mixed(body, n):
            body["delivered"] = True
            body["result"]["mutation"] = dict(delivered=False)

        with fixture(routes.Routed) as f:
            f.launch()
            for n, role in enumerate(("owner", "origin")):
                with f.as_role(role):
                    for verb in ("run-current", "check"):
                        reads = f.calls.count("check")
                        with change_read(verb, mixed), self.assertRaises(Blocked):
                            f.read(role)
                        self.assertEqual(f.calls.count("check") - reads, int(verb == "check"))
                        self.assertEqual(len(f.g.events("received")), n)
                    original = f.read(role)
                    with change_read("run-current", mixed), self.assertRaises(Blocked):
                        f.watch().handle(original["message"])
                    self.assertFalse(f.watch().handle(original["message"])["duplicate"])


@contextmanager
def ordinary_inbox(**echoes):
    """One unconfirmed ordinary attempt, followed only by the coordinator's own reads."""
    with fixture() as g:
        def lost_reply(ctx, name, args, **kw):
            if args[1] != "send":
                return g.invoke(ctx, name, args, **kw)
            g.sent.append(args)
            reply = dict(ok=False, result=dict(message=dict(id="msg_found", **echoes)))
            return SimpleNamespace(returncode=1, stdout=wire(reply))

        with patch.object(orca, "invoke", side_effect=lost_reply):
            key, = g.check(900000)["unresolved"]
        args, = g.sent
        row = dict(id="msg_found", type="question", from_handle=sample.actor(1), to_handle=sample.actor(2),
                   subject=args[args.index("--subject")+1], body=args[args.index("--body")+1], run_id="run_sample")
        g.received.append(row)
        yield g, key, row


class InboxClocks(unittest.TestCase):
    def test_ordinary_inbox_checks_caller_and_envelope_at_the_actual_read(self):
        with ordinary_inbox() as (g, key, row):
            row["created_at"] = sample.iso(g.now)
            ingest = goal.Goal.ingest

            def drift(self, *args, **kw):
                result = ingest(self, *args, **kw)
                os.environ["ORCA_AGENT_SESSION_ID"] = sample.actor(91)
                return result

            def response(body, n):
                if n == 1:
                    os.environ["ORCA_AGENT_SESSION_ID"] = sample.actor(91)
                if n == 2:
                    body.update(queued=True, mutation=dict(queued=False))

            with change_read("inbox", response) as calls:
                with patch.dict(os.environ), patch.object(goal.Goal, "ingest", drift):
                    self.assertEqual(g.check(900001)["unresolved"], [key])
                    self.assertFalse(calls)
                for n in (1, 2, 3):
                    with patch.dict(os.environ):
                        state = g.check(900001+n)
                        self.assertEqual((len(calls), len(g.events("receipt"))), (n, int(n == 3)))
                        self.assertEqual(state["unresolved"], [] if n == 3 else [key])

    def test_only_the_original_creation_clock_can_match_issue_to_observation(self):
        with ordinary_inbox() as (g, key, row):
            start = g.now
            earlier = sample.iso(start-1)[:-1] + "999999Z"
            for change in ({}, dict(createdAt=sample.iso(start)), dict(delivered_at=sample.iso(start)),
                           dict(created_at=None), dict(created_at=1), dict(created_at="bad"),
                           dict(created_at=routes.second(start-1000)), dict(created_at=earlier),
                           dict(created_at=sample.iso(start+2)), dict(created_at=routes.second(start+1000)),
                           dict(created_at=sample.iso(start), delivered_at=earlier),
                           dict(created_at=sample.iso(start+1), deliveredAt=sample.iso(start))):
                with self.subTest(change=change), patch.dict(row, change):
                    state = g.check(900001)
                    self.assertEqual((state["unresolved"], state["notices"][key]["status"]), ([key], "unknown"))
                    self.assertFalse(g.events("receipt"))
            row.update(created_at=routes.second(start))
            self.assertFalse(g.check(900001)["unresolved"])
            receipt, = g.events("receipt")
            self.assertEqual((receipt["clock"], receipt["via"]), (row["created_at"], "inbox"))
            g.received.clear()
            self.assertEqual(g.check(900002)["notices"][key]["status"], "inbox")
            self.assertEqual(len(g.sent), 1)

    def test_read_completion_and_the_first_sender_observation_are_different_limits(self):
        with ordinary_inbox() as (g, key, row):
            def complete(body, n):
                g.now += 90_000

            row["created_at"] = sample.iso(g.now + 90_001)
            with change_read("inbox", complete) as calls:
                self.assertEqual(g.check(900001)["notices"][key]["status"], "inbox")
                self.assertEqual(calls, [["--run", "run_sample", "--limit", "100"]])
            self.assertEqual(g.events("receipt")[0]["clock"], row["created_at"])
        for offset in (0, 1):
            stamp = sample.iso(START + 900000 + offset)
            with self.subTest(offset=offset), ordinary_inbox(created_at=stamp) as (g, key, row):
                row["created_at"] = stamp
                self.assertEqual(g.check(910000)["unresolved"], [key] if offset else [])
                self.assertEqual(g.check(1800000)["issued"], ["origin"])
                self.assertEqual(len(g.sent), 2)

    def test_older_fingerprint_only_receipt_needs_that_row_within_its_original_interval(self):
        for offset in (None, -1000, 1, 2):
            with self.subTest(offset=offset), ordinary_inbox() as (g, key, row):
                if offset is not None:
                    row["created_at"] = sample.iso(g.now+offset)
                g.now += 1
                old = dict(key=key, message=row["id"], via="inbox", source=fingerprint(row))
                with goal.Goal(g.root, g.anchor).journal() as log:
                    goal.append(log, "receipt", old)
                g.received.clear()
                self.assertEqual(g.check(900002)["unresolved"], [key])
                g.received.append(dict(row, read=True))
                self.assertEqual(g.check(900003)["unresolved"], [key])
                g.received[:] = [row]
                expected = [] if offset == 1 else [key]
                self.assertEqual(g.check(910000)["unresolved"], expected)
                cancelled = g.record("cancelled", 920000, target=g.config["target"])
                closed = g.check(920001, originals=[cancelled])
                self.assertEqual((closed["closed"], closed["unresolved"]), ("cancelled", expected))
                self.assertEqual(g.events("receipt"), [old])
                self.assertEqual(len(g.sent), 1)

    def test_both_unmapped_recipients_compare_sub_milliseconds_and_read_completion(self):
        for cls in (ports.Ports, handover.Handover):
            with self.subTest(cls=cls), fixture(cls) as setup:
                if cls is handover.Handover:
                    setup.seal(*setup.ended())
                    setup.accept()
                    p = setup.p
                    owner = p.c["owner"]
                else:
                    p = setup
                    owner = p.delegate("receipt-test")["owner"]["session"]
                g = p.g
                self.assertEqual(g.check(900200)["issued"], ["owner"])
                row = p.mail(1)
                row["created_at"] = sample.iso(g.now-1)[:-1] + "999999Z"
                g.received[:] = [row]
                with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=owner):
                    with self.assertRaises(Blocked):
                        p.goal().receive(row["id"])
                    self.assertFalse(g.events("received"))
                    row["created_at"] = sample.iso(g.now+1)

                    def later(body, n):
                        g.now += 1

                    with change_read("check", later):
                        self.assertFalse(p.goal().receive(row["id"])["duplicate"])
                    self.assertFalse(p.goal().handle(row["id"])["duplicate"])
                    self.assertTrue(p.goal().handle(row["id"])["duplicate"])

    def test_unhandled_old_recipient_record_cannot_round_up_a_pre_issue_creation(self):
        with fixture(ports.Ports) as p:
            owner = p.delegate("receipt-test")["owner"]
            g = p.g
            with patch.object(goal.native, "notify", side_effect=Blocked("goal-notice-unknown")):
                key, = g.check(900000)["unresolved"]
            old = dict(key=key, level="owner", message="msg_found", goal=p.c["goal"], at=g.now,
                       clock=sample.iso(g.now-1)[:-1] + "999999Z", source=sample.sha("older matching row"),
                       recipient=owner["dispatchId"])
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=owner["session"]):
                with p.goal().journal("owner") as log:
                    goal.append(log, "received", old)
                with self.assertRaisesRegex(Blocked, "wrong-goal-message-time"):
                    p.goal().receive(old["message"])
                with self.assertRaisesRegex(Blocked, "wrong-goal-message-time"):
                    p.goal().handle(old["message"])
            state = g.check(1800000)
            self.assertEqual((state["unresolved"], state["issued"]), ([key], ["origin"]))
            self.assertEqual(g.events("received"), [old])
            self.assertFalse(g.events("handled"))
