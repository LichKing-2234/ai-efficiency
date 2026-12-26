"""Original coordinator re-reads of the same synthetic Task and Dispatch."""
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_linkage as linkage
import test_delivery_goal_wakes as wakes
from delivery import goal, goal_access as access
from delivery.common import Blocked
from delivery.flow import frame, wire

START, iso = sample.START, sample.iso


@contextmanager
def coordinator(*, indexed=True, until=4000000, other=False):
    g = sample.Continuity()
    g.setUp()
    try:
        g.duty = g.worker(8, until=until)
        g.peer = [g.worker(9)] if other else []
        watch = goal.Goal(g.root, g.anchor)

        def step(ms, *originals):
            g.now = START + ms
            return watch.check("resume", originals=originals)

        g.step = step
        g.step(0, g.duty, *g.peer)
        g.task, g.show = g.workers["ctx_8"]
        if indexed:
            g.task.update(status="completed", completed_at=iso(START+1001))
            g.step(1002)
        g.linked = g.task.copy()
        g.show["dispatch"].update(status="completed", completedAt=iso(START+1000),
                                  capabilityRevokedAt=iso(START+1000))
        g.show["worker"].update(state="settled", stage="succeeded")
        g.dispatch = g.native(None, "dispatch-show", "--task", "task_8")["dispatch"]
        g.task.update(dispatch_id=None, assignee_handle=None)
        native = g.native
        g.fault = None

        def read(ctx, verb, *args, **kwargs):
            if verb == "dispatch-show":
                if args != ("--task", "task_8"):
                    raise AssertionError(args)
                if g.fault == "missing":
                    raise OSError("no independent Dispatch")
                if g.fault == "wrong":
                    return dict(dispatch=dict(g.dispatch, task_id="task_other"))
                if g.fault == "interrupted":
                    raise KeyboardInterrupt
                return dict(dispatch=g.dispatch)
            if verb == "worker-show" and args[1] == "ctx_8" and g.fault == "worker":
                raise OSError("no worker")
            if verb == "task-list" and g.fault == "offline":
                raise OSError("index unavailable")
            result = native(ctx, verb, *args, **kwargs)
            if verb == "task-list" and g.fault == "duplicate":
                result["tasks"].append(g.task.copy())
            return result

        with patch.object(g, "native", side_effect=read):
            yield g
    finally:
        g.doCleanups()


class CoordinatorReread(unittest.TestCase):
    def pending(self, g, state):
        self.assertEqual(state["wake"], "read-original")
        self.assertTrue(state["indeterminate"])
        self.assertFalse(state["issued"] or state["can_return"] or state["missed"])
        self.assertNotIn(g.duty[0], state["active"])
        self.assertIsNone(state["gap_since"])

    def incomplete(self, g, status="completed"):
        g.task.update(g.linked, status=status, completed_at=None)
        g.show["dispatch"].update(status="dispatched", completedAt=None, capabilityRevokedAt=None)
        g.show["worker"].update(state="ready", stage="input_accepted")

    def test_first_bound_terminal_without_a_clock_precedes_worker_reads_and_survives_restart(self):
        for first, changed in (("completed", "failed"), ("failed", "completed")):
            for fault in (None, "interrupt", "worker", "absent-clock"):
                with self.subTest(status=first, fault=fault), coordinator(indexed=False) as g:
                    self.incomplete(g, first)
                    if fault == "absent-clock":
                        del g.task["completed_at"]
                    if fault == "interrupt":
                        with patch.object(goal.native, "exits", side_effect=KeyboardInterrupt), \
                                self.assertRaises(KeyboardInterrupt):
                            g.step(1002)
                    else:
                        g.fault = fault
                        self.pending(g, g.check(1002))
                    held = [r for r in g.events("observation") if r.get("task_status") == first]
                    self.assertEqual(len(held), 1)
                    self.assertEqual((held[0]["state"], held[0]["at"]), ("unknown", START+1002))
                    self.assertNotIn("clock", held[0])
                    g.fault = None
                    g.exit(8, 1003, changed)
                    for ms in (901003, 1801003):
                        state = g.check(ms)
                        self.assertTrue(state["indeterminate"])
                        self.assertEqual(state["wake"], "read-original")
                        self.assertFalse(state["active"] or state["issued"] or state["missed"] or g.sent)
                    rows = g.events("observation")
                    self.assertNotIn(changed, [r.get("task_status") for r in rows])
                    self.assertTrue(any("disputed_task" in r for r in rows))
                    self.assertIn(("exited", iso(START+1003)),
                                  [(r["state"], r["clock"]) for r in rows if r.get("index_disputed")])
                    # Only the Task changes back. The independent Dispatch cutoff remains in force.
                    g.task.update(status=first, completed_at=iso(START+1001))
                    resolved = g.check(1801004)
                    self.assertEqual((resolved["gap_since"], resolved["issued"]), (START+1001, ["owner", "origin"]))
                    self.assertFalse(g.check(1801005)["issued"])
                    self.assertEqual(len(g.sent), 2)

    def test_clockless_terminal_on_first_identity_read_and_late_matching_clock(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), coordinator(indexed=False) as g:
                self.incomplete(g)
                other = g.worker(7)
                task, show = g.workers["ctx_7"]
                task.update(status="failed", completed_at=None)
                self.pending(g, g.step(1002, other))
                first = next(r for r in g.events("observation") if r["ref"] == other[0])
                self.assertEqual((first["state"], first["task_status"]), ("unknown", "failed"))
                self.assertIn("identity", first)
                self.assertNotIn("clock", first)
                task.update(status="completed", completed_at=iso(START+1000))
                self.pending(g, g.check(1003))
                self.assertFalse(any(r.get("task_status") == "completed" and r["ref"] == other[0]
                                     for r in g.events("observation")))
                task["status"] = "failed"
                g.task["completed_at"] = iso(START+1001)
                if fallback:
                    g.fault = "worker"
                for ms, issued in ((901000, []), (901001, ["owner"]), (1801000, []), (1801001, ["origin"])):
                    state = g.check(ms)
                    self.assertEqual((state["gap_since"], state["issued"]), (START+1001, issued))
                self.assertEqual(len(g.sent), 2)

    def test_missing_task_time_cannot_be_replaced_by_live_display_or_a_different_index(self):
        for cleared in (False, True):
            with self.subTest(cleared=cleared), coordinator(indexed=False) as g:
                self.incomplete(g)
                if cleared:
                    g.task.update(dispatch_id=None, assignee_handle=None)
                    g.fault = "missing"
                self.pending(g, g.check(1002))
                g.fault = None
                g.task.update(g.linked)
                self.pending(g, g.check(1003))
                g.task.update(status="failed", completed_at=None)
                self.pending(g, g.check(1004))
                g.task.update(dispatch_id=None, assignee_handle=None, completed_at=iso(START+1001))
                g.show["dispatch"].update(status="completed", completedAt=iso(START+1000),
                                          capabilityRevokedAt=iso(START+1000))
                self.pending(g, g.check(901000))
                self.assertFalse(g.sent)
                g.task["status"] = "completed"
                self.assertEqual(g.check(901001)["issued"], ["owner"])
                self.assertFalse(g.check(901002)["issued"])

    def test_clockless_task_dispute_does_not_erase_a_peer_or_a_real_revocation(self):
        with coordinator(indexed=False, other=True) as g:
            self.incomplete(g)
            self.assertEqual(g.check(1002)["active"], [g.peer[0][0]])
            g.task.update(status="failed", completed_at=iso(START+1003))
            g.show["dispatch"].update(capabilityRevokedAt=iso(START+1000))
            state = g.check(1005)
            self.assertEqual(state["active"], [g.peer[0][0]])
            self.assertTrue(state["covered"] and state["can_return"])
            self.assertTrue(any(o.get("index_disputed") and o["state"] == "lost"
                                and o["clock"] == iso(START+1000) for o in g.events("observation")))
            g.exit(9, 2000)
            self.assertEqual(g.check(901999)["gap_since"], START+2000)
            self.assertEqual(g.check(902000)["issued"], ["owner"])
            self.assertEqual(g.check(1802000)["issued"], ["origin"])
            self.assertEqual(len(g.sent), 2)

    def test_disputed_task_cannot_be_settled_by_a_stale_active_row_but_dispatch_clocks_survive(self):
        for field in ("completedAt", "capabilityRevokedAt"):
            with self.subTest(field=field), coordinator(indexed=False) as g:
                self.incomplete(g)
                self.pending(g, g.check(1002))
                g.task.update(g.linked)
                if field == "completedAt":
                    g.show["dispatch"]["status"] = "completed"
                g.show["dispatch"][field] = iso(START+1000)
                state = g.check(901000)
                self.assertTrue(state["indeterminate"])
                self.assertFalse(state["issued"] or state["active"] or state["missed"])
                last = g.events("observation")[-1]
                self.assertTrue(last["index_disputed"])
                self.assertEqual(last["clock"], iso(START+1000))
                self.assertNotIn("task_status", last)
                g.task.update(status="completed", completed_at=iso(START+1001))
                self.assertEqual(g.check(901001)["issued"], ["owner"])

    def test_later_progress_cannot_revive_an_explicit_terminal_after_revocation(self):
        for terminal in (None, "failed"):
            with self.subTest(terminal=terminal), coordinator(indexed=False) as g:
                self.incomplete(g, terminal or "dispatched")
                g.show["dispatch"]["capabilityRevokedAt"] = iso(START+1000)
                self.assertEqual(g.check(1002)["gap_since"], START+1000)
                g.task.update(g.linked)
                g.show["dispatch"]["capabilityRevokedAt"] = None
                claim = frame(g.duty[1])
                progress = g.record("assigned", 1004, until=START+2000000,
                                    **{k: claim[k] for k in ("stage", "next", "session", "taskId", "dispatchId", "spec")})
                state = g.check(1005, originals=[progress])
                if terminal:
                    self.pending(g, state)
                    self.assertFalse(g.check(901000)["issued"])
                else:
                    self.assertEqual(state["active"], [progress[0]])
                    self.assertTrue(state["can_return"])

    def test_valid_bound_index_precedes_interrupt_or_wrong_worker_even_with_a_task_clock(self):
        for fault in ("interrupt", "wrong-worker"):
            with self.subTest(fault=fault), coordinator(indexed=False) as g:
                self.incomplete(g)
                g.task["completed_at"] = iso(START+1000)
                if fault == "interrupt":
                    with patch.object(goal.native, "exits", side_effect=KeyboardInterrupt), \
                            self.assertRaises(KeyboardInterrupt):
                        g.check(1002)
                else:
                    with patch.dict(g.show["dispatch"], taskId="task_other"):
                        self.pending(g, g.check(1002))
                first, = [o for o in g.events("observation") if "task_clock" in o]
                self.assertEqual((first["task_status"], first["task_clock"]), ("completed", iso(START+1000)))
                g.exit(8, 1003, "failed")
                conflict = g.check(901003)
                self.assertTrue(conflict["indeterminate"])
                self.assertFalse(conflict["issued"] or conflict["missed"] or g.sent)
                g.task.update(status="completed", completed_at=iso(START+1000))
                self.assertEqual(g.check(901004)["issued"], ["owner"])

    def test_impossible_task_clock_cannot_replace_an_earlier_terminal_or_forbid_correction(self):
        for cleared in (False, True):
            for tick in (-1, 1003):
                for pinned in (False, True):
                    with self.subTest(cleared=cleared, tick=tick, pinned=pinned), coordinator(indexed=False) as g:
                        self.incomplete(g)
                        if cleared:
                            g.task.update(dispatch_id=None, assignee_handle=None)
                        if pinned:
                            self.pending(g, g.check(1001))
                        g.task["completed_at"] = iso(START+tick)
                        self.pending(g, g.check(1002))
                        bad = g.events("observation")[-1]
                        self.assertEqual(bad["reason"], "invalid-goal-exit")
                        self.assertNotIn("task_status", bad)
                        self.assertNotIn("clock", bad)
                        g.task.update(status="failed", completed_at=iso(START+1001))
                        g.show["dispatch"].update(status="completed", completedAt=iso(START+1000),
                                                  capabilityRevokedAt=iso(START+1000))
                        state = g.check(901000)
                        if pinned:
                            self.assertTrue(state["indeterminate"])
                            self.assertFalse(g.sent or state["missed"] or state["active"])
                            g.task["status"] = "completed"
                            state = g.check(901001)
                        self.assertEqual((state["issued"], state["gap_since"]), (["owner"], START+1000))
                        self.assertEqual(len(g.sent), 1)

    def test_task_clock_uses_the_task_list_witness_before_later_reads(self):
        for case in ("whole-second", "companion", "same-second", "cleared", "precise", "future"):
            with self.subTest(case=case), coordinator(indexed=False) as g:
                self.incomplete(g)
                self.pending(g, g.check(1002))
                g.task["completed_at"] = iso(START+1001).split(".")[0] + "Z"
                if case == "companion":
                    g.show["dispatch"].update(status="completed", completedAt=iso(START+1600))
                elif case == "same-second":
                    g.show["dispatch"].update(status="completed", completedAt=g.task["completed_at"])
                elif case == "cleared":
                    g.task.update(dispatch_id=None, assignee_handle=None)
                    g.show["dispatch"].update(status="completed", completedAt=iso(START+1000),
                                              capabilityRevokedAt=iso(START+1000))
                elif case == "precise":
                    g.task["completed_at"] = iso(START+1001)[:-1] + "511Z"
                elif case == "future":
                    g.task["completed_at"] = iso(START+1201)
                read = goal.native.exits

                def later(*args):
                    result = read(*args)
                    g.now += 500
                    return result

                with patch.object(goal.native, "exits", side_effect=later):
                    state = g.check(1200)
                if case == "future":
                    self.pending(g, state)
                    self.assertEqual(g.check(2000)["gap_since"], START+1201)
                    continue
                expected = START + (1002 if case == "precise" else 1200)
                end, = [o for o in g.events("observation") if o["state"] == "task-ended"]
                self.assertEqual((end["at"], end["clock"]), (expected, g.task["completed_at"]))
                cutoff = START+1000 if case == "cleared" else expected
                self.assertEqual(state["gap_since"], cutoff)
                self.assertEqual(g.check(2000)["gap_since"], cutoff)
                self.assertFalse(g.check(cutoff-START+899999)["issued"])
                self.assertEqual(g.check(cutoff-START+900000)["issued"], ["owner"])

    def test_dispatch_completion_requires_a_terminal_status_before_starting_either_clock(self):
        for status in ("dispatched", None, "unknown", "ready", "succeeded", [], "absent"):
            with self.subTest(status=status), coordinator(indexed=False) as g:
                g.task.update(g.linked)
                d = g.show["dispatch"]
                d.update(status=status, capabilityRevokedAt=None)
                if status == "absent":
                    del d["status"]
                g.show["worker"].update(state="ready", stage="input_accepted")
                initial = g.step(1001)
                late = g.check(901000, "before-return")
                self.assertEqual(late["issued"], [])
                self.pending(g, initial)
                self.pending(g, late)
                with self.assertRaisesRegex(Blocked, "conflicting-goal-exit"):
                    access.project(g.config, g.duty[1], g.task, g.show, START+901000, START+901010)
                d["status"] = "failed"
                self.assertEqual(g.check(901001)["issued"], ["owner"])
                self.assertEqual(g.check(1801000)["issued"], ["origin"])
                self.assertFalse(g.check(1801001)["issued"])
                self.assertEqual(len(g.sent), 2)

    def test_dispatch_conflict_cannot_turn_into_an_outage_fallback(self):
        with coordinator(indexed=False) as g:
            g.task.update(g.linked, status="completed", completed_at=iso(START+1001))
            with patch.dict(g.show["dispatch"], status="dispatched"):
                self.pending(g, g.step(1100))
            g.fault = "worker"
            self.pending(g, g.check(901001))
            g.fault = None
            self.assertEqual(g.check(901002)["issued"], ["owner"])
            self.assertFalse(g.check(901003)["issued"])

    def test_terminal_dispatch_is_independent_of_index_and_live_host(self):
        for status in ("completed", "failed"):
            with self.subTest(status=status), coordinator(indexed=False) as g:
                g.show["worker"].update(state="succeeded", stage="settled")
                g.show["dispatch"]["status"] = g.dispatch["status"] = status
                with patch.dict(g.task, g.linked):
                    self.assertEqual(g.step(1000)["gap_since"], START+1000)
                g.task.update(status="completed", completed_at=iso(START+1001))
                projected = access.project(g.config, g.duty[1], g.task, g.show, START+1100,
                                           START+1200, dispatch=g.dispatch)
                obs = frame(projected)["observation"]
                self.assertEqual((obs["state"], obs["at"]), ("exited", START+1000))
                self.assertEqual(obs["also"], {"lost": iso(START+1000), "task-ended": iso(START+1001)})
                self.assertEqual(g.check(1100)["gap_since"], START+1000)
                self.assertEqual(g.show["observation"]["status"], "live")
                g.assert_deadlines(1000)

    def test_index_alone_cannot_override_a_missing_or_foreign_dispatch(self):
        for fault in ("missing", "wrong", "worker"):
            with self.subTest(fault=fault), coordinator() as g:
                g.fault = fault
                for state in (g.step(1100), g.step(901001), g.check(1801001, "before-return")):
                    self.pending(g, state)
                self.assertFalse(g.sent or g.events("issue"))
                self.assertIn(iso(START+1001), [r.get("clock") for r in g.events("observation")])
                g.fault = None
                aligned = g.check(1801002)
                self.assertEqual((aligned["gap_since"], aligned["issued"]), (START+1000, ["owner", "origin"]))
                self.assertFalse(g.check(1801003)["issued"])
                self.assertEqual(len(g.sent), 2)

    def test_unconfirmed_index_survives_interruption_stale_links_and_clock_substitution(self):
        with coordinator() as g:
            g.fault = "interrupted"
            with self.assertRaises(KeyboardInterrupt):
                g.step(1100)
            g.fault = "offline"
            self.pending(g, g.check(901001))
            g.fault = None
            with patch.dict(g.task, g.linked):
                self.pending(g, g.check(901002))
            with patch.dict(g.task, completed_at=iso(START+1001)[:-1]+"001Z"):
                self.pending(g, g.check(901003))
            self.assertFalse(g.sent)
            self.assertEqual(g.check(901004)["issued"], ["owner"])
            self.assertFalse(g.check(1800999)["issued"])
            self.assertEqual(g.check(1801000)["issued"], ["origin"])
            self.assertEqual(len(g.sent), 2)

    def test_missing_after_first_issue_and_after_corroboration_never_spends_a_level_twice(self):
        with coordinator() as g:
            self.assertEqual(g.step(901000)["issued"], ["owner"])
            first, = g.events("issue")
            g.fault = "wrong"
            self.pending(g, g.step(1801000))
            self.pending(g, g.check(1801001))
            self.assertEqual(g.events("issue"), [first])
            g.fault = None
            self.assertEqual(g.check(1801002)["issued"], ["origin"])
            self.assertFalse(g.check(1801003)["issued"])
            self.assertEqual(len(g.sent), 2)

    def test_earlier_dispatch_after_a_task_only_issue_preserves_the_first_attempt(self):
        with coordinator() as g:
            with patch.dict(g.task, g.linked), patch.dict(
                    g.show["dispatch"], status="dispatched", completedAt=None, capabilityRevokedAt=None):
                self.assertFalse(g.step(901000)["issued"])
                self.assertEqual(g.step(901001)["issued"], ["owner"])
            first, = g.events("issue")
            self.assertEqual(first["gap_since"], START+1001)
            g.fault = "wrong"
            self.pending(g, g.step(1801000))
            self.pending(g, g.check(1801001))
            self.assertEqual(g.events("issue"), [first])
            g.fault = None
            self.assertEqual(g.check(1801002)["issued"], ["origin"])
            self.assertFalse(g.check(1801003)["issued"])
            self.assertEqual([r["gap_since"] for r in g.events("issue")], [START+1001, START+1000])
            self.assertEqual(len(g.sent), 2)

    def test_independent_earlier_dispatch_kept_without_endorsing_the_changed_task(self):
        with coordinator() as g:
            with patch.dict(g.task, dict(g.linked, status="failed")):
                for state in (g.step(901001), g.check(1801001)):
                    self.assertTrue(state["indeterminate"])
                    self.assertEqual(state["wake"], "read-original")
                    self.assertFalse(state["issued"] or state["missed"] or g.sent)
                disputed = [o for o in g.events("observation") if o.get("index_disputed")]
                self.assertEqual({(o["state"], o["clock"]) for o in disputed},
                                 {(k, iso(START+1000)) for k in ("exited", "lost")})
                self.assertTrue(all("task_status" not in o for o in disputed))
            self.assertEqual(g.check(1801002)["issued"], ["owner", "origin"])
            self.assertEqual([r["gap_since"] for r in g.events("issue")], [START+1000]*2)
            self.assertFalse(g.check(1801003)["issued"])
            self.assertEqual(len(g.sent), 2)

    def test_a_live_peer_can_cover_then_end_an_independent_segment(self):
        with coordinator(other=True) as g:
            g.fault = "wrong"
            held = g.step(1100)
            self.assertEqual(held["active"], [g.peer[0][0]])
            self.assertTrue(held["covered"] and held["can_return"])
            g.exit(9, 2000)
            self.assertEqual(g.check(2001)["gap_since"], START+2000)
            self.assertEqual(g.check(902000)["issued"], ["owner"])
            g.fault = None
            self.assertFalse(g.check(902001)["issued"])
            self.assertEqual(g.check(1802000)["issued"], ["origin"])
            self.assertEqual(len(g.sent), 2)

    def test_missing_link_is_not_a_missed_pair_at_cancellation(self):
        with coordinator() as g:
            g.fault = "missing"
            g.step(1300)
            closed = g.record("cancelled", 1802000, target=g.config["target"])
            for state in (g.step(1802000, closed), g.check(1802001)):
                self.assertEqual(state["closed"], "cancelled")
                self.assertTrue(state.get("indeterminate"))
                self.assertFalse(state["missed"] or state["issued"] or g.sent)

    def test_duplicate_generation_or_scope_conflict_does_not_supply_a_loss_clock(self):
        for fault, edit in (("duplicate", {}), (None, dict(created_by_run_generation=2)),
                            (None, dict(spec="not the assignment")), (None, dict(run_id="run_foreign")),
                            (None, dict(dispatch_id="ctx_other")), (None, dict(assignee_handle=None))):
            with self.subTest(fault=fault, edit=edit), coordinator(indexed=False) as g:
                g.fault = fault
                with patch.dict(g.task, dict(g.linked, **edit)):
                    self.pending(g, g.step(1100))
                    self.pending(g, g.check(1801100))
                    self.assertFalse(g.sent)
                    self.assertEqual(g.events("observation")[-1]["state"], "unknown")
                g.fault = None
                self.assertEqual(g.check(1801101)["issued"], ["owner", "origin"])
                self.assertEqual([v["gap_since"] for v in g.events("issue")], [START+1000]*2)

    def test_one_read_failure_is_not_loss_and_recovery_does_not_revive_a_verified_exit(self):
        with coordinator(indexed=False) as g:
            g.fault = "offline"
            self.pending(g, g.step(100))
            g.fault = None
            with patch.dict(g.task, g.linked), patch.dict(g.show["worker"], state="ready", stage="input_accepted"), \
                    patch.dict(g.show["dispatch"], status="dispatched", completedAt=None, capabilityRevokedAt=None):
                self.assertTrue(g.check(150)["covered"])
                g.fault = "duplicate"
                self.pending(g, g.step(200))
                g.fault = None
                self.assertTrue(g.check(250)["can_return"])
            self.assertEqual(g.check(1010)["gap_since"], START+1000)
            self.assertFalse(g.sent)

    def test_index_conflict_after_known_task_is_not_repaired_by_an_unreadable_source(self):
        with coordinator() as g:
            g.fault = "duplicate"
            self.pending(g, g.step(1100))
            g.fault = "offline"
            self.pending(g, g.check(901001))
            g.fault = None
            self.assertEqual(g.check(901002)["issued"], ["owner"])
            self.assertEqual(len(g.sent), 1)

    def test_disputed_cleared_index_requires_a_corroborated_archival_read(self):
        with coordinator() as g:
            with patch.dict(g.task, status="failed"):
                self.pending(g, g.step(1100))
            with patch.dict(g.task, g.linked):
                g.fault = "worker"
                self.pending(g, g.check(901001))
            g.fault = None
            self.assertEqual(g.check(901002)["issued"], ["owner"])
            self.assertFalse(g.check(901003)["issued"])
            self.assertEqual(len(g.sent), 1)

    def test_changed_task_binding_is_pinned_before_any_next_read(self):
        for edit in (dict(dispatch_id="ctx_other"), dict(assignee_handle="structworker_other")):
            with self.subTest(edit=edit), coordinator() as g:
                self.assertEqual(g.step(1100)["gap_since"], START+1000)
                with patch.dict(g.task, dict(g.linked, **edit)), \
                        patch.object(goal.native, "exits", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    g.step(1300)
                g.fault = "offline"
                state = g.check(901000)
                self.assertTrue(state["indeterminate"])
                self.assertFalse(state["issued"] or g.sent)
                g.fault = None
                self.assertEqual(g.check(901001)["issued"], ["owner"])
                self.assertEqual(len(g.sent), 1)

    def test_authenticated_revocation_then_completion_do_not_depend_on_a_live_host(self):
        with coordinator(indexed=False) as g:
            g.fault = "worker"
            self.pending(g, g.step(1100))
            g.fault = None
            with patch.dict(g.dispatch, status="dispatched", completed_at=None), \
                    patch.dict(g.show["dispatch"], status="dispatched", completedAt=None):
                self.assertEqual(g.check(1101)["gap_since"], START+1000)
            g.task.update(status="failed", completed_at=iso(START+1001))
            self.assertEqual(g.check(1102)["gap_since"], START+1000)
            self.assertEqual(g.show["observation"]["status"], "live")
            g.assert_deadlines(1000)

    def test_competing_native_envelopes_never_prove_an_exit_or_an_identity(self):
        for command in ("task-list", "dispatch-show", "worker-show"):
            with self.subTest(command=command), coordinator() as g:
                def reply(ctx, name, args, **kwargs):
                    result = g.invoke(ctx, name, args, **kwargs)
                    if args[1] == command:
                        return SimpleNamespace(returncode=0, stdout=wire(dict(frame(result.stdout), error="mixed")))
                    return result

                with patch.object(sample.orca, "invoke", side_effect=reply):
                    self.pending(g, g.check(901001))
                self.assertFalse(g.sent)
                self.assertEqual(g.check(901002)["issued"], ["owner"])

    def test_full_and_limited_holders_only_know_submitted_evidence(self):
        for suffix in (False, True):
            with self.subTest(suffix=suffix), linkage.example(suffix=suffix) as f:
                f.g.duty = f.duty
                with patch.dict(f.task, dispatch_id=f.d["id"], assignee_handle=f.handle), \
                        patch.dict(f.show["dispatch"], status="dispatched", completedAt=None, capabilityRevokedAt=None):
                    first = f.observe(f.duty, 510)
                linkage.start(f, first, at=520)
                self.assertEqual(f.g.check(521)["gap_since"], START+501)
                notice = access.unlinked(f.c, f.duty[1], f.task, START+550, START+590)
                f.g.check(560, originals=[f.evidence(notice)])
                if suffix:
                    f.segment.review(610)
                self.pending(f.g, f.g.check(610))
                f.g.check(620, originals=[f.evidence(linkage.project(f))])
                if suffix:
                    f.segment.review(621)
                self.assertEqual(f.g.check(621)["gap_since"], START+500)
                self.assertFalse(f.g.sent)
                f.own_reads_only()

    def test_task_terminal_value_survives_reopen_and_link_reclamation(self):
        for before in ("linked", "cleared"):
            for after in ("linked", "cleared"):
                with self.subTest(before=before, after=after), coordinator(indexed=False) as g:
                    g.linked.update(status="completed", completed_at=iso(START+1001))
                    g.task.update(status="completed", completed_at=iso(START+1001))
                    with patch.dict(g.task, g.linked if before == "linked" else {}):
                        self.assertEqual(g.step(1100)["gap_since"], START+1000)
                    with patch.dict(g.task, g.linked if after == "linked" else {}):
                        g.task["status"] = "failed"
                        for held in (g.step(901000), g.check(1801000)):
                            self.assertEqual(held["wake"], "read-original")
                            self.assertTrue(held["indeterminate"])
                            self.assertFalse(held["issued"] or held["missed"] or g.sent)
                        reads = g.events("observation")
                        self.assertIn("conflicting-goal-task-status", [r.get("reason") for r in reads])
                        self.assertNotIn("failed", [r.get("task_status") for r in reads])
                        # Omitting the disputed field cannot resolve it.
                        g.task.update(status="dispatched", completed_at=None)
                        self.assertFalse(g.check(1801001)["issued"] or g.sent)
                    restored = g.check(1801002)
                    self.assertEqual(restored["issued"], ["owner", "origin"])
                    self.assertFalse(g.check(1801003)["issued"])
                    self.assertEqual(len(g.sent), 2)

    def test_same_instant_task_supplement_stays_bound_after_a_dispatch_only_end(self):
        with coordinator(indexed=False) as g:
            with patch.dict(g.task, g.linked):
                self.assertEqual(g.check(1001)["gap_since"], START+1000)
                g.task.update(status="failed", completed_at=iso(START+1000))
                self.assertEqual(g.check(1002)["gap_since"], START+1000)
                self.assertEqual(g.events("observation")[-1]["task_status"], "failed")
                g.task["status"] = "completed"
                state = g.check(901000)
                self.assertEqual(state["wake"], "read-original")
                self.assertFalse(state["issued"] or g.sent)

    def test_transport_fallback_and_duplicate_index_between_checks(self):
        with coordinator() as g:
            with patch.dict(g.task, g.linked), patch.dict(g.show["dispatch"], taskId="task_other"):
                self.pending(g, g.step(1300))
            g.fault = "worker"
            with patch.dict(g.task, g.linked):
                self.pending(g, g.check(901001))
            g.fault = None
            self.assertEqual(g.check(901002)["issued"], ["owner"])
            g.fault = "duplicate"
            with patch.object(goal.native, "exits", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                g.step(1801000)
            g.fault = "offline"
            self.assertFalse(g.check(1801001)["issued"])
            self.assertEqual(len(g.sent), 1)
            g.fault = None
            self.assertEqual(g.check(1801002)["issued"], ["origin"])
            self.assertEqual(len(g.sent), 2)

    def test_missing_failure_clock_cannot_become_a_loss_at_read_time(self):
        with coordinator(indexed=False) as g:
            with patch.dict(g.task, dict(g.linked, status="failed")), \
                    patch.dict(g.show["dispatch"], status="failed", completedAt=None, capabilityRevokedAt=None):
                self.pending(g, g.step(1100))
                self.pending(g, g.check(1801100))
                self.assertFalse(g.sent)
            g.task.update(status="failed", completed_at=iso(START+1001))
            self.assertEqual(g.check(1801101)["issued"], ["owner", "origin"])

    def test_direct_binding_rejects_mixed_coordinator_success(self):
        with coordinator() as g:
            valid = dict(id=g.config["run"], consumer_generation=g.config["generation"])
            for body in (dict(ok=True, error="mixed", result=dict(run=valid)),
                         dict(ok=True, result=dict(run=valid, error="mixed")),
                         dict(ok=True, result=dict(run=dict(valid, error="mixed"))),
                         dict(ok=True, result={}), dict(ok=True, result=dict(run={})),
                         dict(ok=True, result=dict(run=dict(id=valid["id"]))),
                         dict(ok=True, result=dict(run=dict(valid, consumer_generation=True))),
                         dict(result=dict(run=valid))):
                def reply(ctx, name, args, **kwargs):
                    if args[1] == "run-current":
                        return SimpleNamespace(returncode=0, stdout=wire(body))
                    return g.invoke(ctx, name, args, **kwargs)

                with self.subTest(body=body), patch.object(sample.orca, "invoke", side_effect=reply):
                    with self.assertRaises(Blocked):
                        g.check(901001)
                    with self.assertRaises(Blocked):
                        goal.native.current_run(g, g.config["coordinator"])
            self.assertFalse(g.sent or g.events("issue"))
            self.assertEqual(g.check(901002)["issued"], ["owner"])

    def test_handover_terminal_values_agree_across_cleared_linked_and_pending_inputs(self):
        for suffix in (False, True):
            for kind in ("linked", "cleared", "unlinked"):
                with self.subTest(suffix=suffix, kind=kind), linkage.example(suffix=suffix) as f:
                    with patch.dict(f.task, dispatch_id=f.d["id"], assignee_handle=f.handle):
                        original = f.observe(f.duty, 600)
                    linkage.start(f, original, at=610)
                    self.assertEqual(frame(original)["observation"]["task_status"], "completed")
                    # Independent proof of archival without a change of status.
                    f.g.check(630, originals=[f.evidence(linkage.project(f, 620))])
                    f.task["status"] = "failed"
                    if kind == "unlinked":
                        changed = access.unlinked(f.c, f.duty[1], f.task, START+640, START+660)
                    elif kind == "linked":
                        with patch.dict(f.task, dispatch_id=f.d["id"], assignee_handle=f.handle):
                            changed = f.observe(f.duty, 640)
                    else:
                        changed = linkage.project(f, 640)
                    candidate = f.evidence(changed)
                    for _ in range(2):
                        with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                            f.g.check(650, originals=[candidate])
                    self.assertFalse(any(candidate[0] in entry for entry in f.g.events("facts")))
                    f.task["status"] = "completed"
                    if suffix:
                        f.segment.review(900500)
                    for old in ([], [f.evidence(original)]):
                        held = f.g.check(900500, originals=old)
                        self.assertEqual(held["wake"], "read-original")
                        self.assertFalse(held["issued"] or held["missed"])
                    self.assertFalse(f.g.sent)
                    if not suffix:
                        # A previously established value must be corroborated
                        # after the conflict, including any cleared links.
                        if kind != "linked":
                            with patch.dict(f.task, dispatch_id=f.d["id"], assignee_handle=f.handle):
                                incomplete = f.evidence(f.observe(f.duty, 900501))
                            self.assertFalse(f.g.check(900501, originals=[incomplete])["issued"])
                        proof = f.evidence(linkage.project(f, 900502))
                        self.assertEqual(f.g.check(900502, originals=[proof])["issued"], ["owner"])
                        self.assertFalse(f.g.check(900503, originals=[proof])["issued"])
                        self.assertEqual(len(f.g.sent), 1)
                    f.own_reads_only()

    def test_wake_and_work_share_the_task_status_in_both_orders(self):
        for suffix in (False, True):
            for reverse in (False, True):
                with self.subTest(suffix=suffix, reverse=reverse), wakes.shared(suffix=suffix) as f:
                    self.assertEqual(frame(f.wake)["terminal"]["task_status"], "failed")
                    f.task["status"] = "completed"
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                        wakes.start(f, reverse=reverse, observations=[f.observe(f.duty, 800)])
                    self.assertFalse(f.g.events("handover") or f.g.sent)

    def test_legacy_projection_only_binds_its_explicit_task_status(self):
        with linkage.example() as f:
            archived = frame(linkage.project(f))
            archived["observation"].pop("task_status")
            linkage.start(f, wire(archived), at=610)
            self.assertEqual(f.g.check(620)["gap_since"], START+500)
            with patch.dict(f.task, status="failed"), self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                f.g.check(640, originals=[f.evidence(linkage.project(f, 630))])
            self.assertFalse(f.g.sent)


def task_read(f, status, at, kind="linked"):
    with patch.dict(f.task, status=status):
        if kind == "unlinked":
            return access.unlinked(f.c, f.duty[1], f.task, START+at, START+2200000)
        if kind == "cleared":
            return linkage.project(f, at)
        with patch.dict(f.task, dispatch_id=f.d["id"], assignee_handle=f.handle):
            return f.observe(f.duty, at)


def renewed_claim(f):
    progress = f.claim(frame(f.scopes[0]), 700)
    with patch.dict(f.task, status="dispatched", dispatch_id=f.d["id"], assignee_handle=f.handle), \
            patch.dict(f.show["dispatch"], capabilityRevokedAt=None):
        return progress, f.observe(progress, 750, until=2200000)


class PendingTerminals(unittest.TestCase):
    def test_pending_renewal_keeps_independent_work_and_releases_on_a_matching_end(self):
        for limited in (False, True):
            for initial in (False, True):
                with self.subTest(limited=limited, initial=initial), \
                        linkage.example(suffix=limited, other=True, completed=None, task_end=None, revoked=500) as f:
                    loss = task_read(f, "completed", 850)
                    progress, live = renewed_claim(f)
                    if initial:
                        f.extra.append(progress)
                        f.others.append(live)
                        with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                            linkage.start(f, loss, at=1000)
                        continue
                    linkage.start(f, at=400)
                    f.g.check(1000, originals=[progress, f.evidence(live), f.evidence(loss)])
                    if limited:
                        f.segment.review(1100)
                    state = f.g.check(1100)
                    self.assertEqual(state["pending_coverage"], [progress[0]])
                    self.assertEqual(state["active"], [f.extra[0][0]])
                    self.assertTrue(state["indeterminate"])
                    self.assertFalse(state["can_return"])
                    f.task.update(completed_at=iso(START+800))
                    f.g.check(1250, originals=[f.evidence(task_read(f, "completed", 1200))])
                    if limited:
                        f.segment.review(1300)
                    recovered = f.g.check(1300)
                    self.assertEqual(recovered["active"], [f.extra[0][0]])
                    self.assertTrue(recovered["can_return"])
                    self.assertFalse(recovered["indeterminate"] or f.g.sent)
                    f.own_reads_only()

    def test_revoked_task_outcome_blocks_only_stale_renewal_in_either_arrival_order(self):
        for limited in (False, True):
            for status in ("dispatched", "completed"):
                for order in ("AB", "BA", "A B", "B A"):
                    with self.subTest(limited=limited, status=status, order=order), \
                            linkage.example(suffix=limited, completed=None, task_end=None, revoked=500) as f:
                        loss = task_read(f, status, 600)
                        progress, live = renewed_claim(f)
                        groups = {"A": [f.evidence(loss)], "B": [progress, f.evidence(live)]}
                        linkage.start(f, at=400)
                        for i, batch in enumerate(order.split()):
                            f.g.check(1000+i, originals=[row for letter in batch for row in groups[letter]])
                        if limited:
                            f.segment.review(1100)
                        state = f.g.check(1100)
                        if status == "dispatched":
                            self.assertEqual(state["active"], [progress[0]])
                            self.assertTrue(state["can_return"])
                        else:
                            self.assertEqual(state["pending_coverage"], [progress[0]])
                            self.assertTrue(state["indeterminate"])
                            self.assertFalse(state["active"] or state["can_return"] or state["missed"])
                            self.assertFalse(f.g.check(901100)["issued"])
                        self.assertFalse(f.g.sent)
                        f.own_reads_only()

    def test_task_outcomes_are_not_deduplicated_as_dispatch_clocks(self):
        for limited in (False, True):
            for batches in ("AB", "BA", "A B", "B A", "A A", "B B"):
                with self.subTest(limited=limited, batches=batches), \
                        linkage.example(suffix=limited, task_end=None) as f:
                    original = task_read(f, "dispatched", 650)
                    first = linkage.start(f, original, at=1000)
                    rows = {k: f.evidence(task_read(f, status, 1200))
                            for k, status in (("A", "completed"), ("B", "failed"))}
                    conflict = "A" in batches and "B" in batches
                    for i, batch in enumerate(batches.split()):
                        inputs = [rows[k] for k in batch]
                        if conflict and (i or len(batch) == 2):
                            with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                                f.g.check(1300+i, originals=inputs)
                        else:
                            f.g.check(1300+i, originals=inputs)
                    self.assertEqual(f.segment.accept() if limited else f.h.accept(), first)
                    if limited:
                        f.segment.review(900500, "owner", gap=500)
                    state = f.g.check(900500, "before-return")
                    if not conflict:
                        self.assertEqual((state["issued"], len(f.g.sent)), (["owner"], 1))
                        continue
                    expected = sorted(rows[k][0] for k in batches.split()[-1])
                    for s in (state, f.g.check(900501)):
                        self.assertEqual(s.get("segment", s).get("pending_inputs"), expected)
                        self.assertEqual((s["indeterminate"], s["can_return"], s["wake"]),
                                         (True, False, "read-original"))
                        self.assertFalse(s["issued"] or s["missed"] or f.g.sent)
                    status = "completed" if batches[0] == "A" else "failed"
                    same = f.evidence(task_read(f, status, 1300+int(" " in batches)))
                    self.assertFalse(f.g.check(900502, originals=[same])["issued"])
                    later = f.evidence(task_read(f, status, 900503))
                    result = f.g.check(900503, originals=[later])
                    if limited:  # Only a separate ruling can exclude a pending input here.
                        self.assertEqual(result["segment"]["pending_inputs"], expected)
                        self.assertFalse(f.g.sent)
                    else:
                        self.assertEqual((result["gap_since"], result["issued"]), (START+500, ["owner"]))
                        self.assertFalse(f.g.check(900504, originals=[later])["issued"])
                        self.assertEqual(len(f.g.sent), 1)

    def test_a_status_reread_cannot_discharge_a_missing_companion_clock(self):
        for field in ("completed_at", "capabilityRevokedAt"):
            with self.subTest(field=field), linkage.example(task_end=None, revoked=None) as f:
                linkage.start(f, task_read(f, "dispatched", 650), at=1000)
                source = f.task if field == "completed_at" else f.show["dispatch"]
                clock = iso(START+501 if field == "completed_at" else START+499)
                with patch.dict(source, {field: clock}):
                    a = f.evidence(task_read(f, "failed", 1200))
                b = f.evidence(task_read(f, "completed", 1200))
                with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                    f.g.check(1300, originals=[a, b])
                confirmed = f.evidence(task_read(f, "completed", 1400))
                state = f.g.check(900500, originals=[confirmed])
                self.assertEqual(state["pending_inputs"], [a[0]])
                self.assertFalse(f.g.sent)
                with patch.dict(source, {field: clock}):
                    complete = f.evidence(task_read(f, "completed", 1500))
                result = f.g.check(900501, originals=[complete])
                self.assertFalse(result["indeterminate"])
                self.assertEqual(result["issued"], ["owner"])
                self.assertFalse(f.g.check(900502, originals=[complete])["issued"])

    def test_interrupted_first_value_is_not_a_conflict_until_the_opposite_is_presented(self):
        for statuses in (("completed", "failed"), ("failed", "completed")):
            with self.subTest(statuses=statuses), linkage.example(task_end=None) as f:
                linkage.start(f, task_read(f, "dispatched", 650), at=1000)
                a = f.evidence(task_read(f, statuses[0], 1200))
                write = goal.append

                def interrupt(log, action, data, **options):
                    write(log, action, data, **options)
                    if action == "segment-input":
                        raise InterruptedError

                with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
                    f.g.check(1300, originals=[a])
                self.assertEqual(f.g.check(1301)["pending_inputs"], [a[0]])
                b = f.evidence(task_read(f, statuses[1], 1400))
                for at, rows in ((1400, [b]), (900500, []), (900501, [b])):
                    state = f.g.check(at, originals=rows)
                    self.assertEqual(state.get("pending_inputs"), [a[0]])
                    self.assertTrue(state["indeterminate"])
                    self.assertFalse(f.g.sent)
                proof = f.evidence(task_read(f, statuses[1], 1401))
                self.assertEqual(f.g.check(900502, originals=[proof])["issued"], ["owner"])
                self.assertFalse(f.g.check(900503)["issued"])

    def test_legacy_cleared_status_needs_independent_link_after_a_linked_disagreement(self):
        with linkage.example(task_end=None) as f:
            archived = frame(task_read(f, "completed", 650, "cleared"))
            archived["observation"].pop("task_status")
            linkage.start(f, wire(archived), at=1000)
            failed = f.evidence(task_read(f, "failed", 1200))
            with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                f.g.check(1300, originals=[failed])
            plain = f.evidence(task_read(f, "completed", 1400))
            self.assertTrue(f.g.check(900500, originals=[plain])["indeterminate"])
            self.assertFalse(f.g.sent)
            link = f.evidence(task_read(f, "completed", 1401, "cleared"))
            self.assertEqual(f.g.check(900501, originals=[link])["issued"], ["owner"])

    def test_joint_disagreement_needs_a_fresh_link_when_either_index_was_cleared(self):
        for kind in ("cleared", "unlinked"):
            for status in ("completed", "failed"):
                with self.subTest(kind=kind, status=status), linkage.example(task_end=None) as f:
                    original = task_read(f, "dispatched", 650)
                    linkage.start(f, original, at=1000)
                    a = f.evidence(task_read(f, "completed", 1200, kind))
                    b = f.evidence(task_read(f, "failed", 1200))
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                        f.g.check(1300, originals=[a, b])
                    self.assertTrue(f.g.check(1301)["indeterminate"])
                    plain = f.evidence(task_read(f, status, 1400))
                    self.assertFalse(f.g.check(900500, originals=[plain])["issued"])
                    self.assertTrue(f.g.check(900501)["indeterminate"])
                    link = f.evidence(task_read(f, status, 900502, "cleared"))
                    self.assertEqual(f.g.check(900502, originals=[link])["issued"], ["owner"])
                    self.assertFalse(f.g.check(900503)["indeterminate"])
                    self.assertEqual(len(f.g.sent), 1)
