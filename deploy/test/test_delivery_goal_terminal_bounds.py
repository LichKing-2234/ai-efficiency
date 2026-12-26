"""A shared terminal clock limits every lease, but proves only its own registration."""
import unittest
from itertools import product
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_ports as ports
from test_delivery_goal_closing import fixture
from test_delivery_goal_loss import duty
from test_delivery_goal_loss_bounds import CUT, END, START, batch, entry, mapped, observe, progress
from delivery import goal
from delivery.common import Blocked
from delivery.flow import frame
from delivery.journal import locked


def terminal(f, work, at=CUT, *, task=False):
    index, show = f.g.workers["ctx_9"]
    values = (dict(status="completed", completed_at=sample.iso(START+at)) if task else
              dict(status="completed", completedAt=sample.iso(START+at)))
    with patch.dict(index if task else show["dispatch"], values):
        return observe(f, work, at+5)


class TerminalWitness(unittest.TestCase):
    def test_same_dispatch_id_in_another_generation_keeps_its_own_clock(self):
        with duty() as f:
            active = f.observe(f.first, 300, until=400)
            f.g.exit(8, 500)
            terminal_row = f.observe(f.second, 600)
            other = f.work(8, 300, generation=4)
            f.pin()
            later = f.observe(other, 700, until=2000)
            f.start([other, f.second, f.first], [terminal_row, later, active])
            self.assertEqual(f.g.check(1001)["active"], [other[0]])
            f.g.exit(8, 1500)
            end = f.evidence(f.observe(other, 1600))
            self.assertEqual(f.g.check(1600, originals=[end])["gap_since"], START+1500)
            self.assertEqual(f.g.check(1601)["gap_since"], START+1500)

    def test_first_batch_compares_each_live_original_to_the_selected_end(self):
        for limited, task, offset in product((False, True), (False, True), (-1, 0, 1)):
            with self.subTest(limited=limited, task=task, offset=offset), mapped(limited) as f:
                readings = [observe(f, f.b, CUT-4000, CUT-3000), terminal(f, f.b, task=task),
                            observe(f, f.a, CUT+offset, CUT+500 if task else 2200000)]
                if task:
                    readings.reverse()
                accept = batch(f, CUT+1000, [f.b, f.a], readings)
                if offset > 0:
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                        accept()
                    self.assertFalse(f.g.events("handover"))
                else:
                    self.assertEqual(accept(), accept())
                    state = f.g.check(CUT+1001)
                    self.assertEqual(state["gap_since"], START+CUT)
                    self.assertFalse(state["active"] or state["missed"] or state["indeterminate"])
                self.assertFalse(f.g.sent)

    def test_unlabelled_registrations_after_import_wait_for_their_own_original(self):
        for limited, split, late in product((False, True), repeat=3):
            with self.subTest(limited=limited, split=split, late=late), mapped(limited) as f:
                accept = batch(f, 1000)
                receipt = accept()
                self.assertNotIn("coverage", frame(f.a[1]))
                rows = [f.a, f.b]
                observations = [entry(f, terminal(f, f.b, task=late)),
                                entry(f, observe(f, f.b, CUT-4000, CUT-3000))]
                if late:
                    observations.insert(0, entry(f, observe(f, f.a, CUT+1)))
                if split:
                    f.g.check(CUT+6, originals=rows)
                f.g.check(CUT+7, originals=observations if split else [*observations, *rows])
                self.assertEqual(receipt, accept())
                due = CUT+900000
                for at in (CUT+8, due-1, due):
                    if limited:
                        f.review(at, "owner" if at == due else None, CUT)
                    state = f.g.check(at, "before-return")
                    self.assertEqual((state["pending_coverage"], state["gap_since"]), ([f.a[0]], None))
                    self.assertTrue(state["indeterminate"])
                    self.assertFalse(state["can_return"] or state["missed"] or f.g.sent)
                # A real terminal can be read late. A live appearance must be witnessed by the bound.
                proof = entry(f, terminal(f, f.a) if late else observe(f, f.a, CUT-1, CUT))
                f.g.check(due+1, originals=[proof])
                if limited:
                    f.review(due+2, "owner", CUT)
                f.g.check(due+2)
                again = f.g.check(due+3, originals=[proof])
                self.assertEqual([v["gap_since"] for v in f.g.events("issue")], [START+CUT])
                self.assertFalse(again["missed"] or again["issued"])
                self.assertEqual(len(f.g.sent), 1)

    def test_earlier_terminal_invalidates_only_the_late_witness_and_keeps_a_peer(self):
        for limited in (False, True):
            with self.subTest(limited=limited), mapped(limited) as f:
                batch(f, 1000)()
                peer, live = f.activity(10, CUT, None, observed=CUT+1, fresh=CUT+500)
                late = entry(f, observe(f, f.a, CUT+1))
                f.g.check(CUT+2, originals=[f.a, late, peer, entry(f, live)])
                if limited:
                    f.review(CUT+3)
                self.assertCountEqual(f.g.check(CUT+4)["active"], [f.a[0], peer[0]])
                f.g.check(CUT+6, originals=[f.b, entry(f, terminal(f, f.b))])
                if limited:
                    f.review(CUT+7)
                held = f.g.check(CUT+8, "before-return", originals=[late])
                self.assertEqual((held["active"], held["pending_coverage"]), ([peer[0]], [f.a[0]]))
                self.assertFalse(held["can_return"] or held["missed"] or f.g.sent)
                f.g.check(CUT+9, originals=[entry(f, observe(f, f.a, CUT-1, CUT))])
                if limited:
                    f.review(CUT+10)
                clear = f.g.check(CUT+11, "before-return")
                self.assertEqual(clear["active"], [peer[0]])
                self.assertTrue(clear["can_return"])
                self.assertFalse(clear["indeterminate"] or clear["missed"] or f.g.sent)

    def test_shorter_lease_or_loss_limits_the_witness_even_when_a_later_exit_is_known(self):
        for kind, offset in product(("lease", "lost", "revoked"), (0, 1)):
            with self.subTest(kind=kind, offset=offset), mapped(False) as f:
                limit = CUT-3
                rows = [f.b]
                readings = [observe(f, f.b, CUT-4000), terminal(f, f.b)]
                if kind == "lease":
                    f.a = f.g.worker(9, END+1000, until=limit)
                elif kind == "lost":
                    rows.append(f.g.record("released", limit, reason="lost", ref=f.b[0]))
                else:
                    with patch.dict(f.g.workers["ctx_9"][1]["dispatch"], capabilityRevokedAt=sample.iso(START+limit)):
                        readings.append(observe(f, f.b, CUT+4))
                readings.append(observe(f, f.a, limit+offset))
                accept = batch(f, CUT+1000, [*rows, f.a], readings)
                if offset:
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                        accept()
                else:
                    accept()
                    expected = CUT if kind == "lease" else limit
                    self.assertEqual(f.g.check(CUT+1001)["gap_since"], START+expected)

    def test_closure_waits_for_earlier_work_and_only_audits_strictly_past_due(self):
        for limited, delay in product((True, False), (0, 1)):
            with self.subTest(limited=limited, delay=delay), mapped(limited) as f:
                batch(f, 1000)()
                f.g.check(CUT+10, originals=[f.b, f.a, entry(f, terminal(f, f.b)),
                                            entry(f, observe(f, f.a, CUT+1))])
                at = CUT+900000+delay
                stop = f.g.record("cancelled", at, target=f.c["target"])
                f.g.check(at, originals=[stop])
                if limited:
                    f.review(at+1)
                before = f.g.check(at+2)
                self.assertEqual((before["pending_coverage"], before["missed"]), ([f.a[0]], []))
                early = entry(f, observe(f, f.a, CUT-1, CUT))
                f.g.check(at+3, originals=[early])
                if limited:
                    f.review(at+4)
                for ms in (at+5, at+6):
                    state = f.g.check(ms)
                    self.assertEqual(state["original"], stop[0])
                    self.assertFalse(state.get("pending_coverage") or f.g.sent)
                    self.assertEqual(state["missed"], [dict(level="owner", gap_since=START+CUT,
                                                             due_at=START+CUT+900000, ended_at=START+at)] * delay)

    def test_first_start_equal_to_end_has_no_interval_to_prove(self):
        with mapped(False) as f:
            batch(f, 1000)()
            at = END+1000
            other = f.g.worker(9, at, until=at+1000)
            self.assertNotEqual(other[0], f.a[0])
            f.g.check(at+10, originals=[f.a, other, entry(f, terminal(f, other, at))])
            state = f.g.check(at+11)
            self.assertFalse(state["indeterminate"] or state["active"])
            self.assertEqual(state["gap_since"], START+END)

    def test_exit_after_loss_keeps_first_attempt_and_independent_second_deadline(self):
        for limited in (False, True):
            with self.subTest(limited=limited), mapped(limited) as f:
                batch(f, 1000)()
                loss = 500000
                b = progress(f.g, f.a, loss-5000)
                release = f.g.record("released", loss, ref=b[0], reason="lost")
                f.g.check(loss+1, originals=[f.a, b, release, entry(f, observe(f, f.a, loss-1)),
                                             entry(f, observe(f, b, loss-4000))])
                first, second = loss+900000, loss+1800000
                if limited:
                    f.review(first, "owner", loss)
                self.assertEqual(f.g.check(first)["issued"], ["owner"])
                issued, = f.g.events("issue")
                end = entry(f, terminal(f, b, loss+100))
                f.g.check(first+1, originals=[end])
                if limited:
                    f.review(second-1)
                self.assertFalse(f.g.check(second-1)["issued"])
                if limited:
                    f.review(second, "origin", loss)
                self.assertEqual(f.g.check(second)["issued"], ["origin"])
                self.assertFalse(f.g.check(second+1, originals=[end])["issued"])
                old, new = f.g.events("issue")
                self.assertEqual((old, new["gap_since"], len(f.g.sent)), (issued, START+loss, 2))

    def test_original_observer_replays_both_readings_without_copying_a_sibling_exit(self):
        for times in ((), (1,), (0,), (1, -1)):
            with self.subTest(times=times), fixture(ports.Ports) as f:
                f.delegate()
                a = f.g.worker(9, END+1000)
                b = progress(f.g, a, CUT-5000)
                rows = [a, b]
                for raw in (terminal(f, b), *(observe(f, a, CUT+t) for t in times)):
                    row = frame(raw)
                    rows.append(f.evidence(raw, kind="observed", at=row["at"], by=row["coordinator"], ref=row["ref"]))
                f.g.check(CUT+10, originals=rows)
                f.g.check(CUT+11)
                observations = f.g.events("observation")
                self.assertEqual([o["ref"] for o in observations if o["state"] in goal.facts.ENDED], [b[0]])
                # Simulate the duplicated terminal projection in an older synthetic journal.
                end = next(o for o in observations if o["ref"] == b[0])
                with locked(f.g.root / "continuity") as log:
                    goal.append(log, "observation", dict(end, ref=a[0]), at=START+CUT+12)
                due = f.g.check(CUT+900000)
                self.assertEqual((due["gap_since"], due["issued"]), (START+CUT, ["owner"]))
                self.assertFalse(f.g.check(CUT+900001)["issued"])
                with locked(f.g.root / "continuity") as log:
                    records = {k: v for group in goal.history(log, "facts") for k, v in group.items()}
                    ctx = f.goal()
                    seen = goal.retained(ctx, log, originals=goal.projections(ctx, records))
                ends, verified, _ = goal.facts.windows(records, seen)
                self.assertEqual((ends[a[0]], ends[b[0]]), (START+CUT, START+CUT))
                self.assertIn(b[0], verified)
                self.assertEqual(a[0] in verified, any(t <= 0 for t in times))
