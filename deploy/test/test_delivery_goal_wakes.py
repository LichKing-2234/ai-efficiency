"""An authorized duty and a different stage's listener can see the same exit."""
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import test_delivery_goal_coverage as history
import test_delivery_goal_segment as limited
from delivery import goal_coverage as coverage
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire

START, actor, iso = history.START, history.actor, history.iso


@contextmanager
def shared(*, suffix=False, task=598, dispatch=598, revoked=None, legacy=False, adjust=None,
           domain="run_review", generation=3, extra=False, until=2_400_000, wait_until=800, woke=600):
    """Construct the two originals separately, before the first batch is pinned."""
    f = history.Coverage()
    scope = limited.Limited() if suffix else f
    scope.setUp()
    try:
        if suffix:
            f.h, f.g, f.c, f.scopes = scope.h, scope.g, scope.c, []
        g, c = f.g, f.c
        c["stages"]["independent"] = dict(needs=[], next="report")
        f.duty = f.work(8, 100, domain=domain, generation=generation)
        f.additional = f.work(9, 120) if extra else None
        f.pin()
        f.live = f.observe(f.duty, 110, until=until)
        f.task, f.show = g.workers["ctx_8"]
        f.d = f.show["dispatch"]
        if task is not None:
            f.task.update(status="failed", completed_at=iso(START+task))
        if dispatch is not None:
            f.d.update(status="failed", completedAt=iso(START+dispatch))
        if revoked is not None:
            f.d["capabilityRevokedAt"] = iso(START+revoked)
        resolver = actor(18)
        block = g.record("blocked", 50, stage="independent", reason="dependency",
                         resolver=resolver, condition="review-return")
        wait = dict(kind="historical-wait", goal=c["goal"], target=c["target"], holder=c["handover"]["holder"],
                    by=c["owner"], run="run_review", generation=3, coordinator=actor(7),
                    session=resolver, stage="independent", blocker=block[0], trigger="worker_done",
                    at=START+100, until=START+wait_until, woke_at=START+woke,
                    proof=f.h.proof(b"listening until the independent return"))
        run = dict(id=wait["run"], consumer_generation=wait["generation"])
        f.msg = dict(id="msg_return", run_id=wait["run"], from_handle=f.task["assignee_handle"],
                     to_handle="run:"+wait["run"], type="worker_done", created_at=iso(START+woke-1),
                     payload=dict(taskId=f.task["id"], dispatchId=f.d["id"], outcome="failed"))
        with patch.dict(f.task, run_id=wait["run"], created_by_run_generation=wait["generation"]), \
                patch.dict(f.d, runId=wait["run"]):
            if adjust:
                adjust(f)
            result = frame(coverage.wakeup(c, wait, run, wire(f.msg), task=f.task, show=f.show))
        if legacy:
            result.pop("terminal")
        f.wake = wire(result)
        raw = wire(dict(wait, wake=f.h.proof(f.wake)))
        f.pin([raw])
        f.wait = [block, (sha256(raw), raw), g.record("released", woke+100, reason="resolved", ref=sha256(raw)),
                  g.record("released", woke+101, by=resolver, reason="resolved", ref=block[0])]
        f.segment = scope if suffix else None
        yield f
    finally:
        scope.doCleanups()


def start(f, *, at=1000, extra=(), observations=(), reverse=False, attempts=()):
    rows = [*f.wait, *extra]
    if f.segment:
        f.segment.build(at=at, duty=(f.duty, f.live), extra=rows, observations=observations, attempts=attempts)
        return f.segment.accept()
    rows.append(f.duty)
    readings = [f.live, *observations]
    if reverse:
        rows.reverse()
        readings.reverse()
    return f.start(rows, readings, attempts, at=at)


class SharedEnd(unittest.TestCase):
    def test_wake_only_terminal_fact_clips_early_activity_and_never_back_sends(self):
        for order in ("single", "reverse", "explicit", "later"):
            with self.subTest(order=order), shared() as f:
                actual = f.observe(f.duty, 800)
                receipt = start(f, at=1800700, reverse=order == "reverse",
                                observations=[actual] if order == "explicit" else [])
                for at in (1800700, 1800701):
                    originals = [f.evidence(actual)] * 2 if order == "later" and at > 1800700 else []
                    state = f.g.check(at, "before-return", originals=originals)
                    self.assertFalse(state["active"] or state["can_return"] or f.g.sent)
                    self.assertEqual(state["gap_since"], START+598)
                    self.assertEqual([r["due_at"] for r in state["missed"]], [START+900598, START+1800598])
                self.assertEqual(f.h.accept(), receipt)
                self.assertEqual(len(f.g.events("handover")), 1)
                f.own_reads_only()

    def test_terminal_projection_carries_raw_distinct_sources_and_native_start(self):
        with shared(task=598, dispatch=599, revoked=250) as f:
            data = frame(f.wake)
            self.assertEqual(data["terminal"], dict(spec=frame(f.duty[1])["spec"],
                             dispatch_clock=f.d["dispatchedAt"], state="exited", clock=iso(START+599), task_status="failed",
                             also={"lost": iso(START+250), "task-ended": iso(START+598)}))
            start(f)
            state = f.g.check(1010)
            self.assertEqual(state["gap_since"], START+250)
            self.assertEqual({o["clock"] for o in f.g.events("observation") if "clock" in o},
                             {iso(START+v) for v in (250, 598, 599)})
            for ms, level in ((900250, "owner"), (1800250, "origin")):
                self.assertFalse(f.g.check(ms-1)["issued"])
                self.assertEqual(f.g.check(ms)["issued"], [level])
                self.assertFalse(f.g.check(ms+1)["issued"])
            self.assertEqual(len(f.g.sent), 2)

    def test_current_and_closed_share_the_same_real_clock_even_after_active_freshness_expires(self):
        for duration, count in ((900000, 0), (900001, 1), (1800000, 1), (1800001, 2)):
            for initial in (True, False):
                with self.subTest(duration=duration, initial=initial), shared(until=200) as f:
                    stop = f.g.record("cancelled", 598+duration, target=f.c["target"])
                    start(f, at=1800700 if initial else 1000, extra=[stop] if initial else [])
                    if not initial:
                        self.assertFalse(f.g.check(1000)["covered"])
                    state = f.g.check(1800700, originals=[stop])
                    self.assertEqual((state["closed"], len(state["missed"])), ("cancelled", count))
                    self.assertEqual(f.g.check(1800700), state)
                    self.assertFalse(f.g.sent)

    def test_limited_interval_keeps_unverified_prefix_and_rechecks_each_prompt(self):
        with shared(suffix=True) as f:
            start(f)
            live = f.g.check(900597)
            self.assertEqual((live["gap_since"], live["segment"]["unverified"]), (START+598, [START, START+100]))
            self.assertFalse(live["covered"] or f.g.sent)
            f.segment.review(900598, "owner", 598)
            self.assertEqual(f.g.check(900598)["issued"], ["owner"])
            again = f.evidence(f.observe(f.duty, 900599))
            self.assertTrue(f.g.check(900599, originals=[again])["segment"]["pending"])
            f.segment.review(1800598, "origin", 598)
            self.assertEqual(f.g.check(1800598, originals=[again])["issued"], ["origin"])
            self.assertFalse(f.g.check(1800599)["issued"])
            self.assertEqual(len(f.g.sent), 2)

    def test_limited_close_counts_only_after_recovery_and_notifies_nobody(self):
        with shared(suffix=True, revoked=200) as f:
            closed = f.g.record("entity-accepted", 1800201, target=f.c["target"])
            start(f, at=1800300, extra=[closed])
            state = f.g.check(1800300)
            self.assertEqual([r["level"] for r in state["missed"]], ["owner", "origin"])
            self.assertEqual(state["segment"]["verified_from"], START+100)
            self.assertEqual(f.g.check(1800300), state)
            self.assertFalse(f.g.sent)

    def test_late_progress_on_a_permanently_ended_dispatch_never_reopens_it(self):
        for timing in ("batch", "reverse", "before-refresh", "reopen"):
            for ms in (598, 650):
                with self.subTest(timing=timing, ms=ms), shared() as f:
                    late = f.claim(frame(f.scopes[0]), ms)
                    with patch.dict(f.task, status="dispatched", completed_at=None), \
                            patch.dict(f.d, status="dispatched", completedAt=None):
                        observation = f.observe(late, 800, until=2000000)
                    if timing in ("batch", "reverse"):
                        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                            start(f, extra=[late], observations=[observation], reverse=timing == "reverse")
                        self.assertFalse(f.g.events("handover"))
                    else:
                        start(f)
                        if timing == "reopen":
                            self.assertEqual(f.g.check(1000)["gap_since"], START+598)
                        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                            f.g.check(1001, originals=[f.evidence(observation), late])
                        self.assertEqual(f.g.check(1001)["gap_since"], START+598)
                    self.assertFalse(f.g.sent)

    def test_same_source_drift_or_identity_change_is_not_a_refinement(self):
        for field in ("task", "dispatch", "revoked"):
            for change in (-1, 1, "precision", "fraction"):
                for when in ("batch", "reverse", "late", "closed"):
                    with self.subTest(field=field, change=change, when=when), shared(revoked=300) as f:
                        row, key = {"task": (f.task, "completed_at"), "dispatch": (f.d, "completedAt"),
                                    "revoked": (f.d, "capabilityRevokedAt")}[field]
                        raw = row[key]
                        stamp = (raw[:-1]+("0Z" if change == "precision" else "001Z") if type(change) is str
                                 else iso(START+(300 if field == "revoked" else 598)+change))
                        with patch.dict(row, {key: stamp}):
                            other = f.observe(f.duty, 810)
                        if when in ("batch", "reverse"):
                            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                                start(f, observations=[other], reverse=when == "reverse")
                            self.assertFalse(f.g.events("handover"))
                        else:
                            start(f)
                            extra = [f.g.record("cancelled", 1100, target=f.c["target"])] if when == "closed" else []
                            before = f.g.check(1100, originals=extra)
                            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                                f.g.check(1101, originals=[f.evidence(other)])
                            after = f.g.check(1101)
                            self.assertEqual(after.get("gap_since"), before.get("gap_since"))
                            self.assertEqual(after["closed"], before["closed"])
                        self.assertFalse(f.g.sent)

    def test_different_model_spec_or_task_cannot_take_over_a_duty(self):
        def runtime(f):
            f.show["worker"]["startOptions"]["runtime"]["model"] = "different"

        def task(f):
            f.task["id"] = f.d["taskId"] = f.msg["payload"]["taskId"] = "task_other"

        def spec(f):
            f.task["spec"] = "different task specification"

        for update in (runtime, task, spec):
            for suffix in (False, True):
                with self.subTest(update=update, suffix=suffix), shared(suffix=suffix, adjust=update) as f:
                    with self.assertRaisesRegex(Blocked, "changed-goal-dispatch"):
                        start(f)
                    self.assertFalse(f.g.sent or f.g.events("handover"))

    def test_legacy_digest_needs_its_own_original_terminal_projection(self):
        for source in ("missing", "different", "matching"):
            with self.subTest(source=source), shared(legacy=True) as f:
                if source == "different":
                    f.task["completed_at"] = iso(START+599)
                readings = [] if source == "missing" else [f.observe(f.duty, 800)]
                if source == "matching":
                    start(f, observations=readings)
                    self.assertEqual(f.g.check(1100)["gap_since"], START+598)
                else:
                    with self.assertRaisesRegex(Blocked, "missing-historical-terminal"):
                        start(f, observations=readings)
                    self.assertFalse(f.g.events("handover"))
                self.assertFalse(f.g.sent)

    def test_wake_is_not_an_observation_of_work(self):
        with shared() as f:
            f.h.seal([*f.wait, f.duty])
            with self.assertRaises(Blocked):
                f.h.accept()
            self.assertFalse(f.g.events("handover") or f.g.sent)

    def test_other_generation_domain_and_parallel_work_do_not_inherit_the_exit(self):
        for kwargs in (dict(domain="run_other"), dict(generation=4), dict(domain="run_other", legacy=True)):
            with self.subTest(kwargs=kwargs), shared(**kwargs) as f:
                start(f)
                self.assertEqual(f.g.check(1800700)["active"], [f.duty[0]])
                self.assertFalse(f.g.sent)
        with shared(extra=True) as f:
            start(f, extra=[f.additional], observations=[f.observe(f.additional, 180, until=1900000)])
            self.assertEqual(f.g.check(1100)["active"], [f.additional[0]])
            f.g.exit(9, 1300, "failed")
            other = f.evidence(f.observe(f.additional, 1350))
            self.assertEqual(f.g.check(1350, originals=[other])["gap_since"], START+1300)
            self.assertFalse(f.g.check(901299)["issued"])
            self.assertEqual(f.g.check(901300)["issued"], ["owner"])
            self.assertEqual(len(f.g.sent), 1)

    def test_wait_and_duty_keep_their_own_endpoints(self):
        for until, expected in ((400, 598), (800, 600)):
            with self.subTest(until=until), shared(wait_until=until) as f:
                done = [f.g.record("stage-done", 598, stage=s) for s in ("check", "verify")]
                start(f, extra=done)
                self.assertEqual(f.g.check(1100)["gap_since"], START+expected)
                self.assertFalse(f.g.sent)

    def test_distinct_clock_and_earlier_revocation_do_not_repeat_owner(self):
        with shared(task=500, dispatch=None) as f:
            start(f)
            self.assertEqual(f.g.check(900500)["issued"], ["owner"])
            f.d.update(status="failed", completedAt=iso(START+500)[:-1]+"001Z")
            later = f.evidence(f.observe(f.duty, 900600))
            state = f.g.check(900600, originals=[later])
            self.assertEqual((state["gap_since"], state["issued"]), (START+501, []))
            f.d["capabilityRevokedAt"] = iso(START+300)
            earlier = f.evidence(f.observe(f.duty, 900700))
            state = f.g.check(900700, originals=[earlier, later])
            self.assertEqual((state["gap_since"], state["issued"]), (START+300, []))
            self.assertEqual(f.g.check(1800300)["issued"], ["origin"])
            self.assertFalse(f.g.check(1800301, originals=[later, earlier])["issued"])
            self.assertEqual(len(f.g.sent), 2)
        for task, expected in ((610, 598), (590, 590)):
            with self.subTest(task=task), shared(task=task) as f:
                start(f)
                self.assertEqual(f.g.check(1000)["gap_since"], START+expected)

    def test_fresh_duty_after_loss_and_before_exit_ends_at_the_real_exit(self):
        with shared(revoked=200) as f:
            next_duty = f.claim(frame(f.scopes[0]), 250)
            with patch.dict(f.task, status="dispatched", completed_at=None), \
                    patch.dict(f.d, status="dispatched", completedAt=None, capabilityRevokedAt=None):
                observation = f.observe(next_duty, 300, until=2000000)
            start(f, extra=[next_duty], observations=[observation])
            state = f.g.check(1001)
            self.assertIn((START+200, START+250), state["gaps"])
            self.assertEqual((state["gap_since"], state["active"]), (START+598, []))
            self.assertFalse(f.g.sent)

    def test_prior_unknown_stays_occupied_until_the_exact_original_is_read(self):
        with shared() as f:
            gap = START+598
            key = fingerprint([f.c["goal"], "owner", gap])
            prior = f.h.attempt("unknown", request="req_previous", key=key, gap_since=gap,
                                issued_at=gap+900000)
            receipt = start(f, at=900600, attempts=[prior])
            for at in (900601, 1800598):
                state = f.g.check(at)
                self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
            self.assertEqual(f.h.accept(), receipt)
            correct = f.g.record("notice-result", 1800600, ref=sha256(prior), request="req_previous",
                                 status="accepted", message="msg_previous")
            self.assertEqual(f.g.check(1800600, originals=[correct])["issued"], ["origin"])
            self.assertFalse(f.g.check(1800601, originals=[correct])["issued"])
            self.assertEqual(len(f.g.sent), 1)

    def test_one_native_message_cannot_be_reused_by_a_different_wait_or_generation(self):
        for worker in (False, True):
            for generation, changed in ((3, "original"), (4, "original"), (4, "body"), (4, "id")):
                with self.subTest(worker=worker, generation=generation, changed=changed):
                    f = history.Coverage()
                    f.setUp()
                    try:
                        items = f.old_wait(worker=worker)
                        wait, run, msg, args = f.wake_input
                        wait.update(generation=generation, proof=f.h.proof(b"other wait"), woke_at=START+700)
                        if worker:
                            args["task"]["created_by_run_generation"] = generation
                        if changed == "body":
                            msg["body"] = "another version"
                        if changed == "id":
                            msg["id"] = "msg_second"
                        other = coverage.wakeup(f.c, wait, dict(run, consumer_generation=generation),
                                                wire(msg), **args)
                        raw = wire(dict(wait, wake=f.h.proof(other)))
                        f.pin([items[1][1], raw])
                        items.extend([(sha256(raw), raw), f.g.record("released", 700, reason="resolved",
                                                                     ref=sha256(raw))])
                        if changed == "id":
                            f.start(items, [])
                            self.assertEqual(f.g.check(1100)["gap_since"], START+700)
                        else:
                            f.h.seal(items)
                            with self.assertRaisesRegex(Blocked, "reused-historical-wake"):
                                f.h.accept()
                            self.assertFalse(f.g.events("handover"))
                        self.assertFalse(f.g.sent)
                    finally:
                        f.doCleanups()

    def test_limited_history_rejects_the_same_terminal_conflicts_before_or_after_import(self):
        for batch in (True, False):
            with self.subTest(batch=batch), shared(suffix=True, revoked=310) as f:
                with patch.dict(f.d, capabilityRevokedAt=iso(START+311)):
                    wrong = f.observe(f.duty, 900)
                if batch:
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        start(f, observations=[wrong])
                    self.assertFalse(f.g.events("handover"))
                else:
                    start(f)
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        f.g.check(1100, originals=[f.evidence(wrong)])
                    self.assertFalse(f.g.events("issue"))
                self.assertFalse(f.g.sent)

    def test_missing_wake_evidence_on_reopen_cannot_revive_the_old_active_duty(self):
        with shared() as f:
            start(f)
            path = f.g.root / "proofs" / sha256(f.wake)[7:]
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(900598, "before-return")
            self.assertFalse(f.g.sent or f.g.events("issue"))
            history.sample.store(path, f.wake)
            self.assertEqual(f.g.check(900599)["issued"], ["owner"])
            self.assertFalse(f.g.check(900600)["issued"])
            self.assertEqual(len(f.g.sent), 1)
