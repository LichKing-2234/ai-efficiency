"""An authenticated stop and disputed history on the same anonymous goal."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_progress as progress
from test_delivery_goal_closing import accepted, fixture
from test_delivery_goal_segment_recheck import evidence, rule, setup
from delivery import goal, goal_access as access
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire

START, iso = sample.START, sample.iso
CUT = 90_000


def inventory(f, mode, *, at=1000, extra=(), attempts=(), disputed=False):
    g = f.g
    work = g.worker(8, 50)
    task, show = g.workers["ctx_8"]

    def project(t):
        return access.project(f.c, work[1], task, show, START + t, START + 2_300_000)

    if mode == "plain":
        del f.c["origin_route"]
    active = project(100)
    g.exit(8, 500)
    task["completed_at"] = iso(START + 501)
    observations = [project(650)]
    if disputed:
        with patch.dict(show["dispatch"], completedAt=iso(START + 499)):
            observations.append(project(700))
    if mode == "limited":
        f.build(50, 500, at, extra=extra, duty=(work, active), observations=observations, attempts=attempts)
        accept = f.accept
    else:
        f.h.seal([work, *extra], [active, *observations], attempts, at=at, until=at + 500)
        if mode == "mapped":
            f.r.publish(100, f.r.until)
        accept = f.h.accept
    return accept, project


def conflict(f, project, change, at=1500):
    task, show = f.g.workers["ctx_8"]
    record, fields = {
        "dispatch": (show["dispatch"], dict(completedAt=iso(START + 499))),
        "task": (task, dict(completed_at=iso(START + 502))),
        "status": (task, dict(status="failed")),
    }[change]
    with patch.dict(record, fields):
        return evidence(f, project(at))


class Termination(unittest.TestCase):
    def test_valid_terminal_survives_conflicting_projection_in_either_order_and_on_reopen(self):
        for mode, kind, change in (("mapped", "cancelled", "dispatch"), ("mapped", "cancelled", "status"),
                                   ("plain", "entity-accepted", "task"), ("limited", "cancelled", "status"),
                                   ("limited", "entity-accepted", "dispatch")):
            for order in ("SX", "XS", "S X", "X S"):
                with self.subTest(mode=mode, kind=kind, change=change, order=order), setup() as f:
                    g = f.g
                    accept, project = inventory(f, mode)
                    first = accept()
                    initial = accepted(g)
                    bad = conflict(f, project, change)
                    stop = g.record(kind, CUT, target=f.c["target"])
                    rows = {"S": stop, "X": bad}
                    reason = "conflicting-goal-task-status" if change == "status" else "conflicting-goal-clock"
                    for i, batch in enumerate(order.split()):
                        if "X" in batch:
                            with self.assertRaisesRegex(Blocked, reason):
                                g.check(CUT + 1 + i, originals=[rows[key] for key in batch])
                        else:
                            g.check(CUT + 1 + i, originals=[stop])
                    self.assertEqual(accepted(g), initial | {stop[0]})
                    self.assertEqual(accept(), first)
                    self.assertIn(bad[0], {k for group in g.events("segment-input") for k in group})
                    for i, submitted in enumerate(([], [stop], [bad, stop], [stop, bad])):
                        if bad in submitted:
                            with self.assertRaisesRegex(Blocked, reason):
                                g.check(CUT + 3 + i, originals=submitted)
                            continue
                        state = g.check(CUT + 3 + i, originals=submitted)
                        self.assertEqual((state["closed"], state["original"], state["at"], state["missed"]),
                                         (kind, stop[0], START + CUT, []))
                        if mode == "limited":
                            self.assertEqual(f.watch().segment_status()["pending_inputs"], [bad[0]])
                        elif change == "status":
                            self.assertEqual(state["pending_inputs"], [bad[0]])
                    good = evidence(f, project(CUT + 10))
                    g.check(CUT + 10, originals=[good])
                    state = g.check(1_800_502, originals=[stop])
                    self.assertEqual((state["closed"], state["missed"], state["issued"]), (kind, [], []))
                    self.assertEqual(accepted(g), initial | {stop[0], good[0]})
                    self.assertEqual(sum(stop[0] in group for group in g.events("facts")), 1)
                    if mode == "limited":
                        self.assertEqual(f.watch().segment_status()["pending_inputs"], [bad[0]])
                    else:
                        self.assertFalse(state.get("pending_inputs"))
                    self.assertFalse(g.sent or g.events("issue"))

    def test_same_clock_and_stop_are_accepted_together_but_first_inventory_remains_indivisible(self):
        for mode in ("plain", "mapped", "limited"):
            with self.subTest(mode=mode), setup() as f:
                stop = f.g.record("cancelled", 900, target=f.c["target"])
                accept, _ = inventory(f, mode, extra=[stop], disputed=True)
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    accept()
                self.assertFalse(f.g.events("facts") or f.g.events("handover") or f.g.events("segment-input"))
            with self.subTest(mode=mode), setup() as f:
                accept, project = inventory(f, mode)
                accept()
                initial = accepted(f.g)
                repeated = evidence(f, project(1500))
                stop = f.g.record("cancelled", CUT, target=f.c["target"])
                state = f.g.check(CUT + 1, originals=[repeated, stop])
                self.assertEqual(state["closed"], "cancelled")
                self.assertEqual(accepted(f.g), initial | {stop[0], repeated[0]})
                self.assertFalse(f.g.sent)

    def test_interruption_keeps_presentations_separate_from_proof_and_never_retries_a_write(self):
        for mode in ("mapped", "limited"):
            for action in ("segment-input", "facts"):
                with self.subTest(mode=mode, action=action), setup() as f:
                    g = f.g
                    accept, project = inventory(f, mode)
                    accept()
                    initial = accepted(g)
                    stop = g.record("cancelled", CUT, target=f.c["target"])
                    bad = conflict(f, project, "status")
                    write = goal.append

                    def lose_reply(log, name, data, **kwargs):
                        write(log, name, data, **kwargs)
                        if name == action:
                            raise InterruptedError

                    with patch.object(goal, "append", side_effect=lose_reply), self.assertRaises(InterruptedError):
                        g.check(CUT + 1, originals=[bad, stop])
                    state = g.check(CUT + 2)
                    self.assertEqual(state["closed"], "cancelled" if action == "facts" else None)
                    if action == "segment-input":
                        self.assertEqual(accepted(g), initial)
                        state = g.check(CUT + 3, originals=[stop])
                    self.assertEqual(state["original"], stop[0])
                    self.assertEqual(accepted(g), initial | {stop[0]})
                    self.assertEqual(sum(stop[0] in batch for batch in g.events("facts")), 1)
                    self.assertEqual(len(g.events("segment-input")), 1)
                    self.assertFalse(g.sent)

    def test_independent_authority_and_original_are_mandatory_even_on_retry(self):
        for mode in ("mapped", "limited"):
            for case in ("missing", "wrong-target", "wrong-verifier", "grant", "competing"):
                with self.subTest(mode=mode, case=case), setup() as f:
                    g = f.g
                    grants = []
                    if case in ("grant", "competing"):
                        del f.c["verifier"]
                        grants = [g.record("verifier-bound", 9000, by=f.c["origin"], session=sample.actor(n))
                                  for n in ([4] if case == "grant" else [4, 7])]
                    accept, project = inventory(f, mode)
                    accept()
                    initial = accepted(g)
                    bad = conflict(f, project, "dispatch")
                    stop = g.record("entity-accepted", CUT, by=sample.actor(7 if case == "wrong-verifier" else 4),
                                    target=sample.sha("another") if case == "wrong-target" else f.c["target"])
                    if case == "missing":
                        path = g.root / "proofs" / frame(stop[1])["proof"][7:]
                        raw = path.read_bytes()
                        path.unlink()
                    with self.assertRaises(Blocked):
                        g.check(CUT + 1, originals=[stop, bad, *grants])
                    state = g.check(CUT + 2)
                    if case == "grant":
                        self.assertEqual((state["original"], accepted(g)), (stop[0], initial | {stop[0], grants[0][0]}))
                    else:
                        self.assertIsNone(state["closed"])
                        self.assertEqual(accepted(g), initial)
                    if case == "missing":
                        sample.store(path, raw)
                        self.assertEqual(g.check(CUT + 3, originals=[stop])["original"], stop[0])
                    if case == "competing":
                        with self.assertRaises(Blocked):
                            g.check(CUT + 3, originals=[stop])
                        self.assertEqual(accepted(g), initial)
                    self.assertFalse(g.sent)

    def test_direct_ledger_does_not_admit_a_conflicting_order_or_reuse_its_proof(self):
        for kind in ("entity-accepted", "cancelled"):
            with self.subTest(kind=kind), fixture() as g:
                order = g.record("admitted", 10, order=sample.sha("first"))
                other = g.record("admitted", 20, order=sample.sha("other"))
                self.assertFalse(g.check(10, originals=[order])["active"])
                stop = g.record(kind, CUT, target=g.config["target"])
                reused = wire(dict(frame(stop[1]), proof=frame(order[1])["proof"]))
                with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                    g.check(CUT, originals=[other, (sha256(reused), reused)])
                self.assertEqual(accepted(g), {order[0]})
                with self.assertRaisesRegex(Blocked, "goal-order-changed"):
                    g.check(CUT + 1, originals=[other, stop])
                self.assertEqual(g.check(2_000_000)["original"], stop[0])
                self.assertEqual(accepted(g), {order[0], stop[0]})
                self.assertFalse(g.sent)

    def test_late_binding_needs_its_own_original_and_cannot_choose_between_incompatible_roles(self):
        for case in ("lost", "joint", "role"):
            with self.subTest(case=case), setup() as f:
                g = f.g
                del f.c["verifier"]
                accept, project = inventory(f, "limited")
                accept()
                grant = g.record("verifier-bound", 1200, by=f.c["origin"], session=sample.actor(4))
                stop = g.record("entity-accepted", CUT, target=f.c["target"])
                bad = conflict(f, project, "status")
                if case == "role":
                    admitted = g.record("admitted", 1100, order=sample.sha("order"))
                    executor = g.record("execution-bound", 1200, coordinator=sample.actor(4), generation=1,
                                        run="run_work", order=sample.sha("order"))
                    with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
                        g.check(CUT, originals=[stop, grant, admitted, executor])
                    self.assertTrue({stop[0], grant[0], executor[0]}.isdisjoint(accepted(g)))
                    continue
                if case == "lost":
                    g.check(1200, originals=[grant])
                source = grant if case == "lost" else stop
                path = g.root / "proofs" / frame(source[1])["proof"][7:]
                raw = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                    g.check(CUT + 1, originals=[stop, grant, bad])
                self.assertNotIn(stop[0], accepted(g))
                sample.store(path, raw)
                if case == "joint":
                    with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                        g.check(CUT + 2, originals=[grant])
                self.assertEqual(g.check(CUT + 3, originals=[grant, stop])["original"], stop[0])
                # A missing committed original blocks before the new presentation.
                self.assertEqual(f.watch().segment_status()["pending_inputs"], [] if case == "lost" else [bad[0]])

    def test_direct_acceptance_cannot_borrow_a_missing_verifier_original(self):
        with fixture() as g:
            del g.config["verifier"]
            g.anchor = sample.store(g.root / "mandate.json", wire(g.config), replace=True)
            bound = g.record("verifier-bound", 1, by=g.config["origin"], session=sample.actor(4))
            order = g.record("admitted", 2, order=sample.sha("first"))
            g.check(3, originals=[bound, order])
            path = g.root / "proofs" / frame(bound[1])["proof"][7:]
            raw = path.read_bytes()
            path.unlink()
            stop = g.record("entity-accepted", CUT, target=g.config["target"])
            wrong = g.record("admitted", 4, order=sample.sha("other"))
            for originals in ([wrong, stop], [stop]):
                with self.assertRaises(Blocked):
                    g.check(CUT, originals=originals)
                self.assertNotIn(stop[0], accepted(g))
            sample.store(path, raw)
            self.assertEqual(g.check(CUT + 1, originals=[stop])["original"], stop[0])

    def test_dispatch_challenge_is_durable_even_when_a_stop_is_proved(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), progress.example(suffix=suffix) as f:
                progress.begin(f)
                g = f.g
                g.check(progress.CUT + 1, originals=[f.new, f.progress])
                stop = g.record("cancelled", progress.CUT + 2, target=f.c["target"])
                for i in (3, 4):
                    with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                        g.check(progress.CUT + i, originals=[f.terminal, stop])
                state = g.check(2_200_000)
                self.assertEqual((state["original"], state["missed"]), (stop[0], []))
                self.assertTrue(state["pending_dispatches"])
                self.assertEqual(len(g.events("dispatch-conflict")), 1)
                self.assertNotIn(f.terminal[0], accepted(g))
                self.assertFalse(g.sent)

    def test_attempt_history_and_current_authority_still_bind_a_separate_stop(self):
        for mode in ("mapped", "limited"):
            with self.subTest(mode=mode), setup() as f:
                gap = START + 500
                key = fingerprint([f.c["goal"], "owner", gap])
                prior = f.h.attempt("unknown", request="req_prior", key=key, gap_since=gap, issued_at=gap + 900000)
                accept, project = inventory(f, mode, at=900510, attempts=[prior])
                accept()
                g = f.g
                bad = conflict(f, project, "status", at=900520)
                impossible = g.record("cancelled", 900500, target=f.c["target"])
                with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                    g.check(900530, originals=[impossible, bad])
                state = g.check(900531)
                self.assertEqual((state["closed"], state["unresolved"]), (None, [key]))
                stop = g.record("cancelled", 1_800_501, target=f.c["target"])
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    g.check(1_800_502, originals=[stop, bad])
                state = g.check(1_800_503)
                self.assertEqual((state["original"], state["unresolved"], state["missed"]), (stop[0], [key], []))
                self.assertNotIn(impossible[0], accepted(g))
                result = g.record("notice-result", 1_800_504, ref=sha256(prior), request="req_prior",
                                  status="accepted", message="msg_prior")
                state = g.check(1_800_504, originals=[result])
                self.assertFalse(state["unresolved"])
                self.assertIn("unknown", state["notices"][key])
                self.assertEqual(state["notices"][key]["status"], "accepted")
                if mode == "limited":
                    rule(f, 1_800_505)
                    f.watch().reconcile_segment()
                    f.review(1_800_506, head=sample.sha("another independently checked source"))
                    self.assertEqual([r["level"] for r in g.check(1_800_507)["missed"]], ["origin"])
                self.assertFalse(g.sent or g.events("submitted") or g.events("received"))

    def test_lost_local_response_stays_on_the_original_key_through_close_and_readback(self):
        with setup() as f:
            accept, project = inventory(f, "mapped")
            accept()
            g = f.g
            with patch.object(f.r, "reply", return_value=SimpleNamespace(returncode=1, stdout=b"")):
                key, = g.check(900500)["unresolved"]
            stop = g.record("cancelled", 1_800_501, target=f.c["target"])
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                g.check(1_800_502, originals=[stop, conflict(f, project, "dispatch")])
            state = g.check(1_800_503)
            self.assertEqual((state["original"], state["unresolved"]), (stop[0], [key]))
            self.assertEqual([row["due_at"] for row in state["missed"]], [START + 1_800_500])
            f.r.record(g.events("issue")[0], f.r.results["owner"])
            self.assertFalse(f.watch().recover(key)["duplicate"])
            self.assertTrue(f.watch().recover(key)["duplicate"])
            again = g.check(1_800_504, originals=[stop])
            self.assertEqual((again["missed"], again["unresolved"]), (state["missed"], []))
            self.assertEqual(len(g.sent), 1)
            self.assertFalse(g.events("received") or g.events("handled"))

    def test_missing_first_source_and_excluded_stop_cannot_be_bypassed(self):
        with setup() as f:
            accept, project = inventory(f, "limited")
            accept()
            g = f.g
            stop = g.record("cancelled", CUT, target=f.c["target"])
            bad = conflict(f, project, "dispatch")
            for key in (f.h.coverage, frame(stop[1])["proof"]):
                path = g.root / "proofs" / key[7:]
                raw = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                    g.check(CUT + 1, originals=[stop, bad])
                self.assertEqual(bool(g.events("segment-input")), key != f.h.coverage)
                sample.store(path, raw)
            rule(f, CUT + 2)
            f.watch().reconcile_segment()
            with self.assertRaisesRegex(Blocked, "excluded-goal-input"):
                g.check(CUT + 3, originals=[stop, bad])
            self.assertIsNone(g.check(CUT + 4)["closed"])
            other = g.record("entity-accepted", CUT + 5, target=f.c["target"])
            with self.assertRaisesRegex(Blocked, "excluded-goal-input"):
                g.check(CUT + 6, originals=[other, bad])
            self.assertEqual(g.check(CUT + 7)["original"], other[0])
            self.assertTrue({stop[0], bad[0]}.isdisjoint(accepted(g)))
            self.assertFalse(g.sent)

    def test_two_terminals_keep_the_same_effective_cut_and_strict_deadlines(self):
        for offset, count in ((0, 0), (1, 1), (900000, 1), (900001, 2)):
            cut = 900500 + offset
            with self.subTest(cut=cut), setup() as f:
                accept, project = inventory(f, "mapped")
                accept()
                g = f.g
                first = g.record("entity-accepted", cut, target=f.c["target"])
                later = g.record("cancelled", cut + 1, target=f.c["target"])
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    g.check(cut + 2, originals=[later, conflict(f, project, "dispatch"), first])
                state = g.check(cut + 3)
                self.assertEqual(state["original"], first[0])
                self.assertNotIn(later[0], accepted(g))
                self.assertEqual([r["due_at"] for r in state["missed"]],
                                 [START + 900500, START + 1_800_500][:count])
                self.assertFalse(g.sent)
