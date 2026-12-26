"""An independently checked suffix. All parties, returned bytes and effects are synthetic."""
import subprocess
import sys
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_segment as limited
from delivery import goal, goal_access as access, goal_handover as transfer, goal_segment as segment
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START, sha = sample.START, sample.sha


@contextmanager
def setup():
    f = limited.Limited()
    f.setUp()
    try:
        yield f
    finally:
        f.doCleanups()


def evidence(f, observation):
    f.h.proof(observation)
    row = transfer.observation(observation)
    return sha256(row), row


def prepared(f, prior="accepted"):
    extra = dict(message="msg_previous") if prior == "accepted" else {}
    previous = f.h.attempt(prior, request="req_previous", **extra)
    f.build(at=900210, attempts=[previous])
    first = f.accept()
    f.review(1800200, "origin")
    return first


def recovery(f, *, start=895200, end=None):
    work, obs = f.activity(9, start, end, fresh=2100000)
    return work, evidence(f, obs)


def contrary(f, delta=1):
    work = f.args["originals"][0]
    f.g.exit(8, 200+delta)
    obs = access.project(f.c, work[1], *f.g.workers["ctx_8"], START+900211, START+1800300)
    return evidence(f, obs)


def rule(f, elapsed, *, keys=None, head=None, cursor=None, instead=None, role=None):
    """Custody's own comparison. The observer never chooses a replacement record."""
    position = f.watch().segment_status()
    cursor = cursor or position["cursor"]
    head = head or sha("another independently checked source")
    keys = position["pending_inputs"] if keys is None else keys
    excluded = {key: f.h.proof(wire(dict(ref=key, original="separate source review"))) for key in keys}
    if instead:
        excluded.update(instead)
    raw = segment.reconciliation(f.c, f.raw, head=head, cursor=cursor, at=START+elapsed, excluded=excluded)
    proofs = f.originals(segment.CURRENT_PROOFS, elapsed)
    proofs["coverage"] = f.h.proof(raw)
    with patch.object(f, "originals", return_value=proofs):
        f.review(elapsed, role, cursor=cursor, head=head)
    return excluded


class Recheck(unittest.TestCase):
    def test_assignment_approval_and_their_digests_do_not_prove_business_output(self):
        for label in ("assignment", "mapping", "permission", "endpoint", "observation", "authority", "claim-text",
                      "claim-hex", "assignment-no-lf", "claim-proof", "original", "spec", "coverage"):
            with self.subTest(label=label), setup() as f:
                work, obs = f.activity(8, 100, None, observed=200, fresh=3000)
                raw = dict(assignment=work[1], mapping=wire(f.r.approval), permission=b"external authority",
                           endpoint=b"origin bot", observation=obs, authority=b"owner bot", original=b"exercise the synthetic target",
                           spec=f.g.workers["ctx_8"][0]["spec"].encode(), coverage=b"independently verified source coverage")
                raw.update({"claim-text": work[0].encode(), "claim-hex": work[0][7:].encode()+b"\n",
                            "assignment-no-lf": work[1].rstrip(),
                            "claim-proof": (f.g.root/"proofs"/frame(work[1])["proof"][7:]).read_bytes()})
                f.build(duty=(work, obs), progress=dict(source=f.h.proof(raw[label])))
                (f.g.root/"proofs"/sha256(b"verified work output")[7:]).unlink()
                for _ in range(2):
                    with self.assertRaisesRegex(Blocked, "unproved-goal-recovery"):
                        f.accept()
                self.assertFalse(f.g.events("handover") or f.g.events("issue") or f.g.sent)

    def test_endpoint_and_inner_observation_bytes_are_control_evidence(self):
        for label in ("owner", "origin", "lease", "observation"):
            for form in ("wire", "body", "digest"):
                with self.subTest(label=label, form=form), setup() as f:
                    duty = f.activity(8, 100, 200)
                    if label == "observation":
                        raw = wire(frame(duty[1])["observation"])
                    elif label == "lease":
                        raw = f.r.capture("origin", 1000)
                    else:
                        raw = f.r.capture(label, 10 if label == "owner" else 12)
                        self.assertEqual(raw, wire(f.r.approval[label]))
                    source = {"wire": raw, "body": raw.rstrip(), "digest": sha256(raw).encode()}[form]
                    f.build(duty=duty, progress=dict(source=f.h.proof(source)))
                    if label == "lease":
                        self.assertEqual(raw, wire(frame(f.lease.read_bytes())["origin"]))
                    for _ in range(2):
                        with self.assertRaisesRegex(Blocked, "unproved-goal-recovery"):
                            f.accept()
                    self.assertFalse(f.g.events("handover") or f.g.events("issue") or f.g.sent)

    def test_a_later_lease_cannot_turn_its_endpoint_into_work(self):
        with setup() as f:
            endpoint = f.r.capture("owner", 900200)
            f.build(progress=dict(source=f.h.proof(endpoint)))
            first = f.accept()
            f.review(900200, "owner")
            self.assertEqual(endpoint, wire(frame(f.lease.read_bytes())["owner"]))
            for at in (900200, 900201):
                self.assertEqual(f.g.check(at)["wake"], "read-original")
                self.assertFalse(f.g.events("issue") or f.g.sent)
            # The rejected lease never granted a prompt. A new comparison
            # with independent endpoints can still authorize the same gap.
            f.review(900202, "owner")
            self.assertEqual(f.accept(), first)
            self.assertEqual(f.g.check(900202)["issued"], ["owner"])
            self.assertEqual(len(f.g.sent), 1)

    def test_late_reuse_of_an_output_as_control_evidence_is_not_admitted(self):
        with setup() as f:
            f.build()
            f.accept()
            f.review(900200, "owner")
            raw = wire(dict(frame(f.g.worker(9, 800000)[1]), proof=sha256(b"verified work output")))
            with self.assertRaisesRegex(Blocked, "unproved-goal-recovery"):
                f.g.check(900200, originals=[(sha256(raw), raw)])
            pending = f.watch().segment_status()["pending_inputs"]
            self.assertEqual(pending, [sha256(raw)])
            self.assertEqual(len(f.g.events("facts")), 1)
            self.assertEqual(f.g.check(900201)["wake"], "read-original")
            self.assertFalse(f.g.sent or f.g.events("issue"))

    def test_current_control_evidence_cannot_double_as_the_business_original(self):
        for field in ("permission", "coverage", "exclusive"):
            with self.subTest(field=field), setup() as f:
                f.build()
                f.accept()
                proofs = f.originals(segment.CURRENT_PROOFS, 900200)
                proofs[field] = sha256(b"verified work output")
                with patch.object(f, "originals", return_value=proofs):
                    f.review(900200, "owner")
                self.assertEqual(f.g.check(900200)["wake"], "read-original")
                self.assertFalse(f.g.sent or f.g.events("issue"))
                f.review(900201, "owner")
                self.assertEqual(f.g.check(900201)["issued"], ["owner"])

    def test_same_or_new_instance_cannot_spend_the_pre_conflict_review(self):
        for reverse in (False, True):
            for kind in ("claim", "forward", "backward"):
                with self.subTest(reverse=reverse, kind=kind), setup() as f:
                    first = prepared(f)
                    instance = f.watch()
                    old = instance.segment_status()
                    if kind == "claim":
                        entries, reason = recovery(f), "conflicting-goal-attempt"
                    else:
                        entries, reason = [contrary(f, 1 if kind == "forward" else -1)], "conflicting-goal-clock"
                    if reverse:
                        entries = list(reversed(entries))
                    for call in (instance, f.watch()):
                        with self.assertRaisesRegex(Blocked, reason):
                            call.check("resume", originals=entries)
                        self.assertEqual(call.check("resume")["issued"], [])
                    current = f.watch().segment_status()
                    self.assertNotEqual(current["cursor"], old["cursor"])
                    self.assertEqual(current["pending_inputs"], sorted(k for k, _ in entries))
                    self.assertEqual(f.accept(), first)
                    self.assertEqual(len(f.g.events("segment-input")), 1)
                    self.assertEqual(len(f.g.events("facts")), 1)
                    for offset, head in enumerate((f.h.batch.head, sha("other"))):
                        f.review(1800201+offset, "origin", head=head)
                        state = f.g.check(1800201+offset, "before-return")
                        self.assertEqual((state["wake"], state["can_return"], state["gap_since"]),
                                         ("read-original", False, None))
                        self.assertFalse(state["issued"] or state["missed"])
                    self.assertEqual(len(f.g.events("issue")), 1)
                    self.assertEqual(len(f.g.events("receipt")), 1)
                    self.assertFalse(f.g.sent or f.g.events("submitted"))

    def test_reversal_split_and_missing_original_then_valid_recovery(self):
        for missing in ("observation-first", "proof", "normal"):
            with self.subTest(missing=missing), setup() as f:
                prepared(f)
                claim, observation = recovery(f, start=900300, end=900400)
                if missing == "proof":
                    path = f.g.root / "proofs" / frame(observation[1])["proof"][7:]
                    saved = path.read_bytes()
                    path.unlink()
                    with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                        f.g.check(1800200, originals=[claim, observation])
                    self.assertEqual(f.g.check(1800200)["wake"], "read-original")
                    sample.store(path, saved)
                if missing == "observation-first":
                    with self.assertRaisesRegex(Blocked, "wrong-goal-projection"):
                        f.g.check(1800200, originals=[observation])
                    self.assertEqual(f.g.check(1800200)["wake"], "read-original")
                state = f.g.check(1800201, originals=[observation, claim, claim])
                self.assertFalse(state["issued"] or state["segment"]["pending_inputs"])
                self.assertTrue(state["segment"]["pending"])
                self.assertFalse(f.g.sent)
                f.review(1800202)
                state = f.g.check(1800202)
                self.assertEqual(state["gap_since"], START+900400)
                self.assertFalse(state["missed"] or state["issued"])
                f.review(1800400, "owner", 900400)
                self.assertEqual(f.g.check(1800400)["issued"], ["owner"])
                self.assertFalse(f.g.check(1800401, originals=[claim, observation])["issued"])
                self.assertEqual(len(f.g.sent), 1)

    def test_no_partial_promotion_and_only_independent_disposition_can_release(self):
        with setup() as f:
            prepared(f)
            entries = recovery(f)
            with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
                f.g.check(1800200, originals=entries)
            for item in entries:
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    f.g.check(1800201, originals=[item])
            self.assertEqual(len(f.g.events("facts")), 1)
            old = f.watch().segment_status()
            self.assertEqual(old["pending_inputs"], sorted(k for k, _ in entries))
            f.review(1800202)
            with self.assertRaises(Blocked):
                f.watch().reconcile_segment()
            rule(f, 1800203, role="origin")
            with self.assertRaises(Blocked):
                f.watch().reconcile_segment()
            self.assertEqual(f.g.check(1800203)["issued"], [])
            with self.assertRaises(Blocked):
                rule(f, 1800204, head=f.h.batch.head)
            rule(f, 1800205, keys=[sha("wrong original")])
            with self.assertRaises(Blocked):
                f.watch().reconcile_segment()
            rule(f, 1800206, cursor=sha("old cursor"))
            with self.assertRaises(Blocked):
                f.watch().reconcile_segment()
            proof_head = sha("new source for the conflicting proof")
            rule(f, 1800207, head=proof_head, instead={entries[0][0]: frame(entries[0][1])["proof"]})
            with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                f.watch().reconcile_segment()
            self.assertFalse(f.g.events("segment-reconciled") or f.g.sent)
            new = sha("confirmed independent head")
            ruling = rule(f, 1800208, head=new)
            current = f.watch().reconcile_segment()
            self.assertNotEqual(current["cursor"], old["cursor"])
            self.assertFalse(current["pending_inputs"])
            self.assertEqual(current["retired_heads"], sorted(
                (f.h.batch.head, sha("another independently checked source"), proof_head)))
            self.assertEqual(len(f.g.events("segment-reconciled")), 1)
            self.assertEqual(f.g.check(1800208)["wake"], "read-original")
            with self.assertRaises(Blocked):
                f.watch().reconcile_segment()
            # A replacement authorization over the known obsolete source head still cannot send.
            f.review(1800209, "origin")
            self.assertFalse(f.g.check(1800209)["issued"] or f.g.sent)
            f.review(1800210, "origin", head=new)
            with self.assertRaisesRegex(Blocked, "excluded-goal-input"):
                f.g.check(1800210, originals=entries)
            name = next(iter(ruling.values()))
            path = f.g.root / "proofs" / name[7:]
            raw = path.read_bytes()
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(1800210)
            sample.store(path, raw)
            self.assertEqual(f.g.check(1800210)["issued"], ["origin"])
            self.assertFalse(f.g.check(1800211)["issued"])
            self.assertEqual(len(f.g.events("facts")), 1)
            self.assertEqual(len(f.g.sent), 1)

    def test_cancellation_survives_dispute_and_reconciliation_does_not_send(self):
        with setup() as f:
            prepared(f)
            with self.assertRaises(Blocked):
                f.g.check(1800200, originals=[contrary(f)])
            terminal = f.g.record("cancelled", 1800200, target=f.c["target"])
            state = f.g.check(1800200, originals=[terminal])
            self.assertEqual((state["closed"], state["missed"]), ("cancelled", []))
            rule(f, 1800201)
            f.watch().reconcile_segment()
            f.review(1800202, head=sha("another independently checked source"))
            audited = f.g.check(1800202)
            self.assertEqual((audited["closed"], audited["missed"]), ("cancelled", []))
            self.assertFalse(f.g.sent or f.g.events("submitted"))
            self.assertEqual(len(f.g.events("receipt")), 1)

    def test_unknown_local_issue_is_lookup_only_even_when_the_conflict_is_disproved(self):
        with setup() as f:
            f.build()
            f.accept()
            f.review(900200, "owner")
            f.r.reply = lambda *a: SimpleNamespace(returncode=1, stdout=b"")
            key, = f.g.check(900200)["unresolved"]
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                f.g.check(1800200, originals=[contrary(f)])
            rule(f, 1800201)
            f.watch().reconcile_segment()
            f.review(1800202, "origin", head=sha("another independently checked source"))
            self.assertEqual(f.g.check(1800202)["unresolved"], [key])
            self.assertEqual(len(f.g.sent), 1)
            f.r.record(f.g.events("issue")[0], f.r.results["owner"])
            self.assertFalse(f.watch().recover(key)["duplicate"])
            self.assertTrue(f.watch().recover(key)["duplicate"])
            self.assertFalse(f.g.check(1800203)["issued"])
            self.assertEqual(len(f.g.sent), 1)
            self.assertFalse(f.g.events("received") or f.g.events("handled"))

    def test_crash_at_the_input_commit_and_during_check_cannot_use_the_old_approval(self):
        program = """
import os, sys
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
from delivery import goal, orca
from delivery.flow import frame,wire
payload=frame(sys.stdin.buffer.read())
def invoke(ctx,name,args,**kw):
    assert args[1] in ("dispatch-show","worker-show")
    return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True,result=payload["ports"][args[1]])))
orca.invoke=invoke
goal.now_ms=lambda:payload["at"]
watch=goal.Goal(sys.argv[2],sys.argv[3])
saved=goal.append
def append(log,action,data,**kw):
    saved(log,action,data,**kw)
    if action == sys.argv[4]:
        os._exit(48)
goal.append=append
if sys.argv[4]=="attempts":
    goal.transfer.verify_attempts=lambda *a:os._exit(48)
originals=[(ref,wire(row)) for ref,row in payload["entries"]]
state=watch.check("resume",originals=originals)
assert state["wake"]=="read-original" and not state["issued"]
"""
        for cut in ("segment-input", "attempts", "facts"):
            with self.subTest(cut=cut), setup() as f:
                prepared(f)
                seat = f.r.seat
                ports = {name: f.g.native(None, name, option, seat[key])
                         for name, option, key in (("dispatch-show", "--task", "taskId"),
                                                   ("worker-show", "--dispatch", "dispatchId"))}
                entries = recovery(f, start=900300, end=900400) if cut == "facts" else recovery(f)
                for op, expected in ((cut, 48), ("empty", 0)):
                    data = [] if op == "empty" else [(ref, frame(raw)) for ref, raw in entries]
                    child = subprocess.run([sys.executable, "-IBS", "-c", program, str(sample.DEPLOY),
                                            str(f.g.root), f.g.anchor, op], capture_output=True, timeout=15,
                                           input=wire(dict(ports=ports, at=f.g.now, entries=data)),
                                           env=dict(HOME=str(f.g.root), ORCA_AGENT_SESSION_ID=seat["session"]))
                    self.assertEqual(child.returncode, expected, child.stderr)
                state = f.g.check(1800201)
                self.assertFalse(state["issued"] or f.g.sent or f.g.events("submitted"))
                self.assertEqual(len(f.g.events("issue")), 1)
                self.assertEqual(len(f.g.events("segment-input")), 1)
                self.assertEqual(bool(state["segment"]["pending_inputs"]), cut != "facts")
                if cut == "facts":
                    f.review(1800202)
                    self.assertEqual(f.g.check(1800202)["gap_since"], START+900400)
                else:
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
                        f.g.check(1800202, originals=reversed(entries))
                    self.assertEqual(len(f.g.events("segment-input")), 1)
                    self.assertFalse(f.g.sent)

    def test_rejected_unrelated_or_unbound_input_cannot_change_the_holder(self):
        with setup() as f:
            prepared(f)
            before = f.watch().segment_status()
            row = frame(f.g.worker(9, 895000)[1])
            for changes in (dict(goal=sha("unrelated")), dict(by=sample.actor(92)),
                            dict(session=f.r.seat["session"])):
                raw = wire(dict(row, **changes))
                with self.subTest(changes=changes), self.assertRaises(Blocked):
                    f.g.check(1800200, originals=[(sha256(raw), raw)])
                self.assertEqual(f.watch().segment_status(), before)
            self.assertFalse(f.g.events("segment-input"))
            self.assertEqual(f.g.check(1800200)["issued"], ["origin"])
            self.assertEqual(len(f.g.sent), 1)

    def test_only_a_new_checked_head_can_exclude_and_all_other_disputes_remain(self):
        with setup() as f:
            f.build()
            first = f.accept()
            self.assertNotIn("pending_inputs", first["segment"])
            previous = sha("already used source head")
            f.review(1100, head=previous)
            self.assertFalse(f.g.check(1100)["segment"]["pending"])
            f.review(900300, "owner", head=previous)
            one, two = contrary(f, 1), contrary(f, -1)
            for row in (one, two):
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    f.g.check(900300, originals=[row])
            rule(f, 900301, head=previous)
            with self.assertRaisesRegex(Blocked, "wrong-goal-ruling"):
                f.watch().reconcile_segment()
            rule(f, 900302, keys=[two[0]])
            remaining = f.watch().reconcile_segment()
            self.assertEqual(remaining["pending_inputs"], [one[0]])
            f.review(900303, "owner", head=sha("next view"))
            self.assertFalse(f.g.check(900303)["issued"])
            rule(f, 900304, head=sha("second correction"))
            f.watch().reconcile_segment()
            f.review(900305, "owner", head=previous)
            self.assertFalse(f.g.check(900305)["issued"])
            f.review(900306, "owner", head=sha("second correction"))
            self.assertEqual(f.g.check(900306)["issued"], ["owner"])
            self.assertEqual(len(f.g.events("segment-reconciled")), 2)
            self.assertEqual(len(f.g.sent), 1)
            self.assertEqual(f.accept(), first)

    def test_foreign_observer_cannot_stall_a_bound_dispatch(self):
        with setup() as f:
            prepared(f)
            _, raw = contrary(f)
            unrelated = wire(dict(frame(raw), by=sample.actor(95)))
            with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
                f.g.check(1800200, originals=[(sha256(unrelated), unrelated)])
            self.assertFalse(f.g.events("segment-input"))
            self.assertEqual(f.g.check(1800201)["issued"], ["origin"])

    def test_unrelated_new_material_cannot_drop_a_dispute_or_reuse_an_old_ruling(self):
        with setup() as f:
            prepared(f)
            changed = contrary(f)
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                f.g.check(1800200, originals=[changed])
            rule(f, 1800201)
            before = f.watch().segment_status()
            later = f.g.record("stage-done", 1200000, stage="check")
            state = f.g.check(1800202, originals=[later])
            self.assertNotEqual(state["segment"]["cursor"], before["cursor"])
            self.assertEqual(state["segment"]["pending_inputs"], [changed[0]])
            with self.assertRaisesRegex(Blocked, "wrong-goal-ruling"):
                f.watch().reconcile_segment()
            self.assertFalse(f.g.events("segment-reconciled") or f.g.sent)
