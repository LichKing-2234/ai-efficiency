"""Reopen the same anonymous ledger across missing sources and independent rulings."""
import json
import unittest
from unittest.mock import patch

import test_delivery_goal_custody as custody
import test_delivery_goal_progress as progress
from delivery import goal, goal_segment as segment, orca
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START, CUT, D = progress.START, progress.CUT, progress.D


def challenge(f):
    progress.begin(f)
    f.g.check(CUT+1, originals=[f.new, f.progress])
    with f.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
        f.g.check(CUT+2, originals=[f.terminal])
    key, = f.g.check(CUT+3)["pending_dispatches"]
    return key


def revoked(f):
    f.d["capabilityRevokedAt"] = progress.iso(START+100000)


def prior_review(f, level, *, stale=False):
    at = custody.launch(f, level)
    f.review(at-3, head=custody.sha("prior"), until=at if not stale else None)
    previous = dict(f.bound)
    if stale:
        prior = f.lease.read_bytes()
        f.review(at-2, head=custody.sha("other"))
        f.g.check(at-2)
        custody.sample.store(f.lease, prior, replace=True)
    f.g.check(at-1)
    return at, previous, custody.hold(f, at)


def line(f, kind):
    events = (f.g.root / "continuity" / "events").read_bytes().splitlines(keepends=True)
    return next(raw for raw in reversed(events) if json.loads(raw)["action"] == kind)


class Evidence(unittest.TestCase):
    def test_original_manifest_journal_and_its_contents_cannot_review_themselves(self):
        for limited in (False, True):
            for source in ("manifest", "binding", "event", "projection", "payload"):
                with self.subTest(limited=limited, source=source), progress.example(suffix=limited) as f:
                    key = challenge(f)
                    raw = f.segment.raw if limited else f.h.raw
                    event = line(f, "dispatch-conflict")
                    proof = {"manifest": raw, "binding": f.h.keyfile.read_bytes(), "event": event,
                             "projection": f.end, "payload": wire(frame(event)["data"])}[source]
                    reuse = progress.decision(f, key, proof=f.h.proof(proof))
                    with self.assertRaisesRegex(Blocked, "wrong-goal-review|reused-goal-proof"):
                        f.g.check(CUT+10, originals=[reuse, f.terminal])
                    self.assertEqual(f.g.check(D+900000)["pending_dispatches"], [key])
                    self.assertFalse(f.g.sent)

    def test_dispatch_review_cannot_use_another_pending_native_read(self):
        for limited in (False, True):
            for kind in ("source", "observation", "independent"):
                with self.subTest(limited=limited, kind=kind), progress.example(suffix=limited, extra=True) as f:
                    key = challenge(f)
                    f.g.exit(9, CUT+4)
                    raw = f.observe(f.additional, CUT+5)
                    peer = f.evidence(raw)
                    write = goal.append

                    def interrupt(log, action, data, **options):
                        write(log, action, data, **options)
                        if action == "segment-input":
                            raise InterruptedError

                    with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
                        f.g.check(CUT+6, originals=[peer])
                    obs = frame(raw)["observation"]
                    proof = {"source": obs["source"].encode(), "observation": wire(obs),
                             "independent": b"independent exit confirmation"}[kind]
                    decision = progress.decision(f, key, proof=f.h.proof(proof))
                    if kind == "independent":
                        f.g.check(CUT+10, originals=[decision, f.terminal])
                        current = f.g.check(CUT+11)
                        self.assertFalse(current.get("pending_dispatches"))
                        self.assertEqual(current.get("segment", current)["pending_inputs"], [peer[0]])
                    else:
                        with self.assertRaisesRegex(Blocked, "wrong-goal-review|reused-goal-proof"):
                            f.g.check(CUT+10, originals=[decision, f.terminal])
                        self.assertEqual(f.g.check(CUT+11)["pending_dispatches"], [key])
                    self.assertFalse(f.g.sent)

    def test_confirmed_exit_must_include_each_original_field_by_its_own_clock(self):
        for limited in (False, True):
            for delta in (None, 1, -1, "precision"):
                with self.subTest(limited=limited, delta=delta), progress.example(suffix=limited, change=revoked) as f:
                    key = challenge(f)
                    if delta is None:
                        del f.d["capabilityRevokedAt"]
                    elif delta == "precision":
                        f.d["capabilityRevokedAt"] = f.d["capabilityRevokedAt"][:-1]+"0Z"
                    else:
                        f.d["capabilityRevokedAt"] = progress.iso(START+100000+delta)
                    altered = f.evidence(f.observe(f.duty, 420001))
                    confirm = progress.decision(f, key)
                    with self.assertRaisesRegex(Blocked, "unconfirmed-goal-exit|conflicting-goal-clock"):
                        f.g.check(CUT+10, originals=[confirm, altered])
                    self.assertEqual(f.g.check(CUT+11)["pending_dispatches"], [key])
                    if limited:
                        # The original comparison and the real terminal are still required.
                        custody.rule(f.segment, CUT+12, keys=[altered[0]])
                        f.segment.watch().reconcile_segment()
                    f.g.check(CUT+13, originals=[f.terminal, confirm])
                    if limited:
                        f.segment.review(CUT+14, head=custody.sha("another independently checked source"))
                    self.assertEqual(f.g.check(CUT+14)["gap_since"], START+100000)
                    self.assertFalse(f.g.sent)

    def test_separate_originals_may_correspond_to_the_same_complete_snapshot(self):
        for limited in (False, True):
            for reverse in (False, True):
                with self.subTest(limited=limited, reverse=reverse), progress.example(
                        suffix=limited, change=revoked) as f:
                    key = challenge(f)
                    with patch.dict(f.d, capabilityRevokedAt=None):
                        done = f.evidence(f.observe(f.duty, 420001))
                    with patch.dict(f.d, completedAt=None, status="dispatched"), \
                            patch.dict(f.task, completed_at=None, status="dispatched"):
                        loss = f.evidence(f.observe(f.duty, 420002))
                    group = [progress.decision(f, key), done, loss]
                    state = f.g.check(CUT+10, originals=group[::-1] if reverse else group)
                    if limited:
                        # Equivalent clocks cannot settle the original limited
                        # input by omission. Re-present its identical bytes.
                        self.assertEqual(state["segment"]["pending_inputs"], [f.terminal[0]])
                        self.assertEqual(state["wake"], "read-original")
                        f.g.check(CUT+10, originals=[f.terminal])
                        f.segment.review(CUT+11)
                    current = f.g.check(CUT+11, originals=group)
                    self.assertEqual(current["gap_since"], START+100000)
                    self.assertFalse(current.get("pending_dispatches") or current["issued"])
                    if limited:
                        f.segment.review(1000000, "owner", 100000)
                    self.assertEqual(f.g.check(1000000)["issued"], ["owner"])
                    self.assertFalse(f.g.check(1000001)["issued"])

    def test_full_dispatch_decision_losing_its_original_at_submission_is_not_replayed(self):
        with progress.example() as f:
            key = challenge(f)
            proof = f.h.proof(b"independent comparison of the earlier exit")
            decision = progress.decision(f, key, proof=proof)
            f.g.check(CUT+10, originals=[decision, f.terminal])
            path = f.g.root / "proofs" / proof[7:]
            saved = path.read_bytes()

            def adapter(ctx, name, args, **kwargs):
                if args[1] == "send":
                    path.unlink()
                    kwargs["issue"]()
                    self.fail("send passed with a missing original")
                return f.g.invoke(ctx, name, args, **kwargs)

            with patch.object(orca, "invoke", side_effect=adapter), self.assertRaisesRegex(
                    Blocked, "missing-goal-proof"):
                f.g.check(D+900000)
            self.assertFalse(f.g.sent)
            self.assertEqual(len(f.g.events("suppressed")), 1)
            custody.sample.store(path, saved)
            self.assertFalse(f.g.check(D+900001)["issued"] or f.g.sent)

    def test_missing_peer_or_crash_preserves_the_whole_submission_until_checked(self):
        for limited in (False, True):
            for mode in ("missing", "reverse", "crash"):
                with self.subTest(limited=limited, mode=mode), progress.example(suffix=limited) as f:
                    progress.begin(f)
                    f.g.check(CUT+1, originals=[f.new])
                    blocked = f.g.record("blocked", CUT+1, stage="verify", reason="dependency",
                                         resolver=progress.wakes.actor(7), condition="original")
                    group = [f.terminal, blocked]
                    path = f.g.root / "proofs" / frame(blocked[1])["proof"][7:]
                    if mode == "crash":
                        write = goal.append

                        def interrupt(log, action, data, **options):
                            write(log, action, data, **options)
                            if action == "segment-input":
                                raise InterruptedError

                        with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
                            f.g.check(CUT+2, originals=group)
                    else:
                        saved = path.read_bytes()
                        path.unlink()
                        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                            f.g.check(CUT+2, originals=group[::-1] if mode == "reverse" else group)
                        custody.sample.store(path, saved)
                    f.g.check(CUT+3, originals=[f.progress])
                    for at in (CUT+4, 1300001, 2200000):
                        state = f.g.check(at, "before-return")
                        pending = state["segment"] if limited else state
                        self.assertEqual(pending["pending_inputs"], sorted((f.terminal[0], blocked[0])))
                        self.assertEqual((state["wake"], state["gap_since"], state["can_return"]),
                                         ("read-original", None, False))
                        self.assertFalse(f.g.sent or state["missed"])
                    for member in group:
                        with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                            f.g.check(2200000, originals=[member])
                    with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                        f.g.check(2200001, originals=group[::-1])
                    key, = f.g.check(2200002)["pending_dispatches"]
                    confirm = progress.decision(f, key, 2200003)
                    f.g.check(2200003, originals=[*group, confirm])
                    if limited:
                        f.segment.review(2200004)
                    self.assertFalse(f.g.sent)
                    repaired = f.g.check(2200004)
                    if not limited:
                        self.assertEqual(repaired["issued"], ["owner", "origin"])
                    self.assertEqual(repaired["gap_since"], START+D)
                    self.assertFalse(f.g.check(2200005)["issued"])

    def test_witnessed_original_log_records_cannot_exclude_a_conflict(self):
        for level in ("owner", "origin"):
            for kind in ("route-seen", "route-stale", "check", "segment-input"):
                with self.subTest(level=level, kind=kind), custody.setup() as f:
                    at, _, entry = prior_review(f, level, stale=kind == "route-stale")
                    original = line(f, kind)
                    custody.rule(f, at+1, instead={entry[0]: f.h.proof(original)})
                    with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                        f.watch().reconcile_segment()
                    self.assertEqual(f.watch().segment_status()["pending_inputs"], [entry[0]])
                    self.assertFalse(f.g.sent or f.g.events("segment-reconciled"))

    def test_earlier_review_missing_without_a_ruling_still_stops_a_new_prompt(self):
        with custody.setup() as f:
            at = custody.launch(f)
            f.review(at-2, until=at-1)
            f.g.check(at-2)
            path = f.g.root / "proofs" / f.bound["coverage"][7:]
            old = path.read_bytes()
            f.review(at, "owner")
            path.unlink()
            for ms in (at, at+1):
                self.assertEqual(f.g.check(ms)["wake"], "read-original")
                self.assertFalse(f.g.sent or f.g.events("issue"))
            custody.sample.store(path, old)
            self.assertEqual(f.g.check(at+2)["issued"], ["owner"])
            self.assertFalse(f.g.check(at+3)["issued"])

    def test_full_pending_batch_does_not_erase_another_worker_or_claim_a_late_gap(self):
        with progress.example(extra=True) as f:
            progress.begin(f)
            f.g.check(CUT+1, originals=[f.new, f.progress])
            other = f.g.record("blocked", CUT+1, stage="verify", reason="dependency",
                               resolver=progress.wakes.actor(7), condition="review")
            (f.g.root / "proofs" / frame(other[1])["proof"][7:]).unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(CUT+2, originals=[other, f.terminal])
            state = f.g.check(CUT+3, "before-return")
            self.assertEqual(state["active"], [f.additional[0]])
            self.assertEqual(goal.summary(state)["pending_inputs"], 2)
            self.assertFalse(state["can_return"] or f.g.sent)
            close = f.g.record("cancelled", 2300000, target=f.c["target"])
            stopped = f.g.check(2300001, originals=[close])
            self.assertEqual((stopped["closed"], stopped["wake"]), ("cancelled", "read-original"))
            self.assertFalse(stopped["missed"] or f.g.sent)

    def test_stale_comparison_before_the_first_import_is_a_witness_only(self):
        with custody.setup() as f:
            f.build()
            old = f.lease.read_bytes()
            f.review(1001, cursor=sha256(f.raw))
            current = f.lease.read_bytes()
            with patch.object(segment, "authorized", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                f.accept()
            custody.sample.store(f.lease, old, replace=True)
            with self.assertRaisesRegex(Blocked, "stale-goal-route"):
                f.accept()
            self.assertFalse(f.g.events("handover"))
            custody.sample.store(f.lease, current, replace=True)
            self.assertEqual(f.accept(), f.accept())
            self.assertEqual([len(f.g.events(name)) for name in ("route-seen", "route-stale", "handover")],
                             [1, 1, 1])
            self.assertFalse(f.g.sent)

    def test_archived_review_needs_its_three_originals_even_after_expiry(self):
        for level in ("owner", "origin"):
            for name in ("coverage", "permission", "exclusive"):
                for when in ("ruling", "reopen", "send"):
                    with self.subTest(level=level, name=name, when=when), custody.setup() as f:
                        at, prior, _ = prior_review(f, level)
                        head = custody.sha("new independent finding")
                        custody.rule(f, at+1, head=head)
                        path = f.g.root / "proofs" / prior[name][7:]
                        saved = path.read_bytes()
                        if when == "ruling":
                            path.unlink()
                            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                                f.watch().reconcile_segment()
                            self.assertFalse(f.g.events("segment-reconciled"))
                            custody.sample.store(path, saved)
                        f.watch().reconcile_segment()
                        f.review(at+2, level, head=head)
                        if when != "ruling":
                            if when == "send":
                                f.r.before = path.unlink
                            else:
                                path.unlink()
                            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                                f.g.check(at+2)
                            self.assertFalse(f.g.sent)
                            custody.sample.store(path, saved)
                            f.r.before = lambda: None
                        self.assertEqual(f.g.check(at+3)["issued"], [] if when == "send" else [level])
                        self.assertFalse(f.g.check(at+4)["issued"])
                        self.assertEqual(len(f.g.events("suppressed")), int(when == "send"))
                        self.assertEqual(len(f.g.sent), int(when != "send"))
