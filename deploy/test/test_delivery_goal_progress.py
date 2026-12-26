"""Late progress and permanent terminal originals on one synthetic Dispatch."""
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import test_delivery_goal_wakes as wakes
import test_delivery_goal_segment_recheck as recheck
from delivery import goal, goal_handover as transfer
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START, iso = wakes.START, wakes.iso
D, INDEX, CUT = 150000, 400001, 430000


@contextmanager
def example(delta=1, *, suffix=False, wait=True, task_first=True, extra=False, change=None):
    """Project in source order. The observation of progress itself may arrive after the earlier end."""
    with wakes.shared(suffix=suffix, task=INDEX if task_first else None, dispatch=None if task_first else INDEX,
                      extra=extra, woke=410000, wait_until=412000) as f:
        f.originals, f.sources = [], []
        if not wait:
            f.wait = []
            f.pin()
            f.sources.append(f.observe(f.duty, 410000))
        if extra:
            f.originals.append(f.additional)
            f.sources.append(f.observe(f.additional, 140, until=2200000))
        f.new = f.claim(frame(f.scopes[0]), D+delta)
        with patch.dict(f.task, status="dispatched", completed_at=None), \
                patch.dict(f.d, status="dispatched", completedAt=None):
            f.timely_raw = f.observe(f.new, D+delta, until=2300000)
            f.progress_raw = f.observe(f.new, 220000, until=2300000)
        if task_first:
            f.d.update(status="failed", completedAt=iso(START+D))
        else:
            f.task.update(status="failed", completed_at=iso(START+D))
        if change:
            change(f)
        f.end = f.observe(f.duty, 420000)
        f.terminal, f.progress = f.evidence(f.end), f.evidence(f.progress_raw)
        f.timely = f.evidence(f.timely_raw)
        yield f


def begin(f, *, batch=False, reverse=False, attempts=(), at=CUT):
    rows, obs = list(f.originals), list(f.sources)
    if batch:
        rows.append(f.new)
        obs.extend((f.end, f.progress_raw, f.timely_raw))
    if reverse:
        obs.reverse()
    return wakes.start(f, at=at, extra=rows, observations=obs, reverse=reverse, attempts=attempts)


def order(f, mode, *, corroborate=False):
    progress = [f.progress, f.timely] if corroborate else [f.progress]
    if mode == "end":
        return [[f.terminal], [f.new, *progress]]
    if mode == "progress":
        return [[f.new, *progress], [f.terminal]]
    if mode == "separate":
        return [[f.new], progress, [f.terminal]]
    if mode == "reverse":
        return [[f.terminal, *progress, f.new]]
    return [[f.new, *progress, f.terminal]]


def decision(f, key, at=CUT+10, *, proof=None, other=None):
    manifest = f.segment.raw if f.segment else f.h.raw
    authority = proof or f.h.proof(b"independently confirmed permanent exit " + key.encode())
    reviewed = transfer.dispatch_review(f.c, manifest, ref=other or key, at=START+at, proof=authority)
    body = wire(dict(kind="dispatch-reviewed", ref=key, proof=f.h.proof(reviewed),
                     goal=f.c["goal"], by=f.c["owner"], at=START+at))
    return sha256(body), body


class PermanentExit(unittest.TestCase):
    def test_later_exit_checks_registered_and_incoming_progress_in_both_modes(self):
        for suffix in (False, True):
            for wait in (True, False):
                for mode in ("progress", "batch", "reverse", "end", "separate"):
                    for delta in (1, 0, -1):
                        with self.subTest(suffix=suffix, wait=wait, mode=mode, delta=delta), \
                                example(delta, suffix=suffix, wait=wait) as f:
                            begin(f)
                            self.assertEqual(f.g.check(CUT)["gap_since"], START+INDEX)
                            # A later live display alone cannot substantiate this earlier interval.
                            groups = order(f, mode, corroborate=delta < 0)
                            for i, entries in enumerate(groups[:-1]):
                                f.g.check(CUT+i+1, originals=entries)
                            if delta < 0:
                                f.g.check(CUT+4, originals=groups[-1])
                                if suffix:
                                    f.segment.review(CUT+5)
                                state = f.g.check(CUT+5)
                                self.assertEqual(state["gap_since"], START+D)
                                self.assertFalse(state["active"] or state["indeterminate"])
                                self.assertFalse(f.g.events("dispatch-conflict"))
                                continue
                            for _ in range(2):
                                with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                                    f.g.check(CUT+4, originals=groups[-1])
                            if suffix:
                                f.segment.review(1300001, "owner", INDEX)
                            for at in (1300001, 2200000):
                                state = f.g.check(at, "before-return")
                                self.assertEqual((state["wake"], state["can_return"]), ("read-original", False))
                                self.assertTrue(state["pending_dispatches"])
                                self.assertNotEqual(state["gap_since"], START+INDEX)
                                self.assertFalse(state["issued"] or state["missed"] or f.g.sent)
                            self.assertEqual(len(f.g.events("dispatch-conflict")), 1)

    def test_first_batch_has_the_same_boundary_without_sealing_invalid_history(self):
        for suffix in (True, False):
            for reverse in (False, True):
                for delta in (-1, 0, 1):
                    with self.subTest(suffix=suffix, reverse=reverse, delta=delta), \
                            example(delta, suffix=suffix) as f:
                        if delta < 0:
                            begin(f, batch=True, reverse=reverse)
                            self.assertEqual(f.g.check(CUT)["gap_since"], START+D)
                        else:
                            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                                begin(f, batch=True, reverse=reverse)
                            self.assertFalse(f.g.events("handover"))
                        self.assertFalse(f.g.sent)

    def test_only_confirmed_earlier_source_releases_fence_and_never_rewrites_prior_claims(self):
        for suffix in (False, True):
            for mode in ("progress", "batch", "end"):
                for task_first in (False, True):
                    with self.subTest(suffix=suffix, mode=mode, task_first=task_first), \
                            example(suffix=suffix, task_first=task_first) as f:
                        begin(f)
                        groups = order(f, mode)
                        if len(groups) == 2:
                            f.g.check(CUT+1, originals=groups[0])
                        before = f.g.events("facts")
                        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                            f.g.check(CUT+2, originals=groups[-1])
                        key, = f.g.check(CUT+3)["pending_dispatches"]
                        if suffix and mode != "progress":
                            # The invalid registration and its active reading were never admitted.
                            # Exclude them in custody, not the earlier terminal.
                            recheck.rule(f.segment, CUT+4, keys=[f.new[0], f.progress[0]])
                            state = f.segment.watch().reconcile_segment()
                            self.assertEqual(state["pending_dispatches"], [key])
                        entries = [decision(f, key)] + ([] if mode == "end" else [f.terminal])
                        f.g.check(CUT+10, originals=entries)
                        if suffix:
                            f.segment.review(CUT+11, head=wakes.history.sha("current"))
                        current = f.g.check(CUT+11)
                        self.assertEqual(current["gap_since"], START+D)
                        self.assertFalse(current["active"] or current["indeterminate"] or current["issued"])
                        self.assertNotIn("pending_dispatches", current)
                        self.assertEqual(f.g.events("facts")[:len(before)], before)
                        self.assertEqual(sum(f.new[0] in group for group in f.g.events("facts")), int(mode == "progress"))
                        for role, delay in goal.native.LEVELS:
                            at = D+delay
                            if suffix:
                                f.segment.review(at, role, D, head=wakes.history.sha("current"))
                            self.assertEqual(f.g.check(at)["issued"], [role])
                            self.assertFalse(f.g.check(at+1, originals=entries)["issued"])
                        self.assertEqual(len(f.g.sent), 2)

    def test_invalid_or_missing_renewal_cannot_clear_an_earlier_witness(self):
        with example() as f:
            begin(f)
            f.g.check(CUT+1, originals=[f.new, f.progress])
            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                f.g.check(CUT+2, originals=[f.terminal])
            key, = f.g.check(CUT+3)["pending_dispatches"]
            other = wakes.history.sha("another case")
            for bad in ([decision(f, key)], [decision(f, other), f.terminal],
                        [decision(f, key, other=other), f.terminal], [decision(f, key, at=CUT+1), f.terminal],
                        [decision(f, key, proof=frame(f.new[1])["proof"]), f.terminal],
                        [decision(f, key, proof=other), f.terminal]):
                with self.assertRaises(Blocked):
                    f.g.check(CUT+10, originals=bad)
                self.assertEqual(f.g.check(CUT+10)["pending_dispatches"], [key])
            f.g.check(1300001, originals=[decision(f, key), f.terminal])
            self.assertFalse(f.g.sent)
            self.assertEqual(f.g.check(1300002)["issued"], ["owner"])
            self.assertFalse(f.g.check(1300002)["issued"])

    def test_terminal_conflict_cannot_bury_another_duty_or_reopen_on_interruption(self):
        for suffix in (True, False):
            with self.subTest(suffix=suffix), example(suffix=suffix, extra=True) as f:
                begin(f)
                f.g.check(CUT+1, originals=[f.new, f.progress])
                append = goal.append

                def crash(log, action, data, **kwargs):
                    append(log, action, data, **kwargs)
                    if action == "dispatch-conflict":
                        raise InterruptedError

                with patch.object(goal, "append", side_effect=crash), self.assertRaises(InterruptedError):
                    f.g.check(CUT+2, originals=[f.terminal])
                for ms in (CUT+2, 1300001):
                    held = f.g.check(ms, "before-return")
                    self.assertEqual(held["active"], [f.additional[0]])
                    self.assertEqual(held["wake"], "read-original")
                    self.assertTrue(held["indeterminate"])
                    self.assertFalse(held["can_return"])
                    self.assertIsNone(held["gap_since"])
                    self.assertFalse(held["issued"] or f.g.sent)
                self.assertEqual(len(f.g.events("dispatch-conflict")), 1)
                key, = held["pending_dispatches"]
                approved = decision(f, key, at=1300002)
                f.g.check(1300002, originals=[approved, f.terminal])
                if suffix:
                    f.segment.review(1300003, head=wakes.history.sha("current"))
                current = f.g.check(1300003, "before-return")
                self.assertEqual(current["active"], [f.additional[0]])
                self.assertTrue(current["can_return"])
                self.assertFalse(current["indeterminate"] or f.g.sent)

    def test_close_retains_effects_and_conflicting_correction_cannot_replay_a_notification(self):
        for close in (True, False):
            with self.subTest(close=close), example() as f:
                begin(f)
                f.g.check(CUT+1, originals=[f.new, f.progress])
                self.assertEqual(f.g.check(1300001)["issued"], ["owner"])
                previous, = f.g.events("issue")
                if close:
                    stop = f.g.record("cancelled", 2100000, target=f.c["target"])
                    f.g.check(2100000, originals=[stop])
                with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                    f.g.check(2100001, originals=[f.terminal])
                pending = f.g.check(2300000)
                self.assertEqual(pending["wake"], "read-original")
                self.assertEqual(pending["closed"], "cancelled" if close else None)
                self.assertEqual(pending["can_return"], close)
                self.assertFalse(pending["missed"])
                key, = pending["pending_dispatches"]
                approved = decision(f, key, at=2300001)
                f.g.check(2300001, originals=[approved, f.terminal])
                self.assertEqual(f.g.events("issue"), [previous])
                current = f.g.check(2300002)
                if close:
                    self.assertEqual([r["level"] for r in current["missed"]], ["origin"])
                    self.assertEqual(current["at"], START+2100000)
                else:
                    self.assertEqual(current["issued"], ["origin"])
                self.assertEqual(len(f.g.sent), 1 if close else 2)

    def test_dispatch_submillisecond_refinement_precedes_the_joint_progress_test(self):
        for suffix in (True, False):
            for delta in (0, 1):
                with self.subTest(suffix=suffix, delta=delta), \
                        wakes.shared(task=D, dispatch=None, woke=410000, wait_until=412000, suffix=suffix) as f:
                    claim = f.claim(frame(f.scopes[0]), D+delta)
                    with patch.dict(f.task, status="dispatched", completed_at=None):
                        active = f.evidence(f.observe(claim, 220000))
                        timely = f.evidence(f.observe(claim, D+delta))
                    f.d.update(status="failed", completedAt=iso(START+D)[:-1]+"001Z")
                    end = f.evidence(f.observe(f.duty, 420000))
                    wakes.start(f, at=CUT)
                    self.assertEqual(f.g.check(CUT)["gap_since"], START+D)
                    if delta:
                        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                            f.g.check(CUT+1, originals=[claim, end, active])
                        self.assertEqual(f.g.check(CUT+2)["wake"], "read-original")
                    else:
                        f.g.check(CUT+1, originals=[claim, end, active, timely])
                        if suffix:
                            f.segment.review(CUT+2)
                        self.assertEqual(f.g.check(CUT+2)["gap_since"], START+D+1)
                    self.assertFalse(f.g.sent)

    def test_earlier_loss_limits_the_old_lease_but_does_not_permanently_end_it(self):
        with example(delta=1) as f:
            begin(f)
            with patch.dict(f.d, completedAt=None, status="dispatched", capabilityRevokedAt=iso(START+D)):
                lost = f.evidence(f.observe(f.duty, 420000))
            state = f.g.check(CUT+1, originals=[f.new, f.progress, lost])
            self.assertEqual(state["gap_since"], START+INDEX)
            self.assertIn((START+D, START+D+1), state["gaps"])
            self.assertFalse(f.g.events("dispatch-conflict") or f.g.sent)

    def test_whole_second_witness_and_later_progress_share_the_same_bound(self):
        def coarse(f):
            f.d["completedAt"] = iso(START+D).split(".")[0]+"Z"

        for delta in (-1, 0, 1):
            with self.subTest(delta=delta), example(delta, change=coarse) as f:
                begin(f)
                f.g.check(CUT+1, originals=[f.new, f.progress, f.terminal, f.timely])
                self.assertEqual(f.g.check(CUT+2)["gap_since"], (START+D)//1000*1000+999)
                with patch.dict(f.task, status="dispatched", completed_at=None):
                    narrow = f.evidence(f.observe(f.duty, D))
                if delta < 0:
                    self.assertEqual(f.g.check(CUT+3, originals=[narrow])["gap_since"], START+D)
                else:
                    with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                        f.g.check(CUT+3, originals=[narrow])
                    key, = f.g.check(CUT+4)["pending_dispatches"]
                    with self.assertRaisesRegex(Blocked, "unconfirmed-goal-exit"):
                        f.g.check(CUT+10, originals=[decision(f, key), f.terminal])
                    closed = f.g.check(CUT+11, originals=[decision(f, key), narrow])
                    self.assertEqual(closed["gap_since"], START+D)
                self.assertFalse(f.g.sent)

    def test_rejected_terminal_cannot_be_replaced_or_cleared_by_an_unrelated_original(self):
        with example() as f:
            begin(f)
            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                f.g.check(CUT+1, originals=[f.new, f.terminal])
            key, = f.g.check(CUT+2)["pending_dispatches"]
            with patch.dict(f.d, completedAt=iso(START+D)[:-1]+"0Z"):
                altered = f.evidence(f.observe(f.duty, 420001))
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                f.g.check(CUT+3, originals=[altered])
            with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
                wrong = wire(dict(frame(decision(f, key)[1]), by=f.c["origin"]))
                f.g.check(CUT+10, originals=[f.terminal, (sha256(wrong), wrong)])
            self.assertEqual(f.g.check(CUT+10)["pending_dispatches"], [key])
            self.assertEqual(f.g.check(CUT+10, originals=[f.terminal, decision(f, key)])["gap_since"], START+D)
            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                f.g.check(CUT+11, originals=[f.new])
            self.assertEqual(len(f.g.events("dispatch-conflict")), 1)
            self.assertFalse(f.g.sent)

    def test_a_confirmed_impossible_registration_without_a_live_read_cannot_extend_coverage(self):
        with example() as f:
            begin(f)
            uncertain = f.g.check(CUT+1, originals=[f.new])
            self.assertIn(f.new[0], uncertain["pending_coverage"])
            self.assertFalse(f.g.events("dispatch-conflict"))
            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                f.g.check(CUT+2, originals=[f.terminal])
            key, = f.g.check(CUT+3)["pending_dispatches"]
            state = f.g.check(CUT+10, originals=[decision(f, key), f.terminal])
            self.assertEqual(state["gap_since"], START+D)
            self.assertFalse(state.get("pending_coverage"))
            self.assertFalse(f.g.sent)

    def test_already_observed_exit_does_not_prove_a_different_pre_exit_registration(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), example(-1, suffix=suffix) as f:
                begin(f)
                f.g.check(CUT)
                for ms in (CUT+1, CUT+2):
                    state = f.g.check(ms, originals=[f.new])
                    self.assertIn(f.new[0], state.get("pending_coverage", []))
                    self.assertFalse(f.g.events("dispatch-conflict"))
                late = f.g.check(CUT+3, originals=[f.progress, f.terminal])
                self.assertIn(f.new[0], late["pending_coverage"])
                self.assertIn(f.new[0], f.g.check(CUT+4)["pending_coverage"])
                f.g.check(CUT+5, originals=[f.timely])
                if suffix:
                    f.segment.review(CUT+6)
                self.assertEqual(f.g.check(CUT+6)["gap_since"], START+D)
                self.assertFalse(f.g.sent)
