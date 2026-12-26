"""An ended Task may release its two link fields before its host stops."""
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import test_delivery_goal_coverage as history
import test_delivery_goal_segment as limited
from delivery import goal_access as access, goal_coverage as coverage
from delivery.common import Blocked
from delivery.flow import frame, wire

START, iso, actor = history.START, history.iso, history.actor


@contextmanager
def example(*, suffix=False, other=False, completed=500, task_end=501, revoked=500):
    f = history.Coverage()
    host = limited.Limited() if suffix else f
    host.setUp()
    try:
        if suffix:
            f.g, f.c, f.h, f.scopes = host.g, host.c, host.h, []
        f.segment = host if suffix else None
        f.duty = f.work(8, 100)
        f.extra = [f.work(9, 120)] if other else []
        f.pin()
        f.live = f.observe(f.duty, 130, until=2200000)
        f.others = [f.observe(x, 135, until=2200000) for x in f.extra]
        f.task, f.show = f.g.workers["ctx_8"]
        d = f.show["dispatch"]
        if task_end is not None:
            f.task.update(completed_at=iso(START+task_end), status="completed")
        if completed is not None:
            d.update(completedAt=iso(START+completed), status="completed")
            f.show["worker"].update(state="settled", stage="succeeded")
        if revoked is not None:
            d["capabilityRevokedAt"] = iso(START+revoked)
        f.handle = f.task["assignee_handle"]
        # dispatch-show is an independently retained record. It is not
        # reconstructed from the cleared index when the source is checked.
        f.d = f.g.native(None, "dispatch-show", "--task", f.task["id"])["dispatch"]
        f.d["creator_orca_session_id"] = actor(7).split(":")[1]
        f.g.calls.clear()
        f.task.update(dispatch_id=None, assignee_handle=None)
        yield f
    finally:
        host.doCleanups()


def project(f, at=600):
    return access.project(f.c, f.duty[1], f.task, f.show, START+at, START+2200000, dispatch=f.d)


def start(f, *sources, at=200):
    if f.segment:
        f.segment.build(duty=(f.duty, f.live), extra=f.extra, observations=[*f.others, *sources], at=at)
        return f.segment.accept()
    return f.start([f.duty, *f.extra], [f.live, *f.others, *sources], at=at)


class ClearedIndex(unittest.TestCase):
    def test_exact_original_dispatch_verifies_cleared_index_without_using_live_host(self):
        for suffix in (False, True):
            for first in (False, True):
                with self.subTest(suffix=suffix, initial=first), example(suffix=suffix) as f:
                    original = wire([f.task, f.show, f.d])
                    self.assertEqual(f.show["observation"]["status"], "live")
                    with self.assertRaises(Blocked):
                        f.observe(f.duty, 600)
                    raw = project(f)
                    obs = frame(raw)["observation"]
                    self.assertEqual((obs["state"], obs["clock"], obs["also"]),
                                     ("exited", iso(START+500), {"task-ended": iso(START+501), "lost": iso(START+500)}))
                    self.assertEqual(wire([f.task, f.show, f.d]), original)
                    if first:
                        receipt = start(f, raw, at=1800501)
                    else:
                        receipt = start(f)
                        self.assertEqual(f.g.check(210)["active"], [f.duty[0]])
                        f.g.check(610, originals=[f.evidence(raw)])
                    if suffix:
                        f.segment.review(1800502 if first else 620)
                    for _ in range(2):
                        s = f.g.check(1800502 if first else 620, originals=[f.evidence(raw)])
                        self.assertEqual(s["gap_since"], START+500)
                        self.assertFalse(s["can_return"] or s["active"] or f.g.sent)
                        if first and suffix:
                            self.assertEqual(s["wake"], "read-original")  # open suffix needs per-level approval
                        self.assertEqual([item["level"] for item in s["missed"]],
                                         ["owner", "origin"] if first and not suffix else [])
                    self.assertEqual(f.segment.accept() if suffix else f.h.accept(), receipt)
                    closed = f.g.record("cancelled", 1800510, target=f.c["target"])
                    f.g.check(1800510, originals=[closed])
                    if suffix:
                        f.segment.review(1800511)
                    audited = f.g.check(1800511)
                    self.assertEqual([r["due_at"] for r in audited["missed"]], [START+900500, START+1800500])
                    self.assertFalse(f.g.sent)
                    f.own_reads_only()

    def test_recycled_identity_partial_clearing_and_clock_disagreements_fail(self):
        with example() as f:
            for key, value in dict(run_id="run_other", consumer_generation=4, id="ctx_2", task_id="task_2",
                                   assignee_handle="structworker_"+actor(99).split(":")[1],
                                   assignee_orca_session_id=actor(77), creator_orca_session_id=actor(88),
                                   host_scope="{}", process_incarnation="structured:"+actor(2).split(":")[1],
                                   completed_at=iso(START+501), dispatched_at=iso(START+101),
                                   capability_revoked_at=iso(START+499), status="dispatched").items():
                with self.subTest(field=key), patch.dict(f.d, {key:value}), self.assertRaises(Blocked):
                    project(f)
            for obj, key, wrong in ((f.task, "dispatch_id", "ctx_8"), (f.task, "assignee_handle", f.handle),
                                    (f.task, "id", "task_9"), (f.task, "spec", "different duty"),
                                    (f.task, "created_by_run_generation", 4),
                                    (f.show["terminalResource"], "ownerDispatchId", "ctx_other"),
                                    (f.show["worker"], "dispatchId", "ctx_9")):
                with self.subTest(key=key), patch.dict(obj, {key:wrong}), self.assertRaises(Blocked):
                    project(f)
            for key in ("dispatch_id", "assignee_handle"):
                with patch.dict(f.task):
                    del f.task[key]
                    with self.assertRaises(Blocked):
                        project(f)
            self.assertFalse(f.g.calls or f.g.sent)

    def test_no_positive_liveness_or_terminal_from_nulls_alone(self):
        with example(completed=None, task_end=None, revoked=None) as f:
            with self.assertRaises(Blocked):
                project(f)
            self.assertFalse(f.g.calls or f.g.sent)

    def test_unlinked_index_holds_across_reopen_until_a_corroborated_read(self):
        for suffix in (False, True):
            for extra in (False, True):
                with self.subTest(suffix=suffix, independent=extra), example(suffix=suffix, other=extra) as f:
                    start(f)
                    pending = access.unlinked(f.c, f.duty[1], f.task, START+550, START+560)
                    self.assertNotIn(f.task["spec"].encode(), pending)
                    with patch.dict(f.d, consumer_generation=4), self.assertRaises(Blocked):
                        project(f)
                    for i, inputs in enumerate(([f.evidence(pending)], [], [f.evidence(pending)])):
                        if suffix and i:
                            f.segment.review(560+i)
                        state = f.g.check(560+i, originals=inputs)
                        self.assertEqual((state["wake"], state["gap_since"]), ("read-original", None))
                        self.assertEqual(state["pending_coverage"], [f.duty[0]])
                        self.assertNotIn(f.duty[0], state["active"])
                        if extra:
                            self.assertIn(f.extra[0][0], state["active"])
                        self.assertFalse(state["can_return"] or state["missed"] or f.g.sent)
                    # The old active bytes cannot clear the negative observation.
                    self.assertFalse(f.g.check(565, originals=[f.evidence(f.live)])["can_return"])
                    f.g.check(650, originals=[f.evidence(project(f))])
                    if suffix:
                        f.segment.review(651)
                    known = f.g.check(651)
                    self.assertFalse(known.get("pending_coverage") or known["indeterminate"])
                    self.assertEqual(known["active"], [ref for ref, _ in f.extra])
                    self.assertEqual(known["gap_since"], None if extra else START+500)
                    self.assertFalse(f.g.sent)
                    f.own_reads_only()

    def test_missing_link_cannot_bootstrap_or_override_a_proven_task_clock(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), example(suffix=suffix) as f:
                pending = access.unlinked(f.c, f.duty[1], f.task, START+550, START+1600)
                with self.assertRaisesRegex(Blocked, "goal-link-unresolved"):
                    start(f, pending, at=610)
                self.assertFalse(f.g.events("handover") or f.g.sent)
            with example(suffix=suffix) as f:
                start(f)
                pending = access.unlinked(f.c, f.duty[1], f.task, START+550, START+1600)
                f.g.check(570, originals=[f.evidence(pending)])
                with patch.dict(f.task, completed_at=iso(START+502)):
                    changed = f.evidence(project(f))
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    f.g.check(620, originals=[changed])
                self.assertEqual(f.g.check(621)["wake"], "read-original")
                self.assertNotIn(changed[0], f.g.events("facts")[-1])
                self.assertFalse(f.g.sent)

    def test_revocation_without_completion_and_late_independent_terminal(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), example(suffix=suffix, completed=None, task_end=None, revoked=310) as f:
                start(f)
                lost = project(f, 320)
                self.assertEqual(frame(lost)["observation"]["state"], "lost")
                f.g.check(330, originals=[f.evidence(lost)])
                if suffix:
                    f.segment.review(340)
                self.assertEqual(f.g.check(340)["gap_since"], START+310)
                f.show["dispatch"].update(completedAt=iso(START+500), status="completed")
                f.d.update(completed_at=iso(START+500), status="completed")
                f.task.update(completed_at=iso(START+501), status="completed")
                both = project(f)
                self.assertIn("task-ended", frame(both)["observation"]["also"])
                f.g.check(610, originals=[f.evidence(both)])
                if suffix:
                    f.segment.review(620)
                self.assertEqual(f.g.check(620)["gap_since"], START+310)
                with patch.dict(f.task, completed_at=iso(START+502)):
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        f.g.check(630, originals=[f.evidence(project(f, 625))])
                self.assertFalse(f.g.sent)

    def test_worker_done_uses_its_exact_handle_and_original_not_just_the_wait_fields(self):
        with example() as f:
            wait = dict(kind="historical-wait", goal=f.c["goal"], target=f.c["target"],
                        holder=f.c["handover"]["holder"], by=f.c["owner"],
                        run="run_review", generation=3, coordinator=actor(7), session=actor(18),
                        stage="verify", blocker=history.sha("blocked"), trigger="worker_done",
                        at=START+150, until=START+1000, woke_at=START+650, proof=history.sha("listener"))
            run = dict(id=wait["run"], consumer_generation=wait["generation"])
            row = dict(id="msg_return", run_id=wait["run"], from_handle=f.handle, to_handle="run:"+wait["run"],
                       type="worker_done", created_at=iso(START+640),
                       payload=dict(taskId=f.task["id"], dispatchId=f.d["id"], outcome="succeeded"))

            def reduce():
                return frame(coverage.wakeup(f.c, wait, run, wire(row), task=f.task, show=f.show, dispatch=f.d))

            wake = reduce()
            self.assertEqual(wake["worker"], frame(project(f))["observation"]["source"])
            self.assertEqual(wake["terminal"]["also"], {"lost": iso(START+500), "task-ended": iso(START+501)})
            for obj, key, value in ((row, "from_handle", "structworker_"+actor(22).split(":")[1]),
                                    (row["payload"], "dispatchId", "ctx_other"),
                                    (f.d, "consumer_generation", 4), (f.d, "task_id", "task_9")):
                with self.subTest(key=key), patch.dict(obj, {key:value}), self.assertRaises(Blocked):
                    reduce()
            self.assertFalse(f.g.sent or f.g.calls)

    def test_source_coordinator_checks_its_exact_task_and_does_not_fallback_on_failure(self):
        g = history.sample.Continuity()
        self.addCleanup(g.doCleanups)
        g.setUp()
        duty = g.worker(8, 100)
        self.assertTrue(g.check(150, originals=[duty])["can_return"])
        g.exit(8, 500)
        task, show = g.workers["ctx_8"]
        show["dispatch"]["capabilityRevokedAt"] = iso(START+500)
        show["worker"].update(state="settled", stage="succeeded")
        row = g.native(None, "dispatch-show", "--task", task["id"])
        task.update(dispatch_id=None, assignee_handle=None, completed_at=iso(START+501))
        initial = g.native

        def source(ctx, verb, *args, **kwargs):
            if verb == "dispatch-show":
                self.assertEqual(args, ("--task", "task_8"))
                return row
            return initial(ctx, verb, *args, **kwargs)

        with patch.object(g, "native", side_effect=source):
            with patch.dict(row["dispatch"], id="ctx_other"):
                held = g.check(600)
                self.assertTrue(held["indeterminate"])
                self.assertFalse(held["can_return"] or held["active"] or held["missed"])
                self.assertEqual(g.events("observation")[-1]["state"], "unknown")
            self.assertEqual(g.check(610)["gap_since"], START+500)
            self.assertFalse(g.check(900499)["issued"])
            self.assertEqual(g.check(900500)["issued"], ["owner"])
            self.assertFalse(g.check(900501)["issued"])
            self.assertEqual(len(g.sent), 1)

    def test_a_different_active_task_does_not_mask_an_earlier_completed_task_changing(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), example(suffix=suffix, other=True) as f:
                terminal = project(f)
                start(f, terminal, at=700)
                with patch.dict(f.task, completed_at=iso(START+501)[:-1]+"0001Z"):
                    changed = f.evidence(project(f, at=701))
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    f.g.check(702, originals=[changed])
                self.assertEqual(f.g.events("handover")[0]["manifest"]["observations"].count(
                    history.sha256(terminal)), 1)
                self.assertNotIn(changed[0], f.g.events("facts")[-1])
                self.assertFalse(f.g.sent)

    def test_original_task_scope_and_authorized_execution_scope_are_not_interchangeable(self):
        f = history.fixtures.Handover()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.seal(*f.ended())
        f.accept()
        admitted, bound, work = f.authorized()
        task, show = f.g.workers["ctx_9"]
        f.g.exit(9, 1500, "failed")
        d = f.g.native(None, "dispatch-show", "--task", task["id"])["dispatch"]
        d["creator_orca_session_id"] = actor(5).split(":")[1]
        task.update(dispatch_id=None, assignee_handle=None)
        with self.assertRaises(Blocked):
            access.project(f.c, work[1], task, show, START+1550, START+2000, dispatch=d)
        with patch.dict(d, creator_orca_session_id=actor(1)), self.assertRaises(Blocked):
            access.project(f.c, work[1], task, show, START+1550, START+2000, authority=bound[1], dispatch=d)
        src = access.project(f.c, work[1], task, show, START+1550, START+2000, authority=bound[1], dispatch=d)
        self.assertNotIn(task["spec"].encode(), src)
        self.assertNotIn(d["assignee_handle"].encode(), src)
        ended = f.p.evidence(src, kind="observed", ref=work[0], at=START+1550, by=actor(5))
        state = f.g.check(1600, originals=[ended, work, bound, admitted])
        self.assertEqual((state["gap_since"], state["order"]), (START+1500, history.sha("order")))
        self.assertFalse(f.g.sent)

    def test_millisecond_rounding_or_an_earlier_projection_cannot_clear_a_new_notice(self):
        with example() as f:
            t = f.task["completed_at"][:-1]+"0001Z"
            with patch.dict(f.task, completed_at=t):
                before = project(f)
                start(f, before, at=640)
                missing = access.unlinked(f.c, f.duty[1], f.task, START+700, START+710)
                for seen in ([f.evidence(missing)], [f.evidence(before)], []):
                    self.assertEqual(f.g.check(750, originals=seen)["wake"], "read-original")
                with patch.dict(f.task, completed_at=t[:-2]+"2Z"):
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        f.g.check(770, originals=[f.evidence(project(f, 760))])
                self.assertFalse(f.g.sent)

    def test_linkage_without_a_clock_requires_corroboration_and_allows_real_late_completion(self):
        with example(completed=None, task_end=None, revoked=None) as f:
            start(f)
            missing = access.unlinked(f.c, f.duty[1], f.task, START+300, START+310)
            self.assertEqual(f.g.check(350, originals=[f.evidence(missing)])["wake"], "read-original")
            f.task.update(status="completed", completed_at=iso(START+501))
            f.show["dispatch"].update(status="completed", completedAt=iso(START+500))
            f.d.update(status="completed", completed_at=iso(START+500))
            actual = f.evidence(project(f))
            self.assertEqual(f.g.check(601, originals=[actual])["gap_since"], START+500)
            self.assertEqual(f.g.check(900500)["issued"], ["owner"])
            self.assertFalse(f.g.check(900501)["issued"])
            self.assertEqual(len(f.g.sent), 1)
