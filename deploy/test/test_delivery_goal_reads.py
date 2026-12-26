"""Read-only boundaries of one supervised goal. All Runs, clocks and commands are synthetic."""
import os
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_coverage as coverage
import test_delivery_goal_ports as ports
import test_delivery_goal_route as routes
import test_delivery_goal_segment as segment
from test_delivery_goal_closing import fixture
from test_delivery_goal_reread import coordinator
from test_delivery_goal_segment_recheck import evidence, rule
from test_delivery_goal_signals import lost
from delivery import goal, goal_access as access, orca
from delivery.common import Blocked, sha256
from delivery.flow import frame, wire

START = sample.START


@contextmanager
def change_read(verb, change):
    """Count actual invocations independently of the journal's de-duplicated events."""
    original, calls = orca.invoke, []

    def read(ctx, name, args, **kw):
        reply = original(ctx, name, args, **kw)
        if args[1] == verb:
            calls.append(args[4:-2])
            data = frame(reply.stdout)
            change(data, len(calls))
            reply.stdout = wire(data)
        return reply

    with patch.object(orca, "invoke", side_effect=read):
        yield calls


class RequestReads(unittest.TestCase):
    def test_observer_generation_before_and_during_each_level_read(self):
        for cls in (routes.Routed, segment.Limited):
            for role in ("owner", "origin"):
                with self.subTest(cls=cls, role=role), fixture(cls) as run:
                    limited = run if cls is segment.Limited else None
                    f = run.r if limited else run
                    g = f.g
                    key, issue = lost(f, role, prefix=lambda raw: raw, limited=limited)
                    at = issue["issued_at"] - START
                    if limited:
                        run.review(at+1)
                        cursor = run.watch().segment_status()["cursor"]
                    task, _ = g.workers[f.seat["dispatchId"]]
                    ingest = goal.Goal.ingest
                    before = len(g.sent)

                    def drift(self, *args, **kw):
                        result = ingest(self, *args, **kw)
                        task["created_by_run_generation"] = 2
                        return result

                    def during(body, n):
                        if n == 1:
                            task["created_by_run_generation"] = 2

                    with change_read("request-show", during) as calls:
                        with patch.object(goal.Goal, "ingest", drift):
                            early = g.check(at+1)
                        self.assertEqual(calls, [])
                        task["created_by_run_generation"] = 1
                        late = g.check(at+2)
                        query = ["--request", "req_" + role]
                        self.assertEqual(calls, [query])
                        self.assertFalse(g.events("request-status"))
                        for state in (early, late):
                            self.assertEqual((state["wake"], state["unresolved"]), ("read-original", [key]))
                            if limited:
                                self.assertEqual(state["segment"]["cursor"], cursor)
                        task["created_by_run_generation"] = 1
                        for offset in (3, 4):
                            self.assertEqual(g.check(at+offset)["unresolved"], [key])
                        self.assertEqual(calls, [query] * 3)
                    self.assertEqual(len(g.events("request-status")), 1)
                    self.assertEqual((len(g.sent), len(g.events("issue"))), (before, before))

    def test_original_holder_and_seat_rechecked_at_the_query(self):
        for fault in ("holder", "permission", "worker", "identity"):
            with self.subTest(fault=fault), fixture(routes.Routed) as f:
                key, _ = lost(f, prefix=lambda raw: raw)
                ingest = goal.Goal.ingest

                def drift(self, *args, **kw):
                    result = ingest(self, *args, **kw)
                    if fault == "holder":
                        sample.store(f.h.keyfile, b"foreign", replace=True)
                    elif fault == "permission":
                        f.revoke()
                    elif fault == "worker":
                        f.g.workers[f.seat["dispatchId"]][1]["worker"]["state"] = "stopped"
                    else:
                        os.environ["ORCA_AGENT_SESSION_ID"] = f.c["owner"]
                    return result

                with patch.object(goal.Goal, "ingest", drift):
                    self.assertEqual(f.g.check(900201)["unresolved"], [key])
                self.assertNotIn("request-show", f.calls)
                self.assertFalse(f.g.events("request-status") or f.g.events("receipt"))

    def test_original_caller_on_legacy_lookups_and_independent_second_level(self):
        for mode in (None, "original", "receipt-test"):
            with self.subTest(mode=mode), fixture(ports.Ports) as f:
                if mode:
                    f.delegate(mode)
                g = f.g
                reads = []
                ingest = goal.Goal.ingest

                def drift(self, *args, **kw):
                    result = ingest(self, *args, **kw)
                    os.environ["ORCA_AGENT_SESSION_ID"] = sample.actor(91)
                    return result

                def reply(ctx, name, args, **kw):
                    if args[1] == "send" and not g.sent:
                        g.sent.append(args)
                        return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, requestId="req_first")))
                    if args[1] in ("request-show", "inbox"):
                        reads.append(args[1])
                    if args[1] == "request-show":
                        self.assertEqual(args[4:6], ["--request", "req_first"])
                        if len(reads) == 1:
                            os.environ["ORCA_AGENT_SESSION_ID"] = sample.actor(91)
                        return routes.response(dict(requestId="req_first", state="completed"))
                    return g.invoke(ctx, name, args, **kw)

                with patch.object(orca, "invoke", side_effect=reply):
                    key, = g.check(900000)["unresolved"]
                    with patch.dict(os.environ), patch.object(goal.Goal, "ingest", drift):
                        self.assertEqual(g.check(900001)["unresolved"], [key])
                    self.assertFalse(reads)
                    with patch.dict(os.environ):
                        self.assertEqual(g.check(900002)["unresolved"], [key])
                    self.assertEqual(reads, ["request-show"])
                    self.assertFalse(g.events("request-status"))
                    state = g.check(1800000)
                    self.assertEqual(state["issued"], ["origin"])
                    self.assertIn(key, state["unresolved"])
                    self.assertEqual(reads, ["request-show"] * 2 + ([] if mode else ["inbox"]))
                    self.assertEqual(len(g.events("request-status")), 1)

    def test_query_refusal_never_moves_the_limited_cursor(self):
        with fixture(segment.Limited) as run:
            f, g = run.r, run.g
            key, _ = lost(f, prefix=lambda raw: raw, limited=run)
            run.review(900201)
            cursor = run.watch().segment_status()["cursor"]
            cases = [dict(rejected=True), dict(status="rejected"), dict(error="denied"),
                     dict(refused=True), dict(accepted=False), dict(replayed=True)]

            def reply(body, n):
                body["result"] = dict(state="completed", requestId="req_owner", interpretation="advisory")
                body["mutation"] = cases[n-1] if n <= len(cases) else dict(replayed=False, error=None)
                body["metadata"] = dict(status="rejected")

            with change_read("request-show", reply) as calls:
                for n in range(1, len(cases)+3):
                    state = g.check(900200+n)
                    self.assertEqual(calls, [["--request", "req_owner"]] * n)
                    accepted = n > len(cases)
                    self.assertEqual(len(g.events("request-status")), int(accepted))
                    self.assertEqual(state["segment"]["cursor"] != cursor, accepted)
                    self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
            self.assertEqual(len(g.sent), 1)
            self.assertFalse(g.events("receipt"))


class ReadEnvelopes(unittest.TestCase):
    def test_refusals_at_command_layers_never_classify_nested_business_objects(self):
        result = dict(dispatch=dict(status="failed"), worker=dict(stage="settled", state="failed"),
                      tasks=[dict(status="failed")], metadata=dict(error="denied"),
                      messages=[dict(type="worker_done", payload=dict(outcome="failed"))])
        for path in ((), ("mutation",), ("result",), ("result", "mutation")):
            for flags in (dict(accepted=False), dict(replayed=True), dict(rejected=True), dict(refused=True),
                          dict(status="permission-denied"), dict(status="failed"), dict(error={}),
                          dict(ok=1), dict(rejected=0)):
                with self.subTest(path=path, flags=flags):
                    body = dict(ok=True, result=result.copy())
                    row = body
                    for name in path:
                        row = row.setdefault(name, {})
                    row.update(flags)
                    with self.assertRaises(Blocked):
                        orca.read_result(body)
        valid = dict(ok=True, result=result, mutation=dict(error=None, accepted=True, rejected=False))
        self.assertEqual(orca.read_result(valid), result)
        self.assertEqual([row for row, raw in orca.raw_messages(wire(valid))], result["messages"])

    def test_both_original_recipients_check_before_and_after_read_and_before_handling(self):
        with fixture(routes.Routed) as f:
            f.launch()
            for role in ("owner", "origin"):
                with self.subTest(role=role), f.as_role(role):
                    with change_read("run-current", lambda body, n: body.update(mutation=dict(status="rejected"))):
                        with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                            f.capture(role, 20)
                    prior = len(f.g.events("received"))
                    for phase, flags in ((1, dict(rejected=True)), (1, dict(status="rejected")),
                                         (2, dict(rejected=True)), (1, dict(error="denied"))):
                        def deny(body, n):
                            if n == phase:
                                body["mutation"] = flags

                        reads = f.calls.count("check")
                        with change_read("run-current", deny), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                            f.read(role)
                        self.assertEqual(f.calls.count("check") - reads, phase-1)
                        self.assertEqual(len(f.g.events("received")), prior)
                    seen = f.read(role)
                    with change_read("run-current", lambda b, n: b.update(mutation=dict(refused=True))):
                        with self.assertRaises(Blocked):
                            f.watch().handle(seen["message"])
                    self.assertEqual(len(f.g.events("handled")), prior)
                    self.assertFalse(f.watch().handle(seen["message"])["duplicate"])
                    self.assertTrue(f.watch().handle(seen["message"])["duplicate"])

    def test_ordinary_delegated_and_reclaimed_dispatches_use_the_same_read_rule(self):
        def refusal(body, _):
            body["result"]["mutation"] = dict(rejected=True)

        with fixture() as g, change_read("run-current", refusal), self.assertRaises(Blocked):
            g.check(900000)
        for verb in ("dispatch-show", "worker-show"):
            with self.subTest(verb=verb), fixture(ports.Ports) as p:
                p.delegate("receipt-test")
                with change_read(verb, refusal), self.assertRaises(Blocked):
                    p.g.check(900000)
                self.assertFalse(p.g.sent)
                self.assertEqual(p.g.check(900000)["issued"], ["owner"])
        for verb in ("task-list", "dispatch-show", "worker-show"):
            with self.subTest(verb=verb), coordinator() as g:
                with change_read(verb, refusal):
                    state = g.check(901001)
                self.assertEqual((state["indeterminate"], state["issued"]), (True, []))
                self.assertEqual(g.check(901002)["issued"], ["owner"])

    def test_terminal_failure_and_live_host_are_legal_data_in_a_successful_read(self):
        with fixture() as g:
            work = g.worker(8)
            g.check(0, originals=[work])
            g.exit(8, 200, "failed")
            g.workers["ctx_8"][1]["worker"].update(stage="settled", state="failed")
            self.assertEqual(g.check(201)["gap_since"], START+200)
            self.assertEqual(g.check(900200)["issued"], ["owner"])

    def test_worker_done_read_keeps_failed_outcome_and_original_bytes(self):
        with fixture() as g:
            g.worker(8)
            dispatch = g.workers["ctx_8"][1]["dispatch"]
            row = dict(run_id="run_sample", type="worker_done", id="msg_result", to_handle="run:run_sample",
                       from_handle=dispatch["assigneeHandle"],
                       payload=dict(outcome="failed", taskId="task_8", dispatchId="ctx_8"))
            raw = wire(row).rstrip()
            for flag in (b'false', b'true'):
                reply = (b'{"ok":true,"mutation":{"rejected":' + flag +
                         b'},"result":{"messages":[ ' + raw + b' ]}}')
                with patch.object(orca, "invoke", return_value=SimpleNamespace(stdout=reply, returncode=0)):
                    if flag == b'true':
                        with self.assertRaises(Blocked):
                            orca.completed(g, "task_8", dispatch)
                    else:
                        self.assertEqual(orca.completed(g, "task_8", dispatch), (row, raw))


class IndependentWork(unittest.TestCase):
    def held(self, f, at, expected):
        state = f.g.check(at, "before-return")
        self.assertEqual(state["active"], sorted(expected))
        self.assertEqual((state["indeterminate"], state["wake"], state["can_return"]),
                         (True, "read-original", False))
        self.assertTrue(state["segment"]["pending"])
        self.assertIsNone(state["gap_since"])
        self.assertFalse(state["covered"] or state["missed"] or state["issued"] or f.g.sent)
        self.assertNotIn("active", goal.summary(state))
        return state

    def start(self, f, *, reverse=False):
        older = f.activity(8, 100, 200)
        work, live = f.activity(9, 300, None, observed=800, fresh=2500)
        shorter = access.project(f.c, work[1], *f.g.workers["ctx_9"], START+800, START+1300)
        readings = [shorter, live] if reverse else [live, shorter]
        f.build(duty=older, extra=[work], observations=readings)
        f.accept()
        self.assertTrue(f.g.check(1001)["can_return"])
        f.g.exit(8, 199)
        other = access.project(f.c, older[0][1], *f.g.workers["ctx_8"], START+1002, START+1003)
        return work, evidence(f, other)

    def test_unrelated_clock_conflict_keeps_only_current_credit_on_reopen(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse), fixture(segment.Limited) as f:
                work, other = self.start(f, reverse=reverse)
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    f.g.check(1002, originals=[other])
                state = self.held(f, 1003, [work[0]])
                self.assertEqual(state["segment"]["pending_inputs"], [other[0]])
                self.assertEqual(state["next_at"], START+1300)
                self.held(f, 1299, [work[0]])
                self.held(f, 1300, [])
                self.held(f, 1301, [])
                fresh = access.project(f.c, work[1], *f.g.workers["ctx_9"], START+1302, START+3000)
                f.g.check(1302, originals=[evidence(f, fresh)])
                self.held(f, 1303, [work[0]])
                f.g.exit(9, 1400)
                end = access.project(f.c, work[1], *f.g.workers["ctx_9"], START+1410, START+2000)
                f.g.check(1410, originals=[evidence(f, end)])
                self.held(f, 1411, [])
                rule(f, 1412)
                f.watch().reconcile_segment()
                f.review(1413, head=sample.sha("fresh review"))
                resolved = f.g.check(1413)
                self.assertEqual((resolved["gap_since"], resolved["active"]), (START+1400, []))
                self.assertFalse(resolved["indeterminate"])

    def test_a_pending_group_never_contributes_work_or_hides_its_own_possible_exit(self):
        for kind in ("new", "exit", "release", "identity"):
            with self.subTest(kind=kind), fixture(segment.Limited) as f:
                work, other = self.start(f)
                if kind == "new":
                    peer, live = f.activity(10, 901, None, observed=950, fresh=3000)
                    rows = [peer, evidence(f, live)]
                elif kind == "exit":
                    f.g.exit(9, 1004)
                    rows = [evidence(f, access.project(f.c, work[1], *f.g.workers["ctx_9"],
                                                       START+1005, START+2500))]
                elif kind == "release":
                    rows = [f.g.record("released", 1004, ref=work[0], reason="lost")]
                else:
                    claim = frame(work[1])
                    changed = wire(dict(claim, session=sample.actor(72), at=START+1004,
                                        proof=f.h.proof(b"other source")))
                    rows = [(sha256(changed), changed)]
                with self.assertRaises(Blocked):
                    f.g.check(1006, originals=[other, *rows])
                with self.assertRaisesRegex(Blocked, "incomplete-goal-resubmission"):
                    f.g.check(1007, originals=rows)
                state = self.held(f, 1008, [work[0]] if kind == "new" else [])
                self.assertEqual(state["segment"]["pending_inputs"], sorted(k for k, _ in (other, *rows)))
                self.assertEqual(len(f.g.events("facts")), 1)

    def test_stale_comparison_alone_cannot_hide_work_or_allow_return(self):
        with fixture(segment.Limited) as f:
            work, _ = self.start(f)
            f.review(1002, until=1004)
            self.assertTrue(f.g.check(1003)["can_return"])
            self.held(f, 1004, [work[0]])
            # Without the original, the journal itself cannot be reopened.
            path = f.g.root / "proofs" / frame(work[1])["proof"][7:]
            raw = path.read_bytes()
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                f.g.check(1004)
            sample.store(path, raw)
            f.review(1005)
            self.assertTrue(f.g.check(1005)["can_return"])

    def test_coverage_grant_is_a_source_of_only_its_own_assignment(self):
        with fixture(segment.Limited) as f:
            external = coverage.Coverage()
            external.c, external.g, external.h, external.scopes = f.c, f.g, f.h, []
            work = external.work(9, 300)
            external.pin()
            live = external.observe(work, 800)
            peer, seen = f.activity(10, 301, None, observed=800, fresh=3000)
            f.build(extra=[work, peer], observations=[live, seen])
            f.accept()
            self.assertEqual(f.g.check(1001)["active"], sorted([peer[0], work[0]]))
            admission = f.g.record("admitted", 1002, order=sample.sha("new"))
            raw = wire(dict(frame(admission[1]), proof=frame(external.scopes[0])["proof"]))
            with self.assertRaisesRegex(Blocked, "reused-goal-proof"):
                f.g.check(1002, originals=[(sha256(raw), raw)])
            self.held(f, 1003, [peer[0]])

    def test_a_disputed_source_withholds_only_the_work_using_it(self):
        for case in ("assignment", "observation", "authority", "order", "grant", "admission"):
            with self.subTest(case=case), fixture(segment.Limited) as f:
                peer, seen = f.activity(10, 300, None, observed=800, fresh=3000)
                f.build(extra=[peer], observations=[seen])
                f.accept()
                admitted, grant, work = f.h.authorized()
                live = access.project(f.c, work[1], *f.g.workers["ctx_9"], START+1200, START+3000,
                                      authority=grant[1])
                f.g.check(1200, originals=[admitted, grant, work, evidence(f, live)])
                f.review(1201)
                self.assertEqual(f.g.check(1201)["active"], sorted([peer[0], work[0]]))
                if case == "authority":
                    rival = f.g.record("execution-bound", 1202, order=sample.sha("order"), run="run_other",
                                       coordinator=sample.actor(75), generation=2)
                elif case == "order":
                    rival = f.g.record("admitted", 1202, order=sample.sha("other"))
                else:
                    proof = dict(assignment=frame(work[1])["proof"], observation=sha256(live),
                                 grant=frame(grant[1])["proof"], admission=frame(admitted[1])["proof"])[case]
                    extra = f.g.record("admitted", 1202, order=sample.sha("order"))
                    raw = wire(dict(frame(extra[1]), proof=proof))
                    rival = sha256(raw), raw
                with self.assertRaisesRegex(Blocked, "changed-goal-authority|reused-goal-proof|goal-order-changed"):
                    f.g.check(1202, originals=[rival])
                self.held(f, 1203, [peer[0]])
