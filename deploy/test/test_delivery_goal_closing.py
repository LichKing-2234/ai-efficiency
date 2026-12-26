"""Event-time closure on anonymous ledgers, with no live dispatch or process."""
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_ports as ports
import test_delivery_goal_segment as segment
import test_delivery_goal_segment_recheck as recheck
from delivery import goal, goal_access as access, goal_direct as direct
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START, actor = sample.START, sample.actor
CLOSE = 2_000_000


@contextmanager
def fixture(cls=sample.Continuity):
    f = cls()
    f.setUp()
    try:
        yield f
    finally:
        f.doCleanups()


def question(g, at=0):
    block = g.record("blocked", at, stage="check", reason="user-decision",
                     resolver=g.config["origin"], condition="scope-choice")
    decision = g.record("decision", at, blocker=block[0], stage="check", basis="scope",
                        choices=["narrow", "cancel"], until=START + 4_000_000)
    return block, decision


def accepted(g):
    return {key for batch in g.events("facts") for key in batch}


class Closing(unittest.TestCase):
    def audit(self, g, terminal, gap=None):
        result = g.check(CLOSE + 10, "before-return")
        self.assertEqual((result["closed"], result["original"], result["at"]),
                         (frame(terminal[1])["kind"], terminal[0], START + CLOSE))
        expected = [] if gap is None else [
            dict(level=name, gap_since=START + gap, due_at=START + gap + offset, ended_at=START + CLOSE)
            for name, offset in goal.native.LEVELS if gap + offset < CLOSE]
        self.assertEqual(result["missed"], expected)
        self.assertFalse(g.sent or result["issued"])
        self.assertEqual(g.check(CLOSE + 11, originals=[terminal]), result)

    def test_close_uses_the_same_cut_for_both_orders_split_and_duplicate(self):
        for kind, reason, registered in (("cancelled", "answered", True), ("entity-accepted", "resolved", False),
                                         ("cancelled", "resolved", True), ("entity-accepted", "answered", False)):
            for at in (CLOSE + 1, CLOSE, 100):
                for order in ("first", "last", "split"):
                    with self.subTest(kind=kind, reason=reason, at=at, order=order), fixture() as g:
                        block, decision = question(g)
                        before = [block, decision]
                        if registered:
                            g.check(1, originals=before)
                            before = []
                        stop = g.record(kind, CLOSE, target=g.config["target"])
                        ref, by = (decision[0], actor(2)) if reason == "answered" else (block[0], actor(3))
                        end = g.record("released", at, ref=ref, by=by, reason=reason)
                        if order == "split":
                            g.check(CLOSE, originals=[stop, *before])
                            batch = [end]
                        else:
                            batch = [stop, end, *before]
                            if order == "last":
                                batch.reverse()
                        for i, group in enumerate((batch, [end, stop, end])):
                            if at > CLOSE:
                                with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                                    g.check(CLOSE + 2 + i, originals=group)
                            else:
                                g.check(CLOSE + 2 + i, originals=group)
                        expected = {block[0], decision[0], stop[0]}
                        self.assertEqual(accepted(g), expected | ({end[0]} if at <= CLOSE else set()))
                        self.audit(g, stop, at if at <= CLOSE else None)

    def test_mixed_supplements_keep_the_valid_history_and_never_open_new_work(self):
        with fixture() as g:
            block, decision = question(g)
            stop = g.record("cancelled", CLOSE, target=g.config["target"])
            early = g.record("released", 100, ref=decision[0], reason="answered")
            later = g.record("released", CLOSE + 1, ref=block[0], reason="resolved", by=actor(3))
            work = g.worker(3, CLOSE + 1)
            with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                g.check(CLOSE + 2, originals=[later, decision, stop, early, work, block])
            self.assertEqual(accepted(g), {stop[0], early[0], block[0], decision[0]})
            self.assertFalse(g.events("observation"))
            self.audit(g, stop, 100)

    def test_unproved_close_does_not_choose_the_cut_or_rewrite_a_previous_attempt(self):
        with fixture() as g:
            first = g.check(900000)
            bad = g.record("cancelled", 900001, by=actor(5), target=g.config["target"])
            block, decision = question(g, 900010)
            end = g.record("released", 900020, ref=decision[0], reason="answered")
            with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
                g.check(900030, originals=[bad, block, decision, end])
            self.assertFalse(g.events("facts"))
            stop = g.record("entity-accepted", CLOSE, target=g.config["target"])
            late = g.record("released", CLOSE + 1, by=actor(3), ref=block[0], reason="resolved")
            with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                g.check(CLOSE + 2, originals=[stop, late, end, block, decision])
            state = g.check(CLOSE + 3)
            self.assertEqual((state["original"], state["notices"]), (stop[0], first["notices"]))
            self.assertEqual([r["due_at"] - START for r in state["missed"]], [1800020])
            self.assertEqual(len(g.sent), 1)

    def test_closing_requires_existing_or_joint_authority(self):
        for what, error in (("absent", "wrong-goal-history"), ("wrong", "unresolved-goal-blocker"),
                            ("missing", "missing-goal-proof")):
            with self.subTest(what=what), fixture() as g:
                del g.config["verifier"]
                g.anchor = sample.store(g.root / "mandate.json", wire(g.config), replace=True)
                bound = g.record("verifier-bound", 1, by=actor(3), session=actor(4))
                stop = g.record("entity-accepted", CLOSE, target=g.config["target"])
                block, decision = question(g)
                ref = sample.sha("absent") if what == "absent" else block[0]
                bad = g.record("released", 100, by=actor(2 if what == "wrong" else 3), ref=ref, reason="resolved")
                if what == "missing":
                    (g.root / "proofs" / frame(bad[1])["proof"][7:]).unlink()
                with self.assertRaisesRegex(Blocked, error):
                    g.check(CLOSE + 2, originals=[bad, stop, decision, block, bound])
                self.assertEqual(accepted(g), {stop[0], block[0], decision[0], bound[0]})
                self.audit(g, stop)

    def test_delayed_close_retains_previous_input_bytes_without_reviving_a_release(self):
        with fixture() as g:
            block, decision = question(g)
            end = g.record("released", CLOSE + 1, ref=decision[0], reason="answered")
            g.check(1, originals=[block, decision])
            g.check(CLOSE + 1, originals=[end])
            journal = g.root / "continuity" / "events"
            prior = journal.read_bytes()
            stop = g.record("cancelled", CLOSE, target=g.config["target"])
            g.check(CLOSE + 2, originals=[stop])
            self.assertTrue(journal.read_bytes().startswith(prior))
            self.assertIn(end[0], accepted(g))
            self.audit(g, stop)

    def test_reused_support_cannot_displace_an_independent_stop_or_choose_a_winner(self):
        for registered in (False, True):
            for conflict in ("source", "pair"):
                with self.subTest(registered=registered, conflict=conflict), fixture() as g:
                    block, decision = question(g)
                    claims = [decision, block]
                    if registered:
                        g.check(1, originals=claims)
                        claims = []
                    stop = g.record("cancelled", CLOSE, target=g.config["target"])
                    valid = g.record("released", 100, ref=decision[0], reason="answered")
                    peer = g.record("released", 200, ref=block[0], by=actor(3), reason="resolved")
                    source = decision if conflict == "source" else valid
                    raw = wire(dict(frame(peer[1]), proof=frame(source[1])["proof"]))
                    reused = (sha256(raw), raw)
                    extra = [valid] if conflict == "pair" else []
                    for at, batch in enumerate(([reused, *claims, stop, *extra], [*extra, stop, reused]), 2):
                        with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                            g.check(CLOSE + at, originals=batch)
                        self.assertEqual(accepted(g), {block[0], decision[0], stop[0]})
                    self.audit(g, stop)
                    g.check(CLOSE + 12, originals=[peer])
                    self.assertEqual([m["gap_since"] for m in g.check(CLOSE + 13)["missed"]], [START + 200] * 2)
                    self.assertFalse(g.sent)

    def test_claim_and_native_wait_share_the_release_cut(self):
        for wait in (False, True):
            with self.subTest(wait=wait), fixture() as g:
                block = g.record("blocked", stage="check", reason="dependency", resolver=actor(11),
                                 condition="obtain-source")
                work = g.worker(1, blocker=block[0] if wait else None)
                self.assertTrue(g.check(1, originals=[work, block] if wait else [work])["covered"])
                stop = g.record("entity-accepted", CLOSE, target=g.config["target"])
                late = g.record("released", CLOSE + 1, ref=work[0], reason="failed")
                early = g.record("released", 100, ref=work[0], reason="lost")
                with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                    g.check(CLOSE + 2, originals=[late, stop, early])
                self.assertNotIn(late[0], accepted(g))
                self.audit(g, stop, 100)

    def test_direct_exit_cannot_certify_work_across_a_prior_cut(self):
        for order in ("same", "earlier", "confirmed"):
            with self.subTest(order=order), fixture(ports.Ports) as p:
                child = p.prepare_direct(until=4_000_000)
                with patch.object(direct.subprocess, "run", return_value=p.ps(child)):
                    work = p.owner_original(child)
                    if order == "confirmed":
                        self.assertTrue(p.g.check(1, originals=[work])["active"])
                late = p.owner_exit(child, work, CLOSE + 1)
                stop = p.g.record("cancelled", CLOSE, target=p.c["target"])
                with patch.object(direct, "inspect", side_effect=AssertionError("no live read")):
                    if order == "earlier":
                        p.g.check(CLOSE + 1, originals=[late, work])
                        p.g.check(CLOSE + 2, originals=[stop])
                        self.assertIn(late[0], accepted(p.g))
                    else:
                        with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                            p.g.check(CLOSE + 2, originals=[work, late, stop])
                        self.assertNotIn(late[0], accepted(p.g))
                    state = p.g.check(CLOSE + 3)
                    self.assertEqual(state["wake"], None if order == "confirmed" else "read-original")
                    self.audit(p.g, stop)

    def test_withdrawn_stop_cannot_authorize_new_historical_facts(self):
        with fixture() as g:
            block, decision = question(g)
            stop = g.record("cancelled", CLOSE, target=g.config["target"])
            g.check(CLOSE, originals=[block, decision, stop])
            end = g.record("released", 100, ref=decision[0], reason="answered")
            proof = g.root / "proofs" / frame(stop[1])["proof"][7:]
            raw = proof.read_bytes()
            proof.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                g.check(CLOSE + 2, originals=[end])
            self.assertNotIn(end[0], accepted(g))
            sample.store(proof, raw)
            g.check(CLOSE + 3, originals=[end])
            self.audit(g, stop, 100)

    def test_busy_cancel_is_honored_even_if_a_supplement_fails_or_the_append_reply_is_lost(self):
        with fixture() as g:
            block, decision = question(g)
            g.check(1, originals=[block, decision])
            stop = g.record("cancelled", CLOSE, target=g.config["target"])
            late = g.record("released", CLOSE + 1, ref=decision[0], reason="answered")
            with goal.Goal(g.root, g.anchor).journal(), self.assertRaisesRegex(Blocked, "goal-busy"):
                g.check(CLOSE, originals=[stop])
            write = goal.append

            def interrupt(log, action, data, **options):
                write(log, action, data, **options)
                if action == "facts":
                    raise InterruptedError

            with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
                g.check(CLOSE + 2, originals=[late])
            self.assertEqual(accepted(g), {block[0], decision[0], stop[0]})
            self.audit(g, stop)
            self.assertEqual(len(g.events("facts")), 2)

    def test_delayed_projection_uses_the_terminal_clock_not_the_read_clock(self):
        for at in (100, CLOSE, CLOSE + 1):
            with self.subTest(at=at), fixture(ports.Ports) as p:
                p.delegate()
                g = p.g
                work = g.worker(8)
                g.exit(8, at)
                raw = access.project(g.config, work[1], *g.workers["ctx_8"], START + CLOSE + 2, START + CLOSE + 10)
                seen = p.evidence(raw, kind="observed", at=START + CLOSE + 2, ref=work[0], by=actor(1))
                stop = g.record("cancelled", CLOSE, target=g.config["target"])
                if at > CLOSE:
                    with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                        g.check(CLOSE + 2, originals=[seen, stop, work])
                    self.assertNotIn(seen[0], accepted(g))
                    self.assertEqual(g.check(CLOSE + 3)["wake"], "read-original")
                    self.audit(g, stop)
                else:
                    g.check(CLOSE + 2, originals=[seen, stop, work])
                    self.assertIn(seen[0], accepted(g))
                    self.audit(g, stop, at)
                self.assertFalse(g.sent)

    def test_unreadable_projection_does_not_replace_the_stop_or_prove_a_gap(self):
        with fixture(ports.Ports) as p:
            p.delegate()
            g = p.g
            work = g.worker(7)
            raw = access.project(g.config, work[1], *g.workers["ctx_7"], START + 10, START + CLOSE + 10)
            row = frame(raw)
            del row["observation"]["state"]
            stop = g.record("cancelled", CLOSE, target=g.config["target"])
            bad = p.evidence(wire(row), kind="observed", at=START + 10, ref=work[0], by=actor(1))
            with self.assertRaises(Blocked):
                g.check(CLOSE + 1, originals=[bad, stop, work])
            self.assertEqual(accepted(g), {stop[0], work[0]})
            self.assertEqual(g.check(CLOSE + 2)["wake"], "read-original")
            good = p.evidence(raw, kind="observed", at=START + 10, ref=work[0], by=actor(1))
            self.assertIsNone(g.check(CLOSE + 3, originals=[good])["wake"])
            self.audit(g, stop)

    def test_observation_already_logged_after_a_delayed_stop_cannot_supply_coverage(self):
        for state in ("active", "exited"):
            with self.subTest(state=state), fixture(ports.Ports) as p:
                p.delegate()
                g = p.g
                work = g.worker(8)
                prior = access.project(g.config, work[1], *g.workers["ctx_8"], START + 100, START + CLOSE + 20)
                if state == "exited":
                    g.exit(8, CLOSE + 1)
                raw = access.project(g.config, work[1], *g.workers["ctx_8"], START + CLOSE + 2, START + CLOSE + 20)
                seen = p.evidence(raw, kind="observed", at=START + CLOSE + 2, ref=work[0], by=actor(1))
                g.check(CLOSE + 2, originals=[work, seen])
                stop = g.record("cancelled", CLOSE, target=g.config["target"])
                result = g.check(CLOSE + 3, originals=[stop])
                self.assertEqual((result["wake"], result["missed"]), ("read-original", []))
                self.assertIn(seen[0], accepted(g))
                # An independent, earlier observation resolves the historical uncertainty.
                prior = p.evidence(prior, kind="observed", at=START + 100, ref=work[0], by=actor(1))
                self.assertIsNone(g.check(CLOSE + 4, originals=[prior])["wake"])
                self.audit(g, stop)

    def test_local_active_read_uses_its_own_witness_time_on_a_delayed_stop(self):
        for process in (False, True):
            for read_at in (CLOSE, CLOSE + 1):
                with self.subTest(process=process, read_at=read_at), fixture(ports.Ports) as p:
                    g = p.g
                    if process:
                        child = p.prepare_direct(until=4_000_000)
                        with patch.object(direct.subprocess, "run", return_value=p.ps(child)):
                            live = g.check(read_at, originals=[p.owner_original(child)])
                    else:
                        live = g.check(read_at, originals=[g.worker(7)])
                    self.assertTrue(live["active"])
                    stop = g.record("cancelled", CLOSE, target=g.config["target"])
                    state = g.check(CLOSE + 2, originals=[stop])
                    self.assertEqual(state["wake"], "read-original" if read_at > CLOSE else None)
                    self.audit(g, stop)

    def test_sealed_inventory_must_never_be_trimmed_to_admit_a_late_release(self):
        for limited in (False, True):
            with self.subTest(limited=limited), fixture(segment.Limited) as f:
                block, decision = question(f.g, 200)
                stop = f.g.record("cancelled", 800, target=f.c["target"])
                end = f.g.record("released", 801, ref=decision[0], reason="answered")
                rows = [block, decision, end, stop]
                if limited:
                    f.build(extra=rows)
                    accept = f.accept
                else:
                    f.h.seal(rows)
                    f.r.publish(100, f.r.until)
                    accept = f.h.accept
                with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                    accept()
                self.assertFalse(f.g.events("handover") or f.g.sent)
                with self.assertRaisesRegex(Blocked, "missing-goal-handover"):
                    f.g.check(1200)

    def test_checkpoint_trace_is_not_a_fact_and_cannot_erase_a_known_interval(self):
        for limited in (False, True):
            for split in (False, True):
                with self.subTest(limited=limited, split=split), fixture(segment.Limited) as f:
                    block, decision = question(f.g, 200)
                    if limited:
                        f.build(extra=[block, decision])
                        f.accept()
                    else:
                        f.h.seal([block, decision])
                        f.r.publish(100, f.r.until)
                        f.h.accept()
                    original = accepted(f.g)
                    stop = f.g.record("cancelled", CLOSE, target=f.c["target"])
                    early = f.g.record("released", 1200, ref=decision[0], reason="answered")
                    late = f.g.record("released", CLOSE + 1, ref=block[0], reason="resolved", by=f.c["origin"])
                    if split:
                        f.g.check(CLOSE, originals=[early, stop])
                    for at in (CLOSE + 2, CLOSE + 3):
                        with self.assertRaisesRegex(Blocked, "post-close-goal-event"):
                            f.g.check(at, originals=[late, early, stop])
                    self.assertEqual(accepted(f.g), original | {early[0], stop[0]})
                    self.assertEqual(sum(late[0] in batch for batch in f.g.events("segment-input")), 1)
                    if limited:
                        # The holder may not adjudicate a limited submission itself.
                        self.assertEqual(f.watch().segment_status()["pending_inputs"], [late[0]])
                        self.assertFalse(f.g.check(CLOSE + 4)["missed"])
                        recheck.rule(f, CLOSE + 5)
                        f.watch().reconcile_segment()
                        f.review(CLOSE + 6, head=sample.sha("new comparison"))
                    self.audit(f.g, stop, 1200)
