"""Read-boundary probes only. All ledgers, native calls and clocks are in memory."""
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import test_delivery_site_read_sequence as sequence
from delivery_support import sha
from delivery import controller, journal, native_process, operations, orca, peers, site_window
from delivery import site_control as control, site_validation as validation
from delivery.common import Blocked, canonical, fingerprint, sha256
from delivery.flow import wire


class CallerReads(unittest.TestCase):
    """Reuse the previous in-memory queue, member, mandate and virtual millisecond clock."""

    def setUp(self):
        fixture = self.f = sequence.ReadSequence()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.subTest = self.subTest
        self.ctx, self.patch = fixture.ctx, fixture.patch

    def begin(self, member=123, mandate=199):
        self.f.begin(member, mandate)
        self.ctx.site_member["mode"] = "accept"

    def provider(self):
        """An issued worker with original records. No dispatch, inbox or filesystem access."""
        f, ctx = self.f, self.ctx
        self.begin()
        second = f.second
        for module in (orca, operations, peers, controller):
            self.patch(module, "time", new=NS(time=lambda: second))
        op = f.worker()
        actor = "00000000-0000-4000-8000-000000000001"
        handle = "structworker_" + actor
        runtime = dict(source="admitted", model="example", effort="high")
        settings = dict(agent="example", model=runtime["model"], effort="high",
                        instance=sha("instance"), worktree="example")
        ctx.config = dict(run="run_example", generation=1, coordinator="00000000-0000-4000-8000-000000000002",
                          workers=dict(validator=settings), field_actors={})
        ctx.order, ctx.isolation = dict(authority=sha("authority")), dict(inspector=sha("inspector"))
        ctx.guard = Mock()
        op.queue.jobs[op.key] = op.queue.last = op
        op.seal_floor = lambda: second - 1
        spec = validation.spec(op)
        end = "2025-01-01T00:00:00.110Z"
        task = dict(id="task_example", run_id=ctx.config["run"], created_by_run_generation=1,
                    dispatch_id="ctx_example", assignee_handle=handle, spec=spec.decode(),
                    task_title="AE " + op.key[7:], created_at="2025-01-01 00:00:00.100",
                    completed_at=end, status="completed")
        dispatch = dict(id=task["dispatch_id"], taskId=task["id"], runId=task["run_id"], status="completed",
                        assigneeHandle=handle, processIncarnation="structured:" + actor,
                        hostScope=dict(kind="local", hostId="local"), dispatchedAt="2025-01-01 00:00:00.101",
                        completedAt=end)
        show = dict(dispatch=dispatch, coordinatedFrom=None,
                    worker=dict(dispatchId=dispatch["id"], worktreeId=settings["worktree"],
                                agentTerminalHandle=handle,
                                startOptions=dict(agent=settings["agent"], runtime=runtime)),
                    terminalResource=dict(terminalHandle=handle, worktreeId=settings["worktree"],
                                          endpointIncarnation=dispatch["processIncarnation"]))
        assigned = orca.Orca(op).dispatch_proof(task, show, settings, second-1)
        path = "/example/report.json"
        message = dict(type="worker_done", id="msg_example", from_handle=handle, to_handle="run:run_example",
                       run_id=task["run_id"], created_at=end,
                       payload=dict(outcome="succeeded", taskId=task["id"], dispatchId=dispatch["id"],
                                    reportPath=path, workerSettings=dict(runtime=runtime)))
        report = dict(at=second, taskId=task["id"], dispatchId=dispatch["id"], session=actor, request=op.key)
        source = dict(taskId=task["id"], dispatchId=dispatch["id"], session=actor, opened_at=second,
                      received_at=second, receipt=sha256(canonical(message)), reportPath=path,
                      report=sha256(wire(report)), mapping=sha256(wire(orca.mapping(show))))
        records = {"spec": spec, "dispatch.json": wire(assigned),
                   "task.json": wire(dict(id=task["id"], dispatch=dispatch["id"], run=task["run_id"],
                                          spec=sha256(spec), created_at=task["created_at"],
                                          completed_at=end, status="completed")),
                   "validator.mapping.json": wire(orca.mapping(show)), "validator.done.json": canonical(message),
                   "validator.report.json": wire(report), "source.json": wire(source)}
        op.items = {name: sha256(raw) for name, raw in records.items()}
        op.retained_at = dict.fromkeys(records, second)
        op.site_seen = f.epoch+120
        op.terminal = dict(started_at=second, at=second, worker=actor, outcome="done", data=dict(source=source),
                           evidence=op.items["task.json"], request=op.key, approval=op.permit, actor=op.ack["actor"])
        op.finished = second
        self.records = records
        self.responses = {"task-list": dict(runId=task["run_id"], tasks=[task]), "worker-show": show,
                          "inbox": dict(messages=[message])}

        def acquire(command, **kwargs):
            verb = command[2]
            reply = NS(returncode=0, stdout=wire(dict(ok=True, result=self.responses[verb])))
            return f.take(verb, reply)

        self.patch(native_process, "environment", return_value={})
        self.patch(native_process, "program", return_value="example")
        self.patch(native_process, "subprocess", new=NS(run=acquire, DEVNULL=-3, TimeoutExpired=TimeoutError))
        self.patch(orca, "binding")
        self.patch(orca, "placement", return_value=(ctx.repo, "example"))
        self.patch(operations, "raw_file", side_effect=lambda p: records[p.name])
        self.patch(operations, "put", side_effect=AssertionError)
        self.patch(validation, "lookup", return_value={"reportPath": path, "report": report})
        self.patch(orca.Orca, "project", return_value={})
        fake = NS(O_RDONLY=1, O_NOFOLLOW=2, O_NONBLOCK=4,
                  open=lambda p, flags: f.take("mapping-open", 7),
                  fdopen=lambda fd, mode: nullcontext(NS(fileno=lambda: fd,
                      read=lambda: f.take("mapping-read", records["validator.mapping.json"]))))
        self.patch(peers, "os", new=fake)
        self.patch(peers, "private")
        return op

    def test_issued_operation_provider_and_mapping(self):
        op = self.provider()
        f = self.f
        keys = dict(op.items)
        names = ["task-list", "worker-show", "inbox", "mapping-open", "mapping-read"]

        def verify():
            self.ctx.site_member["mode"] = "accept"
            try:
                self.assertEqual(controller.seal_original(op), op.terminal)
            finally:
                self.assertEqual(op.items, keys)
        f.sweep(names, verify)

    def test_reading_the_event_stream_and_tail(self):
        f = self.f
        anchor = sha("location")
        first = dict(previous=anchor, action="open", at=f.second-1, data={})
        last = dict(previous=fingerprint(first), action="request", at=f.second, data={})
        tail = fingerprint(last).encode()

        def events():
            yield f.take("open-event", wire(first))
            yield f.take("request-event", wire(last))

        def original(name, mode):
            self.assertEqual(mode, "rb")
            stream = events() if name == "events" else NS(read=lambda: f.take("digest", tail))
            return nullcontext(f.take(name, stream))

        fake = NS(open=lambda *args: f.take("directory", 7), close=Mock(), O_DIRECTORY=1, O_NOFOLLOW=2)
        self.patch(controller, "os", new=fake)
        self.patch(controller, "directory", return_value=anchor)
        self.patch(journal.Journal, "file", side_effect=original)

        def tail_read():
            self.ctx.site_member["mode"] = "accept"
            try:
                self.assertEqual(controller.flow_tail(self.ctx), last)
            finally:
                if f.trace:
                    fake.close.assert_called_once_with(7)
                else:
                    fake.close.assert_not_called()
                fake.close.reset_mock()

        f.sweep(["directory", "events", "open-event", "request-event", "head", "digest"], tail_read)

    def test_shorter_mandate_before_protected_read(self):
        f, ctx = self.f, self.ctx
        ctx.site_receipt = sha("receipt")
        log = NS(head=sha("driver"))
        archive = dict(mandate=dict(at=f.epoch+99, through=f.epoch+123))
        self.patch(control, "archive_for", return_value=(archive, {}))
        self.patch(control, "membership")
        self.patch(control, "receipt", return_value=ctx.site_receipt)
        self.patch(control, "os", new=NS(getpid=lambda: 10, getppid=lambda: 9))

        def locate(**kwargs):
            f.clock = f.finish
            return Path("/example")

        root = NS(resolve=locate)
        self.patch(control, "Path", return_value=root)
        protected = NS(fact=lambda *args: f.take("member", ctx.site_member))
        with patch.dict(sys.modules, {"intake.sources": protected}):
            for old in (123, 199):
                for at in (122, 123, 124):
                    with self.subTest(old=old, at=at):
                        self.begin(199, old)
                        ctx.site_member.update(pid=10, parent=9, mode="status")
                        f.finish = at
                        if at < 123:
                            control.recheck_read(ctx, log)
                        else:
                            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                                control.recheck_read(ctx, log)
                        self.assertEqual(f.trace, [("member", 122)] if at < 123 else [])

    def test_late_native_result_stops_before_decoding(self):
        f = self.f
        op = self.provider()
        ports = ["task-list", "worker-show", "inbox"]
        decoded = []
        decode = orca.decode

        def capture(raw):
            if raw.startswith(b'{"ok":'):
                decoded.append(f.clock)
            return decode(raw)
        self.patch(orca, "decode", side_effect=capture)
        for index in (1, 2, 3):
            with self.subTest(index=index):
                self.begin()
                decoded.clear()
                f.cross, f.finish = index, 123
                with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                    controller.seal_original(op)
                self.assertEqual(decoded, [122] * (index-1))
                self.assertEqual(f.trace, [(v, 122) for v in ports[:index]])

    def test_processing_must_not_lead_to_a_late_read_or_use(self):
        f = self.f
        op = self.provider()
        sources = ((native_process, "program", 0), (orca.Orca, "task", 1),
                   (validation, "native_prefix", 2), (orca, "check_source_record", 3),
                   (operations.Operation, "result", 5))
        for obj, name, count in sources:
            for at in (122, 123, 124):
                with self.subTest(after=name, at=at):
                    self.begin(199, 123)
                    original = getattr(obj, name)

                    def processed(*args, **kwargs):
                        value = original(*args, **kwargs)
                        f.clock = at
                        return value
                    with patch.object(obj, name, processed):
                        if at < 123:
                            self.assertEqual(controller.seal_original(op), op.terminal)
                        else:
                            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                                controller.seal_original(op)
                    self.assertEqual(len(f.trace), 5 if at < 123 else count)
                    self.assertTrue(all(t < 123 for _, t in f.trace))

    def test_flow_tails_at_authorization_and_acceptance(self):
        f, ctx = self.f, self.ctx
        op = self.provider()
        auth, exe = NS(events=[dict(action="open")]), NS(events=[dict(action="open")])
        self.patch(controller, "ledger", side_effect=lambda ctx, name: nullcontext(
            auth if name == "authority" else exe))
        self.patch(controller, "approved", return_value=op.approval)
        self.patch(controller, "Queue", return_value=op.queue)
        self.patch(control, "guard")
        self.patch(controller, "os", new=NS(open=lambda *args: 7, close=lambda fd: None,
                                           O_DIRECTORY=1, O_NOFOLLOW=2))
        self.patch(controller, "directory", return_value=sha("previous"))
        self.patch(validation, "before", side_effect=AssertionError)
        ctx.runner = Mock(side_effect=AssertionError)
        for action in (validation.ACTION, "restore"):
            for role in ("authority", "executor"):
                for first in (True, False):
                    with self.subTest(action=action, role=role, member=first):
                        self.begin(*((123, 199) if first else (199, 123)))
                        key = sha("previous")
                        req = dict(op.request, action=action, previous=key)
                        row = dict(action="request" if role == "authority" else "sent", at=f.second,
                                   previous=key, data=req if role == "authority" else op.approval)

                        def opened(name, mode):
                            if name == "head":
                                self.fail("late head read")
                            f.clock = 123
                            return nullcontext([wire(row)])

                        with patch.object(journal.Journal, "file", side_effect=opened), \
                                self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                            if role == "authority":
                                controller.authority(ctx, dict(op="authorize", request=req))
                            else:
                                controller.adapter(ctx, dict(op="perform", request=req, approval=op.approval))

    def test_shortening_last_recheck_sticks_to_this_call_only(self):
        f, ctx = self.f, self.ctx
        ctx.site_receipt = sha("receipt")
        other = NS(site_member=dict(at=f.epoch+120, through=f.epoch+199), site_mandate_until=f.epoch+199)
        self.patch(control, "trusted", side_effect=lambda *_:
                   (dict(mandate=dict(through=f.epoch+123)), {}, ctx.site_member))
        self.patch(control, "receipt", return_value=ctx.site_receipt)
        self.begin(199, 199)
        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            with control.reading(ctx):
                control.recheck_read(ctx, NS(head=sha("head")))
                f.clock = 123
                with control.reading(other), site_window.part():
                    f.take("independent", None)
                with site_window.part():
                    f.take("late", None)
        self.assertEqual(f.trace, [("independent", 123)])
        with control.reading(other):
            self.assertEqual(control.read_clock(other), f.epoch+123)

    def test_issued_executor_stops_without_another_attempt_or_terminal(self):
        f, ctx = self.f, self.ctx
        op = self.provider()
        op.terminal = op.finished = None
        self.patch(controller, "executing", side_effect=lambda *args: nullcontext(op))
        self.patch(controller, "supervised_sleep", side_effect=AssertionError)
        self.patch(control, "guard")
        ctx.active = Mock()
        op.write, op.issue, op.wait = Mock(), Mock(side_effect=AssertionError), Mock(side_effect=AssertionError)
        names = ["task-list", "worker-show", "inbox", "mapping-open", "mapping-read"]
        for index in (1, 3, 5):
            with self.subTest(index=index):
                self.begin()
                f.cross, f.finish = index, 123
                with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                    controller.settle(ctx, op.key)
                self.assertEqual(f.trace, [(port, 122) for port in names[:index]])
                op.write.assert_not_called()
                self.assertEqual(op.issued, {"dispatch": f.second})

    def test_original_error_and_conflict_are_not_retried(self):
        f = self.f
        op = self.provider()
        with patch.object(native_process.subprocess, "run", side_effect=TimeoutError) as run, \
                self.assertRaisesRegex(Blocked, "native-read-unavailable"):
            controller.seal_original(op)
        run.assert_called_once()
        self.assertFalse(f.trace)
        saved = self.records["validator.mapping.json"]
        self.records["validator.mapping.json"] = saved + b" "
        with self.assertRaisesRegex(Blocked, "native-original-conflict"):
            controller.seal_original(op)
        self.assertEqual(f.trace, [("task-list", 122), ("worker-show", 122)])
        self.assertEqual(op.items["validator.mapping.json"], sha256(saved))

    def test_sealed_replay_only_uses_the_registered_result(self):
        f = self.f
        op = self.provider()
        record = operations.seal_record(op.terminal, f.second)
        log = NS(events=[dict(action="sealed", at=f.second, data=record)], append=Mock(side_effect=AssertionError))
        self.patch(control, "guard")
        self.patch(controller, "ledger", side_effect=lambda *_: nullcontext(log))
        self.patch(controller, "approved", return_value=op.approval)
        self.patch(controller, "Queue", return_value=op.queue)
        self.patch(controller, "seal_original", side_effect=AssertionError)

        def replay(job, auth, *, final):
            self.assertIs(job, op)
            self.assertIs(auth, log)
            self.assertTrue(final)
            f.take("replay", None)

        self.patch(validation, "verify", side_effect=replay)
        request = dict(op="seal", request=op.key, approval=op.permit)
        for at in (122, 123, 124):
            with self.subTest(at=at):
                self.begin()
                f.cross, f.finish = 1, at
                if at < 123:
                    self.assertEqual(controller.authority(self.ctx, request),
                                     dict(request=op.key, anchor=record["anchor"]))
                else:
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        controller.authority(self.ctx, request)
                self.assertEqual(f.trace, [("replay", 122)])

    def authorized_peer(self):
        f, ctx = self.f, self.ctx
        self.begin(199, 199)
        ctx.policy = dict(expires_at=f.second+1)
        ctx.active = Mock()
        ctx.goal = NS(last=dict(request=sha("checkpoint"), next_at=None))
        ctx.site_receipt = sha("receipt")
        ctx.config = dict(run="run_example", generation=1)
        archive = dict(mandate=dict(at=f.epoch+98, through=f.epoch+199, driver=sha("domain")))
        log = NS(events=[{}, {}, {}, dict(data=dict(at=f.epoch+110))])
        member = ctx.site_member
        member.update(pid=10, parent=9, role="driver", domain=sha("domain"), access=sha("reader"),
                      pin=fingerprint(archive), previous=fingerprint({}), interruption=None, endpoint=sha("ep"),
                      **ctx.config)
        access = dict(pid=11, parent=10, role="authority", order=ctx.anchor, grant=ctx.grant,
                      member=fingerprint(member), receipt=ctx.site_receipt, endpoint=member["endpoint"],
                      access=sha("authority"), at=f.epoch+111, through=f.epoch+199)
        self.patch(control, "os", new=NS(getpid=lambda: 11, getppid=lambda: 10))
        self.patch(control, "archive_for", return_value=(archive, {}))
        self.patch(control, "snapshot", return_value=log)
        self.patch(control, "receipt", return_value=ctx.site_receipt)
        self.patch(control, "fact", side_effect=lambda name: member if name == "member-10" else access)
        return access

    def test_execution_and_goal_do_not_expire_independent_read_rights(self):
        f, ctx = self.f, self.ctx
        access = self.authorized_peer()
        reader = NS(site_member=dict(ctx.site_member, mode="status"), site_mandate_until=ctx.site_mandate_until)
        for goal in (False, True):
            with self.subTest(goal=goal):
                f.clock = 122
                access["through"] = f.epoch + (199 if goal else 123)
                ctx.goal.last["next_at"] = f.epoch+123 if goal else None
                reason = "stale-goal-checkpoint" if goal else control.PAUSED
                with self.assertRaisesRegex(Blocked, reason), controller.acting(ctx, "authority"):
                    f.clock = 123
                    with site_window.part():
                        self.fail("expired execution window")
                with control.reading(reader):
                    self.assertEqual(control.read_clock(reader), f.epoch+123)
        f.clock = 122
        access["member"] = sha("other")
        with self.assertRaisesRegex(Blocked, control.PAUSED), controller.acting(ctx, "authority"):
            self.fail("unrelated member")

    def test_final_guard_must_finish_before_acceptance(self):
        f, ctx = self.f, self.ctx
        access = self.authorized_peer()
        # The final execution check itself can consume the remainder. Stop before
        # returning to acceptance, even when the flow tail has already been read.
        access.update(role="executor", through=f.epoch+123)
        approval = dict(permit=sha("approval"))
        log = NS(events=[dict(action="open")])
        queue = NS(enqueue=Mock(return_value={"accepted": True}))
        self.patch(controller, "ledger", side_effect=lambda *_: nullcontext(log))
        self.patch(controller, "Queue", return_value=queue)
        self.patch(controller, "approved", return_value=approval)
        self.patch(controller, "flow_tail", return_value=dict(action="sent", data=approval))
        self.patch(validation, "before")
        message = dict(op="perform", request=dict(action="restore"), approval=approval)
        for at in (122, 123, 124):
            with self.subTest(final=at):
                f.clock = 122
                ctx.active.reset_mock()
                queue.enqueue.reset_mock()

                def finish(_):
                    if ctx.active.call_count == 2:
                        f.clock = at

                ctx.active.side_effect = finish
                if at < 123:
                    self.assertEqual(controller.adapter(ctx, message), {"accepted": True})
                else:
                    with self.assertRaisesRegex(Blocked, control.PAUSED):
                        controller.adapter(ctx, message)
                self.assertEqual(queue.enqueue.call_count, int(at < 123))

    def test_partial_windows_and_fresh_reentry_do_not_authorize_a_suspended_reader(self):
        from contextvars import copy_context

        f, ctx = self.f, self.ctx
        self.begin()
        with patch.object(ctx, "site_mandate_until", None), self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            with control.bound_reading(ctx):
                self.fail("missing mandate")
        self.begin(199, 199)
        other = NS(site_member=dict(at=f.epoch+100, through=f.epoch+180), site_mandate_until=f.epoch+180)
        with control.reading(ctx):
            def narrow():
                site_window.shorten(ctx, f.epoch+123, control.UNAVAILABLE)
                f.clock = 123
                with control.reading(other):
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE), control.reading(ctx):
                        self.fail("resumed outer deadline")
                with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                    control.read_clock(ctx)
            copy_context().run(narrow)
            self.assertEqual(control.read_clock(ctx), f.epoch+123)

    def test_placement_uses_two_repository_lookups(self):
        f, ctx = self.f, self.ctx
        settings = dict(worktree="example", instance=sha("instance"))
        ctx.config = dict(workers=dict(validator=settings))
        row = dict(id=settings["worktree"], instanceId=settings["instance"], environment=dict(id="local"),
                   hostId="local", isArchived=False, isMainWorktree=False, path="/example/judge",
                   address=dict(environment="local", worktree="id:example"))
        self.patch(orca, "call", return_value={"worktree": row})
        self.patch(orca, "Path", return_value=NS(resolve=lambda **kw: f.take("root", Path(row["path"]))))
        self.patch(orca, "git", side_effect=lambda path, *args: f.take(path.name, "same"))

        def check():
            ctx.site_member["mode"] = "accept"
            self.assertEqual(orca.placement(ctx, "validator")[1], "id:example")
        f.sweep(["root", "judge", "repo"], check)

    def test_executable_verification_precedes_the_command(self):
        f, ctx = self.f, self.ctx
        ctx.config = dict(binaries=dict(orca=sha256(b"example")))
        self.patch(native_process, "os", new=NS(environ={"ORCA_CLI_COMMAND": "/example/orca"},
                                                path=NS(isabs=lambda p: True)))
        self.patch(native_process, "environment", return_value={})
        self.patch(native_process, "subprocess", new=NS(DEVNULL=-3, TimeoutExpired=TimeoutError,
                   run=lambda *args, **opts: f.take("query", NS(stdout=wire(dict(ok=True, result={})), returncode=0))))
        path = NS(name="orca")
        path.resolve = lambda **kw: f.take("path", path)
        self.patch(native_process, "Path", return_value=path)

        def check():
            ctx.site_member["mode"] = "accept"
            chunks = iter([("bytes", b"example"), ("end", b"")])
            reader = NS(read=lambda _: f.take(*next(chunks)))
            path.open = lambda _: f.take("open", nullcontext(reader))
            self.assertEqual(orca.call(ctx, "run-current"), {})
        f.sweep(["path", "open", "bytes", "end", "query"], check)

    def test_no_bootstrap_for_a_linked_reader_missing_both_bounds(self):
        ctx = self.ctx
        del ctx.site_member, ctx.site_mandate_until
        job = NS(ctx=ctx, obtain=Mock(return_value={"registered": True}))
        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            controller.seal_original(job)
        job.obtain.assert_not_called()
        ctx.site_required = False
        with patch.object(control, "now_ms", side_effect=AssertionError):
            self.assertEqual(controller.seal_original(job), {"registered": True})

    def test_first_seal_keeps_the_inclusive_receipt_second(self):
        f, ctx = self.f, self.ctx
        op = self.provider()
        end = controller.receipt_deadline(op)
        cutoff = (end+1-f.second)*1000
        ctx.policy["expires_at"] = end+10
        ctx.active = Mock()
        log = NS(events=[dict(action="open")], append=Mock())
        self.patch(control, "guard")
        self.patch(controller, "ledger", side_effect=lambda *_: nullcontext(log))
        self.patch(controller, "approved", return_value=op.approval)
        self.patch(controller, "Queue", return_value=op.queue)
        request = dict(op="seal", request=op.key, approval=op.permit)
        self.patch(controller.time, "time", side_effect=lambda: f.second+f.clock//1000)

        def obtain(*, verify):
            self.assertTrue(verify)
            with site_window.part():
                f.take("before", None)
            with site_window.part():
                self.fail("started a read beyond the receipt window")

        op.obtain = obtain
        self.begin(cutoff+100, cutoff+100)
        f.clock, f.cross, f.finish = cutoff-1, 1, cutoff
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.authority(ctx, request)
        self.assertEqual(f.trace, [("before", cutoff-1)])
        self.assertEqual([c.args[0] for c in log.append.call_args_list], ["refused"])

    def test_interruption_read_cannot_outlive_the_checked_attachment(self):
        f, ctx = self.f, self.ctx
        initial = dict(pid=9, endpoint=sha("former"))
        last = dict(at=f.second, data=dict(at=f.epoch+117))
        log = NS(head=fingerprint(last), events=[{}, dict(data=dict(member=initial)), {}, last])
        tips = {name: sha(name) for name in ("flow", "stops", "authority", "executor")}
        ctx.site_receipt = log.head
        ctx.site_prefix = tips, f.second, f.epoch+118
        proof = dict(order=ctx.anchor, grant=ctx.grant, receipt=log.head, driver=log.head, tips=tips,
                     run="run_example", generation=1, endpoint=initial["endpoint"], writer=initial["pid"],
                     at=f.epoch+119, original=sha("interruption"))

        def locate(**kw):
            f.clock = f.finish
            return Path("/example")
        self.patch(control, "Path", return_value=NS(resolve=locate))
        protected = NS(fact=lambda *args: f.take("interruption", proof))
        with patch.dict(sys.modules, {"intake.sources": protected}):
            for at in (122, 123, 124):
                with self.subTest(at=at):
                    self.begin(199, 199)
                    ctx.site_member.update(mode="resume", at=f.epoch+120, previous=log.head,
                                           interruption=fingerprint(proof), run=proof["run"], generation=1)
                    ctx.site_attachment = (fingerprint(ctx.site_member), log.head, log.head, f.epoch+121, f.epoch+123)
                    f.finish = at
                    if at < 123:
                        control.interrupted(ctx, tips, log)
                    else:
                        with self.assertRaisesRegex(Blocked, control.PAUSED):
                            control.interrupted(ctx, tips, log)
                    self.assertEqual(f.trace, [("interruption", 122)] if at < 123 else [])

    def test_pending_dispatch_stops_before_completion_without_another_launch(self):
        f = self.f
        op = self.provider()
        op.terminal = op.finished = op.site_seen = None
        op.items = {k: op.items[k] for k in ("spec", "dispatch.json")}
        op.retained_at = {k: f.second for k in op.items}
        op.issue = Mock(side_effect=AssertionError)
        self.responses["task-list"]["tasks"][0].update(status="dispatched", completed_at=None)
        self.responses["worker-show"]["dispatch"].update(status="dispatched", completedAt=None)
        for at in (122, 123, 124):
            with self.subTest(at=at):
                self.begin(123, 123)
                f.cross, f.finish = 2, at
                if at < 123:
                    self.assertIsNone(op.obtain())
                else:
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        op.obtain()
                self.assertEqual(f.trace, [("task-list", 122), ("worker-show", 122)])
                self.assertEqual(op.issued, {"dispatch": f.second})

    def test_a_shorter_projection_cannot_change_the_pinned_member(self):
        f, ctx = self.f, self.ctx
        self.begin(199, 199)
        ctx.config = dict(run="run_example", generation=1)
        old = dict(mandate=dict(at=f.epoch+98, through=f.epoch+199, driver=sha("driver")))
        new = dict(mandate=dict(old["mandate"], through=f.epoch+123))
        log = NS(head=sha("original"))
        ctx.site_member.update(pin=fingerprint(old), domain=sha("driver"), mode="status", previous=log.head,
                               access=sha("access"), pid=10, parent=9, interruption=None,
                               endpoint=sha("endpoint"), role="driver", **ctx.config)
        self.patch(control, "os", new=NS(getpid=lambda: 10, getppid=lambda: 9))
        self.patch(control, "archive_for", return_value=(new, {}))
        self.patch(control, "fact", return_value=ctx.site_member)
        self.patch(control, "receipt", side_effect=AssertionError)
        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            control.recheck_read(ctx, log)
        self.assertEqual(ctx.site_mandate_until, f.epoch+199)
        self.assertEqual(ctx.site_member["pin"], fingerprint(old))

    def test_terminal_revalidation_keeps_the_execution_bound_and_preserves_a_late_append(self):
        f, ctx = self.f, self.ctx
        op = self.provider()
        terminal = op.terminal
        ctx.active = Mock()
        op.obtain = Mock(return_value=terminal)
        op.queue.read_only = False
        self.patch(controller, "ledger", side_effect=lambda *_: nullcontext(op.queue.log))
        self.patch(controller, "Queue", return_value=op.queue)
        self.patch(control, "guard", side_effect=lambda order, role="driver":
                   site_window.shorten(order, f.epoch+123, control.PAUSED))
        self.patch(operations, "raw_file", side_effect=lambda p: f.take(p.name, self.records[p.name]))

        def remember(name, *args):
            f.take(name, None)

        op.queue.log = NS(append=remember)
        names = ["source.json", "validator.mapping.json", "terminal"]
        for index in (1, 2, 3):
            for at in (122, 123, 124):
                with self.subTest(index=index, at=at):
                    self.begin(199, 199)
                    op.finished = op.terminal = op.failure = None
                    f.cross, f.finish = index, at
                    if at == 122:
                        controller.settle(ctx, op.key)
                    else:
                        with self.assertRaisesRegex(Blocked, control.PAUSED):
                            controller.settle(ctx, op.key)
                    committed = at == 122 or index == len(names)
                    self.assertEqual(op.terminal, terminal if committed else None)
                    self.assertEqual([name for name, _ in f.trace], names if committed else names[:index]+["blocked"])

    def test_acceptance_cannot_open_a_new_job_after_processing_expires(self):
        f, ctx = self.f, self.ctx
        op = self.provider()
        queue = operations.Queue(ctx, NS(events=[{"action": "open"}]))
        self.patch(operations, "nonce", side_effect=lambda: f.take("nonce", sha("operation")))
        opened = self.patch(operations, "folder", side_effect=Blocked("reached-job"))
        for at in (122, 123, 124):
            with self.subTest(at=at):
                opened.reset_mock()
                self.begin()
                f.cross, f.finish = 1, at
                reason = "reached-job" if at < 123 else control.UNAVAILABLE
                with self.assertRaisesRegex(Blocked, reason), control.reading(ctx):
                    queue.enqueue(op.request, op.approval)
                self.assertEqual(opened.call_count, int(at < 123))
                self.assertFalse(queue.jobs)
