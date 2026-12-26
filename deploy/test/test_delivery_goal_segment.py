"""Finite custody of a proven suffix. All evidence and clocks are synthetic."""
import unittest

import test_delivery_goal as sample
import test_delivery_goal_route as routed
from delivery import goal, goal_access as access, goal_handover as transfer, goal_route, goal_segment as segment
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire

START, sha = sample.START, sample.sha


class Limited(unittest.TestCase):
    def setUp(self):
        self.r = routed.Routed()
        self.addCleanup(self.r.doCleanups)
        self.r.prepare()
        self.g, self.h, self.c, self.watch = self.r.g, self.r.h, self.r.c, self.r.watch

    def originals(self, names, label):
        return {name: self.h.proof(wire(dict(checked=label, item=name))) for name in names.split()}

    def activity(self, n, start, end, *, observed=None, fresh=None):
        work = self.g.worker(n, start)
        if end is not None:
            self.g.exit(n, end)
        at = observed or (end or start) + 1
        obs = access.project(self.c, work[1], *self.g.workers["ctx_%d" % n], START+at, START+(fresh or at+1))
        return work, obs

    def build(self, start=100, end=200, at=1000, extra=(), observations=(), attempts=(), *,
              duty=None, progress=None, edit=None):
        work, source = duty or self.activity(8, start, end)
        claim, obs = frame(work[1]), frame(source)
        self.h.seal([work, *extra], [source, *observations], attempts, pin=False, at=at, until=at+500)
        b = self.h.batch
        activity = dict(goal=b.goal, target=self.c["target"], holder=b.holder, action="business-progress",
                        run=obs["run"], generation=obs["generation"], identity=obs["observation"]["identity"],
                        source=self.h.proof(b"verified work output"), role="review",
                        **{k: claim[k] for k in ("taskId", "dispatchId", "session", "stage", "next", "at", "until")})
        activity.update(progress or {})
        recovery = dict(at=START+start, role="review", proof=self.h.proof(wire(activity)),
                        claim=work[0], observation=sha256(source))
        old = dict(run="run_previous", generation=2, retired_at=START+at, attempts=sorted(map(sha256, attempts)),
                   **self.originals("grant send reopen recover", "retired"))
        records = [*b.originals, *((sha256(transfer.observation(o)), transfer.observation(o))
                                   for o in b.observations)]
        self.cut = dict(goal=b.goal, target=self.c["target"], anchor=b.anchor, holder=b.holder, head=b.head,
                        received=b.received, through=START+at, owner=self.c["owner"], origin=self.c["origin"],
                        observer=fingerprint(self.r.seat), recovery=recovery, epochs=[old],
                        carried=sorted(ref for ref, raw in records if frame(raw)["at"] <= START+start),
                        proofs=self.originals(segment.BOUNDARY_PROOFS, "initial"))
        if edit:
            edit(self.cut)
        boundary = wire(self.cut)
        self.h.proof(boundary)
        self.raw = segment.manifest(self.c, self.g.root, b, at=START+at, until=START+at+500,
                                    proof=self.h.coverage, boundary=boundary)
        self.args = dict(originals=b.originals, observations=b.observations, attempts=b.attempts)
        name, pin = transfer.commitment(self.c, self.raw)
        self.assertEqual(self.h.parent / name, self.h.keyfile)
        sample.store(self.h.keyfile, pin)
        self.review(at, cursor=sha256(self.raw))

    def accept(self):
        return self.watch().handover_segment(sha256(self.raw), self.raw, **self.args)

    def review(self, at, role=None, gap=200, *, cursor=None, until=None, head=None):
        self.g.now = START+at
        until = START+until if until is not None else self.r.until
        current = cursor or self.watch().segment_status()["cursor"]
        prompt = None
        if role:
            prompt = dict(level=role, gap_since=START+gap, key=fingerprint([self.c["goal"], role, START+gap]))
        self.bound = self.originals(segment.CURRENT_PROOFS, at)
        raw = segment.review(self.c, self.raw, head=head or self.h.batch.head, cursor=current,
                             at=START+at, until=until, proofs=self.bound, prompt=prompt)
        name, original = goal_route.lease(self.c, self.r.capture("owner", at, until),
                                          self.r.capture("origin", at, until), at=START+at, until=until,
                                          permission=self.h.proof(raw))
        self.lease = self.h.parent / name
        sample.store(self.lease, original, replace=self.lease.exists())

    def test_prefix_stays_unknown_on_import_reopen_and_close(self):
        self.build(1800100, 1800150, 1800400)
        first = self.accept()
        self.assertEqual(first["segment"]["unverified"], [START, START+1800100])
        self.assertEqual(first["holder"], self.c["handover"]["holder"])
        self.assertEqual(self.accept(), first)
        state = self.g.check(1800401)
        self.assertEqual((state["gap_since"], state["missed"], state["issued"]), (START+1800150, [], []))
        self.assertEqual(goal.summary(state)["segment"]["mode"], "limited")
        self.assertFalse(state["segment"]["pending"])
        closed = self.g.record("cancelled", 1800500, target=self.c["target"])
        self.g.check(1800500, originals=[closed])
        self.review(1800501)
        state = self.g.check(1800501)
        self.assertEqual((state["closed"], state["missed"]), ("cancelled", []))
        self.assertEqual(goal.summary(state)["segment"]["unverified"], [START, START+1800100])
        self.assertFalse(self.g.sent)
        self.assertEqual(len(self.g.events("handover")), 1)

    def test_versions_are_exclusive_and_no_other_holder_can_start(self):
        self.build()
        with self.assertRaises(Blocked):
            self.h.accept()
        with self.assertRaises(Blocked):
            self.watch().handover(sha256(self.raw), self.raw, **self.args)
        with self.assertRaises(Blocked):
            self.watch().handover_segment(self.h.expected, self.h.raw, **self.args)
        self.assertFalse((self.g.root / "continuity").exists())
        self.accept()
        with self.assertRaises(Blocked):
            self.h.accept()
        self.assertEqual(self.watch().segment_status()["cursor"], sha256(self.raw))
        self.assertFalse(self.g.sent)

    def test_two_exact_thresholds_recheck_separately_and_never_replay(self):
        self.build()
        self.accept()
        for level, due in (("owner", 900200), ("origin", 1800200)):
            if level == "origin":
                self.review(due-2)
            early = self.g.check(due-1)
            self.assertEqual((early["gap_since"], early["next_at"]), (START+200, START+due))
            self.assertFalse(early["issued"])
            waiting = self.g.check(due)
            self.assertEqual((waiting["wake"], waiting["issued"]), ("read-original", []))
            self.assertTrue(waiting["segment"]["pending"])
            self.review(due, level)
            state = self.g.check(due)
            self.assertEqual(state["issued"], [level])
            self.assertTrue(state["segment"]["pending"])
            self.assertFalse(self.g.check(due+1)["issued"])
            with self.r.as_role(level):
                received = self.r.read(level)
                self.assertEqual(received["level"], level)
                self.assertFalse(self.watch().handle(received["message"])["duplicate"])
                self.assertTrue(self.r.read(level)["duplicate"])
            self.assertFalse(self.g.check(due+1)["issued"])
        self.assertEqual(len(self.g.sent), 2)
        self.assertEqual([len(self.g.events(op)) for op in ("issue", "submitted", "received", "handled")],
                         [2, 2, 2, 2])

    def test_elapsed_open_gap_keeps_its_actual_start_and_requires_a_current_per_level_check(self):
        self.build(at=1800201)
        self.accept()
        stale = self.g.check(1800201)
        self.assertEqual((stale["gap_since"], stale["wake"]), (START+200, "read-original"))
        self.assertFalse(self.g.sent or stale["missed"])
        self.review(1800202, "origin")
        self.assertFalse(self.g.check(1800202)["issued"])
        self.review(1800203, "owner")
        self.assertEqual(self.g.check(1800203)["issued"], ["owner"])
        self.review(1800204, "origin", cursor=sha256(self.raw))
        self.assertFalse(self.g.check(1800204)["issued"])
        self.review(1800205, "origin")
        self.assertEqual(self.g.check(1800205)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 2)

    def test_recovered_gap_is_only_audited_and_last_worker_controls_new_deadline(self):
        second, obs = self.activity(9, 900201, 900300)
        other, obs2 = self.activity(10, 900220, 900400)
        self.build(at=901000, extra=(other, second), observations=(obs, obs2))
        self.accept()
        status = self.g.check(901000)
        self.assertEqual([r["due_at"] for r in status["missed"]], [START+900200])
        self.assertEqual(status["gap_since"], START+900400)
        self.review(1800399, "owner", gap=200)
        self.assertFalse(self.g.check(1800399)["issued"])
        self.assertFalse(self.g.check(1800400)["issued"])
        self.review(1800401, "owner", gap=900400)
        self.assertEqual(self.g.check(1800401)["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)

    def test_only_independent_actual_progress_can_split_a_gap(self):
        for detail in (dict(action="registered"), dict(action="reply"), dict(role="observer"),
                       dict(generation=True), dict(session=self.r.seat["session"]), dict(at=START+99),
                       dict(until=START+201), dict(identity=sha("unrelated")), dict(source=sha("absent")),
                       dict(target=sha("other")), dict(dispatchId="ctx_other"), dict(stage="verify")):
            with self.subTest(detail=detail):
                case = Limited()
                case.setUp()
                try:
                    case.build(progress=detail)
                    with self.assertRaises(Blocked):
                        case.accept()
                    self.assertFalse(case.g.sent or case.g.events("handover"))
                finally:
                    case.doCleanups()

    def test_retirement_fence_and_carry_in_are_mandatory(self):
        for change in (lambda r: r.update(epochs=[]), lambda r: r["epochs"][0].pop("reopen"),
                       lambda r: r["epochs"][0].update(retired_at=r["through"]+1),
                       lambda r: r.update(epochs=r["epochs"]*2), lambda r: r.update(carried=[]),
                       lambda r: r["proofs"].pop("queue"), lambda r: r["proofs"].update(returns=sha("absent")),
                       lambda r: r["proofs"].update(work=r["proofs"]["waits"]),
                       lambda r: r.update(observer=sha("other")), lambda r: r.update(owner=self.c["origin"]),
                       lambda r: r.update(through=r["through"]+1), lambda r: r.update(head=sha("other"))):
            with self.subTest(change=change):
                case = Limited()
                case.setUp()
                try:
                    with self.assertRaises(Blocked):
                        case.build(edit=change)
                        case.accept()
                    self.assertFalse(case.g.sent)
                finally:
                    case.doCleanups()

    def test_each_independent_original_must_still_exist_on_reopen(self):
        self.build()
        self.accept()
        retirement = self.cut["epochs"][0]
        for ref in (*self.cut["proofs"].values(), *(retirement[k] for k in ("grant", "send", "reopen", "recover")),
                    self.cut["recovery"]["proof"], sha256(b"verified work output")):
            path = self.g.root / "proofs" / ref[7:]
            prior = path.read_bytes()
            path.unlink()
            with self.assertRaises(Blocked):
                self.g.check(900200)
            sample.store(path, prior)
        self.assertFalse(self.g.sent)
        self.review(900201, "owner")
        (self.g.root / "proofs" / self.bound["exclusive"][7:]).unlink()
        self.assertEqual(self.g.check(900201)["wake"], "read-original")
        self.assertFalse(self.g.events("issue"))

    def test_no_implicit_full_or_timing_reset_from_a_prior_unissued_generation(self):
        old = dict(run="run_sample", generation=1, unissued=self.h.proof(b"non-issuance evidence"))
        self.build(edit=lambda r: r.update(epochs=[old]))
        self.accept()
        self.review(1050, until=1100)
        saved = self.lease.read_bytes()
        self.assertEqual(self.g.check(1099)["next_at"], START+1100)
        self.assertEqual(self.g.check(1100)["wake"], "read-original")
        self.review(1101)
        self.assertEqual(self.g.check(1101)["gap_since"], START+200)
        sample.store(self.lease, saved, replace=True)
        self.assertEqual(self.g.check(900200)["wake"], "read-original")
        self.assertFalse(self.g.sent)
        self.review(900201, "owner")
        self.assertEqual(self.g.check(900201)["issued"], ["owner"])

    def test_hold_unresolved_attempt_before_recovery_then_read_original_only(self):
        prior = self.h.attempt("unknown", request="req_prior")
        self.build(901000, 901100, 902000, attempts=(prior,))
        self.accept()
        self.review(1801100, "owner", 901100)
        status = self.g.check(1801100)
        self.assertEqual(status["unresolved"], [frame(prior)["key"]])
        self.assertEqual(status["wake"], "read-original")
        self.assertFalse(self.g.sent)
        result = self.g.record("notice-result", 1801101, ref=sha256(prior), status="accepted",
                               request="req_prior", message="msg_prior")
        status = self.g.check(1801101, originals=[result, result])
        self.assertTrue(status["segment"]["pending"])
        self.assertFalse(status["unresolved"] or self.g.sent)
        self.review(1801102, "owner", 901100)
        latest = self.g.check(1801102)
        self.assertEqual(latest["issued"], ["owner"])
        self.assertEqual(len(latest["notices"]), 2)
        self.assertFalse(self.g.events("received"))
        self.assertNotIn("request-show", self.r.calls)

    def test_unresolved_or_queued_same_gap_never_issues_that_level(self):
        for kind in ("unknown", "rejected", "queued"):
            with self.subTest(kind=kind):
                case = Limited()
                case.setUp()
                try:
                    extra = dict(message="msg_prior") if kind == "queued" else {}
                    prior = case.h.attempt(kind, request="req_prior", **extra)
                    case.build(at=900210, attempts=(prior,))
                    case.accept()
                    case.review(900211, "owner")
                    status = case.g.check(900211)
                    self.assertEqual(status["notices"][frame(prior)["key"]]["status"], kind)
                    self.assertFalse(case.g.sent)
                    case.review(1800200, "origin")
                    self.assertEqual(case.g.check(1800200)["issued"], [] if kind == "unknown" else ["origin"])
                    self.assertFalse(case.g.check(1800201)["issued"])
                finally:
                    case.doCleanups()

    def test_attempt_straddling_unverified_prefix_cannot_be_rekeyed(self):
        prior = self.h.attempt("unknown", request="req_prior")
        self.build(900100, 900150, 902000, attempts=(prior,))
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.accept()
        self.assertFalse(self.g.events("handover") or self.g.sent)

    def test_retirement_cannot_omit_duplicate_or_predate_a_known_attempt(self):
        for change in (lambda e: e.update(attempts=[]), lambda e: e.update(attempts=e["attempts"]*2),
                       lambda e: e.update(retired_at=START+900199)):
            with self.subTest(change=change):
                case = Limited()
                case.setUp()
                try:
                    previous = case.h.attempt("rejected")
                    with self.assertRaises(Blocked):
                        case.build(at=900210, attempts=(previous,), edit=lambda r: change(r["epochs"][0]))
                        case.accept()
                    self.assertFalse(case.g.sent)
                finally:
                    case.doCleanups()

    def test_recheck_originals_at_the_actual_send_boundary(self):
        self.build()
        self.accept()
        self.review(900200, "owner")
        self.r.before = (self.g.root / "proofs" / self.cut["proofs"]["intents"][7:]).unlink
        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            self.g.check(900200)
        self.assertFalse(self.g.sent)
        self.assertEqual(len(self.g.events("suppressed")), 1)

    def test_unresolved_active_claim_stops_at_expiry_until_actual_late_exit_and_review(self):
        duty = self.activity(8, 100, None, observed=500, fresh=1100)
        self.build(duty=duty)
        self.accept()
        self.assertTrue(self.g.check(1099, "before-return")["can_return"])
        for at in (1100, 1800200):
            status = self.g.check(at)
            self.assertEqual((status["wake"], status["gap_since"], status["missed"]), ("read-original", None, []))
        self.g.exit(8, 5000)
        obs = access.project(self.c, duty[0][1], *self.g.workers["ctx_8"], START+1800201, START+1800202)
        entry = transfer.observation(obs)
        self.h.proof(obs)
        status = self.g.check(1800201, originals=[(sha256(entry), entry)])
        self.assertTrue(status["segment"]["pending"])
        self.assertFalse(self.g.sent)
        self.review(1800202, "owner", 5000)
        self.assertEqual(self.g.check(1800202)["issued"], ["owner"])
        self.assertFalse(self.g.check(1800203)["issued"])

    def test_equal_observation_clocks_bound_the_segment_and_later_refresh(self):
        work, long = self.activity(8, 100, None, observed=900, fresh=2500)
        short = access.project(self.c, work[1], *self.g.workers["ctx_8"], START+900, START+1200)
        self.build(duty=(work, long), observations=(short,))
        initial = self.accept()
        self.assertEqual(self.g.check(1199)["next_at"], START+1200)
        self.assertEqual(self.accept(), initial)
        state = self.g.check(1200, "before-return")
        self.assertEqual((state["active"], state["can_return"], state["indeterminate"]), ([], False, True))
        fresh = access.project(self.c, work[1], *self.g.workers["ctx_8"], START+1300, START+1700)
        self.h.proof(fresh)
        row = transfer.observation(fresh)
        self.assertFalse(self.g.check(1300, originals=[(sha256(row), row)])["can_return"])
        self.review(1301)
        state = self.g.check(1301, "before-return")
        self.assertEqual((state["active"], state["next_at"], state["can_return"]), ([work[0]], START+1700, True))
        self.assertFalse(self.g.sent)

    def test_decision_carried_across_end_keeps_its_own_expiry(self):
        block = self.g.record("blocked", 50, stage="verify", reason="user-decision",
                              resolver=self.c["origin"], condition="confirm")
        decision = self.g.record("decision", 51, stage="verify", blocker=block[0], basis="scope",
                                 choices=["stop", "continue"], until=START+1300)
        done = self.g.record("stage-done", 200, stage="check")
        self.build(extra=(decision, block, done))
        self.accept()
        state = self.g.check(1299)
        self.assertTrue(state["covered"])
        self.assertEqual(list(state["waiting"].values()), [decision[0]])
        self.assertEqual(self.g.check(1300)["gap_since"], START+1300)
        self.assertFalse(self.g.sent)

    def test_late_terminal_fact_cannot_reopen_or_retroactively_prompt(self):
        self.build()
        self.accept()
        self.review(1800201, "owner")
        stop = self.g.record("entity-accepted", 1800201, target=self.c["target"])
        held = self.g.check(1800201, originals=[stop])
        self.assertEqual((held["closed"], held["missed"]), ("entity-accepted", []))
        self.assertTrue(held["segment"]["pending"])
        self.review(1800202)
        final = self.g.check(1800202, originals=[stop])
        self.assertEqual([r["level"] for r in final["missed"]], ["owner", "origin"])
        self.assertFalse(self.g.sent or self.g.events("issue"))
        self.assertEqual(self.g.check(1800202), final)

    def test_delivery_and_coverage_checked_again_before_actual_send(self):
        self.build()
        self.accept()
        self.review(900200, "owner")
        path = self.g.root / "proofs" / self.bound["coverage"][7:]
        self.r.before = path.unlink
        state = self.g.check(900200)
        self.assertFalse(self.g.sent)
        self.assertEqual([r["status"] for r in state["notices"].values()], ["suppressed"])
        self.review(900201, "owner")
        self.assertFalse(self.g.check(900201)["issued"])
        self.assertEqual(len(self.g.events("issue")), 1)

    def test_late_work_invalidates_the_review_before_issue_and_preserves_its_real_end(self):
        self.build()
        self.accept()
        self.review(900200, "owner")
        work, projection = self.activity(9, 900190, 900199)
        entry = transfer.observation(projection)
        self.h.proof(projection)
        added = [(sha256(entry), entry), work]
        self.assertTrue(self.g.check(900200, originals=added)["segment"]["pending"])
        self.review(900201)
        result = self.g.check(900201, originals=reversed(added))
        self.assertEqual(result["gap_since"], START+900199)
        self.assertFalse(result["missed"] or self.g.sent)
        self.review(1800199, "owner", 900199)
        self.assertEqual(self.g.check(1800199)["issued"], ["owner"])

    def test_late_release_invalidating_the_boundary_never_certifies_the_prefix(self):
        self.build()
        self.accept()
        release = self.g.record("released", 100, ref=self.cut["recovery"]["claim"], reason="lost")
        self.assertTrue(self.g.check(1001, originals=[release])["segment"]["pending"])
        self.review(900200, "owner")
        result = self.g.check(900200)
        self.assertEqual((result["wake"], result["gap_since"], result["missed"]), ("read-original", None, []))
        self.assertFalse(self.g.sent)

    def test_closed_release_in_full_and_limited_history_keeps_the_same_cut(self):
        for limited in (False, True):
            for reason in ("answered", "resolved"):
                with self.subTest(limited=limited, reason=reason):
                    f = Limited()
                    f.setUp()
                    self.addCleanup(f.doCleanups)
                    block = f.g.record("blocked", 200, stage="check", reason="user-decision",
                                       resolver=f.c["origin"], condition="scope-choice")
                    decision = f.g.record("decision", 200, blocker=block[0], stage="check", basis="scope",
                                          choices=["narrow", "cancel"], until=START + 2300000)
                    if limited:
                        f.build(extra=[block, decision])
                        f.accept()
                    else:
                        f.h.seal([block, decision])
                        f.r.publish(100, f.r.until)
                        f.h.accept()
                    terminal = f.g.record("cancelled", 1801201, target=f.c["target"])
                    self.assertFalse(f.g.check(1801201, originals=[terminal])["missed"])
                    ref, by = (decision[0], f.c["owner"]) if reason == "answered" else (block[0], f.c["origin"])
                    late = f.g.record("released", 1200, ref=ref, by=by, reason=reason)
                    f.g.check(1801202, originals=[late])
                    if limited:
                        f.review(1801203)
                    state = f.g.check(1801204, originals=[terminal, late])
                    self.assertEqual([m["due_at"] - START for m in state["missed"]], [901200, 1801200])
                    self.assertEqual(state["original"], terminal[0])
                    self.assertFalse(f.g.sent)
