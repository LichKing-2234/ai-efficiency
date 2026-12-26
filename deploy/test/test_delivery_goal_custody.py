"""A comparison seen while blocked is still a source, never a confirmed effect."""
import unittest
from unittest.mock import patch

import test_delivery_goal_segment_recheck as checks
from delivery import goal, goal_segment as segment
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START, sample, sha = checks.START, checks.sample, checks.sha
setup, rule, contrary = checks.setup, checks.rule, checks.contrary


def launch(f, level="owner"):
    at = 1000 if level == "owner" else 900210
    prior = () if level == "owner" else (f.h.attempt("accepted", message="msg_first"),)
    f.build(at=at, attempts=prior)
    f.accept()
    return 900300 if level == "owner" else 1800200


def hold(f, at):
    wrong = contrary(f)
    with f.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
        f.g.check(at, originals=[wrong])
    return wrong


def missing(f, entry):
    path = f.g.root / "proofs" / frame(entry[1])["proof"][7:]
    saved = path.read_bytes()
    path.unlink()
    try:
        with f.assertRaisesRegex(Blocked, "missing-goal-proof"):
            f.g.check(1201, originals=[entry])
    finally:
        sample.store(path, saved)


def pair(f):
    del f.c["verifier"]
    launch(f)
    return [f.g.record("verifier-bound", 1200, by=f.c["origin"], session=sample.actor(i)) for i in (81, 82)]


class Custody(unittest.TestCase):
    def test_old_lease_and_every_underlying_comparison_are_reserved_for_both_levels(self):
        for level in ("owner", "origin"):
            for key in ("review", "permission", "coverage", "exclusive", "digest", "lease", "endpoint"):
                with self.subTest(level=level, key=key), setup() as f:
                    at = launch(f, level)
                    f.review(at-2, until=at-1, head=sha("past authorization"))
                    self.assertFalse(f.g.check(at-2)["issued"])
                    old = f.g.events("route-seen")[-1]["route"]
                    material = dict(f.bound, review=old["permission"],
                                    digest=f.h.proof(old["permission"].encode()),
                                    lease=f.h.proof(wire(old)), endpoint=f.h.proof(wire(old["owner"])))
                    entry = hold(f, at)
                    head = sha("ruling over stale evidence")
                    rule(f, at+1, head=head, instead={entry[0]: material[key]})
                    with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                        f.watch().reconcile_segment()
                    self.assertEqual(f.watch().segment_status()["pending_inputs"], [entry[0]])
                    f.review(at+2, level, head=head)
                    self.assertEqual(f.g.check(at+2)["wake"], "read-original")
                    self.assertEqual(len(f.g.events("issue")), int(level == "origin"))
                    self.assertFalse(f.g.events("segment-reconciled") or f.g.sent)

    def test_pending_observation_cannot_supply_its_own_or_another_exclusion(self):
        for level in ("owner", "origin"):
            for label in ("source", "raw", "observation", "digest", "companion", "peer"):
                with self.subTest(level=level, label=label), setup() as f:
                    at = launch(f, level)
                    entry = hold(f, at)
                    raw = (f.g.root / "proofs" / frame(entry[1])["proof"][7:]).read_bytes()
                    obs = frame(raw)["observation"]
                    old = f.watch().segment_status()
                    reuse = {"source": obs["source"].encode(), "raw": raw, "observation": wire(obs),
                             "digest": sha256(wire(obs)).encode(), "companion": wire(obs["also"])}
                    if label == "peer":
                        other = contrary(f, -1)
                        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                            f.g.check(at, originals=[other])
                        reuse[label] = wire(obs).rstrip()
                        old = f.watch().segment_status()
                        entry = other
                    head = sha("not an independent exclusion")
                    rule(f, at+1, head=head, keys=[entry[0]], instead={entry[0]: f.h.proof(reuse[label])})
                    with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                        f.watch().reconcile_segment()
                    self.assertEqual(f.watch().segment_status(), old)
                    f.review(at+2, level, head=head)
                    self.assertEqual(f.g.check(at+2)["wake"], "read-original")
                    self.assertFalse(f.g.events("segment-reconciled") or f.g.sent)
                    independent = sha("separate original disposition")
                    rule(f, at+3, head=independent)
                    settled = f.watch().reconcile_segment()
                    self.assertEqual(f.watch().segment_status(), settled)
                    self.assertFalse(settled["pending_inputs"] or f.g.sent)
                    f.review(at+4, level, head=independent)
                    self.assertEqual(f.g.check(at+4)["issued"], [level])
                    self.assertFalse(f.g.check(at+5)["issued"])
                    self.assertEqual(len(f.g.sent), 1)

    def test_each_exclusion_needs_an_independent_original_even_across_rulings(self):
        for split in (False, True):
            with self.subTest(split=split), setup() as f:
                a, b = pair(f)
                with self.assertRaisesRegex(Blocked, "goal-verifier-changed"):
                    f.g.check(1201, originals=[a, b])
                proof = wire(dict(reason="separate review"))
                originals = {a[0]: f.h.proof(proof), b[0]: f.h.proof(proof.rstrip())}
                if split:
                    rule(f, 1202, keys=[a[0]], instead={a[0]: originals.pop(a[0])})
                    f.watch().reconcile_segment()
                position = f.watch().segment_status()
                rule(f, 1203, head=sha("next"), instead=originals)
                with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                    f.watch().reconcile_segment()
                self.assertEqual(f.watch().segment_status(), position)
                rule(f, 1204, head=sha("independent"))
                self.assertFalse(f.watch().reconcile_segment()["pending_inputs"])
                self.assertFalse(f.g.sent)

    def test_ruling_reopens_its_sources_without_consuming_a_later_missing_input(self):
        with setup() as f:
            at = launch(f)
            entry = hold(f, at)
            path = f.g.root / "proofs" / frame(entry[1])["proof"][7:]
            raw = path.read_bytes()
            rule(f, at+1)
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.watch().reconcile_segment()
            self.assertEqual(f.watch().segment_status()["pending_inputs"], [entry[0]])
            sample.store(path, raw)
            settled = f.watch().reconcile_segment()
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.watch().segment_status()
            sample.store(path, raw)
            self.assertEqual(f.watch().segment_status(), settled)
            later = contrary(f, -1)
            other = f.g.root / "proofs" / frame(later[1])["proof"][7:]
            other.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(at+2, originals=[later])
            self.assertEqual(f.watch().segment_status()["pending_inputs"], [later[0]])
            self.assertEqual(f.g.check(at+3)["wake"], "read-original")
            self.assertEqual(len(f.g.events("segment-reconciled")), 1)
            self.assertFalse(f.g.sent)

    def test_head_seen_only_in_the_wait_cannot_rule_or_return_as_an_approval(self):
        for level in ("owner", "origin"):
            for expired in (True, False):
                with self.subTest(level=level, expired=expired), setup() as f:
                    at = launch(f, level)
                    entry = hold(f, at)
                    past, fresh = sha("seen during hold"), sha("independent replacement")
                    f.review(at+1, level, head=past, until=at+2)
                    for _ in range(2):
                        self.assertEqual(f.g.check(at+1+int(expired))["wake"], "read-original")
                    self.assertFalse(f.g.sent or f.g.events("submitted"))
                    rule(f, at+3, head=past)
                    with self.assertRaisesRegex(Blocked, "wrong-goal-ruling"):
                        f.watch().reconcile_segment()
                    self.assertEqual(f.watch().segment_status()["pending_inputs"], [entry[0]])
                    rule(f, at+4, head=fresh)
                    # Read the same current ruling twice before confirming it.
                    self.assertFalse(f.g.check(at+4)["issued"])
                    result = f.watch().reconcile_segment()
                    self.assertEqual(result, f.watch().segment_status())
                    self.assertEqual(result["retired_heads"], sorted((f.h.batch.head, past)))
                    f.review(at+5, level, head=past)
                    self.assertFalse(f.g.check(at+5)["issued"] or f.g.sent)
                    f.review(at+6, level, head=fresh)
                    self.assertEqual(f.g.check(at+6)["issued"], [level])
                    self.assertFalse(f.g.check(at+7)["issued"])
                    self.assertEqual(len(f.g.sent), 1)

    def test_joint_presentations_survive_missing_proof_reopen_order_and_duplicates(self):
        for initial in ("neither", "first", "both"):
            for reverse in (False, True):
                with self.subTest(initial=initial, reverse=reverse), setup() as f:
                    a, b = pair(f)
                    if initial != "neither":
                        missing(f, a)
                    if initial == "both":
                        missing(f, b)
                    together = [b, a, b] if reverse else [a, b]
                    with self.assertRaisesRegex(Blocked, "goal-verifier-changed"):
                        f.g.check(1202, originals=together)
                    held = f.watch().segment_status()
                    for entry in (a, b, a):
                        with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                            f.g.check(1203, originals=[entry])
                        self.assertEqual(held, f.watch().segment_status())
                    self.assertEqual(held["pending_inputs"], sorted((a[0], b[0])))
                    self.assertEqual(len(f.g.events("facts")), 1)
                    unrelated = f.g.record("stage-done", 1203, stage="verify")
                    f.g.check(1204, originals=[unrelated])
                    self.assertIn(unrelated[0], f.g.events("facts")[-1])
                    rule(f, 1205, keys=[b[0]])
                    self.assertEqual(f.watch().reconcile_segment()["pending_inputs"], [a[0]])
                    f.g.check(1206, originals=[a])
                    self.assertFalse(f.watch().segment_status()["pending_inputs"])
                    with self.assertRaisesRegex(Blocked, "excluded-goal-input"):
                        f.g.check(1206, originals=[b])
                    self.assertEqual(sum(a[0] in g for g in f.g.events("facts")), 1)
                    self.assertFalse(f.g.sent)

    def test_separate_pending_exclusive_bindings_do_not_self_resolve_on_reopen(self):
        # Older logs could preserve two one-item checkpoints after a joint refusal.
        with setup() as f:
            a, b = pair(f)
            missing(f, a)
            missing(f, b)
            for item in (a, b):
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    f.g.check(1202, originals=[item])
            self.assertEqual(len(f.g.events("facts")), 1)
            self.assertEqual(f.watch().segment_status()["pending_inputs"], sorted((a[0], b[0])))
            rule(f, 1203, keys=[a[0]])
            f.watch().reconcile_segment()
            f.g.check(1204, originals=[b])
            self.assertFalse(f.watch().segment_status()["pending_inputs"] or f.g.sent)

    def test_a_crash_after_the_joint_checkpoint_preserves_the_full_group(self):
        with setup() as f:
            a, b = pair(f)
            missing(f, a)
            append = goal.append

            def interrupt(log, name, data, **kwargs):
                append(log, name, data, **kwargs)
                if name == "segment-input":
                    raise InterruptedError

            with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
                f.g.check(1202, originals=[a, b])
            self.assertEqual(set(f.g.events("segment-input")[-1]), {a[0], b[0]})
            before = f.watch().segment_status()
            for item in (a, b):
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    f.g.check(1203, originals=[item])
            self.assertEqual(before, f.watch().segment_status())
            with self.assertRaisesRegex(Blocked, "goal-verifier-changed"):
                f.g.check(1204, originals=[b, a])
            self.assertEqual(before, f.watch().segment_status())
            stop = f.g.record("cancelled", 1205, target=f.c["target"])
            self.assertEqual(f.g.check(1205, originals=[stop])["closed"], "cancelled")
            self.assertFalse(f.g.sent)

    def test_overlapping_batches_cannot_be_split_by_disproving_only_the_bridge(self):
        with setup() as f:
            a, b = pair(f)
            c = f.g.record("stage-done", 1200, stage="verify")
            with self.assertRaisesRegex(Blocked, "goal-verifier-changed"):
                f.g.check(1201, originals=[a, b])
            with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                f.g.check(1202, originals=[b, c])
            rule(f, 1203, keys=[b[0]])
            f.watch().reconcile_segment()
            for item in (a, c):
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    f.g.check(1204, originals=[item])
            f.g.check(1205, originals=[c, a])
            self.assertEqual(set(f.g.events("facts")[-1]), {a[0], c[0]})
            self.assertFalse(f.g.sent)

    def test_missing_old_comparison_requires_the_same_original_for_review_and_reopen(self):
        with setup() as f:
            at = launch(f)
            f.review(at-10, head=sha("prior"))
            f.g.check(at-10)
            prior = f.g.events("route-seen")[-1]["route"]
            path = f.g.root / "proofs" / prior["permission"][7:]
            old = path.read_bytes()
            hold(f, at)
            fresh = sha("new review")
            rule(f, at+1, head=fresh)
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.watch().reconcile_segment()
            sample.store(path, old)
            result = f.watch().reconcile_segment()
            self.assertIn(sha("prior"), result["retired_heads"])
            f.review(at+2, "owner", head=fresh)
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(at+2)
            self.assertFalse(f.g.sent)
            sample.store(path, old)
            self.assertEqual(f.g.check(at+2)["issued"], ["owner"])
            self.assertFalse(f.g.check(at+2)["issued"])

    def test_explicit_failure_after_route_seen_never_means_the_head_was_unused_or_the_notice_was_sent(self):
        with setup() as f:
            at = launch(f)
            hold(f, at)
            old = sha("interrupted approval")
            f.review(at+1, "owner", head=old)
            with patch.object(segment, "authorized", side_effect=Blocked("interrupted")):
                state = f.g.check(at+1)
            self.assertFalse(state["issued"] or f.g.events("issue"))
            rule(f, at+2, head=old)
            with self.assertRaisesRegex(Blocked, "wrong-goal-ruling"):
                f.watch().reconcile_segment()
            rule(f, at+3)
            f.watch().reconcile_segment()
            f.review(at+4, "owner", head=old)
            self.assertEqual(f.g.check(at+4)["wake"], "read-original")
            self.assertFalse(f.g.sent or f.g.events("received"))

    def test_pending_group_does_not_block_evidence_for_an_independent_ended_worker(self):
        with setup() as f:
            del f.c["verifier"]
            independent, live = f.activity(9, 220, None, observed=250, fresh=1800)
            f.build(extra=[independent], observations=[live])
            f.accept()
            a, b = [f.g.record("verifier-bound", 1200, by=f.c["origin"], session=sample.actor(i)) for i in (81, 82)]
            missing(f, a)
            with self.assertRaisesRegex(Blocked, "goal-verifier-changed"):
                f.g.check(1202, originals=[a, b])
            f.g.exit(9, 1250)
            ended = checks.access.project(f.c, independent[1], *f.g.workers["ctx_9"], START+1300, START+1900)
            terminal = checks.evidence(f, ended)
            f.g.check(1400, originals=[terminal])
            self.assertIn(terminal[0], f.g.events("facts")[-1])
            rule(f, 1500, keys=[a[0]])
            f.watch().reconcile_segment()
            f.g.check(1501, originals=[b])
            f.review(1502, head=sha("newly confirmed"))
            self.assertEqual(f.g.check(1502)["gap_since"], START+1250)
            self.assertFalse(f.g.sent)

    def test_seen_but_stale_or_contradictory_lease_cannot_be_resurrected(self):
        for delta in (-1, 0):
            with self.subTest(delta=delta), setup() as f:
                at = launch(f)
                hold(f, at)
                rejected = sha("seen but unusable")
                f.review(at+1+delta, "owner", head=rejected)
                stale = f.lease.read_bytes()
                f.review(at+1, "owner", head=sha("seen during review"))
                self.assertFalse(f.g.check(at+1)["issued"])
                current = f.watch().segment_status()
                sample.store(f.lease, stale, replace=True)
                for _ in range(2):
                    self.assertEqual(f.g.check(at+2)["wake"], "read-original")
                self.assertEqual(f.watch().segment_status(), current)
                rule(f, at+3)
                reviewed = f.watch().reconcile_segment()
                self.assertIn(rejected, reviewed["retired_heads"])
                f.review(at+4, "owner", head=rejected)
                self.assertFalse(f.g.check(at+4)["issued"] or f.g.sent)
                f.review(at+5, "owner", head=sha("genuinely new"))
                self.assertEqual(f.g.check(at+5)["issued"], ["owner"])
