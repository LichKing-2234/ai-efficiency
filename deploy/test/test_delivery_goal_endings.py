"""Synthetic clocks on one already verified Dispatch. No native mailbox or send."""
import unittest
from itertools import permutations
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_handover as handover
from delivery import goal, goal_access as access
from delivery.common import Blocked
from delivery.flow import frame, wire

START, iso = sample.START, sample.iso
EARLY, LATE = 200, 1_800_500


def endings(g, *, revoked=None, dispatch=None, task=None):
    row, show = g.workers["ctx_8"]
    if revoked is not None:
        show["dispatch"]["capabilityRevokedAt"] = iso(START + revoked)
    if dispatch is not None:
        show["dispatch"].update(status="completed", completedAt=iso(START + dispatch))
    if task is not None:
        row.update(status="failed", completed_at=iso(START + task))


class Endings(unittest.TestCase):
    def test_handover_rejects_source_clock_drift_before_retiming_history(self):
        for source in ("task", "dispatch", "revoked"):
            for change in ("earlier", "later", "sub-ms", "precision"):
                for order in ("split", "batch", "reverse"):
                    with self.subTest(source=source, change=change, order=order):
                        self.drift_case(source, change, order)

    def drift_case(self, source, change, order):
        f = handover.Handover()
        f.setUp()
        try:
            g = f.g
            work, active = g.worker(8), g.worker(9, 901000)
            task, show = g.workers["ctx_8"]
            g.exit(8, 1001)
            if source == "revoked":
                task["completed_at"] = iso(START + 1000)
            row, key = {"task": (task, "completed_at"), "dispatch": (show["dispatch"], "completedAt"),
                        "revoked": (show["dispatch"], "capabilityRevokedAt")}[source]
            row[key] = iso(START + 1000)
            if change == "sub-ms":
                row[key] = iso(START + 999)[:-1] + "900Z"
            first = access.project(f.c, work[1], task, show, START + 1002, START + 2000000)
            live = access.project(f.c, active[1], *g.workers["ctx_9"], START + 901001, START + 2000000)
            row[key] = {"earlier": iso(START + 999), "later": iso(START + 1002),
                        "precision": iso(START + 1000)[:-1] + "0Z",
                        "sub-ms": iso(START + 999)[:-1] + "100Z"}[change]
            second = access.project(f.c, work[1], task, show, START + 901003, START + 2000000)
            observations = {"split": [first, live], "batch": [first, live, second],
                            "reverse": [second, live, first]}[order]
            f.seal([work, active], observations, at=901002 if order == "split" else 901004, until=902000)
            if order != "split":
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    f.accept()
                self.assertFalse(g.events("handover"))
            else:
                receipt = f.accept()
                initial = g.check(901004, "entrusted")
                self.assertEqual((initial["covered"], initial["missed"]), (True, []))
                extra = f.p.evidence(second, kind="observed", by=f.c["coordinator"], ref=work[0], at=START + 901003)
                for ms in (901005, 901006):
                    with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                        g.check(ms, originals=[extra, extra])
                self.assertEqual(f.accept(), receipt)
                restored = g.check(901007)
                self.assertEqual(restored["gaps"], [(START + 1000, START + 901000)])
                self.assertEqual(restored["missed"], [])
                self.assertEqual(len(g.events("facts")), 1)
            self.assertFalse(g.sent)
        finally:
            f.doCleanups()

    def test_revocation_keeps_its_identity_across_partial_and_combined_witnesses(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        g = f.g
        work = g.worker(8)
        task, show = g.workers["ctx_8"]

        def project(at):
            return access.project(f.c, work[1], task, show, START + at, START + 2000)

        def record(raw):
            return f.p.evidence(raw, kind="observed", by=f.c["coordinator"], ref=work[0], at=frame(raw)["at"])

        active = project(1)
        endings(g, revoked=200)
        loss = project(201)
        with patch.dict(show["dispatch"], capabilityRevokedAt=iso(START + 199)):
            changed_loss = project(202)
        g.exit(8, 500)
        combined = project(501)
        with patch.dict(show["dispatch"], capabilityRevokedAt=None):
            partial = project(502)
        with patch.dict(show["dispatch"], capabilityRevokedAt=iso(START + 201)):
            changed_companion = project(503)

        f.seal([work], [active, loss, partial])
        receipt = f.accept()
        self.assertEqual(g.check(1000)["gap_since"], START + 200)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            g.check(1001, originals=[record(changed_companion)])
        self.assertEqual(g.check(1002, originals=[record(combined)])["gap_since"], START + 200)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            g.check(1003, originals=[record(changed_loss)])
        self.assertEqual(f.accept(), receipt)
        self.assertEqual(len(g.events("facts")), 2)
        g.assert_deadlines(200)

    def test_equal_clocks_pin_both_sources_even_after_issue_and_closure(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        g = f.g
        work, evidence = f.ended(200)
        task, show = g.workers["ctx_8"]
        endings(g, revoked=200)
        evidence.append(access.project(f.c, work[0][1], task, show, START + 202, START + 300))
        clock = iso(START + 200)
        first = frame(evidence[0])["observation"]
        self.assertEqual((first["clock"], first["also"]["task-ended"]), (clock, clock))
        self.assertEqual(frame(evidence[1])["observation"]["also"], {"lost": clock, "task-ended": clock})
        old = f.attempt("accepted", message="msg_prior")
        f.seal(work, evidence, [old], at=900201, until=901000)
        f.accept()
        sent = g.check(1800200)
        self.assertEqual(sent["issued"], ["origin"])
        for offset, (row, key) in enumerate(((task, "completed_at"), (show["dispatch"], "completedAt"),
                                             (show["dispatch"], "capabilityRevokedAt"))):
            at = 1800210 + offset
            with patch.dict(row, {key: iso(START + 201)}):
                raw = access.project(f.c, work[0][1], task, show, START + at, START + 2000000)
            extra = f.p.evidence(raw, kind="observed", by=f.c["coordinator"], ref=work[0][0], at=START + at)
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                g.check(at, originals=[extra])
            result = g.check(at, originals=[g.record("cancelled", 1800201, target=f.c["target"])])
            self.assertEqual((result["notices"], result["missed"]), (sent["notices"], []))
        self.assertEqual(len(g.sent), 1)

    def test_later_distinct_terminal_source_may_advance_a_bound_gap_without_reissuing(self):
        for source, later in permutations(("dispatch", "task", "revoked"), 2):
            with self.subTest(first=source, later=later):
                f = handover.Handover()
                f.setUp()
                try:
                    g = f.g
                    work = g.worker(8)
                    active = access.project(f.c, work[1], *g.workers["ctx_8"], START + 1, START + 2)
                    endings(g, **{source: 500})
                    first = access.project(f.c, work[1], *g.workers["ctx_8"], START + 501, START + 601)
                    f.seal([work], [active, first] if source == "revoked" else [first])
                    f.accept()
                    self.assertEqual(g.check(900500)["issued"], ["owner"])
                    endings(g, **{later: 200})
                    second = access.project(f.c, work[1], *g.workers["ctx_8"], START + 900501, START + 950000)
                    extra = f.p.evidence(second, kind="observed", by=f.c["coordinator"],
                                         ref=work[0], at=START + 900501)
                    state = g.check(900501, originals=[extra, extra])
                    self.assertEqual((state["gap_since"], state["next_at"], state["issued"]),
                                     (START + 200, START + 1800200, []))
                    self.assertEqual(g.check(1800200)["issued"], ["origin"])
                    self.assertFalse(g.check(1800500, originals=[extra])["issued"])
                    self.assertEqual(len(g.sent), 2)
                finally:
                    f.doCleanups()

    def test_unreadable_dispatch_still_checks_the_original_start_before_rounding(self):
        g = sample.Continuity()
        g.setUp()
        self.addCleanup(g.doCleanups)
        claim = g.worker(8)
        task, show = g.workers["ctx_8"]
        show["dispatch"]["dispatchedAt"] = "2023-11-14 22:13:20.510900"
        self.assertTrue(g.check(0, originals=[claim])["covered"])
        original = g.native

        def missing(ctx, verb, *args, **kwargs):
            if verb == "worker-show":
                raise OSError("dispatch unavailable")
            return original(ctx, verb, *args, **kwargs)

        task.update(status="completed", completed_at="2023-11-14T22:13:20.510100Z")
        for fault in (False, True):
            with self.subTest(fault=fault), patch.object(g, "native", side_effect=missing if fault else original):
                for event in ("task-exit", "resume"):
                    state = g.check(900000, event)
                    self.assertTrue(state["indeterminate"])
                    self.assertIsNone(state["gap_since"])
                    self.assertEqual(state["wake"], "read-original")
                    self.assertFalse(g.sent)
        self.assertNotIn("task-ended", [r["state"] for r in g.events("observation")])
        with patch.object(g, "native", side_effect=missing):
            task.update(status="failed", completed_at="2023-11-14T22:13:20.510900Z")
            self.assertEqual(g.check(900000)["issued"], ["owner"])
            self.assertFalse(g.check(900000)["issued"])
            self.assertEqual(g.check(1800000)["issued"], ["origin"])
            self.assertEqual(len(g.sent), 2)

    def test_handle_without_verified_raw_start_is_not_a_fallback_clock(self):
        g = sample.Continuity()
        g.setUp()
        self.addCleanup(g.doCleanups)
        claim = g.worker(8)
        task, _ = g.workers["ctx_8"]
        task.update(status="completed", completed_at=iso(START + 1))
        watch = goal.Goal(g.root, g.anchor)
        with patch.object(goal.native.orca, "call", side_effect=Blocked("native-read-unavailable")):
            with self.assertRaises(Blocked):
                goal.native.inspect(watch, [task], {}, frame(claim[1]),
                                    known_handle=goal.fingerprint(task["assignee_handle"]))
        with patch.object(goal.native.orca, "call") as call:
            with self.assertRaisesRegex(Blocked, "goal-observation-unavailable"):
                access.project(g.config, claim[1], task, None, START + 1, START + 100)
            call.assert_not_called()

    def test_an_exit_cannot_validate_an_earlier_claim_on_fallback_or_reopen(self):
        for missing in (False, True):
            for order in ("late", "together", "reverse"):
                with self.subTest(missing=missing, order=order):
                    self.claim_case(missing, order)

    def claim_case(self, missing, order):
        g = sample.Continuity()
        g.setUp()
        try:
            work = g.worker(8, 900001)
            claim = frame(work[1])
            early = g.record("assigned", 0, **{k: claim[k] for k in (
                "stage", "next", "session", "taskId", "dispatchId", "spec", "until")})
            if order == "late":
                g.check(900001, originals=[work])
            initial = [early, work] if order == "reverse" else [work, early]
            original = g.native

            def read(ctx, verb, *args, **kwargs):
                if missing and verb == "worker-show":
                    raise OSError("dispatch unavailable")
                return original(ctx, verb, *args, **kwargs)

            with patch.object(g, "native", side_effect=read):
                live = g.check(900002, originals=initial)
                self.assertEqual((live["covered"], live["indeterminate"]), (not missing, missing))
            verified = g.check(900003)
            self.assertEqual(verified["active"], [work[0]])
            self.assertEqual([m["level"] for m in verified["missed"]], ["owner"])
            g.exit(8, 900004)
            with patch.object(g, "native", side_effect=read):
                for at in (900005, 900006):
                    state = g.check(at, originals=[early])
                    self.assertEqual(state["missed"], verified["missed"])
                    self.assertEqual(state["gap_since"], START + 900004)
            self.assertFalse(g.sent)
        finally:
            g.doCleanups()

    def test_projection_keeps_both_raw_clocks_even_when_their_milliseconds_match(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        work = f.g.worker(8)
        task, show = f.g.workers["ctx_8"]
        for dispatch, index in (("510900", "510100"), ("510100", "510900"), ("510100", "522100")):
            with self.subTest(dispatch=dispatch, index=index):
                task.update(status="completed", completed_at="2023-11-14T22:13:21." + index + "Z")
                show["dispatch"].update(status="completed", completedAt="2023-11-14T22:13:21." + dispatch + "Z")
                projected = access.project(f.c, work[1], task, show, START + 2000, START + 2100)
                observation = frame(projected)["observation"]
                self.assertEqual(observation["clock"], show["dispatch"]["completedAt"])
                self.assertEqual(observation["also"]["task-ended"], task["completed_at"])

    def test_exit_or_revocation_before_dispatch_must_fail_before_rounding(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        work = f.g.worker(8)
        task, show = f.g.workers["ctx_8"]
        dispatch = show["dispatch"]
        dispatch.update(status="completed", dispatchedAt="2023-11-14 22:13:20.510900",
                        completedAt=iso(START + 100))
        task.update(status="completed", completed_at=iso(START + 101))
        for record, key in ((task, "completed_at"), (dispatch, "completedAt"), (dispatch, "capabilityRevokedAt")):
            with self.subTest(key=key), patch.dict(record, {key: "2023-11-14T22:13:20.510100Z"}):
                with self.assertRaisesRegex(Blocked, "invalid-goal-exit"):
                    access.project(f.c, work[1], task, show, START + 200, START + 300)
        self.assertFalse(f.g.sent)

    def test_adjacent_raw_ticks_are_not_a_same_tick_dispatch_refinement(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        work = f.g.worker(8)
        task, show = f.g.workers["ctx_8"]
        task.update(status="completed", completed_at=iso(START + 499)[:-1] + "999Z")
        show["dispatch"].update(status="completed", completedAt=iso(START + 500)[:-1] + "001Z")
        raw = access.project(f.c, work[1], task, show, START + 601, START + 800)
        f.seal([work], [raw])
        f.accept()
        self.assertEqual(f.g.check(1100)["gap_since"], START + 500)
        f.g.assert_deadlines(500)

    def test_direct_clock_order_and_reopen(self):
        names = ("revoked", "dispatch", "task")
        for size in (1, 2, 3):
            for order in permutations(names, size):
                with self.subTest(order=order):
                    g = sample.Continuity()
                    g.setUp()
                    try:
                        work = g.worker(8)
                        self.assertTrue(g.check(1, originals=[work])["covered"])
                        endings(g, **dict(zip(order, (EARLY, LATE, LATE + 1))))
                        state = g.check(LATE + 2)
                        self.assertEqual((state["gap_since"], state["issued"]),
                                         (START + EARLY, ["owner", "origin"]))
                        self.assertFalse(g.check(LATE + 3, originals=[work])["issued"])
                        self.assertEqual(len(g.sent), 2)
                        if size > 1:
                            with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
                                g.check(LATE + 4, originals=[g.worker(8, LATE + 4)])
                    finally:
                        g.doCleanups()

    def test_unreadable_then_combined_does_not_invent_loss(self):
        g = sample.Continuity()
        g.setUp()
        self.addCleanup(g.doCleanups)
        g.check(1, originals=[g.worker(8)])
        with patch.object(goal.native, "tasks", side_effect=OSError):
            self.assertTrue(g.check(100)["indeterminate"])
        self.assertEqual(g.events("observation")[-1]["state"], "unknown")
        endings(g, revoked=EARLY, task=500)
        self.assertEqual(g.check(600)["gap_since"], START + EARLY)
        g.assert_deadlines(EARLY)

    def test_task_and_dispatch_in_one_tick_use_dispatch_precision_in_either_order(self):
        for first in ("task", "dispatch"):
            with self.subTest(first=first):
                g = sample.Continuity()
                g.setUp()
                try:
                    g.check(1, originals=[g.worker(8)])
                    task, show = g.workers["ctx_8"]
                    clock = iso(START + EARLY)
                    for name in (first, "dispatch" if first == "task" else "task"):
                        if name == "task":
                            task.update(status="completed", completed_at=clock)
                        else:
                            show["dispatch"].update(status="completed", completedAt=clock[:-1] + "000001Z")
                        state = g.check(500)
                    self.assertEqual(state["gap_since"], START + EARLY + 1)
                    g.assert_deadlines(EARLY + 1)
                finally:
                    g.doCleanups()

    def test_earlier_revocation_keeps_original_notice_and_fences_renewal(self):
        g = sample.Continuity()
        g.setUp()
        self.addCleanup(g.doCleanups)
        g.check(1, originals=[g.worker(8)])
        endings(g, dispatch=500)
        self.assertEqual(g.check(900500)["issued"], ["owner"])
        original, = g.events("issue")
        endings(g, revoked=EARLY, task=600)
        state = g.check(900501)
        self.assertEqual((state["gap_since"], state["next_at"], state["issued"]),
                         (START + EARLY, START + EARLY + 1800000, []))
        self.assertEqual(g.check(1800200)["issued"], ["origin"])
        self.assertFalse(g.check(1800201)["issued"])
        self.assertEqual(g.events("issue")[0], original)
        self.assertEqual(len(g.sent), 2)
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            g.check(1800202, originals=[g.worker(8, 500)])

    def test_whole_second_loss_uses_first_witness_even_with_a_later_completion(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        g = f.g
        work = g.worker(8)
        task, show = g.workers["ctx_8"]

        def project(ms):
            return access.project(f.c, work[1], task, show, START + ms, START + 2000)

        active = project(1)
        clock = iso(START).split(".")[0] + "Z"
        show["dispatch"]["capabilityRevokedAt"] = clock
        first = project(250)
        endings(g, dispatch=700)
        later = project(800)
        self.assertEqual(frame(later)["observation"]["also"]["lost"], clock)
        f.seal([work], [later, active, first])
        f.accept()
        self.assertEqual(g.check(1100)["gap_since"], START + 250)
        g.assert_deadlines(250)

    def test_invalid_companion_is_neither_a_loss_nor_a_fresh_observation(self):
        f = handover.Handover()
        f.setUp()
        self.addCleanup(f.doCleanups)
        g = f.g
        work = g.worker(8)
        active = frame(access.project(f.c, work[1], *g.workers["ctx_8"], START + 600, START + 700))
        endings(g, revoked=EARLY, dispatch=500)
        closed = frame(access.project(f.c, work[1], *g.workers["ctx_8"], START + 600, START + 700))
        for scoped, bad in ((active, {"lost": iso(START + EARLY)}), (closed, {"lost": iso(START + 601)}),
                            (closed, {"lost": iso(START - 1)}), (closed, {"lost": False}),
                            (closed, {"exited": iso(START + EARLY)}), (closed, {})):
            with self.subTest(bad=bad):
                raw = wire(dict(scoped, observation=dict(scoped["observation"], also=bad)))
                entry = f.p.evidence(raw, kind="observed", by=f.c["coordinator"], ref=work[0], at=START + 600)
                with self.assertRaises(Blocked):
                    g.check(600, originals=[work, entry])
        self.assertFalse(g.events("facts"))
        self.assertFalse(g.sent)

    def test_one_native_read_survives_interruption_after_first_observation_write(self):
        for phase in ("index", "worker"):
            with self.subTest(phase=phase):
                self.interrupt_read(phase)

    def interrupt_read(self, phase):
        g = sample.Continuity()
        g.setUp()
        self.addCleanup(g.doCleanups)
        g.check(1, originals=[g.worker(8)])
        endings(g, revoked=EARLY, dispatch=500, task=600)
        append = goal.append

        def interrupt(log, action, data, **kwargs):
            append(log, action, data, **kwargs)
            # Interrupt after the first write of each native read, even
            # if the worker were to lose one of its companion clocks.
            if action == "observation" and (phase == "index" or "task_clock" not in data):
                raise InterruptedError

        with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
            g.check(601)
        if phase == "index":
            pin = g.events("observation")[-1]
            self.assertEqual((pin["state"], pin["task_status"], pin["task_clock"], pin["at"]),
                             ("unknown", "failed", iso(START + 600), START + 601))
            with patch.object(goal.native, "tasks", side_effect=OSError):
                pending = g.check(602)
            self.assertTrue(pending["indeterminate"])
            self.assertIsNone(pending["gap_since"])
            self.assertEqual(g.check(603)["gap_since"], START + EARLY)
            return
        with patch.object(goal.native, "tasks", side_effect=OSError):
            self.assertEqual(g.check(602)["gap_since"], START + EARLY)
        self.assertEqual({(o["state"], o["at"] - START) for o in g.events("observation")},
                         {("active", 0), ("unknown", 601), ("lost", EARLY), ("exited", 500), ("task-ended", 600)})
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            g.check(603, originals=[g.worker(8, 603)])
        g.assert_deadlines(EARLY)

    def test_combined_exit_online_closed_and_first_batch(self):
        for mode in ("live", "split", "late", "cancelled", "entity-accepted", "after-close", "import"):
            with self.subTest(mode=mode):
                f = handover.Handover()
                f.setUp()
                try:
                    self.check_timeline(f, mode)
                finally:
                    f.doCleanups()

    def check_timeline(self, f, mode):
        g = f.g
        work = g.worker(8)

        def projection(ms):
            return access.project(f.c, work[1], *g.workers["ctx_8"], START + ms, START + 2_500_000)

        def record(raw):
            return f.p.evidence(raw, kind="observed", by=f.c["coordinator"], ref=work[0], at=frame(raw)["at"])

        active = projection(1)
        if mode != "import":
            self.assertTrue(g.check(1, originals=[work, record(active)])["covered"])
        if mode == "split":
            endings(g, revoked=EARLY)
            self.assertEqual(g.check(300, originals=[record(projection(300))])["gap_since"], START + EARLY)
        if mode == "late":
            endings(g, dispatch=LATE)
            self.assertEqual(g.check(LATE, originals=[record(projection(LATE))])["gap_since"], START + LATE)
        endings(g, revoked=EARLY, dispatch=LATE, task=LATE + 1)
        combined = projection(LATE + 2)
        observed = record(combined)
        if mode == "import":
            f.seal([work], [combined, active], at=LATE + 3, until=LATE + 100)
            receipt = f.accept()
            self.assertEqual(f.accept(), receipt)
            state = g.check(LATE + 4)
        elif mode in ("cancelled", "entity-accepted", "after-close"):
            kind = "cancelled" if mode == "after-close" else mode
            # In the late supplement only the revocation predates closure.
            close = g.record(kind, LATE - 1 if mode == "after-close" else LATE + 3, target=f.c["target"])
            if mode == "after-close":
                self.assertFalse(g.check(LATE + 3, originals=[close])["missed"])
            state = g.check(LATE + 4, originals=[close, observed, observed])
            self.assertEqual(state["original"], close[0])
        else:
            state = g.check(LATE + 4, originals=[observed, observed])
            self.assertEqual((state["gap_since"], state["issued"]), (START + EARLY, ["owner", "origin"]))
        online = mode in ("live", "late", "split")
        expected = [] if online else [(level, START + EARLY + delay) for level, delay in goal.native.LEVELS]
        reopened = g.check(LATE + 5, originals=[observed])
        self.assertFalse(reopened["issued"])
        self.assertEqual(reopened["missed"], state["missed"])
        self.assertEqual([(m["level"], m["due_at"]) for m in state["missed"]], expected)
        self.assertEqual(len(g.sent), 2 if online else 0)
