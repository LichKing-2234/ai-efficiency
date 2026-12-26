"""Synthetic, millisecond-precise supervision. No real Orca, orders or credentials."""
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_support import CLI, DEPLOY, sha
from delivery import controller, goal, orca
from delivery.common import Blocked, sha256
from delivery.flow import directory, frame, wire
from delivery.journal import locked

START = 1700000000511


def actor(n):
    return "orca_session_id:00000000-0000-4000-a000-%012d" % n


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def store(path, data, *, replace=False):
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_TRUNC if replace else os.O_EXCL)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as f:
        f.write(data)
    return sha256(data)


class Continuity(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.now = START
        self.config = dict(version=1, location=directory(self.root),
                           goal=store(self.root / "original", b"exercise the synthetic target"),
                           received_at=START, target=sha("target"), verifier=actor(4),
                           coordinator=actor(1), owner=actor(2), origin=actor(3),
                           run="run_sample", generation=1, binaries=dict(orca=sha("binary")),
                           stages=dict(check=dict(needs=[], next="inspect"),
                                       verify=dict(needs=["check"], next="verify")))
        self.anchor = store(self.root / "mandate.json", wire(self.config))
        (self.root / "proofs").mkdir(mode=0o700)
        self.workers, self.listen = {}, None
        self.sent, self.received = [], []
        self.calls = []
        for mock in (patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(1)),
                     patch.object(goal, "now_ms", lambda: self.now),
                     patch.object(orca, "invoke", side_effect=self.invoke)):
            mock.start()
            self.addCleanup(mock.stop)

    def invoke(self, ctx, name, args, **kwargs):
        self.assertEqual((name, args[0], args[2:4], args[-2:]),
                         ("orca", "orchestration", ["--environment", "local"], ["--json", "--full"]))
        data = self.native(ctx, args[1], *args[4:-2], **kwargs)
        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=data)))

    def native(self, ctx, verb, *args, **kwargs):
        self.calls.append((verb, args, kwargs))
        if verb == "run-current":
            return dict(run=dict(id="run_sample", consumer_generation=1))
        if verb == "task-list":
            return dict(runId=self.config["run"], tasks=[t for t, _ in self.workers.values()])
        if verb == "worker-show":
            return self.workers[args[1]][1]
        if verb == "dispatch-show":
            task, show = next((t, s) for t, s in self.workers.values() if t["id"] == args[1])
            d = show["dispatch"]
            return dict(dispatch=dict(
                run_id=task["run_id"], consumer_generation=task["created_by_run_generation"],
                id=d["id"], task_id=task["id"], assignee_handle=task["assignee_handle"],
                host_scope=wire(d["hostScope"]).decode().strip(), process_incarnation=d["processIncarnation"],
                creator_orca_session_id=self.config["coordinator"].split(":")[1],
                assignee_orca_session_id=d["processIncarnation"].split(":")[1],
                dispatched_at=d["dispatchedAt"], status=d["status"], completed_at=d["completedAt"],
                capability_revoked_at=d.get("capabilityRevokedAt"), termination_reason=d.get("terminationReason")))
        if verb == "inbox":
            return dict(messages=self.received)
        if verb == "check":
            if "--all" in args:
                return dict(messages=self.received)
            return self.listen(int(args[args.index("--timeout-ms") + 1]))
        if verb == "send":
            self.sent.append(args)
            return dict(messageId="msg_sample%d" % len(self.sent))
        raise AssertionError(verb)

    def check(self, elapsed, event="resume", **kwargs):
        self.now = START + elapsed
        return goal.Goal(self.root, self.anchor).check(event, **kwargs)

    def test_thresholds_and_duplicate_reopen(self):
        for ms, n in ((0, 0), (899000, 0), (899999, 0), (900000, 1), (901000, 1),
                      (1799000, 1), (1799999, 1), (1800000, 2), (1801000, 2)):
            with self.subTest(ms=ms):
                state = self.check(ms, "before-return")
                self.assertEqual(state["gap_since"], START)
                self.assertEqual(len(self.sent), n)
        self.assertEqual([a[a.index("--to") + 1] for a in self.sent], [actor(2), actor(3)])

    def record(self, kind, ms=0, **values):
        by = {"entity-accepted": actor(4), "cancelled": actor(3)}.get(kind, self.config["owner"])
        body = dict(goal=self.config["goal"], kind=kind, at=START + ms, by=by)
        body.update(values)
        proof = b"independent synthetic original " + wire(body)
        path = self.root / "proofs" / sha256(proof)[7:]
        if not path.exists():
            store(path, proof)
        raw = wire(dict(body, proof=sha256(proof)))
        return sha256(raw), raw

    def worker(self, n, ms=0, *, stage="check", until=4000000, blocker=None):
        dispatch, task, uid = "ctx_%d" % n, "task_%d" % n, actor(n + 10)
        handle = "structworker_" + uid.split(":")[1]
        incarnation = "structured:" + uid.split(":")[1]
        spec = "synthetic scoped instruction " + str(n)
        data = dict(id=task, dispatch_id=dispatch, run_id="run_sample", created_by_run_generation=1,
                    spec=spec, status="dispatched", completed_at=None, assignee_handle=handle)
        show = dict(
            dispatch=dict(id=dispatch, runId="run_sample", taskId=task, assigneeHandle=handle,
                          processIncarnation=incarnation, status="dispatched", completedAt=None,
                          hostScope=dict(kind="local", hostId="local"),
                          dispatchedAt=iso(START + ms).replace("T", " ").removesuffix("Z")),
            worker=dict(dispatchId=dispatch, worktreeId="synthetic", agentTerminalHandle=handle,
                        startOptions=dict(runtime=dict(source="admitted", model="model-a", effort="high")),
                        state="ready", stage="input_accepted"),
            terminalResource=dict(worktreeId="synthetic", ownerDispatchId=dispatch,
                                  endpointIncarnation=incarnation, terminalHandle=handle,
                                  ownershipState="owned", releaseState="not_requested"),
            observation=dict(exactWorker=True, addressable=True, status="live"), coordinatedFrom=None)
        self.workers[dispatch] = (data, show)
        ref = dict(stage=stage, session=uid, taskId=task, dispatchId=dispatch,
                   spec=sha256(spec.encode()), until=START + until)
        if blocker:
            return self.record("wait", ms, **ref, blocker=blocker, trigger="worker_done")
        return self.record("assigned", ms, **ref, next=self.config["stages"][stage]["next"])

    def exit(self, n, ms, status="completed"):
        data, show = self.workers["ctx_%d" % n]
        data.update(status=status, completed_at=iso(START + ms))
        show["dispatch"].update(status=status, completedAt=iso(START + ms))

    def events(self, action):
        with locked(self.root / "continuity") as log:
            return goal.history(log, action)

    def test_historical_exit_before_comment_and_next_day_resumption(self):
        self.check(0, "entrusted", originals=[self.worker(1)])
        t = 10_000
        self.exit(1, t)
        for delta, event, expected in ((20_500, "before-return", []),
                                       (900_000, "timeout", ["owner"]),
                                       (90_000_000, "native", ["origin"])):
            state = self.check(t + delta, event)
            self.assertEqual((state["gap_since"], state["issued"]), (START + t, expected))
        renewed = t + 91_000_000
        state = self.check(renewed, "native", originals=[self.worker(2, renewed, until=renewed + 1000)])
        self.assertIsNone(state["gap_since"])
        self.assertEqual(len(self.sent), 2)

    def test_different_exit_times_and_other_active_worker(self):
        one, two = self.worker(1), self.worker(2)
        self.check(0, "entrusted", originals=[one, two])
        self.exit(1, 20, "failed")
        self.assertIsNone(self.check(901000, "task-exit")["gap_since"])
        self.exit(2, 903000)
        state = self.check(1803000, "task-exit", originals=[one])
        self.assertEqual((state["gap_since"], state["issued"]), (START + 903000, ["owner"]))
        self.assertEqual(len(self.sent), 1)

    def test_effective_resumption_at_both_limits_and_new_gap(self):
        self.check(0, "entrusted")
        new = self.worker(1, 900000)
        self.assertIsNone(self.check(900000, "native", originals=[new])["gap_since"])
        self.exit(1, 900001)
        self.assertEqual(self.check(1800001)["issued"], ["owner"])
        second = self.worker(2, 2700001)
        self.assertEqual(self.check(2700001, originals=[second])["issued"], [])
        self.exit(2, 2820000)
        self.assertEqual(self.check(4620001)["issued"], ["owner", "origin"])
        self.assertEqual(len({a["key"] for a in self.events("issue")}), 3)

    def test_admission_switch_and_late_first_check(self):
        self.check(100, "entrusted")
        admitted = self.record("admitted", 500, order=sha("order"))
        self.assertEqual(self.check(901000, "admitted", originals=[admitted])["issued"], ["owner"])
        with self.assertRaisesRegex(Blocked, "goal-order-changed"):
            self.check(902000, "admitted", originals=[self.record("admitted", 600, order=sha("other"))])
        state = self.check(1900000, "before-return", originals=[admitted])
        self.assertEqual((state["gap_since"], state["order"], state["issued"]),
                         (START, sha("order"), ["origin"]))

    def test_delayed_duplicate_and_out_of_order(self):
        self.assertEqual(self.check(2000000)["issued"], ["owner", "origin"])
        old = self.worker(1, 20000)
        self.exit(1, 70000)
        self.assertEqual(self.check(2000001, originals=[old, old])["issued"], [])
        self.assertEqual(self.check(2100000, originals=[old])["gap_since"], START + 70000)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(len(self.events("facts")), 1)

    def test_loss_does_not_renew_on_reappearance(self):
        self.check(0, originals=[self.worker(1)])
        worker = self.workers["ctx_1"][1]
        worker["observation"]["addressable"] = False
        self.assertEqual(self.check(500)["gap_since"], START + 500)
        worker["observation"]["addressable"] = True
        self.assertEqual(self.check(900500)["issued"], ["owner"])
        self.assertEqual(self.events("observation")[-1]["state"], "lost")

    def test_first_loss_fences_old_progress_but_not_verified_new_work(self):
        work = self.worker(1)
        row = frame(work[1])
        endpoint = self.workers["ctx_1"][1]["observation"]

        def progress(at):
            return self.record("assigned", at, **{k: row[k] for k in (
                "stage", "next", "session", "taskId", "dispatchId", "spec", "until")})

        old, simultaneous, fresh = progress(100), progress(500), progress(900501)
        endpoint["addressable"] = False
        self.assertFalse(self.check(500, originals=[work])["can_return"])
        self.assertEqual(self.events("observation")[-1]["state"], "lost")
        endpoint["addressable"] = True
        state = self.check(900499, originals=[simultaneous, old, work, old])
        self.assertEqual((state["can_return"], state["gap_since"], state["issued"]),
                         (False, START + 500, []))
        self.assertEqual(self.check(900500, originals=[old])["issued"], ["owner"])
        self.assertEqual(self.check(900501, originals=[fresh])["active"], [fresh[0]])
        self.assertTrue(self.check(1800500, originals=[work, old])["can_return"])
        self.assertEqual(len(self.sent), 1)

    def test_first_read_failure_does_not_fence_old_progress(self):
        work = self.worker(1)
        with patch.object(goal.native, "tasks", side_effect=OSError):
            unknown = self.check(500, originals=[work])
        self.assertTrue(unknown["indeterminate"])
        self.assertIsNone(unknown["gap_since"])
        self.assertTrue(self.check(900500, originals=[work])["can_return"])
        self.assertFalse(self.sent)

    def test_delayed_explicit_loss_fences_other_old_attestations(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        row = frame(work[1])
        old = self.record("assigned", 100, **{k: row[k] for k in (
            "stage", "next", "session", "taskId", "dispatchId", "spec", "until")})
        loss = self.record("released", 500, ref=work[0], reason="lost")
        state = self.check(900500, originals=[loss, old, loss])
        self.assertEqual((state["can_return"], state["gap_since"], state["issued"]),
                         (False, START + 500, ["owner"]))
        self.assertEqual(self.check(1800500, originals=[old, work])["issued"], ["origin"])
        self.assertEqual(len(self.sent), 2)

    def test_native_earlier_exit_only_for_the_same_verified_dispatch(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        self.exit(1, 500)
        self.assertEqual(self.check(500)["gap_since"], START + 500)
        self.exit(1, 200)
        task, show = self.workers["ctx_1"]
        for row, key, wrong in ((task, "created_by_run_generation", True),
                                (task, "created_by_run_generation", 2),
                                (show["worker"]["startOptions"]["runtime"], "model", "other")):
            with self.subTest(key=key, wrong=wrong), patch.dict(row, {key: wrong}):
                self.assertEqual(self.check(600)["gap_since"], START + 500)
        self.assertEqual(self.check(601)["gap_since"], START + 200)
        self.exit(1, 700)
        self.assert_deadlines(200)

    def assert_deadlines(self, end):
        for level, delay in goal.native.LEVELS:
            self.assertEqual(self.check(end + delay - 1)["issued"], [])
            self.assertEqual(self.check(end + delay)["issued"], [level])
            self.assertEqual(self.check(end + delay)["issued"], [])
        self.assertEqual([a["issued_at"] for a in self.events("issue")],
                         [START + end + delay for _, delay in goal.native.LEVELS])
        self.assertEqual(len(self.sent), 2)

    def interrupted(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        with patch.object(goal.native, "tasks", side_effect=Blocked("native-read-unavailable")):
            state = self.check(100)
        self.assertFalse(state["can_return"])
        self.assertTrue(state["indeterminate"])
        self.assertEqual(state["wake"], "read-original")
        self.assertIsNone(state["gap_since"])
        self.assertEqual(self.events("observation")[-1]["state"], "unknown")
        return work

    def test_probe_error_then_later_exit_is_not_a_disconnect(self):
        work = self.interrupted()
        self.exit(1, 150)
        self.assertEqual(self.check(200, originals=[work])["gap_since"], START + 150)
        self.assert_deadlines(150)

    def test_probe_error_then_delayed_verified_loss(self):
        work = self.interrupted()
        loss = self.record("released", 150, ref=work[0], reason="lost")
        self.assertEqual(self.check(200, originals=[loss, work, loss])["gap_since"], START + 150)
        self.assert_deadlines(150)

    def test_unknown_until_reconciliation_does_not_permit_return_or_early_send(self):
        work = self.interrupted()
        with patch.object(goal.native, "tasks", side_effect=OSError):
            s = self.check(1_800_100, originals=[work])
        self.assertEqual((s["covered"], s["issued"], s["gap_since"]), (False, [], None))
        self.exit(1, 150)
        self.assertEqual(self.check(1_800_100)["issued"], ["owner"])
        self.assertEqual(self.check(1_800_150)["issued"], ["origin"])
        self.assertEqual(len(self.sent), 2)

    def test_read_recovery_and_other_executor(self):
        work = self.interrupted()
        self.assertTrue(self.check(200)["can_return"])
        other = self.worker(2, 250)
        self.check(250, originals=[other])
        self.exit(1, 275)
        self.assertTrue(self.check(300, originals=[work])["covered"])
        self.exit(2, 350)
        self.assert_deadlines(350)

    def test_task_terminal_time_without_dispatch_clock(self):
        self.check(0, originals=[self.worker(1)])
        t = 10_001
        self.workers["ctx_1"][0].update(status="completed", completed_at=iso(START + t))
        state = self.check(t + 21_636, "task-exit")
        self.assertEqual(state["gap_since"], START + t)
        self.assertEqual(self.events("observation")[-1]["clock"], iso(START + t))
        self.assert_deadlines(t)

    def test_task_history_first_seen_after_both_deadlines_and_late_dispatch(self):
        work = self.worker(1)
        self.workers["ctx_1"][0].update(status="failed", completed_at=iso(START + 250))
        state = self.check(1_800_250, "task-exit", originals=[work])
        self.assertEqual((state["gap_since"], state["issued"]), (START + 250, ["owner", "origin"]))
        self.exit(1, 200)
        state = self.check(1_850_000)
        self.assertEqual((state["gap_since"], state["issued"]), (START + 200, []))
        self.assertEqual(len(self.sent), 2)

    def test_no_dispatch_or_mail_read_reuses_only_bound_task_handle(self):
        self.check(0, originals=[self.worker(1)])
        self.workers["ctx_1"][0].update(status="completed", completed_at=iso(START + 1))
        original = self.native

        def adapter(ctx, verb, *args, **kwargs):
            if verb in ("worker-show", "inbox"):
                raise Blocked("native-read-unavailable")
            return original(ctx, verb, *args, **kwargs)
        with patch.object(self, "native", side_effect=adapter):
            self.assertEqual(self.check(300)["gap_since"], START + 1)
            self.assert_deadlines(1)

    def test_revocation_after_probe_error_is_an_original_not_a_read_clock(self):
        self.interrupted()
        self.workers["ctx_1"][1]["dispatch"]["capabilityRevokedAt"] = iso(START + 150)
        self.assertEqual(self.check(200)["gap_since"], START + 150)
        self.assert_deadlines(150)

    def test_task_only_partial_dispatch_clock_rounds_up_and_never_renews(self):
        work = self.worker(1)
        task, show = self.workers["ctx_1"]
        del show["dispatch"]["completedAt"]
        task.update(status="completed", completed_at=iso(START + 1).replace("Z", "000001Z"))
        self.assertEqual(self.check(10, originals=[work])["gap_since"], START + 2)
        task.update(status="dispatched", completed_at=None)
        self.assert_deadlines(2)

    def test_legacy_failed_read_is_not_a_positive_loss_observation(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        previous = self.events("observation")
        previous.append(dict(ref=work[0], at=START + 100, state="lost", reason="goal-task-list-unavailable"))
        previous.append(dict(ref=work[0], at=START + 150, state="exited"))
        state = goal.facts.replay(self.config, {work[0]: frame(work[1])}, previous, START + 200)
        self.assertEqual(state["gap_since"], START + 150)

    def test_native_wait_interrupted_by_exit_before_return(self):
        def listen(delay):
            self.assertGreater(delay, 10)
            self.now += 10
            self.exit(1, 9)
            return dict(messages=[dict(type="worker_done")])
        self.listen = listen
        state = self.check(0, "entrusted", originals=[self.worker(1)], wait_ms=30000)
        self.assertEqual((state["wake"], state["gap_since"]), ("unread", START + 9))
        calls = [a for verb, a, _ in self.calls if verb == "check"]
        self.assertEqual(len(calls), 1)
        self.assertIn("--peek", calls[0])
        self.assertIn("--wait", calls[0])
        self.assertNotIn("status", calls[0][calls[0].index("--types") + 1].split(","))
        self.assertEqual(self.check(900009, "task-exit")["issued"], ["owner"])

    def test_listener_and_exit_inbox_do_not_accept_mixed_read_results(self):
        def denied(ctx, name, args, **kwargs):
            if args[1] == verb:
                result = dict(messages=[dict(type="worker_done")], mutation=dict(error="denied"))
                return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))
            return self.invoke(ctx, name, args, **kwargs)

        work = self.worker(1)
        with patch.object(orca, "invoke", side_effect=denied):
            verb = "check"
            state = self.check(0, originals=[work], wait_ms=1000)
            self.assertEqual(state["wake"], "listener-unavailable")
            self.assertEqual(state["active"], [work[0]])
            verb = "inbox"
            state = self.check(2)
            self.assertTrue(state["indeterminate"])
            self.assertFalse(state["can_return"])
            self.exit(1, 3)
            self.assertEqual(self.check(5)["gap_since"], START + 3)
        self.assertFalse(self.sent)

    def test_runtime_deadlines_only_no_unbounded_poll(self):
        def listen(delay):
            self.now += delay
            return dict(messages=[])
        self.listen = listen
        state = self.check(5000, "before-return", wait_ms=1800000)
        self.assertEqual((state["issued"], state["next_at"]), (["owner", "origin"], None))
        self.assertEqual([a[a.index("--timeout-ms") + 1] for verb, a, _ in self.calls if verb == "check"],
                         ["895000", "900000"])

    def test_wait_must_be_bound_and_expire(self):
        block = self.record("blocked", stage="check", reason="dependency", resolver=actor(11),
                            condition="obtain-source")
        wait = self.worker(1, until=1500, blocker=block[0])
        self.assertTrue(self.check(0, originals=[wait, block])["covered"])
        self.assertEqual(self.check(1500)["gap_since"], START + 1500)
        self.assertEqual(self.check(901500)["issued"], ["owner"])

    def test_late_native_wait_and_release_retime_only_the_new_segment(self):
        self.assertEqual(self.check(900000)["issued"], ["owner"])
        block = self.record("blocked", 100, stage="check", reason="dependency", resolver=actor(11),
                            condition="obtain-source")
        wait = self.worker(1, 110, blocker=block[0])
        self.exit(1, 300)
        release = self.record("released", 300, ref=block[0], by=actor(11), reason="resolved")
        state = self.check(900001, originals=[release, wait, block])
        self.assertEqual((state["gaps"], state["next_at"]), ([(START, START + 110)], START + 900300))
        self.assertFalse(self.check(900299)["issued"])
        self.assertEqual(self.check(900300)["issued"], ["owner"])
        self.assertFalse(self.check(900300, originals=[wait, release, block])["issued"])
        self.assertEqual(len(self.sent), 2)

    def test_explicit_user_decision_only_until_resolved(self):
        block = self.record("blocked", stage="check", reason="user-decision", resolver=actor(3),
                            condition="scope-choice")
        pending = self.record("decision", blocker=block[0], stage="check", basis="scope",
                              choices=["narrow", "cancel"], until=START + 100000)
        self.assertTrue(self.check(0, originals=[block, pending])["covered"])
        answered = self.record("released", 100, ref=pending[0], reason="answered")
        self.assertEqual(self.check(101, originals=[answered])["gap_since"], START + 100)

    def test_closed_release_of_decision_or_block_only_recomputes_history(self):
        for reason, close in (("answered", "cancelled"), ("resolved", "entity-accepted")):
            for elapsed, count in ((0, 0), (900000, 0), (900001, 1), (1800000, 1), (1800001, 2)):
                for split in (False, True):
                    with self.subTest(reason=reason, elapsed=elapsed, split=split):
                        g = Continuity()
                        g.setUp()
                        self.addCleanup(g.doCleanups)
                        block = g.record("blocked", stage="check", reason="user-decision",
                                         resolver=actor(3), condition="scope-choice")
                        decision = g.record("decision", blocker=block[0], stage="check", basis="scope",
                                            choices=["narrow", "cancel"], until=START + 2400000)
                        self.assertTrue(g.check(0, originals=[block, decision])["can_return"])
                        ref, by = (decision[0], actor(2)) if reason == "answered" else (block[0], actor(3))
                        end = 100 + elapsed
                        terminal = g.record(close, end, target=g.config["target"])
                        release = g.record("released", 100, reason=reason, ref=ref, by=by)
                        if split:
                            self.assertFalse(g.check(end, originals=[terminal])["missed"])
                        g.check(end + 1, originals=[release] if split else [terminal, release])
                        state = g.check(end + 2, originals=[release, terminal])
                        self.assertEqual((state["original"], state["at"]), (terminal[0], START + end))
                        self.assertEqual([(m["level"], m["gap_since"]) for m in state["missed"]],
                                         [(level, START + 100) for level in ("owner", "origin")[:count]])
                        self.assertFalse(state["issued"] or g.sent)

    def test_closed_release_still_requires_original_actor_subject_and_effective_time(self):
        block = self.record("blocked", 1, stage="check", reason="dependency", resolver=actor(5), condition="verify")
        terminal = self.record("cancelled", 10, target=self.config["target"])
        self.check(10, originals=[block, terminal])
        for changes in (dict(by=actor(2)), dict(ref=sha("unregistered")), dict(reason="lost"),
                        dict(at=START), dict(at=START + 11)):
            record = dict(by=actor(5), ref=block[0], reason="resolved", at=START + 3)
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.check(20, originals=[self.record("released", **{**record, **changes})])
        self.assertEqual(len(self.events("facts")), 1)
        self.assertEqual(self.check(21, originals=[self.worker(1)])["original"], terminal[0])
        self.assertFalse(self.sent)

    def test_past_decision_and_late_release_cannot_spend_the_new_segment(self):
        first = self.check(900000)
        block = self.record("blocked", 100, stage="check", reason="user-decision", resolver=actor(3),
                            condition="scope-choice")
        question = self.record("decision", 101, blocker=block[0], stage="check", basis="scope",
                               choices=["narrow", "cancel"], until=START + 400)
        answered = self.record("released", 300, ref=question[0], reason="answered")
        self.assertEqual(self.check(900001, originals=[question, block])["next_at"], START + 900400)
        new = self.check(900002, originals=[answered])
        self.assertEqual(new["next_at"], START + 900300)
        self.assertEqual(new["notices"], first["notices"])
        self.assertEqual(self.check(900300)["issued"], ["owner"])
        self.assertFalse(self.check(900400, originals=[question, answered])["issued"])
        self.assertEqual(self.check(1800300)["issued"], ["origin"])
        self.assertEqual(len(self.sent), 3)

    def test_reopened_same_ms_precision_refinement_uses_the_observation_before_issue(self):
        work = self.worker(1)
        task, show = self.workers["ctx_1"]
        task.update(status="completed", completed_at=iso(START + 500))
        self.assertEqual(self.check(900500, originals=[work])["issued"], ["owner"])
        show["dispatch"].update(status="completed", completedAt=iso(START + 500)[:-1] + "001Z")
        corrected = self.check(900500)
        self.assertEqual((corrected["gap_since"], corrected["next_at"], corrected["issued"]),
                         (START + 501, START + 1800501, []))
        self.assertFalse(self.check(900501)["issued"])
        self.assertEqual(self.check(1800501)["issued"], ["origin"])
        self.assertEqual(len(self.sent), 2)

    def test_closed_before_both_due(self):
        self.check(0)
        close = self.record("entity-accepted", 900000, target=self.config["target"])
        self.assertEqual(self.check(1900000, originals=[close])["closed"], "entity-accepted")
        self.assertEqual(self.check(2000000)["original"], close[0])
        self.assertFalse(self.sent)

    def test_cancel_at_escalation(self):
        self.check(900000)
        cancel = self.record("cancelled", 1800000, target=self.config["target"])
        self.assertEqual(self.check(1800000, originals=[cancel])["closed"], "cancelled")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.check(2000000)["issued"], [])

    def test_missing_scope_and_monitor_do_not_count(self):
        valid = self.worker(1)
        for wrong in ("wrong stage", "self", "wrong authority", "wrong goal", "future", "wrong role"):
            with self.subTest(wrong=wrong):
                fields = {"wrong stage": dict(next="unrelated"), "self": dict(session=actor(1)),
                          "wrong authority": dict(by=actor(8)), "wrong goal": dict(goal=sha("other")),
                          "future": dict(at=START + 1), "wrong role": dict(kind="ci-green")}[wrong]
                raw = wire(dict(frame(valid[1]), **fields))
                with self.assertRaises(Blocked):
                    self.check(0, originals=[(sha256(raw), raw)])
        self.assertEqual(self.events("facts"), [])
        self.workers["ctx_1"][0].update(spec="only monitor the goal")
        state = self.check(0, originals=[valid])
        self.assertFalse(state["covered"])
        self.assertEqual(self.events("observation")[-1]["reason"], "wrong-goal-task")

    def test_rebound_coordinator_does_not_change_ownership_or_reset(self):
        self.check(1)
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(9)), self.assertRaises(Blocked):
            self.check(900000)
        self.assertFalse(self.sent)
        self.assertEqual(self.check(901000)["issued"], ["owner"])

    def test_read_worker_done_and_foreground_status_are_separate(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        self.exit(1, 100)
        sender = self.workers["ctx_1"][0]["assignee_handle"]
        self.received.append(dict(type="worker_done", id="msg_old", run_id="run_sample", read=1,
                                  to_handle="run:run_sample", from_handle=sender,
                                  payload=dict(taskId="task_1", dispatchId="ctx_1", outcome="failed")))
        state = self.check(900100, "resume")
        self.assertEqual(state["issued"], ["owner"])
        self.assertTrue(self.events("observation")[-1]["mail"])
        self.assertTrue(all("--terminal" in a and "run:run_sample" in a
                            for verb, a, _ in self.calls if verb == "inbox"))

    def test_worker_done_same_id_cannot_certify_a_dispatch_or_hide_an_independent_end(self):
        first, second = self.worker(1), self.worker(2)
        self.check(0, originals=[first, second])
        row = dict(type="worker_done", id="msg_same", run_id="run_sample", to_handle="run:run_sample",
                   from_handle=self.workers["ctx_1"][0]["assignee_handle"],
                   payload=dict(taskId="task_1", dispatchId="ctx_1", outcome="failed"))
        self.received[:] = [dict(row, to_handle="run:run_other"), row]
        self.assertEqual(self.check(50)["active"], [second[0]])
        self.exit(1, 100)
        self.received.reverse()
        self.assertEqual(self.check(100)["active"], [second[0]])
        exited, = [e for e in self.events("observation") if e["state"] == "exited"]
        self.assertIsNone(exited["mail"])
        self.assertEqual(exited["at"], START+100)
        self.exit(2, 110)
        self.assertEqual(self.check(111)["gap_since"], START+110)
        self.assertFalse(self.sent)

    def test_live_appearance_cannot_extend_a_stale_lease(self):
        work = self.worker(1, until=25)
        self.check(0, originals=[work])
        self.assertEqual(self.check(25, originals=[work])["gap_since"], START + 25)
        self.assertEqual(self.check(900025)["issued"], ["owner"])

    def test_invalid_route_releases_wait_no_busy_loop(self):
        def broken(delay):
            raise Blocked("goal-listener-unavailable")  # A verified loss, not an inconclusive read.
        self.listen = broken
        block = self.record("blocked", stage="check", reason="dependency", resolver=actor(11),
                            condition="obtain-source")
        wait = self.worker(1, blocker=block[0])
        result = self.check(0, wait_ms=5000, originals=[wait, block])
        self.assertEqual((result["wake"], result["gap_since"]), ("listener-unavailable", START))
        self.assertEqual(self.check(900000)["issued"], ["owner"])
        self.assertFalse(any("status" in args for _, args, _ in self.calls))

    def test_spoofed_decision_or_wait_cannot_mask_a_gap(self):
        block = self.record("blocked", stage="check", reason="dependency", resolver=actor(11), condition="inspect")
        false_wait = self.worker(2, blocker=block[0])
        false_question = self.record("decision", stage="check", basis="scope", choices=["allow", "cancel"],
                                     blocker=block[0], until=START + 2000000)
        for fact in (false_wait, false_question):
            with self.assertRaises(Blocked):
                self.check(0, originals=[fact, block])
        self.assertFalse(self.events("facts"))
        self.assertEqual(self.check(901000)["issued"], ["owner"])

    def test_block_preserves_independent_work_and_explicit_return_route(self):
        path = self.root / "mandate.json"
        self.config["stages"]["audit"] = dict(needs=[], next="inspect-records")
        path.write_bytes(wire(self.config))
        self.anchor = sha256(path.read_bytes())
        block = self.record("blocked", stage="check", reason="write-unknown",
                            resolver=actor(8), condition="read-original")
        state = self.check(0, "blocked", originals=[block])
        self.assertEqual(state["issued"], ["blocked"])
        self.assertEqual(state["plan"]["available"], ["audit/inspect-records"])
        self.assertEqual(state["plan"]["return_to"], actor(2))
        self.assertEqual(state["plan"]["blocked"][block[0]]["resolver"], actor(8))
        self.assertIn("audit/inspect-records", self.sent[0][self.sent[0].index("--body") + 1])
        self.assertFalse(self.check(1, originals=[block])["issued"])
        work = self.worker(1, 2, stage="audit")
        self.assertIsNone(self.check(901000, originals=[work])["gap_since"])
        self.assertEqual(len(self.sent), 1)

    def test_unknowns_only_offer_original_reads(self):
        for reason in ("scope-unknown", "identity-unknown", "write-unknown", "admission-unknown"):
            invalid = self.record("blocked", stage="check", resolver=actor(8), reason=reason, condition="repeat")
            with self.assertRaisesRegex(Blocked, "unknown-is-read-only"):
                self.check(0, originals=[invalid])
        unresolved = self.record("blocked", stage="check", resolver=actor(8),
                                 reason="admission-unknown", condition="read-original")
        state = self.check(0, originals=[unresolved])
        self.assertEqual(state["plan"]["available"], [])
        self.assertEqual(state["plan"]["blocked"][unresolved[0]]["condition"], "read-original")
        self.assertEqual(self.check(900000)["issued"], ["owner"])
        self.assertEqual({verb for verb, _, _ in self.calls}, {"run-current", "send"})

    def test_late_release_arriving_before_original(self):
        work = self.worker(1, 20)
        release = self.record("released", 200, ref=work[0], reason="failed")
        self.check(200, originals=[release])
        self.assertEqual(self.check(210, originals=[work])["gap_since"], START + 200)
        self.assertEqual(self.check(900200, originals=[work, release])["issued"], ["owner"])

    def test_lost_reply_never_reissues_or_marks_delivered(self):
        mixed = False

        def lost(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.sent.append(args)
                return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, requestId="req_original")))
            if args[1] == "request-show":
                self.assertIn("req_original", args)
                return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True,
                                       result=dict(requestId="req_original", status="absent"))))
            if args[1] == "inbox" and mixed:
                data = dict(messages=self.received, mutation=dict(error="denied"))
                return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=data)))
            return self.invoke(ctx, name, args, **kwargs)
        with patch.object(orca, "invoke", side_effect=lost):
            first = self.check(900000)
            self.assertEqual(len(first["unresolved"]), 1)
            self.assertEqual(self.check(901000)["unresolved"], first["unresolved"])
            self.assertEqual(self.events("request-status")[0]["status"], "absent")
            self.assertFalse(self.events("receipt"))
            sent = self.sent[0]
            message = dict(id="msg_found", type="question", from_handle=actor(1), to_handle=actor(2),
                           subject=sent[sent.index("--subject")+1], body=sent[sent.index("--body")+1],
                           run_id="run_sample", read=1, created_at=iso(START + 900000))
            self.received.append(dict(message, to_handle=actor(5)))
            self.assertEqual(self.check(902000)["unresolved"], first["unresolved"])
            self.received.append(message)
            self.assertEqual(self.check(902001)["unresolved"], first["unresolved"])
            self.assertFalse(self.events("receipt"))
            self.received[:] = [message]  # Only a new, unambiguous read can settle this attempt.
            mixed = True
            self.assertEqual(self.check(902002)["unresolved"], first["unresolved"])
            self.assertFalse(self.events("receipt"))
            mixed = False
            self.assertFalse(self.check(903000)["unresolved"])
            self.assertEqual(self.events("receipt")[0]["via"], "inbox")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.check(1800000)["issued"], ["origin"])

    def test_inbox_binds_the_original_request_even_after_a_completed_lookup(self):
        for extra in ({}, dict(request_id="req_first"), dict(requestId="req_first", request_id="req_first")):
            with self.subTest(extra=extra):
                f = Continuity()
                f.setUp()
                self.addCleanup(f.doCleanups)

                def lost(ctx, name, args, **kw):
                    if args[1] == "send":
                        f.sent.append(args)
                        result = dict(messageId="msg_found") if extra else {}
                        return SimpleNamespace(returncode=1, stdout=wire(dict(
                            ok=False, requestId="req_first", result=result)))
                    if args[1] == "request-show":
                        self.assertEqual(args[5], "req_first")
                        result = dict(requestId=args[5], state="completed")
                        if extra:
                            result["messageId"] = "msg_other" if f.now == START + 900001 else "msg_found"
                        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))
                    if args[1] == "inbox":
                        return SimpleNamespace(returncode=0, stdout=wire(dict(
                            ok=True, requestId="query_trace", result=dict(messages=f.received))))
                    return f.invoke(ctx, name, args, **kw)

                with patch.object(orca, "invoke", side_effect=lost):
                    key, = f.check(900000)["unresolved"]
                    call, = f.sent
                    row = dict(id="msg_found", type="question", from_handle=actor(1), to_handle=actor(2),
                               subject=call[call.index("--subject")+1], body=call[call.index("--body")+1],
                               run_id="run_sample", created_at=iso(START + 900000),
                               payload=dict(messageId="unrelated", requestId="quoted"))
                    invalid = (dict(request_id="req_else"), dict(requestId="req_else"),
                               dict(requestId="req_first", request_id="req_else"), dict(request_id=None),
                               dict(messageId="msg_other"), dict(message_id=False), dict(status="rejected"),
                               {"from": actor(5)}, dict(toHandle=actor(6)), dict(runId="run_else"))
                    for change in ((dict(id="msg_other"),) if extra else invalid):
                        with self.subTest(change=change):
                            f.received[:] = [dict(row, **change)]
                            state = f.check(900001)
                            self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
                            self.assertFalse(f.events("receipt"))
                    f.received[:] = [row, dict(row, requestId="req_other")]
                    self.assertEqual(f.check(900001)["unresolved"], [key])
                    self.assertEqual(bool(f.events("request-status")), not extra)
                    for change in (dict(to_handle=actor(5)), dict(from_handle=actor(5)), dict(run_id="run_else"),
                                   dict(type="handoff"), dict(subject="other"), dict(body="other"),
                                   dict(id="msg_alias", message_id=row["id"], to_handle=actor(5))):
                        for reverse in (False, True):
                            with self.subTest(change=change, reverse=reverse):
                                pair = [dict(row, **change), row]
                                f.received[:] = pair[::-1] if reverse else pair
                                self.assertEqual(f.check(900001)["unresolved"], [key])
                                self.assertFalse(f.events("receipt"))
                    f.received[:] = [dict(row, **extra)]
                    self.assertFalse(f.check(900002)["unresolved"])
                    self.assertEqual(f.events("request-status")[-1]["status"], "completed")
                    self.assertEqual(f.events("receipt")[0]["via"], "inbox")
                    self.assertFalse(f.check(900003)["issued"])
                    self.assertEqual(len(f.sent), 1)

    def test_pre_send_crash_and_contention_are_fenced(self):
        def interrupt(ctx, attempt):
            with self.assertRaisesRegex(Blocked, "goal-busy"):
                self.check(900000)
            raise SystemExit(4)
        with patch.object(goal.native, "notify", side_effect=interrupt), self.assertRaises(SystemExit):
            self.check(900000)
        state = self.check(900001)
        self.assertEqual(len(state["unresolved"]), 1)
        self.assertEqual(len(self.events("issue")), 1)
        self.assertFalse(self.sent)
        self.assertEqual(self.check(1800000)["issued"], ["origin"])

    def test_active_original_cannot_be_replaced_or_deleted(self):
        self.check(0)
        path = self.root / "original"
        path.write_bytes(b"unrelated goal")
        with self.assertRaisesRegex(Blocked, "wrong-goal-mandate"):
            self.check(900000)
        path.write_bytes(b"exercise the synthetic target")
        (self.root / "continuity").rename(self.root / "retained")
        with self.assertRaisesRegex(Blocked, "missing-goal-history"):
            self.check(900001)
        self.assertFalse(self.sent)

    def test_incomplete_journal_cannot_clear_an_attempt(self):
        self.check(900000)
        with (self.root / "continuity" / "events").open("ab") as stream:
            stream.write(b"{")
        with self.assertRaises((Blocked, ValueError)):
            self.check(901000)
        self.assertEqual(len(self.sent), 1)

    def test_cancellation_between_late_reminders_invalidates_second(self):
        initial = goal.Goal.tick
        def cancel(ctx, event, originals, checked, unavailable):
            if self.sent:
                originals = [self.record("cancelled", 1799999, target=self.config["target"])]
            return initial(ctx, event, originals, checked, unavailable)
        with patch.object(goal.Goal, "tick", cancel):
            state = self.check(1900000)
        self.assertEqual((state["closed"], state["issued"]), ("cancelled", ["owner"]))
        self.assertEqual(len(self.sent), 1)

    def test_new_interpreter_cannot_replay_after_process_loss(self):
        # No real Orca binary, HOME, sender or network. Crash after the double
        # has persisted the single observed call, before returning a receipt.
        child = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from delivery import goal, orca
from delivery.flow import wire
root = Path(sys.argv[2])
def adapter(ctx, name, args, **kwargs):
    if args[1] == "send":
        with (root / "effects").open("ab") as stream:
            stream.write((args[args.index("--to")+1] + "\\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        os._exit(47)
    if args[1] == "run-current":
        result = dict(run=dict(id="run_sample", consumer_generation=1))
    else:
        assert args[1] == "inbox"
        result = dict(messages=[])
    return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))
orca.invoke = adapter
goal.now_ms = lambda: int(sys.argv[4])
state = goal.Goal(root, sys.argv[3]).check("resume")
assert len(state["unresolved"]) == 1
"""
        self.check(0)
        for elapsed, code in ((900000, 47), (900000, 0), (1799999, 0)):
            proc = subprocess.run([sys.executable, "-IBS", "-c", child, str(DEPLOY), str(self.root),
                                   self.anchor, str(START + elapsed)],
                                  env=dict(HOME=str(self.root), ORCA_AGENT_SESSION_ID=actor(1)),
                                  capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
            self.assertEqual(proc.returncode, code, proc.stderr)
        self.assertEqual((self.root / "effects").read_text().splitlines(), [actor(2)])
        self.assertEqual(self.check(1800000)["issued"], ["origin"])
        self.assertEqual(len(self.events("issue")), 2)

    def test_foreground_cli_uses_pinned_local_program_and_never_starts_a_run(self):
        # A tiny throwaway program exercises the actual argv, sanitized env and
        # command parser. It only models the synthetic call boundary.
        binary = self.root / "orca"
        script = b"""#!/bin/sh
set -eu
test "$1" = orchestration
test "$3" = --environment
test "$4" = local
case "$2" in
  run-current)
    printf '%s\\n' '{"ok":true,"result":{"run":{"id":"run_sample","consumer_generation":1}}}' ;;
  send)
    printf '%s\\n' "$*" >> argv
    printf '%s\\n' '{"ok":true,"result":{"messageId":"msg_demo"}}' ;;
  *) exit 9 ;;
esac
"""
        self.config["binaries"]["orca"] = store(binary, script)
        binary.chmod(0o700)
        path = self.root / "mandate.json"
        path.write_bytes(wire(self.config))
        self.anchor = sha256(path.read_bytes())
        env = dict(ORCA_CLI_COMMAND=str(binary), ORCA_AGENT_SESSION_ID=actor(1),
                   HOME=str(self.root), PATH="/usr/bin:/bin")
        command = [sys.executable, "-IBS", str(CLI), "goal", "--root", str(self.root),
                   "--anchor", self.anchor, "--event", "before-return"]
        for expected in (["owner", "origin"], []):
            result = subprocess.run(command, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            actual = frame(result.stdout)
            self.assertEqual(actual["reason"], "goal-uncovered")
            self.assertFalse(actual["can_return"])
            self.assertEqual(actual["issued"], expected)
            self.assertFalse(actual["deployment_authorized"])
            self.assertNotIn(b"orca_session_id", result.stdout)
        rows = (self.root / "argv").read_text().splitlines()
        self.assertEqual(len(rows), 2)
        for n, row in enumerate(rows, 2):
            self.assertIn("--to " + actor(n) + " --type question --delivery immediate", row)
            self.assertNotIn("--retry-request", row)
            self.assertNotIn("--item", row)
        binary.write_bytes(script + b"\n")
        failure = subprocess.run(command, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
        self.assertEqual(frame(failure.stdout)["reason"], "native-program-drift")
        self.assertEqual((self.root / "argv").read_text().splitlines(), rows)

    def test_controller_attachment_and_exit_hook_are_independent_of_permit(self):
        # The three order channels are not run. Simulate the already admitted
        # provider and use the controller's real event/return boundaries.
        observer = goal.Goal(self.root, self.anchor)
        ctx = SimpleNamespace(root=self.root.parent / "mock-order", repo=self.root.parent / "mock-app",
                              config=self.config, anchor=sha("order"), policy=dict(expires_at=9999999999),
                              active=lambda now: None)
        with self.assertRaisesRegex(Blocked, "wrong-goal-order"):
            observer.attach(ctx)
        self.check(0, "admitted", originals=[self.record("admitted", order=ctx.anchor)])
        observer.attach(ctx)
        self.now = START + 899500
        job = SimpleNamespace(issued={"dispatch": 1}, terminal=None, write=lambda *args: None,
                              obtain=unittest.mock.Mock(side_effect=[None, dict(worker="sample")]),
                              wait=unittest.mock.Mock())
        with patch.object(controller, "executing", return_value=nullcontext(job)):
            controller.settle(ctx, "synthetic")
        self.assertEqual([r["event"] for r in self.events("check")][-2:], ["native", "task-exit"])
        job.wait.assert_called_once_with(1)
        self.assertEqual(observer.last["order"], ctx.anchor)

    def test_unrelated_activity_and_normal_replies_cannot_end_goal(self):
        self.worker(1)
        self.received.extend([dict(type=k, read=1) for k in ("status", "handoff", "question")])
        self.check(0, "entrusted")
        self.assertEqual(self.check(900000, "native")["issued"], ["owner"])
        for kind in ("comment", "ci", "worker_done", "reply", "read"):
            with self.assertRaisesRegex(Blocked, "not-goal-evidence"):
                self.check(901000, originals=[self.record(kind)])
        with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.check(901000, originals=[self.record("entity-accepted", by=actor(2),
                                                       target=self.config["target"])])
        with self.assertRaisesRegex(Blocked, "wrong-goal-result"):
            self.check(901000, originals=[self.record("cancelled", target=sha("other"))])
        self.assertEqual(self.check(1800000)["issued"], ["origin"])

    def test_unrelated_incompatible_mail_cannot_displace_active_business(self):
        self.received.append(dict(type="worker_done", id="msg_other", run_id="run_sample", read=1,
                                  to_handle="run:run_sample", from_handle="legacy",
                                  payload=dict(taskId="task_other", dispatchId="ctx_other")))
        state = self.check(901000, originals=[self.worker(1)])
        self.assertTrue(state["covered"])
        self.assertFalse(self.sent)

    def test_unresolved_fact_holds_even_if_a_stage_was_marked_done(self):
        unknown = self.record("blocked", stage="check", resolver=actor(8),
                              reason="write-unknown", condition="read-original")
        done = self.record("stage-done", 1, stage="check")
        state = self.check(5, originals=[unknown, done])
        self.assertEqual(state["plan"]["available"], [])
        self.assertIn(unknown[0], state["plan"]["blocked"])
        with self.assertRaisesRegex(Blocked, "unresolved-goal-blocker"):
            self.check(10, originals=[self.record("released", 5, ref=unknown[0], reason="resolved")])
        released = self.record("released", 6, ref=unknown[0], by=actor(8), reason="resolved")
        restored = self.check(11, originals=[released])
        self.assertEqual(restored["plan"]["available"], ["verify/verify"])

    def test_a_terminated_worker_with_stale_active_display_does_not_cover(self):
        work = self.worker(1)
        self.check(0, originals=[work])
        self.workers["ctx_1"][1]["dispatch"]["terminationReason"] = "failed"
        self.assertEqual(self.check(500)["gap_since"], START + 500)

    def test_premature_empty_wait_is_not_a_valid_wake_path(self):
        self.listen = lambda delay: dict(messages=[])
        block = self.record("blocked", stage="check", reason="dependency", resolver=actor(11), condition="inspect")
        wait = self.worker(1, blocker=block[0])
        state = self.check(0, originals=[block, wait], wait_ms=10000)
        self.assertEqual(state["wake"], "listener-unavailable")
        self.assertFalse(state["covered"])

    def test_no_self_message_or_fictitious_notification_receipt(self):
        path = self.root / "mandate.json"
        self.config["owner"] = actor(1)
        path.write_bytes(wire(self.config))
        self.anchor = sha256(path.read_bytes())
        state = self.check(900000)
        self.assertFalse(self.sent)
        self.assertFalse(self.events("receipt"))
        self.assertEqual(state["foreground"], ["owner"])
        self.assertFalse(self.check(900001)["foreground"])
        self.assertEqual(self.check(1800000)["issued"], ["origin"])

    def test_stage_success_still_needs_target_receipt(self):
        records = [self.record("stage-done", 1, stage="check"), self.record("stage-done", 2, stage="verify")]
        state = self.check(100, originals=records)
        self.assertFalse(state["covered"])
        self.assertEqual(state["plan"]["recovery"], "verify-entity-original")
        self.assertEqual(state["plan"]["return_to"], actor(2))
        self.assertEqual(self.check(900000)["issued"], ["owner"])

    def test_distinct_mail_and_task_clocks_do_not_retime_dispatch_exit(self):
        assignment = self.worker(1)
        self.check(0, originals=[assignment])
        self.exit(1, 9000)
        self.workers["ctx_1"][0]["completed_at"] = iso(START + 11400)
        self.assertEqual(self.check(909000)["issued"], ["owner"])
        self.assertEqual(self.events("issue")[0]["gap_since"], START + 9000)

    def test_changed_live_projection_cannot_resurrect_a_finished_dispatch(self):
        original = self.worker(1)
        self.exit(1, 500)
        self.check(1000, originals=[original])
        renewal = self.worker(1, 1100, until=1100000)
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            self.check(1100, originals=[renewal])
        self.assertEqual(self.check(900500)["issued"], ["owner"])

    def test_lost_contact_can_still_recover_an_earlier_exit(self):
        self.check(0, originals=[self.worker(1)])
        self.workers["ctx_1"][1]["observation"]["status"] = "unknown"
        self.assertEqual(self.check(8000)["gap_since"], START + 8000)
        self.exit(1, 2000)
        state = self.check(902000)
        self.assertEqual((state["gap_since"], state["issued"]), (START + 2000, ["owner"]))

    def test_return_gate_is_separate_from_successful_observation(self):
        self.assertFalse(self.check(0, "before-return")["can_return"])
        self.assertTrue(self.check(10, "before-return", originals=[self.worker(1)])["can_return"])
        self.exit(1, 900)
        self.assertFalse(self.check(950, "task-exit")["can_return"])
        cancel = self.record("cancelled", 980, target=self.config["target"])
        self.assertTrue(self.check(1000, originals=[cancel])["can_return"])

    def test_goal_can_start_before_verifier_or_order_exists(self):
        del self.config["verifier"]
        path = self.root / "mandate.json"
        path.write_bytes(wire(self.config))
        self.anchor = sha256(path.read_bytes())
        self.assertEqual(self.check(0, "entrusted")["gap_since"], START)
        close = self.record("entity-accepted", 100, target=self.config["target"])
        with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.check(200, originals=[close])
        bound = self.record("verifier-bound", 50, by=actor(3), session=actor(4))
        self.assertEqual(self.check(201, originals=[close, bound])["closed"], "entity-accepted")
        self.assertFalse(self.sent)

    def test_controller_return_even_after_failure_but_never_from_status(self):
        observer = goal.Goal(self.root, self.anchor)
        sibling = tempfile.TemporaryDirectory()
        self.addCleanup(sibling.cleanup)
        ctx = SimpleNamespace(root=Path(sibling.name).resolve(), repo=self.root.parent / "mock-app",
                              config=self.config, anchor=sha("order"))
        self.check(0, "admitted", originals=[self.record("admitted", order=ctx.anchor)])
        args = SimpleNamespace(status=False, grant=sha("placeholder"), record=None, seal=None, head=None,
                               authority_fd=None, adapter_fd=None, max_steps=1, timeout=1)
        with patch.object(controller, "PrivateOrder", return_value=ctx), \
                patch.object(controller, "bootstrap", side_effect=Blocked("synthetic-stop")):
            with self.assertRaisesRegex(Blocked, "synthetic-stop"):
                controller.control(args, goal=observer)
            self.assertEqual(self.events("check")[-1]["event"], "before-return")
            self.assertFalse(observer.last["can_return"])
            checks = self.events("check")
            args.status = True
            with self.assertRaisesRegex(Blocked, "synthetic-stop"):
                controller.control(args, goal=observer)
            self.assertEqual(checks, self.events("check"))

    def test_missing_original_and_detached_anchor_are_not_accepted(self):
        close = self.record("entity-accepted", target=self.config["target"])
        with self.assertRaisesRegex(Blocked, "wrong-goal-original"):
            self.check(0, originals=[(sha("wrong"), close[1])])
        (self.root / "proofs" / frame(close[1])["proof"][7:]).write_bytes(b"replaced")
        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            self.check(0, originals=[close])
        self.assertFalse(self.events("facts"))
        self.assertFalse(self.check(100, "before-return")["can_return"])

    def test_exit_and_new_work_at_the_same_instant_never_open_a_gap(self):
        self.check(0, originals=[self.worker(1)])
        self.exit(1, 5000)
        updated = self.check(5000, originals=[self.worker(2, 5000)])
        self.assertIsNone(updated["gap_since"])
        self.assertEqual(self.check(1805000)["issued"], [])
        self.assertFalse(self.sent)

    def test_late_pre_loss_note_cannot_renew_the_same_dispatch(self):
        active = self.worker(1, until=500000)
        self.check(0, originals=[active])
        def progress(at):
            body = frame(active[1])
            return self.record("assigned", at, until=START + 2000000,
                               **{k: body[k] for k in ("stage", "next", "session", "taskId", "dispatchId", "spec")})
        old = progress(100)
        endpoint = self.workers["ctx_1"][1]["observation"]
        endpoint["addressable"] = False
        self.check(500)
        endpoint["addressable"] = True
        stale = self.check(900500, originals=[old])
        self.assertEqual((stale["gap_since"], stale["issued"]), (START + 500, ["owner"]))
        renewed = progress(910000)
        self.assertTrue(self.check(910000, originals=[renewed])["covered"])

    def test_closed_source_withdrawal_is_neither_success_nor_permission_to_repeat(self):
        closed = self.record("entity-accepted", target=self.config["target"])
        self.check(0, originals=[closed])
        path = self.root / "proofs" / frame(closed[1])["proof"][7:]
        path.write_bytes(b"not the same receipt")
        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            self.check(1900000)
        self.assertFalse(self.sent)

    def test_dispatch_clock_change_cannot_establish_new_coverage(self):
        self.check(0, originals=[self.worker(1)])
        show = self.workers["ctx_1"][1]
        show["dispatch"]["dispatchedAt"] = iso(START - 1).replace("T", " ").removesuffix("Z")
        result = self.check(500)
        self.assertEqual(result["gap_since"], START + 500)
        self.assertEqual(self.events("observation")[-1]["reason"], "changed-goal-dispatch")
