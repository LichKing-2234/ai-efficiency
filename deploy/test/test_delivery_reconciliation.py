"""Bounded reconciliation with byte-exact local ledgers and synthetic native services."""
import fcntl
import os
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from delivery_support import sha
from delivery import controller, github, operations, orca
from delivery.common import Blocked, decode, sha256
from delivery.flow import wire
from delivery.private_order import put
import test_delivery_controller as samples


class Reconciliation(unittest.TestCase):
    def setUp(self):
        samples.Controls.setUp(self)
        ctx = self.ctx
        ctx.repo = ctx.root
        ctx.check_app = lambda oid: None
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.clock = int(time.time())
        self.stack.enter_context(patch.object(time, "time", side_effect=lambda: self.clock))
        self.stack.enter_context(patch.object(operations, "check_source"))
        with operations.ledger(ctx, "authority", create=True), operations.ledger(ctx, "executor", create=True):
            pass
        self.ref = "refs/heads/" + ctx.config["integration"]
        self.seed = dict(ref=self.ref, before="0"*40, after=ctx.order["main"], id=41, activity_type="branch_creation",
                         actor=dict(id=101), timestamp=samples.iso(self.clock))
        self.accept("seed-integration")
        with operations.ledger(ctx, "executor") as log:
            job = operations.Queue(ctx, log).last
            evidence = job.proof("seed", dict(id=41, ref=self.ref, before="0"*40, after=ctx.order["main"],
                                              type="branch_creation", actor=101, at=self.seed["timestamp"]))
            self.finish(job, evidence)
        self.clock += 1

    def accept(self, action, *, issue=True, **kwargs):
        ctx = self.ctx
        req = dict(samples.request(ctx, action), arguments=kwargs)
        req["scope"]["suite"] = sha("suite")
        tail = dict(action="request", previous=req["previous"], data=req)
        with patch.object(controller, "flow_tail", return_value=tail):
            approval = controller.authority(ctx, dict(op="authorize", request=req))
        with operations.ledger(ctx, "executor") as log:
            queue = operations.Queue(ctx, log)
            ack = queue.enqueue(req, approval)
            if issue:
                self.assertTrue(queue.last.issue(operations.EFFECTS[action]))
            return ack

    def finish(self, job, evidence):
        receipt = dict(request=job.key, approval=job.permit, actor=job.ack["actor"], outcome="done",
                       data={}, started_at=self.clock, at=self.clock, evidence=evidence)
        job.write("terminal", receipt)
        with operations.ledger(self.ctx, "authority") as auth:
            auth.append("sealed", dict(request=job.key, anchor=sha256(wire(receipt))))

    def landing(self, *, response=True):
        ctx = self.ctx
        self.accept("open-pr")
        with operations.ledger(ctx, "executor") as log:
            opened = operations.Queue(ctx, log).last
            self.pr = dict(number=9, id=97, body=github.Github(opened).body(opened),
                           created_at=samples.iso(self.clock), user=dict(id=101), draft=False,
                           head=dict(sha="c"*40, ref=ctx.config["branch"], repo=dict(id=100)),
                           base=dict(sha=ctx.order["main"], ref=ctx.config["integration"], repo=dict(id=100)))
            self.finish(opened, opened.proof("pull", self.pr))
        self.clock += 1
        self.start = self.clock
        self.ack = self.accept("integrate", number=9)
        self.key = self.ack["request"]
        self.landed = "e"*40
        if response:
            with operations.ledger(ctx, "executor") as log:
                operations.Queue(ctx, log).last.proof("merge-response", dict(sha=self.landed, merged=True))
        self.pr.update(merged=True, state="closed", merge_commit_sha=self.landed, merged_by=dict(id=101),
                       merged_at=samples.iso(self.clock))
        self.merged = dict(ref=self.ref, before=ctx.order["main"], after=self.landed, id=42,
                           activity_type="pr_merge", actor=dict(id=101), timestamp=self.pr["merged_at"])
        self.history = [self.seed]
        self.stack.enter_context(patch.object(github, "identity"))
        self.stack.enter_context(patch.object(github, "check_revision",
                                             return_value=dict(message="AE integration " + self.key[7:])))
        self.stack.enter_context(patch.object(github, "repo_api", side_effect=self.get))

    def get(self, ctx, path="", *, method="GET", **kwargs):
        self.assertEqual(method, "GET")
        if path == "/pulls/9":
            return self.pr
        if path.startswith("/activity?"):
            return self.history
        if path.endswith("/protection"):
            return dict(enforce_admins=dict(enabled=True), required_status_checks=dict(
                strict=True, checks=[dict(app_id=15368, context=k) for k in github.JOBS]))
        self.assertTrue(path.startswith("/branches/"), path)
        return dict(name=ctx.config["integration"], protected=True, commit=dict(sha=self.landed))

    def test_confirmed_merge_waits_through_interruption_on_same_request(self):
        self.landing()
        waits = []
        def wait(seconds):
            self.assertTrue(0 < seconds <= 30)
            waits.append(seconds)
            self.clock += seconds
            if len(waits) == 2:
                raise InterruptedError
            if len(waits) == 4:
                self.history = []
            if len(waits) == 6:
                self.history = [self.merged, self.seed]
        with patch.object(time, "sleep", side_effect=wait):
            with self.assertRaises(InterruptedError):
                controller.settle(self.ctx, self.key)
            with operations.ledger(self.ctx, "executor") as log:
                q = operations.Queue(self.ctx, log)
                self.assertEqual(q.lookup(self.key, self.ack["approval"]), self.ack)
                self.assertIsNone(q.last.failure)
                self.assertEqual(decode(q.last.read("merge.json"))["sha"], self.landed)
            controller.settle(self.ctx, self.key)
            controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.obtain(verify=True), job.terminal)
            self.assertEqual(job.terminal["at"], self.start)
            self.assertEqual(job.terminal["data"]["commit"], self.landed)
            self.assertEqual([e["action"] for e in log.events if e["data"].get("request") == self.key].count("issued"), 1)
            self.assertEqual(len(waits), 6)

    def test_delayed_merge_requires_the_unchanged_original_within_its_real_window(self):
        self.landing(response=False)
        def wait(seconds):
            self.clock += seconds
            raise InterruptedError
        with patch.object(time, "sleep", side_effect=wait), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.history = [self.merged, self.seed]
        with operations.ledger(self.ctx, "executor") as log:
            op = operations.Queue(self.ctx, log).last
            for change in (dict(merged_at=samples.iso(self.clock)), dict(merge_commit_sha="f"*40),
                           dict(id=98), dict(merged_by=dict(id=102)), dict(merged=False, state="open")):
                with self.subTest(change=change), patch.dict(self.pr, change), self.assertRaises(Blocked):
                    op.obtain()
        self.clock = self.start + 301
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)

    def test_read_main_waits_for_the_same_sealed_merge_activity(self):
        self.landing()
        self.history = [self.merged, self.seed]
        controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            merge = operations.Queue(self.ctx, log).last
            original = merge.read("main-activity.json")
            anchor = sha256(wire(merge.terminal))
        controller.authority(self.ctx, dict(op="seal", request=self.key, approval=self.ack["approval"]))
        self.clock += 1
        ack = self.accept("read-main", integration=anchor, number=9)
        self.history = [self.seed]
        waits = []
        def wait(seconds):
            self.clock += seconds
            waits.append(seconds)
            self.history = [] if len(waits) == 1 else [self.seed, self.merged]
        with patch.object(time, "sleep", side_effect=wait):
            controller.settle(self.ctx, ack["request"])
            controller.settle(self.ctx, ack["request"])
        self.assertEqual(waits, [2, 4])
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.read("main-activity.json"), original)
            self.assertEqual(job.terminal["data"]["commit"], self.landed)
            self.assertEqual(job.terminal["at"], self.clock)
            self.assertEqual(job.issued.keys(), {"read"})
            with patch.dict(self.merged, id=44), self.assertRaisesRegex(Blocked, "wrong-github-activity"):
                job.obtain(verify=True)
            self.assertEqual(job.obtain(verify=True), job.terminal)

    def test_incomplete_or_contradictory_history_never_confirms_a_merge(self):
        self.landing()
        with operations.ledger(self.ctx, "executor") as log, patch.object(time, "sleep") as pause:
            op = operations.Queue(self.ctx, log).last
            for rows in ([dict(self.seed, id=43)], [self.seed, self.seed], [self.merged],
                         [self.seed, dict(self.merged, id=41)], [self.seed, dict(self.merged, activity_type="push")],
                         [self.seed, dict(self.merged, ref="refs/heads/main")],
                         [self.seed, dict(self.merged, timestamp=samples.iso(self.start-1))],
                         [self.seed, dict(self.merged, actor=dict(id=102))],
                         [self.seed, self.merged, dict(self.merged, id=43)]):
                with self.subTest(rows=rows), self.assertRaisesRegex(Blocked, "wrong-github-activity"):
                    self.history = rows
                    op.obtain()
            pause.assert_not_called()

    def implementation(self):
        ctx = self.ctx
        ctx.candidate = lambda *a: None
        ctx.requirement = dict(oracle={})
        self.ack = self.accept("implement")
        self.key = self.ack["request"]
        settings = ctx.config["workers"]["implementation"]
        runtime = dict(source="admitted", model=settings["model"], effort=settings["effort"])
        sender = "structworker_" + samples.uid(200)
        session = samples.uid(17)
        inc = "structured:" + session
        start = samples.iso(self.clock)[:-1].replace("T", " ")
        end = samples.iso(self.clock + 25)
        self.task = dict(id="task_sample", dispatch_id="ctx_sample", created_at=start, completed_at=end,
                         assignee_handle=sender, run_id=ctx.config["run"], spec="original", status="completed")
        self.show = dict(coordinatedFrom=None, dispatch=dict(id="ctx_sample", taskId="task_sample",
                         hostScope=dict(kind="local", hostId="local"), runId=ctx.config["run"], status="completed",
                         assigneeHandle=sender, processIncarnation=inc, dispatchedAt=start, completedAt=end),
                         worker=dict(agentTerminalHandle=sender, dispatchId="ctx_sample", worktreeId=settings["worktree"],
                                     startOptions=dict(agent=settings["agent"], runtime=runtime)),
                         terminalResource=dict(terminalHandle=sender, endpointIncarnation=inc,
                                               worktreeId=settings["worktree"]))
        with operations.ledger(ctx, "executor") as log:
            op = operations.Queue(ctx, log).last
            path = op.path / "implementation.report.json"
            s = op.scope
            suite = orca.suite_for(ctx.requirement, s["start"], s["candidate"], s["tree"])
            put(path, wire(dict(session=session, taskId="task_sample", dispatchId="ctx_sample", at=self.clock+20,
                                subject=orca.subject(s, sha256(wire(suite))), request=self.key, verification="sample")))
        self.row = dict(type="worker_done", id="msg_sample", from_handle=sender, run_id=ctx.config["run"],
                        created_at=end, to_handle="run:" + ctx.config["run"],
                        payload=dict(taskId="task_sample", dispatchId="ctx_sample", outcome="succeeded",
                                     workerSettings=dict(runtime=runtime), reportPath=str(path)))
        self.clock += 30
        self.stack.enter_context(patch.object(orca, "binding"))
        self.stack.enter_context(patch.object(orca, "placement", return_value=(None, "id:sample")))
        self.stack.enter_context(patch.object(orca.Orca, "task_input", return_value=b"original"))
        self.stack.enter_context(patch.object(orca.Orca, "task", return_value=self.task))
        self.stack.enter_context(patch.object(orca, "call", return_value=self.show))
        self.mail = [self.row]
        self.stack.enter_context(patch.object(orca, "invoke", side_effect=lambda *a, **kw:
            SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=dict(messages=self.mail))))))
        return dict(op="seal", request=self.key, approval=self.ack["approval"])

    def test_authority_seals_only_after_reread_and_preserves_both_times_on_resume(self):
        message = self.implementation()
        controller.settle(self.ctx, self.key)
        received = self.clock
        self.clock += 11
        with patch.dict(self.row, id="msg_replacement"), self.assertRaises(Blocked):
            controller.authority(self.ctx, message)
        self.clock += 3
        reread = orca.completed
        def delayed(*args):
            result = reread(*args)
            self.clock += 7
            return result
        with patch.object(orca, "completed", side_effect=delayed):
            answer = controller.authority(self.ctx, message)
        sealed = self.clock
        self.clock += 20
        self.assertEqual(controller.authority(self.ctx, message), answer)
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            op = operations.Queue(self.ctx, log, authority=auth).last
            source = decode(op.read("source.json"))
            self.assertNotIn("sealed_at", source)
            self.assertEqual(source["received_at"], received)
            self.assertEqual(op.terminal["at"], received-5)
            self.assertEqual(auth.events[-1]["at"], sealed)
            actual = op.sealed_source()
            self.assertEqual(actual["sealed_at"], sealed)
            self.assertNotIn("received_at", actual)
            self.assertEqual(auth.events[-1]["data"]["source"], actual)
            self.assertEqual(actual["receipt"], sha256(wire(self.row).rstrip(b"\n")))
            with patch.dict(auth.events[-1]["data"]["source"], sealed_at=received), self.assertRaises(Blocked):
                op.sealed_source()

    def test_terminal_mail_may_arrive_after_task_completion_but_never_relaunches(self):
        message = self.implementation()
        completed = self.clock - 5
        self.mail = []
        def wait(seconds):
            self.clock += seconds
            self.mail.append(self.row)
        with patch.object(time, "sleep", side_effect=wait):
            controller.settle(self.ctx, self.key)
        controller.authority(self.ctx, message)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.terminal["at"], completed)
            self.assertEqual(job.issued.keys(), {"dispatch"})

    def test_late_report_does_not_move_first_mail_receipt_or_allow_replacement(self):
        message = self.implementation()
        first = self.clock
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            report = job.path / "implementation.report.json"
            body = report.read_bytes()
            report.unlink()
        with patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 18
        put(report, body)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.row, id="msg_changed"), self.assertRaisesRegex(Blocked, "native-original-conflict"):
                job.obtain()
        controller.settle(self.ctx, self.key)
        controller.authority(self.ctx, message)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.terminal["data"]["source"]["received_at"], first)
            self.assertEqual(job.sealed_source()["sealed_at"], first+18)

    def test_task_and_dispatch_may_finish_in_either_observation_order(self):
        self.implementation()
        self.show["dispatch"]["status"] = "dispatched"
        with patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 5
        self.show["dispatch"]["status"] = "completed"
        with operations.ledger(self.ctx, "executor") as log:
            op = operations.Queue(self.ctx, log).last
            with patch.dict(self.task, completed_at=samples.iso(self.clock)), self.assertRaises(Blocked):
                op.obtain()
        controller.settle(self.ctx, self.key)

    def test_missing_mail_cannot_refresh_the_original_completion_window(self):
        self.implementation()
        self.mail = []
        def tick(seconds):
            self.clock += seconds
        before = self.clock
        with patch.object(time, "sleep", side_effect=tick), self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(self.clock, before + 295)
        self.clock += 10
        self.mail = [self.row]
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)

    def test_late_jobs_pin_every_present_row_and_cannot_hide_red_or_a_replacement(self):
        ctx = self.ctx
        ci = samples.CI()
        ci.setUp()
        self.accept("open-pr")
        with operations.ledger(ctx, "executor") as log:
            op = operations.Queue(ctx, log).last
            self.finish(op, sha("open"))
            pr = sha256(wire(op.terminal))
        ack = self.accept("pr-ci", pr=pr, trigger=ci.event)
        jobs = ci.jobs[:2]
        def get(ctx, path):
            self.assertIn("/jobs?", path)
            return dict(total_count=len(jobs), jobs=jobs)
        for name in ("identity", "check_revision", "protection"):
            self.stack.enter_context(patch.object(github, name))
        for name in ("check_head", "pull"):
            self.stack.enter_context(patch.object(github.Github, name))
        self.stack.enter_context(patch.object(github.Github, "run", return_value=dict(ci.row, check_suite_id=75)))
        self.stack.enter_context(patch.object(github, "repo_api", side_effect=get))
        with patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(ctx, ack["request"])
        with operations.ledger(ctx, "executor") as log:
            job = operations.Queue(ctx, log).last
            self.assertNotIn("jobs.json", job.items)
            self.assertIn("job-" + jobs[0]["name"] + ".json", job.items)
            with patch.object(github.Github, "run", return_value=None), \
                    self.assertRaisesRegex(Blocked, "native-evidence-pending") as missing:
                job.obtain()
            self.assertEqual(missing.exception.details, {"until": github.timestamp(ci.row["updated_at"]) + 300})
            with patch.object(github.Github, "run", return_value=dict(ci.row, check_suite_id=75,
                                                                    status="in_progress")), \
                    self.assertRaisesRegex(Blocked, "ci-drift"):
                job.obtain()
            with patch.dict(jobs[0], conclusion="failure"), self.assertRaisesRegex(Blocked, "ci-not-green"):
                job.obtain()
            with patch.dict(jobs[0], id=500), self.assertRaisesRegex(Blocked, "native-original-conflict"):
                job.obtain()
        self.clock += 31
        jobs.extend(ci.jobs[2:])
        controller.settle(ctx, ack["request"])
        with operations.ledger(ctx, "executor") as log:
            job = operations.Queue(ctx, log, read_only=True).last
            self.assertEqual(job.obtain(verify=True), job.terminal)
            self.assertEqual(job.terminal["data"]["completed_at"], ci.now - 1)
            self.clock = ci.now + 300
            with patch.object(github.Github, "run", return_value=None), \
                    self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                job.obtain(verify=True)

    def test_status_requires_an_idle_order_and_never_takes_over_the_holder(self):
        ctx = self.ctx
        args = SimpleNamespace(status=True, grant=ctx.grant, head=None, max_steps=1, timeout=30,
                               record=None, seal=None, authority_fd=None, adapter_fd=None)
        fd = os.open(ctx.root, os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        with patch.object(controller, "PrivateOrder", return_value=ctx), patch.object(controller, "bootstrap") as boot, \
                patch.object(controller, "drive", return_value=dict(pending="original")) as drive, \
                operations.ledger(ctx, "driver", create=True):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(Blocked, "flow-busy"):
                controller.control(args)
            boot.assert_not_called()
            drive.assert_not_called()
            fcntl.flock(fd, fcntl.LOCK_UN)
        with patch.object(controller, "PrivateOrder", return_value=ctx), patch.object(controller, "bootstrap"), \
                patch.object(controller, "drive", return_value=dict(pending="original")):
            self.assertEqual(controller.control(args), dict(pending="original"))

    def test_premerge_wait_cannot_renew_or_spend_an_expired_write_permit(self):
        ack = self.accept("integrate", issue=False, number=9)
        # Resume the unissued request with only twelve seconds of its permit left.
        self.clock += 288
        start = self.clock
        def tick(seconds):
            self.clock += seconds
        with patch.object(time, "sleep", side_effect=tick), \
                patch.object(github.Github, "observe", side_effect=lambda **kw: operations.pending_original(start)), \
                self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, ack["request"])
        self.assertEqual(self.clock, start + 11)
        self.clock += 1
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with self.assertRaisesRegex(Blocked, "expired-or-unapproved-effect"):
                job.issue("merge")
            self.assertFalse(job.issued)
            self.assertFalse((job.path / "issued.json").exists())

    def test_one_missing_pr_index_cannot_conceal_another_conflict(self):
        rows = [[], [], [], [dict(number=9)]]
        with self.assertRaisesRegex(Blocked, "native-evidence-pending"):
            github.related_pulls(lambda path: rows.pop(0), self.ctx, 9, created=self.clock)
        rows = [[], [dict(number=10)], [], [dict(number=9)]]
        with self.assertRaisesRegex(Blocked, "existing-github-pr"):
            github.related_pulls(lambda path: rows.pop(0), self.ctx, 9, created=self.clock)
        rows = [[dict(number=9)], [], [], [dict(number=9)]]
        github.related_pulls(lambda path: rows.pop(0), self.ctx, 9, created=self.clock)
        self.assertFalse(rows)
