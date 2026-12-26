"""Dispatch start, delivery order and the original witness of each lease."""
import unittest
from contextlib import contextmanager
from itertools import product
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_segment as segment
import test_delivery_goal_wakes as wakes
from test_delivery_goal_closing import fixture
from delivery import goal, goal_access as access
from delivery.common import Blocked
from delivery.flow import frame
from delivery.journal import locked

START = sample.START
END, CUT = 200, 940200


def progress(g, original, at):
    row = frame(original[1])
    return g.record("assigned", at, **{k: row[k] for k in (
        "stage", "next", "session", "taskId", "dispatchId", "spec", "until")})


@contextmanager
def mapped(limited):
    with fixture(segment.Limited) as f:
        f.prior = f.activity(8, 100, END)
        f.a = f.g.worker(9, END+1000)
        f.b = progress(f.g, f.a, CUT-5000)
        f.segment = limited
        yield f


def observe(f, claim, at, until=2200000):
    return access.project(f.c, claim[1], *f.g.workers["ctx_9"], START+at, START+until)


def entry(f, raw):
    row = frame(raw)
    return f.h.p.evidence(raw, kind="observed", at=row["at"], by=row["coordinator"], ref=row["ref"])


def batch(f, at, rows=(), observations=()):
    if f.segment:
        f.build(at=at, duty=f.prior, extra=rows, observations=observations)
        return f.accept
    f.h.seal([f.prior[0], *rows], [f.prior[1], *observations], at=at, until=at+500)
    f.r.publish(100, f.r.until)
    return f.h.accept


def cutoff(f, revoked):
    if not revoked:
        return [f.g.record("released", CUT, ref=f.b[0], reason="lost")], []
    with patch.dict(f.g.workers["ctx_9"][1]["dispatch"], capabilityRevokedAt=sample.iso(START+CUT)):
        return [], [observe(f, f.b, CUT+5)]


class Boundaries(unittest.TestCase):
    def test_lost_reference_does_not_cut_a_sibling_while_dispatch_start_is_unavailable(self):
        with fixture() as g:
            b = g.worker(8, 3000)
            a = progress(g, b, 1000)
            loss = g.record("released", 96511, reason="lost", ref=a[0])
            with patch.object(goal.native, "tasks", side_effect=OSError):
                g.check(96511, originals=[a, b, loss])
                pending = g.check(996511)
            self.assertEqual((pending["wake"], pending["gap_since"]), ("read-original", None))
            self.assertEqual(g.check(996512)["active"], [b[0]])
            self.assertFalse(g.sent)

    def test_native_read_uses_its_first_journal_time_without_overwriting_the_start(self):
        for offset in (-1, 0, 1):
            with self.subTest(offset=offset), fixture() as g:
                a = g.worker(8, 100)
                lost = g.record("released", 500, reason="lost", ref=a[0])
                g.check(500+offset, originals=[a])
                g.check(502, originals=[lost])
                g.check(503)
                stored, = g.events("observation")
                self.assertEqual(stored["at"], START+100)
                with locked(g.root / "continuity") as log:
                    rows = {k: v for group in goal.history(log, "facts") for k, v in group.items()}
                    readings = goal.retained(goal.Goal(g.root, g.anchor), log)
                ends, verified, _ = goal.facts.windows(rows, readings)
                self.assertEqual((ends[a[0]], a[0] in verified), (START+500, offset <= 0))

    def test_only_a_loss_on_an_attributable_registration_can_cut_its_sibling(self):
        for mode, offset in product(("first", "second", "late"), (-1, 1)):
            with self.subTest(order=mode, offset=offset), fixture() as g:
                b = g.worker(8, 3000)
                a = progress(g, b, 3000+offset)
                rows = {"first": [a, b], "second": [b, a], "late": [b]}
                lost = g.record("released", 96511, ref=a[0], reason="lost")
                self.assertIn(b[0], g.check(6000, originals=rows[mode])["active"])
                state = g.check(96511, originals=[lost])
                if mode == "late":
                    self.assertEqual(state["active"], [b[0]])
                    state = g.check(96512, originals=[a])
                valid = offset >= 0
                self.assertEqual(state["active"], [] if valid else [b[0]])
                for delay, level in ((900000, "owner"), (1800000, "origin")):
                    at = 96511+delay
                    self.assertFalse(g.check(at-1)["issued"])
                    self.assertEqual(g.check(at)["issued"], [level] if valid else [])
                    again = g.check(at+1, originals=[a, lost])
                    self.assertEqual(again["gap_since"], START+96511 if valid else None)
                self.assertEqual(len(g.sent), 2 if valid else 0)

    def test_first_batch_needs_own_observation_by_effective_loss_even_if_still_fresh(self):
        for limited, revoked, offset in product((False, True), (False, True), (-1, 0, 1)):
            with self.subTest(limited=limited, revoked=revoked, offset=offset), mapped(limited) as f:
                rows, readings = cutoff(f, revoked)
                readings.extend([observe(f, f.b, CUT-4000, CUT-3000), observe(f, f.a, CUT+offset, CUT+500)])
                accept = batch(f, CUT+1000, [*rows, f.b, f.a], readings)
                if offset > 0:
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                        accept()
                    self.assertFalse(f.g.events("handover"))
                else:
                    self.assertEqual(accept(), accept())
                    self.assertEqual(f.g.check(CUT+1001)["gap_since"], START+CUT)
                self.assertFalse(f.g.sent)

    def test_a_late_original_can_resolve_only_its_own_interval_across_reopens(self):
        for limited, revoked, split in product((False, True), repeat=3):
            with self.subTest(limited=limited, revoked=revoked, split=split), mapped(limited) as f:
                accept = batch(f, 1000)
                receipt = accept()
                rows, readings = cutoff(f, revoked)
                old = [f.a, entry(f, observe(f, f.a, CUT+1))]
                cut = [f.b, entry(f, observe(f, f.b, CUT-4000, CUT-3000)), *rows, *(entry(f, o) for o in readings)]
                if split:
                    # Prove active first. A later original moves its effective bound back.
                    f.g.check(CUT+6, originals=old)
                f.g.check(CUT+7, originals=cut if split else [*cut, *old])
                if limited:
                    f.review(CUT+8)
                self.assertEqual(receipt, accept())
                for at in (CUT+9, CUT+900000):
                    if limited and at == CUT+900000:
                        f.review(at, "owner", CUT)
                    state = f.g.check(at)
                    self.assertEqual((state.get("pending_coverage"), state["gap_since"], state["wake"]),
                                     ([f.a[0]], None, "read-original"))
                    self.assertFalse(state["missed"] or state["can_return"] or f.g.sent)
                proof = entry(f, observe(f, f.a, CUT-8000, CUT-7000))
                f.g.check(CUT+900001, originals=[proof])
                if limited:
                    f.review(CUT+900002, "owner", CUT)
                f.g.check(CUT+900002)
                again = f.g.check(CUT+900003, originals=[proof])
                self.assertFalse(again["missed"] or again["issued"])
                self.assertEqual([r["gap_since"] for r in f.g.events("issue")], [START+CUT])
                self.assertEqual(len(f.g.sent), 1)

    def test_historical_listener_cannot_certify_an_assignment_first_seen_after_revocation(self):
        for own_end in (False, True):
            with self.subTest(own_end=own_end), wakes.shared(revoked=250) as f:
                with patch.dict(f.task, status="dispatched", completed_at=None), \
                        patch.dict(f.d, status="dispatched", completedAt=None, capabilityRevokedAt=None):
                    f.live = f.observe(f.duty, 251)
                if own_end:
                    wakes.start(f, observations=[f.observe(f.duty, 800)])
                    self.assertEqual(f.g.check(1001)["gap_since"], START+250)
                else:
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                        wakes.start(f)
                    self.assertFalse(f.g.events("handover"))
                self.assertFalse(f.g.sent)

    def test_late_pre_dispatch_assignment_cannot_hide_a_gap_at_close(self):
        for when in ("live", "closing", "release-after", "closed"):
            with self.subTest(when=when), fixture() as g:
                b = g.worker(8, 900001)
                a = progress(g, b, 1)
                lost = g.record("released", 900005, ref=a[0], reason="lost")
                stop = g.record("cancelled", 900020, target=g.config["target"])
                original = g.check(900002, originals=[b])
                self.assertEqual([m["level"] for m in original["missed"]], ["owner"])
                early = {"live": [a, lost], "release-after": [a]}
                g.check(900010, originals=early.get(when, []))
                g.check(900020, originals=[stop, lost, a] if when == "closing" else [stop])
                if when == "closed":
                    with self.assertRaisesRegex(Blocked, "wrong-goal-history"):
                        g.check(900021, originals=[lost, a])
                closed = g.check(900021, originals=[lost] if when == "release-after" else [])
                self.assertEqual(closed["missed"], original["missed"])
                self.assertEqual(g.check(900022), closed)
                self.assertFalse(g.sent)

    def test_cancel_keeps_other_work_and_waits_for_the_missing_earlier_observation(self):
        for limited, revoked in product((False, True), repeat=2):
            with self.subTest(limited=limited, revoked=revoked), mapped(limited) as f:
                batch(f, 1000)()
                rows, readings = cutoff(f, revoked)
                peer, live = f.activity(10, CUT+10, None, observed=CUT+15, fresh=CUT+500)
                inputs = [f.a, f.b, *rows, peer, entry(f, live), entry(f, observe(f, f.a, CUT+1)),
                          entry(f, observe(f, f.b, CUT-4000)), *(entry(f, o) for o in readings)]
                f.g.check(CUT+16, originals=inputs)
                if limited:
                    f.review(CUT+17)
                state = f.g.check(CUT+18, "before-return")
                self.assertEqual(state["active"], [peer[0]])
                self.assertTrue(state["indeterminate"])
                self.assertFalse(state["can_return"] or state["missed"] or state["issued"])
                f.g.exit(10, CUT+100)
                end = access.project(f.c, peer[1], *f.g.workers["ctx_10"], START+CUT+110, START+CUT+200)
                at = CUT+900101
                stop = f.g.record("cancelled", at, target=f.c["target"])
                f.g.check(at, originals=[stop, entry(f, end)])
                if limited:
                    f.review(at+1)
                before = f.g.check(at+2)
                self.assertEqual((before["original"], before["missed"], before["wake"]), (stop[0], [], "read-original"))
                proof = entry(f, observe(f, f.a, CUT))
                f.g.check(at+3, originals=[proof])
                if limited:
                    f.review(at+4)
                closed = f.g.check(at+5, originals=[proof])
                self.assertEqual(closed["original"], stop[0])
                self.assertEqual(closed["missed"], [dict(level="owner", gap_since=START+CUT+100,
                                                         due_at=START+at-1, ended_at=START+at)])
                self.assertFalse(f.g.sent)

    def test_only_a_supported_shorter_interval_leaves_the_earlier_deadline_for_audit(self):
        for limited in (False, True):
            with self.subTest(limited=limited), mapped(limited) as f:
                rows, readings = cutoff(f, True)
                batch(f, CUT+1000, [f.b, *rows], [*readings, observe(f, f.b, CUT-4000)])()
                state = f.g.check(CUT+1001)
                self.assertEqual(state["gap_since"], START+CUT)
                self.assertEqual(state["missed"], [dict(level="owner", gap_since=START+END,
                                                        due_at=START+END+900000, ended_at=START+CUT-5000)])
                self.assertFalse(f.g.sent)
