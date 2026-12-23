"""Bounded reconciliation with byte-exact local ledgers and synthetic native services."""
import fcntl
import os
import time
import unittest
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

from delivery_support import sha
from delivery import controller, github, operations, orca
from delivery.common import Blocked, decode, sha256
from delivery.flow import wire
from delivery.journal import locked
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

    def finish(self, job, evidence, data=None):
        receipt = dict(request=job.key, approval=job.permit, actor=job.ack["actor"], outcome="done",
                       data=data or {}, started_at=self.clock, at=self.clock, evidence=evidence)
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
        self.start_ci()
        empty = dict(total_count=0, workflow_runs=[])
        with patch.dict(self.replies["jobs"], jobs=self.jobs[:2]), \
                patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log, patch.dict(self.replies["jobs"], jobs=self.jobs[:2]):
            job = operations.Queue(self.ctx, log).last
            self.assertNotIn("jobs.json", job.items)
            self.assertIn("job-" + self.jobs[0]["name"] + ".json", job.items)
            with patch.dict(self.replies, index=empty), self.assertRaisesRegex(Blocked, "native-evidence-pending") as missing:
                job.obtain()
            self.assertEqual(missing.exception.details, {"until": self.began + 300})
            with patch.dict(self.replies["detail"], status="in_progress", conclusion=None), \
                    self.assertRaisesRegex(Blocked, "ci-drift"):
                job.obtain()
            with patch.dict(self.jobs[0], conclusion="failure"), self.assertRaisesRegex(Blocked, "ci-not-green"):
                job.obtain()
            with patch.dict(self.jobs[0], id=500), self.assertRaisesRegex(Blocked, "native-original-conflict"):
                job.obtain()
        self.clock += 31
        controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.obtain(verify=True), job.terminal)
            self.assertEqual(job.terminal["data"]["completed_at"], self.began - 1)
            self.clock = self.began + 300
            with patch.dict(self.replies, index=empty), self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                job.obtain(verify=True)

    def start_ci(self, *, push=False):
        """Use the real CI adapter and both ledgers. Stub prior actions and the provider boundary."""
        def prior(action, **data):
            self.accept(action)
            with operations.ledger(self.ctx, "executor") as log:
                job = operations.Queue(self.ctx, log).last
                self.finish(job, sha(action), data)
                return sha256(wire(job.terminal))
        if not push:
            self.opened = prior("open-pr")
            self.stack.enter_context(patch.object(github, "identity"))
            self.stack.enter_context(patch.object(github, "protection"))
            self.stack.enter_context(patch.object(github.Github, "check_head"))
            self.stack.enter_context(patch.object(github.Github, "pull"))
            self.stack.enter_context(patch.object(github, "invoke", side_effect=self.github_get))
            self.stack.enter_context(patch.object(github, "revision", side_effect=lambda ctx, oid: self.revision))
        else:
            prior("integrate")
            landed = prior("read-main", commit="f"*40)
        self.clock += 60
        self.began = self.clock
        ci = samples.CI()
        ci.setUp()
        branch = self.ctx.config["integration" if push else "branch"]
        trigger = (dict(event="push", repository=ci.event["repository"], before=ci.event["base"], after="f"*40,
                        tree=ci.event["tree"], ref="refs/heads/" + branch) if push else ci.event)
        self.tested = trigger["after"] if push else "e"*40
        self.revision = (trigger["tree"], [trigger["before"]] if push else [trigger["base"], trigger["head"]])
        self.row = dict(ci.row, id=45 if push else 44, check_suite_id=76 if push else 75,
                        event=trigger["event"], head_branch=branch, head_sha="f"*40 if push else ci.event["head"],
                        created_at=samples.iso(self.clock-60), run_started_at=samples.iso(self.clock-59))
        stamp = ("AE checkout " + self.tested + (" push 0 " if push else " pull_request 12 ")
                 + ci.event["base"] + " " + self.row["head_sha"])
        self.jobs = [dict(j, id=j["id"] + (10 if push else 0), head_branch=branch, head_sha=self.row["head_sha"],
                          run_id=self.row["id"], started_at=samples.iso(self.clock-58),
                          steps=[dict(j["steps"][0], name=stamp)]) for j in ci.jobs]
        self.replies = dict(index=dict(total_count=1, workflow_runs=[self.row]), detail=dict(self.row),
                            jobs=dict(total_count=4, jobs=self.jobs))
        self.query = dict(event=[trigger["event"]], head_sha=[self.row["head_sha"]], branch=[branch], per_page=["10"])
        self.run_id = self.row["id"]
        self.reads = []
        self.ack = (self.accept("main-ci", issue=False, main=landed, trigger=trigger) if push else
                    self.accept("pr-ci", issue=False, pr=self.opened, trigger=trigger))
        self.key = self.ack["request"]
        self.seal = dict(op="seal", request=self.key, approval=self.ack["approval"])

    def github_get(self, ctx, program, args, *, data=None):
        self.assertEqual((program, args[:-1], data), ("gh", ["api", "--hostname", "github.com", "--method", "GET"], None))
        path = args[-1].removeprefix("repos/" + ctx.order["scm"])
        root = "/actions/runs/" + str(self.run_id)
        if path.startswith("/actions/runs?"):
            self.assertEqual(parse_qs(path.split("?")[1]), self.query)
            name = "index"
        elif path == root:
            name = "detail"
        elif path == root + "/jobs?filter=all&per_page=100":
            name = "jobs"
        else:
            self.assertEqual(path, "/git/commits/" + self.tested)
            tree, parents = self.revision
            return SimpleNamespace(returncode=0, stdout=wire(dict(sha=self.tested, tree=dict(sha=tree),
                                   parents=[dict(sha=p) for p in parents])))
        self.reads.append(name)
        value = self.replies[name]
        if callable(value):
            value = value()
        if type(value) is bytes:
            return SimpleNamespace(returncode=1, stdout=b"", stderr=value)
        return SimpleNamespace(returncode=0, stdout=wire(value))

    def tick(self, seconds):
        self.assertTrue(0 < seconds <= 30)
        self.clock += seconds

    def test_completed_list_survives_late_detail_and_jobs_without_manual_resume(self):
        for push in (False, True):
            self.start_ci(push=push)
            detail, jobs = self.replies["detail"], self.replies["jobs"]
            self.replies["detail"] = lambda: b"gh: Not Found (HTTP 404)" if self.clock < self.began + 20 else detail
            self.replies["jobs"] = lambda: b"gh: Unavailable (HTTP 503)" if self.clock < self.began + 50 else jobs
            with patch.object(time, "sleep", side_effect=self.tick) as wait:
                controller.settle(self.ctx, self.key)
                controller.settle(self.ctx, self.key)
            self.assertEqual([c.args[0] for c in wait.call_args_list], [2, 4, 8, 16, 30])
            first = controller.authority(self.ctx, self.seal)
            self.assertEqual(controller.authority(self.ctx, self.seal), first)
            with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
                job = operations.Queue(self.ctx, log).last
                self.assertEqual(job.retained_at["completed.json"], self.began)
                self.assertEqual(job.terminal["data"]["completed_at"], self.began-1)
                self.assertEqual(job.terminal["data"]["tested"], self.tested)
                self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))
                self.assertEqual(job.terminal["request"], self.key)
                self.assertEqual(job.terminal["approval"], self.ack["approval"])
                self.assertEqual(first["anchor"], sha256(wire(job.terminal)))
                self.assertEqual(set(job.terminal["data"]["jobs"]), github.JOBS)
                actions = [e["action"] for e in log.events if e["data"].get("request") == self.key]
                self.assertEqual([a for a in actions if a != "retained"], ["issued", "terminal"])
                self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                                 ["approved", "sealed"])

    def test_completed_list_is_durable_before_detail_even_across_process_exit(self):
        self.start_ci()
        # Exit the test executor in the very first detail read, before it can
        # see a response or enter the wait loop. The parent reopens the ledger.
        pid = os.fork()
        if pid == 0:
            try:
                self.replies["detail"] = lambda: os._exit(73)
                controller.settle(self.ctx, self.key)
            finally:
                os._exit(1)
        self.assertEqual(os.waitpid(pid, 0)[1], 73 << 8)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            first = job.read("completed.json")
            self.assertEqual(decode(first)["updated_at"], self.row["updated_at"])
            self.assertIsNone(job.terminal)
            self.assertEqual(job.ack, self.ack)
        self.clock += 280
        with patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 10
        controller.settle(self.ctx, self.key)
        controller.authority(self.ctx, self.seal)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.read("completed.json"), first)
            self.assertEqual(job.retained_at["completed.json"], self.began)
            self.assertEqual(job.terminal["data"]["completed_at"], self.began-1)
            self.assertEqual(job.terminal["evidence"], sha256(first))
            self.assertEqual(job.issued, {"observe": self.began})
            self.assertEqual(job.ack, self.ack)

    def test_fresh_index_cannot_restart_the_first_completion_deadline(self):
        self.start_ci()
        self.clock += 276
        with patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 5
        with patch.dict(self.replies, index=dict(total_count=0, workflow_runs=[])), \
                patch.object(time, "sleep", side_effect=self.tick), self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(self.clock, self.began+300)
        self.clock += 1
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)

    def test_reopen_after_all_job_clocks_were_seen_uses_the_last_job_deadline(self):
        self.start_ci()
        with patch.object(github, "check_revision", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 298
        with patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                patch.object(time, "sleep", side_effect=self.tick), self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(self.clock, self.began - 1 + 300)

    def test_push_cannot_reuse_any_pr_identifiers_even_during_a_partial_read(self):
        self.start_ci()
        controller.settle(self.ctx, self.key)
        controller.authority(self.ctx, self.seal)
        pr, first = self.row, self.jobs[0]
        self.start_ci(push=True)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            for key in ("id", "check_suite_id"):
                with patch.dict(self.row, {key: pr[key]}), self.assertRaisesRegex(Blocked, "wrong-ci-run"):
                    job.obtain()
            with patch.dict(self.replies["jobs"], jobs=[dict(self.jobs[0], id=first["id"])]), \
                    self.assertRaisesRegex(Blocked, "reused-ci-job"):
                job.obtain()
            self.assertIsNone(job.terminal)
            self.assertNotIn("jobs.json", job.items)

    def test_authority_cannot_seal_later_than_the_last_job_window(self):
        self.start_ci()
        controller.settle(self.ctx, self.key)
        self.clock += 300  # one second too late even though updated_at is still in range
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.authority(self.ctx, self.seal)
        with operations.ledger(self.ctx, "authority") as log:
            self.assertEqual(log.events[-1]["action"], "approved")

    def test_completed_original_cannot_be_retracted_replaced_or_retimed(self):
        self.start_ci()
        with patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 11
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            done = job.read("completed.json")
            for source in (self.row, self.replies["detail"]):
                for change in (dict(id=46), dict(check_suite_id=999), dict(workflow_id=78), dict(run_attempt=2),
                               dict(head_sha="b"*40), dict(head_repository=dict(id=123)), dict(actor=dict(id=99)),
                               dict(status="in_progress", conclusion=None), dict(conclusion="failure"),
                               dict(conclusion="cancelled"), dict(created_at=samples.iso(self.began-59)),
                               dict(updated_at=samples.iso(self.clock)), dict(run_started_at=samples.iso(self.began-51))):
                    with self.subTest(change=change, index=source is self.row), patch.dict(source, change):
                        with self.assertRaises(Blocked) as caught:
                            job.obtain()
                        self.assertNotEqual(caught.exception.reason, "native-evidence-pending")
            self.assertNotIn("jobs", self.reads)
            self.assertEqual(job.read("completed.json"), done)
            self.assertNotIn("jobs.json", job.items)

    def test_github_denials_and_malformed_reads_do_not_enter_the_evidence_wait(self):
        self.start_ci()
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            for name in ("detail", "jobs"):
                for value, error in ((b"gh: Unauthorized (HTTP 401)", "github-auth"),
                                     (b"gh: Forbidden (HTTP 403)", "github-auth"),
                                     (b"gh: Resource not accessible (HTTP 404)", "github-auth"),
                                     (b"gh: Access denied (HTTP 404)", "github-auth"),
                                     (b"gh: API rate limit exceeded (HTTP 403)", "github-quota"),
                                     (b"gh: Too many requests (HTTP 429)", "github-quota"),
                                     (b"gh: Gone (HTTP 410)", "github-read-failed"),
                                     (b"gh: Unclassified error", "github-read-failed"),
                                     (None, "wrong-ci-run" if name == "detail" else "invalid-ci-response")):
                    with self.subTest(name=name, error=error), patch.dict(self.replies, {name: value}), \
                            self.assertRaisesRegex(Blocked, error):
                        job.obtain()
            with patch.dict(self.replies, index=b"gh: Not Found (HTTP 404)"), \
                    self.assertRaisesRegex(Blocked, "native-evidence-pending"):
                job.obtain()
            self.assertNotIn("jobs.json", job.items)

    def test_failed_first_list_or_unconfirmed_run_cannot_open_a_completion_window(self):
        self.start_ci()
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.row, conclusion="failure"), self.assertRaisesRegex(Blocked, "ci-not-green"):
                job.obtain()
            self.assertEqual(self.reads, ["index"])
            with patch.dict(self.row, status="in_progress", conclusion=None), \
                    patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                    self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                job.obtain()
            self.assertNotIn("completed.json", job.items)

    def test_partial_job_cannot_change_name_across_index_pages(self):
        self.start_ci()
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.replies["jobs"], jobs=self.jobs[:1]), \
                    self.assertRaisesRegex(Blocked, "native-evidence-pending"):
                job.obtain()
            other = dict(self.jobs[1], id=self.jobs[0]["id"])
            with patch.dict(self.replies["jobs"], jobs=[other]), self.assertRaisesRegex(Blocked, "reused-ci-job"):
                job.obtain()
            other = self.jobs[1]
            step = other["steps"][0]
            with patch.dict(self.replies["jobs"], jobs=[other]), \
                    patch.dict(step, name=step["name"].replace(self.tested, "b"*40)), \
                    self.assertRaisesRegex(Blocked, "wrong-ci-revision"):
                job.obtain()

    def test_visible_jobs_are_bound_before_a_later_commit_read_can_fail(self):
        self.start_ci()
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.replies["jobs"], jobs=self.jobs[:1]), \
                    patch.object(github, "check_revision", side_effect=Blocked("native-read-unavailable")), \
                    self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                job.obtain()
            with patch.dict(self.jobs[0], id=888), self.assertRaisesRegex(Blocked, "native-original-conflict"):
                job.obtain()

    def test_failed_watch_only_reconciles_the_pinned_run_and_is_never_a_receipt(self):
        self.start_ci()
        running = dict(self.row, status="in_progress", conclusion=None)
        def invoke(ctx, program, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                return SimpleNamespace(returncode=1)
            return self.github_get(ctx, program, args, **kwargs)
        with operations.ledger(self.ctx, "executor") as log, patch.object(github, "invoke", side_effect=invoke):
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                self.assertIsNone(job.obtain())
            for change in (dict(id=47), dict(conclusion="failure"), dict(run_attempt=2)):
                with patch.dict(self.replies["detail"], change), self.assertRaises(Blocked):
                    job.wait(30)
            self.assertNotIn("completed.json", job.items)
            job.wait(30)
            self.assertIsNone(job.terminal)
            self.assertIn("completed.json", job.items)
            self.assertNotIn("jobs.json", job.items)
            self.assertEqual(job.obtain()["evidence"], sha256(job.read("completed.json")))

    def test_driver_reconciles_delayed_detail_on_independent_read_of_the_same_job(self):
        self.start_ci()
        ctx = self.ctx
        (ctx.root / "state").mkdir(mode=0o700)
        with locked(ctx.root / "state/flow", create=True) as log:
            log.append("open", ctx.anchor)
        # Start at an already accepted request. Only the surrounding flow
        # and socket transport are omitted from this short driver test.
        calls = []
        detail = self.replies["detail"]
        def advance(args):
            message = dict(self.seal, op="original")
            reply = controller.adapter(ctx, message)
            calls.append(reply)
            if reply == self.ack:
                raise Blocked("operation-accepted", head=args.head, request_hash=self.key)
            self.replies["detail"] = b"gh: Not Found (HTTP 404)" if self.clock < self.began+18 else detail
            try:
                return controller.authority(ctx, self.seal)
            except Blocked as error:
                raise Blocked(error.reason, head=args.head, request_hash=self.key) from None
        with operations.ledger(ctx, "driver", create=True) as driver, \
                patch.object(controller, "connected", return_value=nullcontext((None, None))), \
                patch.object(controller, "advance", side_effect=advance), patch.object(time, "sleep", side_effect=self.tick):
            result = controller.drive(ctx, SimpleNamespace(status=False, head=None), driver)
        self.assertEqual(self.clock, self.began+30)
        self.assertEqual(calls[0], self.ack)
        self.assertEqual(len(calls), 6)
        self.assertTrue(all(result["anchor"] == sha256(wire(reply)) for reply in calls[1:]))
        with operations.ledger(ctx, "authority") as auth:
            seals = [e for e in auth.events if e["action"] == "sealed" and e["data"]["request"] == self.key]
            self.assertEqual([e["at"] for e in seals], [self.clock])

    def test_detail_can_finish_between_reads_but_later_reads_must_confirm_it(self):
        self.start_ci()
        with patch.dict(self.row, status="in_progress", conclusion=None, updated_at=samples.iso(self.clock-3)), \
                patch.dict(self.replies, jobs=b"gh: Not Found (HTTP 404)"), \
                patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 16
        controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))
            self.assertEqual(job.retained_at["completed.json"], self.began)
            self.assertEqual(job.obtain(verify=True), job.terminal)

    def test_premerge_detail_must_still_match_the_first_completion(self):
        self.start_ci()
        controller.settle(self.ctx, self.key)
        ci = controller.authority(self.ctx, self.seal)
        self.accept("integrate", issue=False, pr=self.opened, number=12, ci=ci["anchor"])
        with operations.ledger(self.ctx, "executor") as log:
            merge = operations.Queue(self.ctx, log).last
            original = github.Github(merge)
            original.config = dict(original.config, budget=dict(workflow_id=77))
            with patch.dict(self.replies, detail=b"gh: Not Found (HTTP 404)"), \
                    self.assertRaisesRegex(Blocked, "native-evidence-pending") as pending:
                original.public_merge_guard()
            self.assertEqual(pending.exception.details["until"], self.began-1+300)
            self.clock += 1
            with patch.dict(self.replies["detail"], updated_at=samples.iso(self.clock)), \
                    self.assertRaisesRegex(Blocked, "native-original-conflict"):
                original.public_merge_guard()
            self.assertFalse(merge.issued)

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
