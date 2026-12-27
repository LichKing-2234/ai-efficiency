"""Pure ordinary-history and mapped-route comparisons. No journal, Run, clock or transport."""
import sys
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).absolute().parents[2]))
from delivery import goal, goal_native as native, goal_route
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, wire
from intake import batch, batch_clock, goal_link, supervised


S = 1704067200000
SECOND = "2024-01-01T00:00:00Z"
START = "2023-12-31 23:59:58.900"
ASSIGNED = S-1000


def stamp(ms):
    return "2024-01-01T00:00:00." + ms + "Z"


def event(action, data, at=S):
    return dict(action=action, data=data, at=at)


def reopen(events):
    return [frame(wire(e)) for e in events]


class Ordinary(unittest.TestCase):
    def setUp(self):
        c = dict(goal=h("anonymous"), owner="owner", coordinator="owner", origin="origin", received_at=S-1800000)
        self.ctx = SimpleNamespace(config=c)
        self.key = k = h([c["goal"], "origin", c["received_at"]])
        self.issue = dict(key=k, level="origin", goal=c["goal"], to="origin", issued_at=S,
                          gap_since=c["received_at"], plan=dict(available=[], blocked={}, recovery=None))
        self.before = dict(key=k, request="req_original", message="msg_one", source=h("send"),
                           echoes=dict(created_at=stamp("001")), delivery=dict(queued=True, delivered=False))
        self.inbox = dict(key=k, via="inbox", message="msg_one", source=h("row"), clock=stamp("001"))

    def records(self, receipt, prior=None):
        return [event("issue", self.issue), event("unknown", prior or self.before, S+2),
                event("receipt", receipt, S+4)]

    def test_creation_is_literal_and_bound_to_both_observations(self):
        events = self.records(self.inbox)
        for rows in (events, reopen(events)):
            raw = list(map(wire, rows))
            (attempt,), ((row, at, issue, known),) = batch.ordinary_attempts(self.ctx, rows)
            self.assertEqual((row, at, issue), (self.inbox, S+4, self.issue))
            self.assertEqual(known, (dict(self.before, observed_at=S+2),))
            self.assertEqual(frame(attempt)["evidence"], h(self.inbox))
            if hasattr(goal.Goal, "check_local_mail"):
                self.assertEqual(batch.checked_attempts(self.ctx, rows), ((attempt,), ()))
            else:
                with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                    batch.checked_attempts(self.ctx, rows)
            self.assertEqual(list(map(wire, rows)), raw)

    def test_missing_clock_remains_an_original_check(self):
        original = {k: v for k, v in self.inbox.items() if k != "clock"}
        events = self.records(original)
        for rows in (events, reopen(events)):
            attempts, pending = batch.ordinary_attempts(self.ctx, rows)
            self.assertEqual(pending[0][:3], (original, S+4, self.issue))
            self.assertNotIn("clock", pending[0][0])
            self.assertEqual(frame(attempts[0])["evidence"], h(original))
            if hasattr(goal.Goal, "check_local_mail"):
                self.assertEqual(batch.checked_attempts(self.ctx, rows), (attempts, pending))
            else:
                with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                    batch.checked_attempts(self.ctx, rows)

    def test_sender_and_recipient_are_separate(self):
        key = h([self.issue["goal"], "owner", self.issue["gap_since"]])
        owner = dict(self.issue, key=key, level="owner", to="owner")
        (local,), pending = batch.checked_attempts(self.ctx, [event("issue", owner),
                                                              event("foreground", dict(key=key))])
        self.assertEqual((frame(local)["status"], pending), ("foreground", ()))
        with self.assertRaises(Blocked):
            batch.checked_attempts(self.ctx, [event("issue", self.issue), event("foreground", dict(key=self.key))])
        for queued in (True, False):
            direct = dict(key=self.key, message="msg_one", source=h("send"), via="send", queued=queued)
            (attempt,), original = batch.checked_attempts(self.ctx, [event("issue", self.issue),
                                                                    event("receipt", direct, S+2)])
            self.assertEqual((frame(attempt)["evidence"], original), (h(direct), ()))
        for change in (dict(message="msg_else"), dict(clock=None), dict(clock=""), dict(queued=True),
                       dict(via="send"), dict(request="req_inbox"), dict(source="invalid"),
                       dict(clock=stamp("001000")), dict(clock=stamp("003"))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                batch.ordinary_attempts(self.ctx, self.records(dict(self.inbox, **change)))
        for change in (dict(reason="conflicting-identifiers"), dict(reason="conflicting-delivery"),
                       dict(delivery=dict(queued=True, delivered=True))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                batch.ordinary_attempts(self.ctx, self.records(self.inbox, dict(self.before, **change)))
        for prior, created in ((dict(self.before, echoes=dict(created_at=stamp("003"))), stamp("003")),
                               (dict(self.before, echoes={}), stamp("005")),
                               (dict(self.before, echoes={}), "2023-12-31T23:59:59.999999999Z"),
                               (dict(self.before, echoes=dict(delivered_at=stamp("003")),
                                     delivery=dict(delivered=True)), stamp("001"))):
            with self.subTest(created=created), self.assertRaises(Blocked):
                batch.checked_attempts(self.ctx, self.records(dict(self.inbox, clock=created), prior))

    def test_query_does_not_discharge_or_move_a_message(self):
        rows = self.records(self.inbox)[:2]
        status = dict(key=self.key, request="req_original", status="completed", source=h("query"))
        rows.append(event("request-status", status, S+3))
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            batch.ordinary_attempts(self.ctx, rows)
        other = dict(self.issue, key=h([self.issue["goal"], "origin", self.issue["gap_since"]+5]),
                     gap_since=self.issue["gap_since"]+5, issued_at=S+5)
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            batch.ordinary_attempts(self.ctx, rows+[event("issue", other, S+5),
                                                   event("receipt", dict(self.inbox, key=other["key"]), S+6),
                                                   event("receipt", self.inbox, S+7)])
        for change in (dict(to="elsewhere"), dict(goal=h("other")), dict(gap_since=S-10), dict(issued_at=S+1)):
            with self.subTest(change=change), self.assertRaises(Blocked):
                batch.ordinary_attempts(self.ctx, [event("issue", dict(self.issue, **change)), *rows[1:]])
        for state in ({}, dict(unresolved=[self.key], can_return=True), dict(unresolved=None)):
            with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                goal_link.settled(state)
        goal_link.settled(dict(unresolved=[]))


class TaskBounds(unittest.TestCase):
    def setUp(self):
        self.claim = dict(kind="assigned", taskId="task_one", dispatchId="ctx_one", spec=h("instruction"),
                          at=ASSIGNED)
        self.ref = h(self.claim)
        self.records = {self.ref: self.claim}
        self.clock = dict(ref=self.ref, state="task-ended", clock=SECOND, task_status="completed",
                          at=S+220, started=S-1100, source=h("index"))
        self.joint = dict(self.clock, state="exited", at=S+520, clock=stamp("520"),
                          also={"task-ended": SECOND, "lost": stamp("710")}, task_observed=S+220)

    def test_primary_and_companion_have_separate_bounds(self):
        for original in (self.clock, self.joint):
            for row in (original, frame(wire(original))):
                before = wire(row)
                batch.check_observation(self.records, row, S+780)
                task, = (o for o in batch.readings(row, S+780) if o["state"] == "task-ended")
                self.assertEqual(task["at"], S+220)
                self.assertEqual(before, wire(row))
        for at in (S, S+780):
            batch.check_observation(self.records, dict(self.clock, at=at), S+780)
        precise = dict(self.joint, also={"task-ended": stamp("219999999"), "lost": stamp("710")})
        batch.check_observation(self.records, precise, S+780)
        self.assertEqual({r["state"]:r["at"]-S for r in batch.readings(precise, S+780)},
                         {"task-ended":220, "exited":520, "lost":710})
        for row in (dict(self.clock, at=S-1), dict(self.clock, at=S+781),
                    dict(self.clock, at=S+450, task_observed=S+220),
                    dict(precise, task_observed=S+219), dict(precise, task_observed=S+781),
                    dict(precise, task_observed=True), dict(precise, started=S-999),
                    dict(precise, at=S+450), dict(precise, also={"lost":stamp("710")})):
            with self.subTest(row=row), self.assertRaises(Blocked):
                batch.check_observation(self.records, row, S+780)

    def test_direct_read_envelope_does_not_turn_an_exit_into_a_wait(self):
        current = dict(self.joint, observed=S+780)
        old = dict(self.clock, observed=S+300)
        active = dict(ref=self.ref, state="active", at=ASSIGNED, identity=h("same"))
        for row in (current, frame(wire(current))):
            before = wire([row, old, active])
            wait, live, *local = batch.ordinary_witnesses([(S+301, old), (S+310, active)], [row])
            self.assertEqual(wait, old)
            self.assertEqual(live["observed"], S+310)
            self.assertFalse(supervised.coverage.witnessed(wait, self.claim, {}))
            self.assertEqual({r["state"]: r["at"]-S for r in local},
                             {"task-ended": 220, "exited": 520, "lost": 710})
            for end in local:
                if end["state"] in batch.facts.ENDED:
                    self.assertTrue(supervised.coverage.witnessed(end, self.claim, {}))
            self.assertEqual(wire([row, old, active]), before)

    def test_two_reads_keep_the_first_actual_index_not_an_intermediate_clock(self):
        first = dict(self.clock, observed=S+780, task_completed=SECOND, checks=dict(indexed_at=S+220),
                     at=S+780)
        last = dict(first, observed=S+970, checks=dict(indexed_at=S+900), at=S+970)
        self.assertEqual(batch.fixed_work(first, last)["at"], S+220)
        self.assertEqual((first["at"], last["at"]), (S+780, S+970))
        for change in (dict(at=S+450), dict(source=h("shift")), dict(checks={}), dict(checks=dict(indexed_at=S+779)),
                       dict(task_completed=stamp("000")), dict(task_status="failed")):
            with self.subTest(change=change), self.assertRaises(Blocked):
                batch.fixed_work(first, dict(last, **change))
        both = dict(first, state="exited", clock=stamp("520"), at=S+520, also={"task-ended":SECOND})
        later = dict(both, observed=last["observed"], checks=last["checks"])
        fixed = batch.fixed_work(both, later)
        self.assertEqual((fixed["at"], fixed["task_observed"]), (S+520, S+220))
        with self.assertRaises(Blocked):
            batch.check_window(stamp("220000001"), ASSIGNED, S+220)
        batch.check_window(stamp("220000001"), ASSIGNED, S+221)

    def test_first_return_bounds_every_task_before_validation_finishes(self):
        for check in (110, 111, 112):
            for end, expected in ((SECOND, 110), (stamp("000"), 0), (stamp("101"), 101),
                                  (stamp("109999999"), 110), (stamp("110"), 110),
                                  (stamp("110000001"), None), (stamp("112"), None)):
                listing = dict(runId="r", tasks=[dict(id="a", completed_at=end), dict(id="b", completed_at=None)])
                before = wire(listing)
                ticks = iter((S+110, S+check, S+200, S+201))
                local = SimpleNamespace(now_ms=lambda: next(ticks))
                with self.subTest(check=check, end=end), batch_clock.serial(), \
                        patch.object(batch_clock, "goal", local), patch.object(batch, "goal", local):
                    batch_clock.begin(S+105, S+240)
                    rounds = []
                    for worker, active in ((150, 199), (210, 220)):
                        rows, index = batch._index_snapshot("r", listing, direct=True)
                        self.assertIs(rows, listing["tasks"])
                        clock = rows[0]["completed_at"]
                        seen = batch_clock.sample(S+worker)
                        if expected is None:
                            with self.assertRaisesRegex(Blocked, batch.INVALID):
                                batch.check_window(clock, ASSIGNED, index)
                            break
                        batch.check_window(clock, ASSIGNED, index)
                        rounds.append(dict(self.clock, clock=clock, observed=seen, task_completed=clock,
                                           checks=dict(indexed_at=index), at=native.observed_end(clock, seen)))
                        batch_clock.sample(S+active)
                    if expected is not None:
                        self.assertEqual(list(ticks), [])
                        first, second = rounds
                        self.assertEqual([r["checks"]["indexed_at"] for r in rounds], [S+110, S+200])
                        fixed = batch.fixed_work(first, second)
                        batch.check_reads([first], [fixed], S+105, S+230, S+240)
                        current, = batch.compare_history(self.records, [], [fixed])
                        for row in (current, frame(wire(current))):
                            self.assertEqual(batch.readings(row, row["observed"])[0]["at"], S+expected)
                    self.assertEqual(wire(listing), before)

    def test_index_return_and_validation_are_both_ordered_and_bounded(self):
        listing = dict(runId="r", tasks=[], count=0)
        for points in ((104,), (240,), (241,), (110, 109), (110, 240), (110, 241)):
            ticks = iter(S+t for t in points)
            local = SimpleNamespace(now_ms=lambda: next(ticks))
            with self.subTest(points=points), batch_clock.serial(), \
                    patch.object(batch_clock, "goal", local), patch.object(batch, "goal", local):
                batch_clock.begin(S+105, S+240)
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    batch._index_snapshot("r", listing, direct=True)
                self.assertEqual(list(ticks), [])

    def test_delegated_list_does_not_supply_a_direct_index(self):
        listing = dict(runId="r", tasks=[], total=0)
        for direct in (False, True):
            ticks = iter([S+110, S+112] if direct else [S+110])
            local = SimpleNamespace(now_ms=lambda: next(ticks))
            with self.subTest(direct=direct), batch_clock.serial(), \
                    patch.object(batch_clock, "goal", local), patch.object(batch, "goal", local):
                batch_clock.begin(S+105, S+240)
                rows, index = batch._index_snapshot("r", listing, direct=direct)
                self.assertEqual(index, S+110 if direct else None)
                self.assertIs(rows, listing["tasks"])
                self.assertEqual(list(ticks), [])
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    batch_clock.sample(S+109)
            for change in (dict(runId="other"), dict(total=1), dict(truncated=True), dict(tasks=[None])):
                with self.subTest(change=change, direct=direct), self.assertRaisesRegex(Blocked, batch.MISSING), \
                        patch.object(batch, "goal", SimpleNamespace(now_ms=lambda: S+110)):
                    batch._index_snapshot("r", dict(listing, **change), direct=direct)

    def joint_read(self, task, end, index, worker, *, loss=None, cleared=False):
        """The two local read times and immutable inputs to fixed_work, without a Run."""
        show = self.worker()
        dispatch = show["dispatch"]
        dispatch["completedAt"] = end
        row = dict(status="completed", completed_at=task, dispatch_id=None if cleared else dispatch["id"],
                   assignee_handle=None if cleared else dispatch["assigneeHandle"])
        batch.check_window(task, ASSIGNED, S+index)
        batch.check_window(end, ASSIGNED, S+worker)
        native.check_end(START, task, end, loss)
        config = dict(run="run_one", generation=1)
        checks = batch.terminal_digests(self.claim, row, show, loss)
        checks.update(batch.local_indexes(config, self.claim, row, show), indexed_at=S+index)
        source = checks["revoked_full" if loss else "full"]
        other = {"task-ended": task}
        if loss:
            batch.check_window(loss, ASSIGNED, S+worker)
            other["lost"] = loss
        result = dict(self.clock, state="exited", identity=h("identity"), started=START, task_completed=task,
                      completed=end, clock=end, at=native.observed_end(end, S+worker), observed=S+worker,
                      revoked=loss, also=other, checks=checks, source=source)
        if cleared:
            link = dict(index=native.index_source(config, self.claim, "completed", task),
                        status="completed", dispatch=h("dispatch"))
            result.update(linkage=link, source=h([source, link]))
        return result

    def test_same_dispatch_uses_its_first_worker_observation(self):
        for second in (201, 200, 1001):
            for end, expected, loss in ((SECOND, 200, None), (SECOND, 200, SECOND),
                                        (stamp("200"), 200, None), (stamp("000"), 0, SECOND),
                                        (stamp("199999999"), 200, None), ("2023-12-31T23:59:59Z", -1, None)):
                with self.subTest(second=second, end=end, loss=loss):
                    first = self.joint_read(stamp("101"), end, 110, 200, loss=loss)
                    last = self.joint_read(stamp("101"), end, second, second, loss=loss)
                    fixed = batch.fixed_work(first, last)
                    self.assertEqual((fixed["at"], fixed["observed"], fixed["checks"]["indexed_at"]),
                                     (S+expected, S+second, S+second))
                    self.assertEqual(last["at"], S+(min(999, second) if end == SECOND else expected))
                    self.assertNotIn("worker_at", last["checks"])
                    earlier = dict(self.clock, at=S+101, clock=stamp("101"), source=first["checks"]["index"][0])
                    current, = batch.compare_history(self.records, [earlier], [fixed])
                    self.assertNotIn("checks", current)
                    bounds = {"task-ended": 101, "exited": expected}
                    if loss:
                        bounds["lost"] = 200
                    for value in (current, frame(wire(current))):
                        self.assertEqual(value["observed"], S+(200 if end == SECOND or loss else second))
                        batch.check_observation(self.records, value, value["observed"])
                        self.assertEqual(batch.compare_history(self.records, [value], [fixed]), (current,))
                        self.assertEqual({r["state"]: r["at"]-S for r in batch.readings(value, value["observed"])},
                                         bounds)

    def test_coarse_companion_still_requires_the_monitor_index_bound(self):
        for second in (201, 200, 1001):
            exact = batch.fixed_work(self.joint_read(stamp("000"), stamp("101"), 110, 200),
                                     self.joint_read(stamp("000"), stamp("101"), second, second))
            self.assertNotIn("task_observed", exact)
            self.assertEqual(batch.readings(exact, exact["observed"])[0]["at"], S)
            for end, expected in ((stamp("101"), 101), (SECOND, 200)):
                with self.subTest(second=second, end=end):
                    first = self.joint_read(SECOND, end, 110, 200, cleared=True)
                    last = self.joint_read(SECOND, end, second, second, cleared=True)
                    fixed = batch.fixed_work(first, last)
                    self.assertEqual((fixed["at"], fixed["task_observed"], fixed["checks"]["indexed_at"]),
                                     (S+expected, S+110, S+second))
                    current, = batch.compare_history(self.records, [], [fixed])
                    for value in (current, frame(wire(current))):
                        self.assertEqual(value["linkage"], first["linkage"])
                        result = batch.readings(value, value["observed"])
                        self.assertEqual({r["state"]: r["at"]-S for r in result},
                                         {"task-ended": 110, "exited": expected})

    def test_two_reads_cannot_mix_originals_or_substitute_bounds(self):
        first = self.joint_read(stamp("101"), SECOND, 110, 200)
        last = self.joint_read(stamp("101"), SECOND, 201, 201)
        for change in (dict(at=S+110), dict(at=S+200), dict(clock=stamp("000")), dict(completed=stamp("000")),
                       dict(also={}), dict(task_status="failed"), dict(identity=h("other")), dict(source=h("other")),
                       dict(state="task-ended"), dict(checks=dict(last["checks"], indexed_at=S+199))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                batch.fixed_work(first, dict(last, **change))
        for changed in (dict(first, at=S+201), self.joint_read(stamp("101"), stamp("200"), 110, 200),
                        self.joint_read(stamp("101"), SECOND, 110, 200, cleared=True),
                        self.joint_read(stamp("100999999"), SECOND, 110, 200)):
            with self.assertRaises(Blocked):
                batch.fixed_work(changed, last)
        for missing in (dict(clock=None), dict(task_completed=None)):
            with self.assertRaises(Blocked):
                batch.fixed_work(dict(first, **missing), dict(last, **missing))
        # A delegated projection does not carry the direct index witness.
        with self.assertRaises(Blocked):
            batch.fixed_work(dict(first, checks={}), dict(last, checks={}))

    def test_read_window_bounds_samples_not_prior_completions(self):
        first = self.joint_read(stamp("101"), SECOND, 110, 200)
        fixed = batch.fixed_work(first, self.joint_read(stamp("101"), SECOND, 201, 201))
        for start, now in ((105, 201), (110, 299)):
            batch.check_reads([first], [fixed], S+start, S+now, S+300)
        for start, now in ((111, 201), (105, 200), (105, 300), (105, 301)):
            with self.subTest(start=start, now=now), self.assertRaises(Blocked):
                batch.check_reads([first], [fixed], S+start, S+now, S+300)
        for task, end in ((stamp("110000001"), SECOND), (SECOND, stamp("200000001"))):
            with self.assertRaises(Blocked):
                self.joint_read(task, end, 110, 200)

    def test_projection_without_direct_index_keeps_the_original_comparison(self):
        def projected(end, observed):
            row = self.joint_read(stamp("101"), end, observed, observed)
            row["checks"] = {key: row["checks"][key] for key in ("full", "dispatch", "index")}
            return row

        for end, last in ((stamp("000"), 201), (SECOND, 200)):
            first, second = projected(end, 200), projected(end, last)
            fixed = batch.fixed_work(first, second)
            batch.check_reads([first], [fixed], S+105, S+230, S+240)
            self.assertEqual(fixed, second)
            self.assertNotIn("indexed_at", fixed["checks"])
            self.assertNotIn("worker_at", fixed["checks"])
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            batch.fixed_work(projected(SECOND, 200), projected(SECOND, 201))

    def test_equal_coarse_witnesses_can_expand_at_their_shared_first_read(self):
        first = self.joint_read(SECOND, SECOND, 200, 200)
        for second in (200, 201, 1001):
            fixed = batch.fixed_work(first, self.joint_read(SECOND, SECOND, second, second))
            batch.check_reads([first], [fixed], S+105, S+1100, S+1200)
            self.assertEqual(fixed["observed"], S+second)
            current, = batch.compare_history(self.records, [], [fixed])
            self.assertEqual(current["observed"], S+200)
            for value in (current, frame(wire(current))):
                self.assertEqual({r["state"]: r["at"]-S for r in batch.readings(value, value["observed"])},
                                 {"task-ended": 200, "exited": 200})

    def test_same_rounded_millisecond_does_not_replace_the_original(self):
        clock = stamp("219999999")
        show = self.worker()
        task = dict(status="completed", completed_at=clock)
        checks = batch.terminal_digests(self.claim, task, show, None)
        old = dict(self.clock, clock=clock, source=checks["index"][0])
        current = dict(self.joint, task_completed=clock, identity=h("identity"), started=START,
                       completed=stamp("520"), source=checks["full"], checks=checks, also={"task-ended": clock})
        for row in (old, frame(wire(old))):
            batch.check_observation(self.records, row, S+780)
            batch.compare_history(self.records, [row], [current])
            for change in (dict(task_status="failed"), dict(clock=stamp("219999998")), dict(source=h("other"))):
                with self.subTest(change=change), self.assertRaises(Blocked):
                    batch.compare_history(self.records, [dict(row, **change)], [current])

    @staticmethod
    def worker():
        handle = "worker"
        dispatch = dict(id="ctx_one", taskId="task_one", assigneeHandle=handle, processIncarnation="one",
                        dispatchedAt=START, status="completed", completedAt=stamp("520"))
        return dict(dispatch=dispatch, worker=dict(agentTerminalHandle=handle, dispatchId="ctx_one",
                    startOptions=dict(runtime=dict(model="example", effort="example", source="admitted"))),
                    terminalResource=dict(terminalHandle=handle, endpointIncarnation="one"))

    def test_early_status_is_not_an_exit_and_cannot_change(self):
        show = self.worker()
        dispatch = show["dispatch"]
        handle = dispatch["assigneeHandle"]
        task = dict(status="completed", completed_at=SECOND, dispatch_id=dispatch["id"], assignee_handle=handle)
        checks = batch.local_indexes(dict(run="run_one", generation=1), self.claim, task, show)
        checks.update(batch.terminal_digests(self.claim, task, show, None))
        current = dict(self.clock, identity=h("identity"), started=START, task_completed=SECOND,
                       source=checks["index"][1], checks=checks)
        old = dict(state="unknown", ref=self.ref, task_status="completed", at=S+220,
                   identity=current["identity"], source=checks["no_end"][0], handle=h(handle),
                   dispatch_clock=START, started=S-1100)
        original = wire(old)
        for value in (old, frame(original)):
            batch.check_observation(self.records, value, S+780)
            batch.compare_history(self.records, [value], [current])
            self.assertEqual(wire(value), original)
            for change in (dict(task_status="failed"), dict(source=h("wrong")), dict(handle=h("wrong")),
                           dict(dispatch_clock="2023-12-31 23:59:58.901")):
                with self.subTest(change=change), self.assertRaises(Blocked):
                    batch.compare_history(self.records, [dict(value, **change)], [current])
        index = dict(ref=self.ref, state="unknown", task_status="completed", at=S+220, task_clock=SECOND)
        if "linked" in checks:
            batch.compare_history(self.records, [dict(index, source=checks["linked"][SECOND])], [current])
        for change in ({}, dict(task_clock=stamp("000")), dict(task_clock=stamp("221"))):
            with self.assertRaises(Blocked):
                batch.compare_history(self.records, [dict(index, source=h("wrong"), **change)], [current])

    def test_cleared_index_must_match_its_own_source_even_before_the_clock(self):
        c = dict(run="run_one", generation=1)
        task = dict(status="completed", completed_at=SECOND, dispatch_id=None, assignee_handle=None)
        checks = batch.local_indexes(c, self.claim, task, self.worker())
        link = dict(index=native.index_source(c, self.claim, "completed", SECOND), status="completed",
                    dispatch=h("dispatch"))
        current = dict(self.clock, identity=h("identity"), started=START, task_completed=SECOND,
                       linkage=link, checks=checks)
        for status, clock in (("dispatched", None), ("completed", None), ("completed", SECOND)):
            notice = native.index_notice(c, self.claim, dict(task, status=status, completed_at=clock), S+220)
            old = dict(ref=self.ref, state="unknown", at=S+220, unlinked=notice)
            for value in (old, frame(wire(old))):
                batch.compare_history(self.records, [value], [current])
                for change in (dict(source=h("different")), dict(status="failed"), dict(task_clock=stamp("221"))):
                    with self.subTest(change=change), self.assertRaises(Blocked):
                        batch.compare_history(self.records, [dict(value, unlinked=dict(notice, **change))], [current])


class AssignmentEvidence(unittest.TestCase):
    """Only reductions of already scoped inputs. No context, holder lookup or live reader."""

    def setUp(self):
        self.clock = dict(handover={}, supervision={}, owner="owner", received_at=S,
                          stages={"work": dict(next="step", needs=[])})
        a = dict(kind="assigned", dispatchId="same", stage="work", at=S+1, until=S+30)
        self.records = dict(a=a, b=dict(a, at=S+2), c=dict(a, dispatchId="other"))
        self.end = dict(ref="b", state="exited", started=S, identity=h("same"), at=S+6,
                        clock=stamp("006"), observed=S+9, fresh_until=S+10)
        self.live = dict(ref="c", state="active", started=S, identity=h("other"),
                         at=S+1, observed=S+10, fresh_until=S+20)
        self.check = event("check", dict(state=dict(active=["c"])), S+12)

    def compare(self, readings, *, incomplete=False, retained=()):
        for timeline in (self.clock, dict(self.clock, audit_from=S+1)):
            for rows in (readings, reopen(readings)):
                before = wire([self.records, rows, list(retained), self.check])
                with self.subTest(limited="audit_from" in timeline, rows=rows):
                    if incomplete:
                        with self.assertRaisesRegex(Blocked, "incomplete-goal-coverage"):
                            supervised.initial_state(timeline, self.records, rows, S+12)
                        with self.assertRaisesRegex(Blocked, supervised.STALE):
                            supervised.checked_duties(timeline, self.records, rows, retained, self.check)
                    else:
                        state = supervised.initial_state(timeline, self.records, rows, S+12)
                        self.assertEqual(state["active"], ["c"])
                        supervised.checked_duties(timeline, self.records, rows, retained, self.check)
                    self.assertEqual(wire([self.records, rows, list(retained), self.check]), before)

    def test_own_observation_before_at_and_after_shared_cutoff(self):
        active = dict(self.live, ref="a", identity=h("same"), observed=S+5, fresh_until=S+6)
        late = dict(active, observed=S+7, fresh_until=S+20)
        for at in (5, 6, 7):
            earlier = dict(active, observed=S+at, fresh_until=S+at+1)
            self.compare([self.live, self.end, earlier, late], incomplete=at > 6)
        # Even a still-fresh row cannot prove work after a single release or a lost lease.
        self.records["r"] = dict(kind="released", ref="a", at=S+4, reason="exited")
        self.compare([self.live, self.end, active], incomplete=True)
        del self.records["r"]
        lost = dict(active, state="lost", reason="goal-capability-revoked", at=S+4, clock=stamp("004"))
        self.compare([self.live, self.end, active, lost], incomplete=True)
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            supervised.checked_duties(self.clock, self.records, [self.live, self.end, active], [lost], self.check)

    def test_retained_copy_wait_and_late_own_exit(self):
        own = dict(self.end, ref="a")
        log = SimpleNamespace(events=[event("observation", own, S+10)])
        ctx = SimpleNamespace(config=self.clock)
        value = {k: v for k, v in own.items() if k != "ref"}
        for ref in ("b", "a"):
            seen = goal.retained(ctx, log, originals={ref: [value]})
            self.assertEqual(seen, [own] if ref == "a" else [])
        self.assertEqual(goal.retained(ctx, log, originals={"a": [dict(value, observed=S+8)]}), [])
        old, = goal.retained(ctx, log)
        self.assertNotIn("fresh_until", old)
        self.compare([], incomplete=True, retained=[own, self.end, self.live])
        self.compare([self.live, self.end], incomplete=True, retained=[own])
        wake = {k: v for k, v in own.items() if k != "fresh_until"}
        late = dict(self.live, ref="a", identity=h("same"), observed=S+7)
        self.compare([self.live, self.end, late, wake], incomplete=True, retained=[old])
        rows = [self.live, self.end, own]
        self.compare(rows)
        self.compare([dict(self.live, fresh_until=S+12), self.end, own], incomplete=True)
        wrong = event("check", dict(state=dict(active=["a", "c"])), S+12)
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            supervised.checked_duties(self.clock, self.records, rows, [], wrong)

    def test_first_instant_cannot_renew_work(self):
        batch.check_window(stamp("001"), S+1, S+1, allow_equal=True)
        with self.assertRaises(Blocked):
            batch.check_window(stamp("001"), S+1, S+1)
        with self.assertRaises(Blocked):
            batch.check_window(stamp("000999999"), S+1, S+1, allow_equal=True)
        end = dict(self.end, ref="a", at=S+1, clock=stamp("001"))
        later = self.records.pop("b")
        self.assertFalse(supervised.facts.progress_conflicts(self.records, {"a": [end]})[0])
        self.compare([self.live, end])
        self.records["b"] = dict(later, at=self.end["at"])
        self.assertIn("b", supervised.facts.progress_conflicts(self.records, {"b": [self.end]})[0])

    def test_unclocked_outcome_blocks_an_apparent_recovery(self):
        active = dict(self.live, ref="a", identity=h("same"), observed=S+1)
        loss = dict(active, state="lost", at=S+2, observed=S+3, reason="goal-capability-revoked",
                    clock=stamp("002"), task_status="completed")
        self.records["b"] = dict(self.records["b"], at=S+4)
        newer = dict(active, ref="b", at=S+4, observed=S+9)
        self.compare([active, loss, newer, self.live], incomplete=True)


class DeliveryPrecision(unittest.TestCase):
    def test_first_delivery_uses_the_clock_of_its_own_mandate(self):
        direct = dict(received_at=S+101)
        delegated = dict(direct, handover={})
        for clock, floor, native_ms in ((SECOND, 0, 0), (stamp("000"), 0, 0), (stamp("1"), 100, 100),
                                        (stamp("101000"), 101, 101), (stamp("101001"), 101, 102),
                                        (stamp("101000001"), 101, 102), (stamp("999999999"), 999, 1000)):
            with self.subTest(clock=clock):
                self.assertEqual(goal_link._received_at(direct, clock), S+floor)
                self.assertEqual(goal_link._received_at(delegated, clock), S+native_ms)
                self.assertEqual(native.milliseconds(clock), S+native_ms)
        self.assertNotEqual(goal_link._received_at(delegated, stamp("101001")), delegated["received_at"])
        self.assertEqual(delegated, dict(received_at=S+101, handover={}))
        # The whole-second anchor is distinct from the first provable upper bound.
        self.assertEqual(native.observed_end(SECOND, S+105), S+105)
        self.assertEqual(native.observed_end(stamp("000"), S+105), S)


class SerialReads(unittest.TestCase):
    """Only the original local read times, before any end-clock projection."""

    @staticmethod
    def rows(index, a, b, *, terminal=0):
        rows = [dict(ref=ref, observed=S+at) for ref, at in (("a", a), ("b", b))]
        if index is not None:
            rows[terminal]["checks"] = dict(indexed_at=S+index)
        return rows

    def test_each_round_and_the_shared_index_between_them(self):
        for last, index, end, valid in ((201, 200, 220, False), (199, 200, 220, True), (200, 200, 220, True),
                                        (201, 149, 220, False), (201, 202, 220, True),
                                        (199, 200, 209, False), (199, 200, 210, True)):
            first = self.rows(110, 150, last)
            second = self.rows(index, 210, end)
            for previous, current in ((first, second), (reopen(first), reopen(second)), (iter(first), iter(second))):
                with self.subTest(last=last, index=index, end=end):
                    if valid:
                        batch.check_reads(previous, current, S+105, S+230, S+240)
                    else:
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            batch.check_reads(previous, current, S+105, S+230, S+240)

        # A shared task-list may only be visible on the last item.
        for stamps in product((110, 111), repeat=6):
            for terminal in (0, 1):
                args = (self.rows(*stamps[:3], terminal=terminal), self.rows(*stamps[3:], terminal=terminal),
                        S+110, S+111, S+112)
                with self.subTest(stamps=stamps, terminal=terminal):
                    if sorted(stamps) == list(stamps):
                        batch.check_reads(*args)
                    else:
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            batch.check_reads(*args)
        rows = self.rows(110, 150, 160)
        rows[1]["checks"] = dict(indexed_at=S+111)
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            batch.check_reads(rows, self.rows(200, 210, 220), S+105, S+230, S+240)

    def test_only_proven_local_cache_hits_reuse_a_sample(self):
        records = {ref: dict(dispatchId=key) for ref, key in zip("abcde", "abacd")}

        def round_at(start):
            return [dict(ref=ref, observed=S+start+offset) for ref, offset in zip(records, (1, 2, 1, 3, 4))]

        first, last = round_at(110), round_at(200)
        args = (first, last, S+105, S+230, S+240)
        batch.check_reads(*args, local_records=records)
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            batch.check_reads(*args, local_records=dict(records, c=dict(dispatchId="other")))
        for i, offset in ((2, 202), (3, 201), (4, 202)):
            changed = [dict(row) for row in last]
            changed[i]["observed"] = S+offset
            with self.subTest(i=i), self.assertRaisesRegex(Blocked, batch.DRIFT):
                batch.check_reads(first, changed, *args[2:], local_records=records)

    def test_projection_has_no_invented_index_or_cache_time(self):
        first = self.rows(None, 110, 201)
        for next_read in (200, 201, 202):
            last = self.rows(None, next_read, 220)
            raw = wire([first, last])
            if next_read < 201:
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    batch.check_reads(first, last, S+105, S+230, S+240)
            else:
                batch.check_reads(first, last, S+105, S+230, S+240)
            self.assertEqual(wire([first, last]), raw)

    def test_local_checks_without_rows_stay_between_reads(self):
        # Includes an active-only task-list, holder, and interposed authority
        # samples. All are local. No such clock is taken from a remote record.
        steps = (110, 150, 199, 200, 201, 210, 220, 230)
        for pos in range(len(steps)):
            with self.subTest(pos=pos), self.assertRaisesRegex(Blocked, batch.DRIFT), batch_clock.serial():
                batch_clock.begin(S+105, S+240)
                for at in steps[:pos]:
                    batch_clock.sample(S+at)
                batch_clock.sample(S+(steps[pos-1] if pos else 105)-1)
        with batch_clock.serial():
            batch_clock.begin(S+105, S+240)
            for at in steps:
                self.assertEqual(batch_clock.sample(S+at), S+at)
            # Rechecking the rows must neither compare them against the last
            # live sample nor discard it on return.
            batch.check_reads([], [], S+105, S+210, S+240)
            with self.assertRaisesRegex(Blocked, batch.DRIFT):
                batch_clock.sample(S+229)
        self.assertEqual(batch_clock.sample(S), S)

    def test_intervening_deadline_uses_its_own_sample_once(self):
        for middle in (198, 199, 200, 201):
            with self.subTest(middle=middle), batch_clock.serial():
                batch_clock.begin(S+105, S+240)
                batch_clock.sample(S+199)
                clock = iter([S+middle])
                with patch.object(goal_link, "goal", SimpleNamespace(now_ms=lambda: next(clock))):
                    if middle < 199:
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            goal_link.check_deadline(S+240)
                    else:
                        goal_link.check_deadline(S+240)
                        if middle > 200:
                            with self.assertRaisesRegex(Blocked, batch.DRIFT):
                                batch_clock.sample(S+200)
                        else:
                            batch_clock.sample(S+200)
                self.assertEqual(list(clock), [])

    def test_checkpoint_only_samples_an_established_window(self):
        clock = iter([S+220])
        with patch.object(batch_clock, "goal", SimpleNamespace(now_ms=lambda: next(clock))):
            batch_clock.checkpoint()
            with batch_clock.serial():
                batch_clock.checkpoint()
                batch_clock.begin(S+105, S+240)
                batch_clock.checkpoint()
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    batch_clock.sample(S+219)
            batch_clock.checkpoint()
        self.assertEqual(list(clock), [])

    def test_launch_return_and_next_launch_have_separate_limits(self):
        # Only exercise the pre-spawn and return predicates. No commands or hooks.
        for limits in ((240, 300, None), (300, 240, None), (300, 310, 240)):
            until = goal_link.earliest(*(S+t if t is not None else None for t in limits))
            for before, reply, following, expected in (
                    (240, 240, 240, []), (241, 241, 241, []),
                    (239, 238, 239, ["seen"]), (239, 240, 240, ["seen"]), (239, 241, 241, ["seen"]),
                    (239, 239, 240, ["seen", "usable"]), (239, 239, 239, ["seen", "usable", "next"])):
                ticks = iter([S+before, S+reply, S+following])
                clock = SimpleNamespace(now_ms=lambda: next(ticks))
                with self.subTest(limits=limits, at=(before, reply, following)), batch_clock.serial(), \
                        patch.object(goal_link, "goal", clock), patch.object(batch_clock, "goal", clock):
                    batch_clock.begin(S+239, until)
                    steps = []
                    try:
                        goal_link.check_deadline(until)
                        steps.append("seen")
                        batch_clock.checkpoint()
                        steps.append("usable")
                        goal_link.check_deadline(until)
                        steps.append("next")
                    except Blocked as error:
                        self.assertEqual(error.reason, batch.DRIFT if steps == ["seen"] else goal_link.STALE)
                    self.assertEqual(steps, expected)

    def test_final_local_samples_bound_use_without_replacing_an_inner_clock(self):
        for entered, returned, explicit, last in ((220, 220, 230, 239), (230, 230, 230, 230),
                                                  (219, 220, 230, 239), (220, 219, 230, 239),
                                                  (220, 231, 230, 239), (220, 240, 240, 240),
                                                  (220, 230, 240, 240), (220, 230, 230, 240),
                                                  (220, 230, 230, 241), (220, 230, 230, 229)):
            ticks = iter([S+entered, S+returned])
            local = SimpleNamespace(now_ms=lambda: next(ticks))
            with self.subTest(at=(entered, returned, explicit, last)), batch_clock.serial(), \
                    patch.object(batch_clock, "goal", local):
                batch_clock.begin(S+105, S+240)
                batch_clock.sample(S+220)
                batch_clock.sample(S//1000, unit=batch_clock.SECOND)
                try:
                    batch_clock.checkpoint()
                    batch_clock.checkpoint()
                    batch_clock.sample(S+explicit)
                    batch_clock.sample(S+last)
                except Blocked as error:
                    self.assertEqual(error.reason, batch.DRIFT)
                    compatible = False
                else:
                    compatible = True
                self.assertEqual(compatible, 220 <= entered <= returned <= explicit <= last < 240)

    def test_final_verification_shares_the_mandate_clock(self):
        original = b"synthetic goal"
        config = dict(goal=sha256(original), received_at=S, location="local",
                      origin_route={}, coverage=dict(work={"a": {"proof": "stub"}}))
        raw = wire(config)
        ctx = SimpleNamespace(root=Path("/anonymous"), config=config, anchor=sha256(raw))
        for v in (219, 220, 225, 230, 231, 240, 241):
            seen = []

            def sample(value):
                seen.append(value)
                batch_clock.sample(value)

            with self.subTest(v=v), batch_clock.serial(), \
                    patch.object(goal, "raw_file", side_effect=[raw, original]), \
                    patch.object(goal, "directory", return_value="local"), \
                    patch.object(goal, "now_ms", side_effect=[S+v]) as clock, \
                    patch.object(goal.routing, "verify_mapping") as binding, \
                    patch.object(goal, "verify_proof") as proof:
                batch_clock.begin(S+105, S+240)
                batch_clock.sample(S+220)
                batch_clock.sample(S//1000, unit=batch_clock.SECOND)
                try:
                    goal.Goal.verify(ctx, sample=sample)
                    batch_clock.sample(S+230)
                    batch_clock.sample(S+239)
                except Blocked as error:
                    self.assertEqual(error.reason, batch.DRIFT)
                    compatible = False
                else:
                    compatible = True
                self.assertEqual(compatible, 220 <= v <= 230)
                self.assertEqual(seen, [S+v])
                clock.assert_called_once_with()
                if 220 <= v < 240:
                    binding.assert_called_once_with(ctx, proof)
                    proof.assert_called_once_with(ctx, config["coverage"]["work"]["a"])
                else:
                    binding.assert_not_called()
                    proof.assert_not_called()

    def test_ordinary_verify_keeps_its_lower_bound_and_short_circuit(self):
        original = b"anonymous"
        c = dict(goal=sha256(original), received_at=S, location="local", origin_route={})
        raw = wire(c)
        ctx = SimpleNamespace(root=Path("/anonymous"), config=c, anchor=sha256(raw))
        with batch_clock.serial(), patch.object(goal, "directory", return_value="local"), \
                patch.object(goal, "raw_file", side_effect=[raw, b"", raw, original, raw, original]), \
                patch.object(goal, "now_ms", side_effect=[S-1, S]) as clock, \
                patch.object(goal.routing, "verify_mapping") as binding:
            batch_clock.begin(S+105, S+240)
            for expected in (0, 1):
                with self.assertRaisesRegex(Blocked, "wrong-goal-mandate"):
                    goal.Goal.verify(ctx, sample=self.fail)
                self.assertEqual(clock.call_count, expected)
                binding.assert_not_called()
            # Ordinary callers do not inherit the intake-only window.
            self.assertIsNone(goal.Goal.verify(ctx))
            self.assertEqual(clock.call_count, 2)
            binding.assert_called_once_with(ctx, goal.verify_proof)

    def test_local_resolution_and_exclusive_limit(self):
        for ms in (239, 240, 241):
            with self.subTest(ms=ms), batch_clock.serial():
                batch_clock.sample(S//1000, unit=batch_clock.SECOND)
                batch_clock.begin(S+105, S+240)
                if ms < 240:
                    batch_clock.sample(S+ms)
                    batch_clock.sample((S+ms)*batch_clock.MS+999999, unit=1)
                    batch_clock.sample(S//1000, unit=batch_clock.SECOND)
                    batch_clock.sample(S+ms)
                    with self.assertRaisesRegex(Blocked, batch.DRIFT):
                        batch_clock.sample((S+ms)*batch_clock.MS, unit=1)
                else:
                    with self.assertRaisesRegex(Blocked, batch.DRIFT):
                        batch_clock.sample(S+ms)
        with self.assertRaisesRegex(Blocked, batch.DRIFT), batch_clock.serial():
            batch_clock.sample(S//1000+1, unit=batch_clock.SECOND)
            batch_clock.begin(S+105, S+240)


class Route(unittest.TestCase):
    def test_later_lease_and_empty_check_never_clear_a_withdrawal(self):
        lease = event("route-seen", dict(route=dict(at=S)))
        tick = event("check", dict(state=dict(unresolved=[])), S+1)
        claim = dict(anchor=h("one"), proof=h("evidence"), revoked_at=S)
        pending = event("route-revocation-pending", claim)
        old = event("route-revoked", claim)
        verified = event("route-revocation-verified", claim)
        for prefix in ([lease], [lease, tick]):
            supervised.check_withdrawals(prefix)
        for facts in ([pending], [old], [pending, old], [old, verified], [verified]):
            events = [lease, *facts, lease, tick]
            reason = ("revoked-goal-route" if hasattr(goal_route, "withdrawals") and
                      (verified in facts or facts == [pending, old]) else "unconfirmed-goal-revocation")
            for rows in (events, reopen(events)):
                with self.subTest(facts=facts), self.assertRaisesRegex(Blocked, reason):
                    supervised.check_withdrawals(rows)
