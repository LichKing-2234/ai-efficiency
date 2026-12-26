"""One scoped dispatch, several real progress records. Synthetic local journals only."""
import unittest
from contextlib import contextmanager
from itertools import product
from unittest.mock import patch

import test_delivery_goal_coverage as history
import test_delivery_goal_segment as segment
from delivery.common import Blocked
from delivery.flow import frame

START, iso = history.START, history.iso
LOSS = 1200


@contextmanager
def duty(limited=False):
    f = history.Coverage()
    host = segment.Limited() if limited else f
    host.setUp()
    try:
        if limited:
            f.h, f.g, f.c, f.scopes = host.h, host.g, host.c, []
        f.segment = host if limited else None
        f.first = f.work(8, 100)
        f.grant = frame(f.scopes[0])
        f.second = f.claim(f.grant, 200)
        f.pin()
        yield f
    finally:
        host.doCleanups()


def start(f, *, extra=(), first_until=1400, second_until=1700, second_at=500):
    first = f.observe(f.first, 400, until=first_until)
    second = f.observe(f.second, second_at, until=second_until)
    if f.segment:
        f.segment.build(duty=(f.first, first), extra=[f.second, *extra], observations=[second])
        return f.segment.accept()
    return f.start([f.first, f.second, *extra], [first, second])


def release(f, ref, at=LOSS, reason="lost"):
    return f.g.record("released", at, ref=ref[0], reason=reason)


class Loss(unittest.TestCase):
    def deadlines(self, f, gap):
        for name, offset in (("owner", 900000), ("origin", 1800000)):
            at = gap + offset
            self.assertEqual(f.g.check(at-1)["issued"], [])
            if f.segment:
                self.assertFalse(f.g.check(at)["issued"])
                f.segment.review(at, name, gap)
            self.assertEqual(f.g.check(at)["issued"], [name])
            self.assertFalse(f.g.check(at+1)["issued"])
        self.assertEqual(len(f.g.sent), 2)
        self.assertEqual([(a["level"], a["gap_since"]) for a in f.g.events("issue")],
                         [("owner", START+gap), ("origin", START+gap)])

    def test_loss_survives_expiry_of_either_observation_reopen_and_an_old_refresh(self):
        for limited, other in product((False, True), repeat=2):
            with self.subTest(limited=limited, other=other), duty(limited) as f:
                receipt = start(f)
                self.assertCountEqual(f.g.check(1000)["active"], [f.first[0], f.second[0]])
                target, sibling = (f.second, f.first) if other else (f.first, f.second)
                lost = release(f, target)
                changed = f.g.check(LOSS, originals=[lost])
                if limited:
                    self.assertTrue(changed["segment"]["pending"])
                    f.segment.review(LOSS+1)
                for at in (LOSS+1, 1400, 1700):
                    state = f.g.check(at, "before-return", originals=[lost])
                    self.assertEqual((state["gap_since"], state["active"]), (START+LOSS, []))
                    self.assertFalse(state["indeterminate"] or state["can_return"] or state.get("pending_coverage"))
                self.assertEqual(f.segment.accept() if limited else f.h.accept(), receipt)
                refresh = f.evidence(f.observe(sibling, 1701, until=2400000))
                f.g.check(1701, originals=[refresh])
                if limited:
                    f.segment.review(1702)
                self.assertEqual(f.g.check(1702)["gap_since"], START+LOSS)
                self.deadlines(f, LOSS)

    def test_first_batch_checks_each_own_witness_but_only_live_work_needs_freshness(self):
        for limited, second_at in product((False, True), (500, 801)):
            with self.subTest(limited=limited, observed=second_at), duty(limited) as f:
                lost = release(f, f.first, 800)
                args = dict(extra=[lost], first_until=850, second_until=900, second_at=second_at)
                if second_at > 800:
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                        start(f, **args)
                    self.assertFalse(f.g.events("handover"))
                else:
                    start(f, **args)
                    self.assertEqual(f.g.check(1001)["gap_since"], START+800)
                self.assertFalse(f.g.sent)

    def test_late_earlier_and_simultaneous_progress_cannot_reopen_but_new_work_can(self):
        for limited, mode in product((False, True), ("together", "loss-first", "progress-first")):
            with self.subTest(limited=limited, mode=mode), duty(limited) as f:
                start(f)
                lost = release(f, f.second)
                delayed = []
                for at in (LOSS-1, LOSS):
                    claim = f.claim(f.grant, at)
                    delayed.extend([f.evidence(f.observe(claim, at, until=1300)), claim])
                batches = {"together": [[*delayed, lost]], "loss-first": [[lost], delayed],
                           "progress-first": [delayed, [lost]]}
                for i, batch in enumerate(batches[mode]):
                    f.g.check(2000+i, originals=batch)
                if limited:
                    f.segment.review(2002)
                self.assertEqual(f.g.check(2002)["gap_since"], START+LOSS)
                new = f.claim(f.grant, LOSS+1)
                live = f.evidence(f.observe(new, 2003, until=3000))
                f.g.check(2003, originals=[new, live])
                if limited:
                    f.segment.review(2004)
                state = f.g.check(2004)
                self.assertEqual(state["active"], [new[0]])
                self.assertIn((START+LOSS, START+LOSS+1), state["gaps"])
                # A second loss applies only from its own instant, even in a replay.
                f.g.check(2200, originals=[release(f, f.second, 2100), lost])
                if limited:
                    f.segment.review(2201)
                state = f.g.check(3000)
                self.assertEqual(state["gap_since"], START+2100)
                self.assertIn((START+LOSS, START+LOSS+1), state["gaps"])
                self.assertFalse(f.g.sent)

    def test_earlier_loss_moves_only_the_unspent_deadline_and_preserves_the_recorded_key(self):
        for limited in (False, True):
            with self.subTest(limited=limited), duty(limited) as f:
                start(f)
                f.g.check(1300, originals=[release(f, f.first, 1300)])
                if limited:
                    f.segment.review(901300, "owner", 1300)
                self.assertEqual(f.g.check(901300)["issued"], ["owner"])
                original, = f.g.events("issue")
                f.g.check(901301, originals=[release(f, f.second)])
                if limited:
                    f.segment.review(901302)
                current = f.g.check(901302)
                self.assertEqual((current["gap_since"], current["issued"]), (START+LOSS, []))
                self.assertEqual(current["notices"][original["key"]]["due_at"], START+901300)
                self.assertFalse(f.g.check(1801199)["issued"])
                if limited:
                    f.segment.review(1801200, "origin", LOSS)
                self.assertEqual(f.g.check(1801200)["issued"], ["origin"])
                self.assertEqual(f.g.events("issue")[0], original)
                self.assertEqual(len(f.g.sent), 2)

    def test_inconsistent_identity_does_not_authorize_a_loss_from_the_same_submission(self):
        for limited in (False, True):
            with self.subTest(limited=limited), duty(limited) as f:
                start(f)
                runtime = f.g.workers["ctx_8"][1]["worker"]["startOptions"]["runtime"]
                with patch.dict(runtime, model="model-b"):
                    changed = f.evidence(f.observe(f.second, LOSS))
                lost = release(f, f.first)
                with self.assertRaisesRegex(Blocked, "changed-goal-dispatch"):
                    f.g.check(LOSS, originals=[lost, changed])
                state = f.g.check(1801200)
                self.assertEqual((state["gap_since"], state["wake"], state["active"]), (None, "read-original", []))
                self.assertNotIn(lost[0], {k for rows in f.g.events("facts") for k in rows})
                self.assertFalse(f.g.sent or state["missed"])

    def test_item_release_and_staleness_do_not_report_dispatch_loss(self):
        with duty() as f:
            start(f)
            state = f.g.check(LOSS, originals=[release(f, f.first, reason="resolved")])
            self.assertEqual(state["active"], [f.second[0]])
            stale = f.g.check(1700)
            self.assertEqual((stale["pending_coverage"], stale["gap_since"], stale["wake"]),
                             ([f.second[0]], None, "read-original"))
            live = f.evidence(f.observe(f.second, 1800, until=2000))
            self.assertEqual(f.g.check(1800, originals=[live])["active"], [f.second[0]])
            self.assertFalse(f.g.sent)

    def test_other_dispatch_or_same_id_in_another_generation_keeps_its_own_five_minutes(self):
        for worker, generation in ((9, 3), (8, 4)):
            with self.subTest(worker=worker, generation=generation), duty() as f:
                originals = f.g.workers["ctx_8"]
                peer = f.work(worker, 300, generation=generation)
                f.pin()
                readings = [f.observe(work, 500, until=1400, pair=originals) for work in (f.first, f.second)]
                f.start([peer, f.second, f.first], [f.observe(peer, 600, until=400000), *readings])
                state = f.g.check(1700, originals=[release(f, f.first)])
                self.assertEqual(state["active"], [peer[0]])
                self.assertTrue(state["can_return"])
                gap = LOSS + 300000
                f.g.exit(worker, gap)
                end = f.evidence(f.observe(peer, gap+1))
                self.assertEqual(f.g.check(gap+1, originals=[end])["gap_since"], START+gap)
                self.deadlines(f, gap)

    def test_late_historical_loss_counts_only_unattempted_strictly_earlier_levels(self):
        for limited, delta in product((False, True), (0, 1)):
            with self.subTest(limited=limited, delta=delta), duty(limited) as f:
                start(f)
                at = LOSS + 1800000 + delta
                stop = f.g.record("cancelled", at, target=f.c["target"])
                self.assertFalse(f.g.check(at, originals=[stop])["missed"])
                lost = release(f, f.second)
                f.g.check(at+1, originals=[lost])
                if limited:
                    f.segment.review(at+2)
                state = f.g.check(at+3, originals=[lost, stop])
                self.assertEqual(state["original"], stop[0])
                self.assertEqual([m["level"] for m in state["missed"]], ["owner", "origin"][:1+delta])
                self.assertTrue(all(m["gap_since"] == START+LOSS for m in state["missed"]))
                self.assertFalse(f.g.sent)

    def test_lost_duty_in_historical_batch_does_not_reissue_or_clear_unknown(self):
        for status in ("unknown", "rejected"):
            with self.subTest(status=status), duty() as f:
                prior = f.h.attempt(status)
                key = frame(prior)["key"]
                records = [f.first, f.second, release(f, f.first, 200)]
                f.start(records, [f.observe(f.first, 150), f.observe(f.second, 200)], [prior], at=900200)
                self.assertFalse(f.g.check(900201)["issued"])
                state = f.g.check(1800200)
                self.assertEqual(state["notices"][key]["status"], status)
                self.assertEqual(state["unresolved"], [key] if status == "unknown" else [])
                self.assertEqual(state["issued"], [] if status == "unknown" else ["origin"])
                self.assertFalse(state["missed"] or f.g.check(1800201)["issued"])

    def test_native_cutoffs_also_end_the_old_lease_without_ensuring_recovery(self):
        for field in ("revoked", "completed"):
            with self.subTest(field=field), duty() as f:
                readings = [f.observe(x, 500, until=900) for x in (f.first, f.second)]
                if field == "revoked":
                    f.g.workers["ctx_8"][1]["dispatch"]["capabilityRevokedAt"] = iso(START+800)
                else:
                    f.g.exit(8, 800)
                f.start([f.second, f.first], [f.observe(f.first, 850), *readings])
                self.assertEqual(f.g.check(1001)["gap_since"], START+800)
                self.assertFalse(f.g.sent)
