"""Anonymous projections only. No orders, live listeners or other Run lookups."""
import unittest
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_handover as fixtures
from delivery import goal_access as access, goal_coverage as coverage, goal_facts as facts
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import directory, frame, wire

START, actor, iso, sha = sample.START, sample.actor, sample.iso, sample.sha


class Coverage(unittest.TestCase):
    def setUp(self):
        self.h = fixtures.Handover()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.g, self.c = self.h.g, self.h.c
        self.c["handover"] = dict(registry=directory(self.h.parent), holder=sha("holder"))
        self.c["supervision"]["until"] = START + 9_000_000
        self.scopes = []

    def work(self, n, start=0, *, domain="run_review", by=7, generation=3, role="review", until=8_000_000):
        work = frame(self.g.worker(n, start, until=until)[1])
        task, show = self.g.workers[work["dispatchId"]]
        task.update(run_id=domain, created_by_run_generation=generation)
        show["dispatch"]["runId"] = domain
        grant = dict(goal=self.c["goal"], target=self.c["target"], holder=sha("holder"),
                     run=domain, coordinator=actor(by), generation=generation, role=role,
                     **{k: work[k] for k in ("at", "until", *coverage.IDENTITY)})
        grant["proof"] = self.h.proof(b"independent duty scope " + wire(grant))
        self.scopes.append(wire(grant))
        return self.claim(grant, start)

    def claim(self, grant, start, **changes):
        data = dict(coverage=sha256(wire(grant)), **{k: grant[k] for k in ("until", *coverage.IDENTITY)})
        return self.g.record("assigned", start, **dict(data, **changes))

    def pin(self, waits=()):
        self.c["coverage"] = coverage.pin(self.c, work=tuple(self.scopes), waits=tuple(waits))

    def observe(self, claim, at, until=None, pair=None):
        row = frame(claim[1])
        task, show = pair or self.g.workers[row["dispatchId"]]
        return access.project(self.c, claim[1], task, show, START + at, START + (until or at + 1000))

    def evidence(self, raw):
        data = frame(raw)
        return self.h.p.evidence(raw, kind="observed", at=data["at"], by=data["coordinator"], ref=data["ref"])

    def start(self, claims, observations, attempts=(), at=1000):
        self.h.seal(claims, observations, attempts, at=at, until=at+1000)
        result = self.h.accept()
        self.assertFalse(self.g.sent)
        return result

    def own_reads_only(self):
        for verb, args, _ in self.g.calls:
            self.assertIn(verb, ("dispatch-show", "worker-show", "send"))
            if verb != "send":
                self.assertIn(args, (("--dispatch", "ctx_1"), ("--task", "task_1")))

    def test_parallel_duties_failed_end_and_two_later_checks_leave_exact_gaps(self):
        # Two sets of parallel assignments followed by two independent checks.
        # The first gap exceeds one deadline by 1 ms. The next ends exactly on it.
        intervals = [(0, 120), (10, 200), (900201, 900400), (900300, 900500),
                     (1800500, 1800600), (1800650, 1800700)]
        claims = []
        for n, (start, end) in enumerate(intervals, 2):
            other = n in (3, 5, 7)
            claims.append(self.work(n, start, domain="run_check" if other else "run_review",
                                    by=8 if other else 7, role="verification" if n > 5 else "review"))
            self.g.exit(n, end, "failed" if n in (3, 7) else "completed")
        self.pin()
        readings = [self.observe(claim, t[1] + 1) for claim, t in zip(claims, intervals)]
        initial = self.start(reversed(claims), reversed(readings), at=1800800)
        state = self.g.check(1800800)
        self.assertEqual(state["gaps"], [(START+200, START+900201), (START+900500, START+1800500),
                                         (START+1800600, START+1800650)])
        self.assertEqual([r["due_at"] for r in state["missed"]], [START+900200])
        self.assertEqual(state["gap_since"], START+1800700)
        self.assertIsNone(state["order"])
        for at, expected in ((2700699, []), (2700700, ["owner"]), (2700701, []),
                             (3600699, []), (3600700, ["origin"]), (3600701, [])):
            self.assertEqual(self.g.check(at)["issued"], expected)
        self.assertEqual(self.h.accept(), initial)
        self.assertEqual(len(self.g.sent), 2)
        self.own_reads_only()

    def test_foreign_and_local_dispatch_ids_are_not_interchangeable(self):
        other = self.work(8)
        self.g.exit(8, 300)
        pair = self.g.workers["ctx_8"]
        local = self.g.worker(8, 90)
        self.g.exit(8, 100)
        self.pin()
        with self.assertRaises(Blocked):
            self.observe(other, 400)
        self.start([other, local], [self.observe(other, 400, pair=pair), self.observe(local, 200)])
        self.assertEqual(self.g.check(1000)["gap_since"], START+300)
        self.assertFalse(self.g.check(900299)["issued"])
        self.assertEqual(self.g.check(900300)["issued"], ["owner"])
        self.own_reads_only()

    def test_parallel_foreign_namespaces_never_share_a_loss_or_completion(self):
        first = self.work(8)
        self.g.exit(8, 200, "failed")
        previous = self.g.workers["ctx_8"]
        second = self.work(8, 10, domain="run_other", by=8, generation=4)
        self.pin()
        self.start([first, second], [self.observe(first, 400, pair=previous), self.observe(second, 500)])
        self.assertEqual(self.g.check(1000)["active"], [second[0]])
        self.g.exit(8, 1100)
        later = self.evidence(self.observe(second, 1200))
        self.assertEqual(self.g.check(1200, originals=[later])["gap_since"], START+1100)
        self.assertFalse(self.g.check(901099)["issued"])
        self.assertEqual(self.g.check(901100)["issued"], ["owner"])
        self.own_reads_only()

    def test_no_live_return_or_reminder_without_fresh_or_terminal_evidence(self):
        assigned = self.work(9, until=2000)
        self.pin()
        self.start([assigned], [self.observe(assigned, 500, until=1100)])
        self.assertEqual(self.g.check(1099)["active"], [assigned[0]])
        for at in (1100, 2000, 1802001):
            state = self.g.check(at, "before-return")
            self.assertEqual((state["wake"], state["indeterminate"], state["can_return"], state["gap_since"]),
                             ("read-original", True, False, None))
            self.assertEqual(state["pending_coverage"], [assigned[0]])
            self.assertFalse(state["missed"] or state["issued"])
        self.g.exit(9, 1500, "failed")
        late = self.evidence(self.observe(assigned, 1802002))
        state = self.g.check(1802002, originals=[late])
        self.assertEqual((state["gap_since"], state["issued"]), (START+1500, ["owner", "origin"]))
        self.assertFalse(self.g.check(1802002, originals=[late])["issued"])
        self.assertEqual(len(self.g.sent), 2)
        self.own_reads_only()

    def test_stale_then_closed_can_only_recompute_missed_from_originals(self):
        assigned = self.work(9, until=2000)
        self.pin()
        self.start([assigned], [self.observe(assigned, 500, until=1100)])
        self.g.check(1802000)
        close = self.g.record("cancelled", 1802001, target=self.c["target"])
        state = self.g.check(1802001, originals=[close])
        self.assertEqual((state["closed"], state["wake"], state["missed"]), ("cancelled", "read-original", []))
        self.g.exit(9, 1500, "failed")
        late = self.evidence(self.observe(assigned, 1802002))
        final = self.g.check(1802002, originals=[late])
        self.assertEqual([r["level"] for r in final["missed"]], ["owner", "origin"])
        self.assertEqual(self.g.check(1802002, originals=[late]), final)
        self.assertFalse(self.g.sent)

    def test_partial_first_batch_and_unavailable_original_never_cover(self):
        for missing in ("claim", "source", "expired", "proof", "projection", "loss-only"):
            with self.subTest(missing=missing):
                t = Coverage()
                t.setUp()
                try:
                    work = t.work(8, until=800)
                    t.pin()
                    if missing == "loss-only":
                        t.g.workers["ctx_8"][1]["dispatch"].update(capabilityRevokedAt=iso(START+300))
                    source = t.observe(work, 500, until=700)
                    if missing in ("proof", "projection"):
                        digest = frame(t.scopes[0] if missing == "proof" else work[1])["proof"]
                        (t.g.root / "proofs" / digest[7:]).unlink()
                    ordinary = t.g.record("stage-done", 200, stage="check")
                    t.h.seal([ordinary] if missing == "claim" else [work],
                             [] if missing in ("claim", "source") else [source])
                    with self.assertRaises(Blocked):
                        t.h.accept()
                    self.assertFalse(t.g.sent)
                    with self.assertRaises(Blocked):
                        t.g.check(1802000)
                finally:
                    t.doCleanups()

    def test_role_generation_session_stage_and_target_cannot_be_substituted(self):
        work = self.work(8, 5)
        grant = frame(self.scopes[0])
        for changes in (dict(goal=sha("other")), dict(target=sha("other")), dict(holder=sha("other")),
                        dict(run=self.c["run"]), dict(generation=True), dict(coordinator=actor(11)),
                        dict(role="supervision"), dict(role="comment"), dict(session=actor(11)),
                        dict(stage="verify"), dict(dispatchId="ctx_1"), dict(at=grant["until"])):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                coverage.pin(self.c, work=(wire(dict(grant, **changes)),))
        with self.assertRaises(Blocked):
            coverage.pin(self.c, work=(self.scopes[0], wire(dict(grant, role="verification"))))
        self.pin()
        task, show = self.g.workers["ctx_8"]
        for changes in (dict(run_id="run_other"), dict(created_by_run_generation=2), dict(spec="different")):
            with self.subTest(changes=changes), patch.dict(task, changes), self.assertRaises(Blocked):
                self.observe(work, 700)
        for changes in (dict(session=actor(6)), dict(coverage=sha("another")), dict(until=grant["until"]+1),
                        dict(authority=sha("order")), dict(spec=sha("other")), dict(by=actor(11))):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.observe(self.claim(grant, 6, **changes), 700)
        with self.assertRaises(Blocked):
            access.project(self.c, work[1], task, show, START+700, START+800, authority=self.scopes[0])
        with self.assertRaises(Blocked):
            facts.mandate({k:v for k,v in self.c.items() if k != "handover"})
        self.assertFalse(self.g.sent)

    def test_clock_sources_late_together_reordered_and_unalterable(self):
        w = self.work(8)
        self.pin()
        task, show = self.g.workers["ctx_8"]
        end = iso(START + 500)
        exact = end[:-1] + "001Z"
        task.update(status="failed", completed_at=end)
        first = self.observe(w, 650)
        show["dispatch"].update(status="failed", completedAt=exact)
        both = self.observe(w, 750)
        self.start([w], [both, first])
        duplicate = self.evidence(both)
        self.assertEqual(self.g.check(1000, originals=[duplicate])["gap_since"], START+501)
        self.assertFalse(self.g.check(900500)["issued"])
        self.assertEqual(self.g.check(900501)["issued"], ["owner"])
        for obj, key in ((task, "completed_at"), (show["dispatch"], "completedAt")):
            for clock in (end[:-1]+"002Z", iso(START+499), iso(START+501)):
                with self.subTest(key=key, clock=clock), patch.dict(obj, {key:clock}):
                    late = self.evidence(self.observe(w, 900510))
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        self.g.check(900520, originals=[late])
        show["dispatch"]["capabilityRevokedAt"] = iso(START+400)
        earlier = self.evidence(self.observe(w, 900550))
        state = self.g.check(900550, originals=[earlier, duplicate])
        self.assertEqual((state["gap_since"], state["issued"]), (START+400, []))
        show["dispatch"]["capabilityRevokedAt"] = iso(START+399)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            self.g.check(900555, originals=[self.evidence(self.observe(w, 900555))])
        self.assertEqual(self.g.check(1800400, originals=[earlier])["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 2)

    def test_terminal_after_partial_index_keeps_unknown_first_key_across_reopen(self):
        work = self.work(8)
        self.pin()
        task, show = self.g.workers["ctx_8"]
        task.update(status="completed", completed_at=iso(START+200))
        index = self.observe(work, 300)
        attempt = self.h.attempt("unknown", request="req_previous")
        self.start([work], [index], [attempt], at=900300)
        key = frame(attempt)["key"]
        show["dispatch"].update(status="completed", completedAt=task["completed_at"][:-1] + "100Z")
        later = self.evidence(self.observe(work, 900310))
        state = self.g.check(1800300, originals=[later])
        self.assertEqual((state["wake"], state["unresolved"], state["issued"]), ("read-original", [key], []))
        wrong = self.g.record("notice-result", 1800301, ref=sha256(attempt), request="req_else", status="accepted",
                              message="msg_previous")
        with self.assertRaises(Blocked):
            self.g.check(1800301, originals=[wrong])
        correct = self.g.record("notice-result", 1800302, ref=sha256(attempt), request="req_previous",
                                status="accepted", message="msg_previous")
        self.assertEqual(self.g.check(1800302, originals=[correct])["issued"], ["origin"])
        state = self.g.check(1800302, originals=[correct, later])
        self.assertEqual((state["notices"][key]["status"], state["issued"]), ("accepted", []))
        self.assertTrue(state["notices"][key]["historical"])
        self.assertEqual(len(self.g.sent), 1)
        self.own_reads_only()

    def test_observed_loss_requires_new_evidenced_progress_not_an_old_registration(self):
        work = self.work(8, 10)
        grant = frame(self.scopes[0])
        self.pin()
        task, show = self.g.workers["ctx_8"]
        active = self.observe(work, 20)
        with patch.dict(show["dispatch"], capabilityRevokedAt=iso(START+100)):
            lost = self.observe(work, 120)
        self.start([work], [lost, active])
        self.assertEqual(self.g.check(1000)["gap_since"], START+100)
        self.assertEqual(self.g.check(900100)["issued"], ["owner"])
        old = self.claim(grant, 50)
        timely = self.observe(old, 75)
        previous = self.evidence(self.observe(old, 900110))
        self.assertFalse(self.g.check(900110, originals=[previous, old])["covered"])
        new = self.claim(grant, 900200)
        current = self.evidence(self.observe(new, 900210))
        state = self.g.check(900210, originals=[new, current])
        self.assertEqual(state["active"], [new[0]])
        self.g.exit(8, 900250)
        exit_row = self.evidence(self.observe(new, 900260))
        state = self.g.check(900260, originals=[exit_row])
        # The new lease ended. Its exit does not attest the old lease before revocation.
        self.assertEqual((state["pending_coverage"], state["wake"]), ([old[0]], "read-original"))
        self.assertFalse(state["missed"] or state["issued"])
        state = self.g.check(900260, originals=[self.evidence(timely)])
        self.assertEqual((state["gap_since"], state["missed"]), (START+900250, []))
        self.assertEqual(self.g.check(1800250, originals=[previous, old, exit_row])["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 2)

    def test_projection_scope_cannot_approve_an_order_or_move_the_hold(self):
        work = self.work(8)
        self.g.exit(8, 200)
        self.pin()
        ready = self.observe(work, 250)
        self.start([work], [ready])
        attested = frame(ready)
        for key, value in (("run", "run_else"), ("coordinator", actor(11)), ("generation", 4)):
            changed = self.evidence(wire(dict(attested, **{key:value})))
            with self.subTest(key=key), self.assertRaises(Blocked):
                self.g.check(1100, originals=[changed])
        with self.assertRaises(Blocked):
            self.g.check(1100, originals=[self.g.record(
                "execution-bound", 1001, order=sha("no order"), run="run_review", coordinator=actor(7), generation=3)])
        self.assertFalse(self.g.sent)
        self.assertIsNone(self.g.check(1100)["order"])
        proof = self.g.root / "proofs" / frame(self.scopes[0])["proof"][7:]
        raw = proof.read_bytes()
        proof.unlink()
        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            self.g.check(900200)
        self.assertFalse(self.g.sent)
        sample.store(proof, raw)
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.own_reads_only()

    def old_wait(self, *, start=100, until=800, wake=600, release=700, worker=False, domain="run_history"):
        resolver = actor(18)
        block = self.g.record("blocked", 50, stage="check", reason="dependency", resolver=resolver,
                              condition="review-return")
        wait = dict(kind="historical-wait", goal=self.c["goal"], target=self.c["target"], holder=sha("holder"),
                    by=self.c["owner"], run=domain, generation=3, coordinator=actor(7),
                    session=resolver, stage="check", blocker=block[0], trigger="worker_done" if worker else "handoff",
                    at=START+start, until=START+until, woke_at=START+wake,
                    proof=self.h.proof(b"independently confirmed wait start and wake"))
        run = dict(id=domain, consumer_generation=3)
        msg = dict(id="msg_wake", run_id=domain, from_handle=resolver, to_handle="run:"+domain,
                   type=wait["trigger"], created_at=iso(START+wake-1), delivered_at=None)
        args = {}
        if worker:
            self.g.worker(8, start)
            self.g.exit(8, wake-2, "failed")
            task, show = self.g.workers["ctx_8"]
            task.update(run_id=domain, created_by_run_generation=3)
            show["dispatch"]["runId"] = domain
            msg.update(from_handle=task["assignee_handle"],
                       payload=dict(taskId=task["id"], dispatchId=task["dispatch_id"], outcome="failed"))
            args = dict(task=task, show=show)
        self.wake_input = wait, run, msg, args
        projected = coverage.wakeup(self.c, wait, run, wire(msg), **args)
        raw = wire(dict(wait, wake=self.h.proof(projected)))
        self.pin([raw])
        ref = sha256(raw)
        return [block, (ref, raw), self.g.record("released", release, reason="resolved", ref=ref),
                self.g.record("released", release+1, reason="resolved", by=resolver, ref=block[0])]

    def test_historical_wake_counts_only_the_original_interval_not_a_holder_wait(self):
        originals = self.old_wait()
        first = self.start(reversed(originals), [])
        state = self.g.check(1100, "before-return", originals=originals)
        self.assertEqual((state["gaps"], state["gap_since"]), ([(START, START+100)], START+600))
        self.assertFalse(state["waiting"] or state["can_return"])
        self.assertEqual(self.g.check(900599)["issued"], [])
        self.assertEqual(self.g.check(900600)["issued"], ["owner"])
        self.assertEqual(self.h.accept(), first)
        self.assertFalse(self.g.check(900600)["issued"])
        self.assertEqual(len(self.g.sent), 1)
        self.own_reads_only()

    def test_historical_worker_done_is_limited_by_deadline_and_does_not_back_send(self):
        originals = self.old_wait(until=400, worker=True)
        self.start(originals, [], at=1800401)
        state = self.g.check(1800500)
        self.assertEqual(state["gap_since"], START+400)
        self.assertEqual([r["due_at"] for r in state["missed"]], [START+900400, START+1800400])
        self.assertFalse(self.g.sent)
        self.assertFalse(state["active"] or state["waiting"])
        self.own_reads_only()

    def test_historical_wait_does_not_hide_parallel_free_work(self):
        self.c["stages"]["independent"] = dict(needs=[], next="verify")
        originals = self.old_wait()
        self.start(originals, [])
        state = self.g.check(1000)
        self.assertEqual((state["gap_since"], state["gaps"]), (START, []))
        self.assertFalse(state["waiting"])
        self.assertFalse(self.g.sent)

    def test_replies_observer_and_unrelated_wakes_are_not_evidence(self):
        self.old_wait(worker=True)
        wait, run, msg, args = self.wake_input
        for changes in (dict(type="status"), dict(type="question"), dict(type="reply"),
                        dict(to_handle="run:run_else"), dict(from_handle="other"),
                        dict(run_id="run_else"), dict(created_at=iso(START+601)),
                        dict(created_at=iso(START+98)),
                        dict(payload=dict(msg["payload"], dispatchId="ctx_other"))):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                coverage.wakeup(self.c, wait, run, wire(dict(msg, **changes)), **args)
        with self.assertRaises(Blocked):
            coverage.wakeup(self.c, wait, dict(run, consumer_generation=4), wire(msg), **args)
        with self.assertRaises(Blocked):
            coverage.wakeup(self.c, dict(wait, session=actor(11)), run, wire(msg), **args)
        with self.assertRaises(Blocked):
            coverage.wakeup(self.c, wait, run, wire(msg))
        self.assertFalse(self.g.sent)

    def test_wait_requires_all_originals_finite_release_and_first_inventory(self):
        for missing in ("wait", "blocker", "release", "wake", "early", "reply", "late", "foreign"):
            with self.subTest(missing=missing):
                t = Coverage()
                t.setUp()
                try:
                    originals = t.old_wait()
                    wait = frame(originals[1][1])
                    if missing in ("wait", "blocker", "release"):
                        originals.pop({"wait":1, "blocker":0, "release":2}[missing])
                    elif missing == "wake":
                        (t.g.root / "proofs" / wait["wake"][7:]).unlink()
                    elif missing == "foreign":
                        originals[2] = t.g.record("released", 700, ref=originals[1][0], reason="resolved",
                                                  by=actor(7))
                    else:
                        originals[2] = t.g.record("released", {"early":599, "reply":700,"late":1100}[missing],
                                                  ref=originals[1][0],
                                                  reason="answered" if missing == "reply" else "resolved")
                    t.h.seal(originals)
                    with self.assertRaises(Blocked):
                        t.h.accept()
                    self.assertFalse(t.g.sent)
                finally:
                    t.doCleanups()

    def test_existing_wait_may_not_be_reopened_as_a_live_wait_or_reused(self):
        first = self.old_wait()
        self.start(first, [])
        actual = self.g.check(1000)
        wait = frame(first[1][1])
        for changes in (dict(woke_at=START+650), dict(generation=4), dict(coordinator=actor(8)),
                        dict(until=START+900000)):
            with self.subTest(changes=changes):
                raw = wire(dict(wait, **changes))
                with self.assertRaises(Blocked):
                    self.g.check(1000, originals=[(sha256(raw), raw)])
        self.assertEqual(self.g.check(1000)["gap_since"], actual["gap_since"])
        old, run, msg, _ = self.wake_input
        for clock in (iso(START+99)[:-1]+"999Z", iso(START+601)):
            with self.assertRaises(Blocked):
                coverage.wakeup(self.c, old, run, wire(dict(msg, created_at=clock)))
        self.own_reads_only()

    def test_coverage_grant_cannot_replace_a_different_recipient_binding(self):
        work = self.work(8, domain="run_destination")
        self.pin()
        with self.assertRaises(Blocked):
            coverage.validate(dict(self.c, origin_route=dict(run="run_destination", generation=3)),
                              self.c["coverage"])
        self.g.exit(8, 200)
        old = self.observe(work, 300)
        self.g.workers["ctx_8"][1]["dispatch"]["completedAt"] = iso(START+200)[:-1]+"001Z"
        conflict = self.observe(work, 301)
        self.h.seal([work], [conflict, old])
        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            self.h.accept()
        self.assertFalse(self.g.sent)

    def test_first_anchor_combines_read_only_duties_and_two_separate_bot_recipients(self):
        import test_delivery_goal_route as routed

        def delegated(h):
            self.h, self.g, self.c = h, h.g, h.c
            duty = self.work(8)
            self.g.exit(8, 200, "failed")
            self.pin()
            return [duty], [self.observe(duty, 300)]

        other = routed.Routed()
        with patch.object(fixtures.Handover, "ended", delegated):
            other.setUp()
        self.addCleanup(other.doCleanups)
        state = other.launch()
        self.assertEqual((state["order"], state["issued"]), (None, ["origin"]))
        self.assertEqual(len(self.g.sent), 2)
        for role in ("owner", "origin"):
            with other.as_role(role):
                seen = other.read(role)
                self.assertEqual(seen["run"], other.routes[role][0])
                self.assertFalse(other.watch().handle(seen["message"])["duplicate"])
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)
        self.own_reads_only()

    def test_historical_release_uses_a_positive_read_before_it_expired_even_on_first_reopen(self):
        work = self.work(9, until=900)
        self.pin()
        active = self.observe(work, 120, until=250)
        release = self.g.record("released", 200, ref=work[0], reason="lost")
        self.start([work, release], [active])
        for at in (1000, 1001):
            state = self.g.check(at, "before-return")
            self.assertEqual((state["gap_since"], state["indeterminate"]), (START+200, False))
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)

    def test_release_and_later_active_appearance_cannot_invent_historical_coverage(self):
        work = self.work(9, until=900)
        self.pin()
        late = self.observe(work, 250)
        release = self.g.record("released", 200, ref=work[0], reason="lost")
        self.h.seal([work, release], [late])
        with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
            self.h.accept()
        self.assertFalse(self.g.sent)

    def test_later_shorter_observation_limits_active_coverage_independent_of_order(self):
        work = self.work(9)
        self.pin()
        long = self.observe(work, 500, until=5000)
        short = self.observe(work, 600, until=1100)
        same = self.observe(work, 600, until=3500)
        self.start([work], [same, short, long])
        self.assertEqual(self.g.check(1099)["next_at"], START+1100)
        for at in (1100, 1101):
            state = self.g.check(at)
            self.assertEqual((state["active"], state["wake"], state["covered"]), ([], "read-original", False))
        fresh = self.evidence(self.observe(work, 1102, until=2200))
        state = self.g.check(1102, originals=[fresh])
        self.assertEqual((state["active"], state["next_at"]), ([work[0]], START+2200))
        self.assertFalse(self.g.sent)
