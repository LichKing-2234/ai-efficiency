"""Atomic and compound driver reads. All ports and times here are synthetic."""
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from delivery_support import sha
from delivery import field_port, flow, journal, operations, orca, peers, private_order, public_baseline, site_window
from delivery import site_control as control, site_validation as validation
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import wire


class ReadSequence(unittest.TestCase):
    epoch = 1735689600000
    second = epoch // 1000
    limits = ((123, 199), (199, 123), (123, 123))

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.ctx = NS(root=Path("/example/order"), home=Path("/example/native"), repo=Path("/example/repo"),
                      anchor=sha("order"), grant=sha("grant"), site_required=True,
                      policy=dict(expires_at=self.second), active=Mock(side_effect=AssertionError))
        self.patch(control, "now_ms", side_effect=lambda: self.epoch + self.clock)
        self.begin(123, 199)

    def patch(self, obj, name, **kw):
        return self.stack.enter_context(patch.object(obj, name, **kw))

    def begin(self, member, mandate):
        self.ctx.site_member = dict(mode="status", at=self.epoch + 99, through=self.epoch + member)
        self.ctx.site_mandate_until = self.epoch + mandate
        self.clock, self.trace = 122, []
        self.cross, self.finish = None, 122

    def take(self, name, value):
        self.trace.append((name, self.clock))
        if self.cross == len(self.trace):
            self.clock = self.finish
        return value

    def sweep(self, names, call):
        # Index 0 expires before the first read. Later indices expire in flight.
        for member, mandate in self.limits:
            for index in range(len(names) + 1):
                for at in (122, 123, 124):
                    with self.subTest(member=member, mandate=mandate, index=index, at=at):
                        self.begin(member, mandate)
                        self.cross, self.finish = index, at
                        if not index:
                            self.clock = at
                        if at < 123:
                            call()
                        else:
                            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                                call()
                        expected = names if at < 123 else names[:index]
                        self.assertEqual(self.trace, [(name, 122) for name in expected])
                        self.ctx.active.assert_not_called()

    def worker(self, action=validation.ACTION, attempt=1):
        ctx, at = self.ctx, self.second
        ctx.actor, ctx.check = lambda action: sha("actor"), fingerprint
        ctx.policy = dict(issuer=sha("issuer"), issued_at=at-2, expires_at=at+60)
        args = dict(measurements=[sha("measurement")], acceptance={}) if action == validation.ACTION else {}
        request = dict(action=action, scope=dict(lane=control.LANE, attempt=attempt), arguments=args, until=None)
        approval = dict(request=fingerprint(request), actor=sha("actor"), issuer=sha("issuer"),
                        decision="authorize", method="policy", issued_at=at-1, expires_at=at+59, evidence=sha("ev"))
        accepted = dict(request=fingerprint(request), approval=sha256(wire(approval)), actor=sha("actor"),
                        operation=sha("operation-" + action), at=at)
        row = dict(request=request, accepted=accepted, approval=approval)
        self.patch(operations, "directory", return_value=sha("location"))
        queue = NS(ctx=ctx, jobs={}, read_only=True)
        op = operations.Operation(queue, row)
        op.issued["dispatch"] = at
        return op

    def test_rebuilding_a_registered_dispatch_reopens_every_item(self):
        op = self.worker()
        assignment = dict(task="task_example", dispatch="ctx_example", opened=self.second,
                          created_at="2025-01-01 00:00:00.100", dispatched_at="2025-01-01 00:00:00.101",
                          previous_seal=self.second-1)
        raw = {"spec": validation.spec(op), "issued.json": op.fence(), "dispatch.json": wire(assignment)}
        row = dict(request=op.request, approval=op.approval, accepted=op.ack)
        events = [dict(action="open", at=self.second-1), dict(action="accepted", data=row, at=self.second)]
        for name, value in raw.items():
            issued = name == "issued.json"
            item = "dispatch" if issued else dict(name=name, anchor=sha256(value))
            data = dict(request=op.key, operation=op.operation, value=item)
            events.append(dict(action="issued" if issued else "retained", data=data, at=self.second))
        self.patch(control, "snapshot", return_value=NS(events=events))
        self.patch(operations, "raw_file", side_effect=lambda p: self.take(p.name, raw[p.name]))

        def rebuild():
            queue, _ = validation.history(self.ctx, auth=NS(events=[]))
            self.assertTrue(queue.read_only)
            self.assertIsNone(queue.last.terminal)
            self.assertEqual(queue.last.items["dispatch.json"], sha256(raw["dispatch.json"]))
        self.sweep(list(raw), rebuild)

    def test_terminal_source_and_mapping_are_two_reads(self):
        op = self.worker()
        mapping = dict(dispatch=dict(taskId="task_example", id="ctx_example", status="completed",
                                     completedAt="2025-01-01T00:00:00.110Z"))
        source = dict(taskId="task_example", dispatchId="ctx_example", mapping=sha256(wire(mapping)),
                      received_at=self.second)
        raw = {"validator.mapping.json": wire(mapping), "source.json": wire(source)}
        terminal = dict(request=op.key, approval=op.permit, actor=op.ack["actor"],
                        worker="00000000-0000-4000-8000-000000000001",
                        started_at=self.second, at=self.second, data=dict(source=source),
                        outcome="done", evidence=sha("evidence"))
        op.site_seen = self.epoch + 120
        op.retained_at["validator.done.json"] = self.second
        op.items = {name: sha256(value) for name, value in raw.items()}
        self.patch(operations, "raw_file", side_effect=lambda p: self.take(p.name, raw[p.name]))

        def replay():
            op.terminal = op.finished = None
            with control.reading(self.ctx):
                op.apply("terminal", terminal, self.second)
        self.sweep(["source.json", "validator.mapping.json"], replay)

    def test_previous_workers_in_dispatch_proof(self):
        op, ctx = self.worker(), self.ctx

        def actor(i):
            return f"00000000-0000-4000-8000-{i:012d}"

        ctx.config = dict(coordinator=actor(0), field_actors={}, run="run_example")
        ctx.order, ctx.isolation = dict(authority=sha("authority")), dict(inspector=sha("inspector"))
        settings = dict(agent="example", worktree="example", model="example", effort="high", instance=sha("new"))
        runtime = dict(source="admitted", model=settings["model"], effort=settings["effort"])
        task = dict(id="task_example", dispatch_id="ctx_example", created_at="2025-01-01 00:00:00.100",
                    assignee_handle="structworker_" + actor(1))
        dispatch = dict(id=task["dispatch_id"], taskId=task["id"], runId=ctx.config["run"],
                        assigneeHandle=task["assignee_handle"], processIncarnation="structured:" + actor(1),
                        hostScope=dict(kind="local", hostId="local"), dispatchedAt="2025-01-01 00:00:00.101")
        show = dict(dispatch=dispatch, coordinatedFrom=None,
                    worker=dict(dispatchId=dispatch["id"], worktreeId=settings["worktree"],
                                agentTerminalHandle=task["assignee_handle"],
                                startOptions=dict(agent=settings["agent"], runtime=runtime)),
                    terminalResource=dict(terminalHandle=task["assignee_handle"], worktreeId=settings["worktree"],
                                          endpointIncarnation=dispatch["processIncarnation"]))
        raws = {}
        for i, action in enumerate(("review-first", "review-second"), 2):
            old = self.worker(action=action, attempt=0)
            old.queue = op.queue
            source = wire(dict(taskId=f"task_{i}", dispatchId=f"ctx_{i}", session=actor(i)))
            raws[old.path] = (action, source)
            old.items["source.json"] = sha256(source)
            op.queue.jobs[old.key] = old
        op.queue.jobs[op.key] = op

        def read(path):
            self.assertEqual(path.name, "source.json")
            return self.take(*raws[path.parent])
        self.patch(operations, "raw_file", side_effect=read)
        self.patch(orca, "time", time=lambda: self.second)

        def check():
            with control.reading(ctx):
                orca.Orca(op).dispatch_proof(task, show, settings, self.second-1)
        self.sweep(["review-first", "review-second"], check)

    def test_guard_inputs_in_the_last_recheck(self):
        ctx = self.ctx
        ctx.checkout, ctx.location = sha("repo"), sha("location")
        values = {name: wire(dict(item=name)) for name in ("flow.json", "field.json", "requirement.json")}
        ctx.inputs = {name: sha256(raw) for name, raw in values.items()}
        self.patch(private_order, "program", return_value="example")
        self.patch(private_order, "directory", return_value=ctx.location)
        self.patch(private_order, "checkout_gitdir", return_value=ctx.repo)
        self.patch(private_order, "checkout_identity", return_value=ctx.checkout)
        self.patch(private_order, "raw_file", side_effect=lambda path: self.take(path.name, values[path.name]))

        def check():
            with control.reading(ctx):
                private_order.PrivateOrder.guard(ctx)
        self.sweep(list(values), check)

    def test_measurement_binds_each_public_original(self):
        ctx, stamp = self.ctx, self.second
        scope = dict(lane=control.LANE, environment=sha("env"), fixture=sha("fixture"),
                     candidate="c"*40, index=sha("index"), image=sha("image"))
        baseline = dict(platform="linux/arm64", executor=sha("executor"), case="case", step="step")
        request = dict(action="inspect-promotion", scope=scope, arguments=dict(baseline=baseline))
        approval = dict(expires_at=stamp+1)
        accepted = dict(request=fingerprint(request), approval=sha256(wire(approval)), operation=sha("operation"),
                        actor=sha("actor"), at=stamp)
        job = field_port.FieldJob(ctx.root, ctx.repo, request, approval, accepted, {})
        common = dict(request=accepted["request"], operation=accepted["operation"], at=stamp, instance=sha("instance"),
                      environment=scope["environment"], fixture=scope["fixture"])
        raw = {
            "original": wire(dict(key=accepted["request"])),
            "runtime.json": wire(dict(common, source="colima-inspect", commit=scope["candidate"],
                                      platform=baseline["platform"], index=scope["index"], image=scope["image"])),
            "probe.json": wire(dict(common, source="read-only-probe", executor=baseline["executor"],
                                    case="case", step="step", actual=200)),
            "saves.json": wire(dict(common, source="business-save-audit", since=stamp, attempts=0,
                                    committed=0, before=sha("state"), after=sha("state"))),
        }
        comparison = {key: sha256(raw[key + ".json"]) for key in ("runtime", "probe", "saves")}
        result = dict(accepted, started_at=stamp, outcome="done", evidence=sha256(raw["original"]),
                      data=dict(comparison=dict(comparison, actual=200), observed_at=stamp))
        self.patch(flow, "directory", return_value=sha("location"))

        def read(path):
            return self.take(path.name, raw[path.name])
        self.patch(flow, "raw_file", side_effect=read)
        self.patch(public_baseline, "raw_file", side_effect=read)

        def verify():
            with control.reading(ctx):
                field_port.field_result(job, result)
        self.sweep(list(raw), verify)

    def test_loaded_journal_ready_and_head_are_separate(self):
        entry = dict(action="open", at=self.second, data={}, previous=sha("first"))
        head = fingerprint(entry)
        raw = {"ready.json": wire(dict(flow=head)), "head": head.encode()}
        log = NS(events=[entry], head=head, load=lambda: self.take("events", None))
        fake = NS(O_DIRECTORY=1, O_NOFOLLOW=2, open=Mock(return_value=7), close=Mock(),
                  listdir=lambda fd: ["head", "events"])
        self.patch(control, "os", new=fake)
        self.patch(control, "directory", return_value=entry["previous"])
        self.patch(control, "Journal", return_value=log)
        self.patch(control, "raw_file", side_effect=lambda path: self.take(path.name, raw[path.name]))

        def fetch():
            with control.reading(self.ctx):
                self.assertIs(control.snapshot(self.ctx, "flow"), log)
        self.sweep(["events", "ready.json", "head"], fetch)
        self.assertEqual(fake.open.call_count, fake.close.call_count)

    def test_in_memory_history_needs_no_additional_port(self):
        auth, queue = NS(events=[]), NS(jobs={})
        with patch.object(control, "snapshot", side_effect=AssertionError), \
                patch.object(control, "now_ms", side_effect=AssertionError):
            self.assertEqual(validation.history(self.ctx, queue=queue, auth=auth), (queue, auth))

    def test_arithmetic_does_not_require_new_reads(self):
        for separate in (False, True):
            self.clock = 122
            calls = []
            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                with control.reading(self.ctx):
                    calls.append(1)
                    self.clock = 123
                    if not separate:
                        calls.append(2)
                if separate:
                    with control.reading(self.ctx):
                        calls.append(2)
            self.assertEqual(calls, [1] if separate else [1, 2])

    def test_record_and_tail_are_distinct_even_under_lock(self):
        entry = dict(action="open", previous=sha("first"), at=self.second, data={})

        def read(name, mode):
            self.assertEqual(mode, "rb")
            if name == "events":
                stream = Mock()
                stream.__iter__ = lambda _: iter([self.take("event", wire(entry))])
            else:
                self.assertEqual(name, "head")
                stream = NS(read=lambda: self.take("head", fingerprint(entry).encode()))
            return nullcontext(stream)

        def load():
            log = journal.Journal(0, entry["previous"])
            log.file = read
            with control.reading(self.ctx):
                log.load()
            self.assertEqual(log.events, [entry])
        self.sweep(["event", "head"], load)

    def test_a_late_read_is_not_decoded_or_compared(self):
        op = self.worker()
        op.items["spec"] = sha("expected")
        self.patch(operations, "raw_file", side_effect=lambda path: self.take(path.name, b"different"))
        for at in (122, 123, 124):
            self.begin(123, 199)
            self.cross, self.finish = 1, at
            reason = "native-original-conflict" if at < 123 else control.UNAVAILABLE
            with patch.object(operations, "sha256", wraps=sha256) as compare, self.assertRaisesRegex(Blocked, reason):
                op.read("spec")
            self.assertEqual(compare.call_count, int(at < 123))
            self.assertEqual(self.trace, [("spec", 122)])
            self.assertEqual(op.items, {"spec": sha("expected")})

    def test_expiry_while_comparing_stops_the_next_read(self):
        op = self.worker()
        op.items = {name: sha256(name.encode()) for name in ("spec", "dispatch.json")}
        self.patch(operations, "raw_file", side_effect=lambda p: self.take(p.name, p.name.encode()))

        def compare(value):
            if value == b"spec":
                self.clock = 123
            return sha256(value)

        with patch.object(operations, "sha256", side_effect=compare), \
                self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            with control.reading(self.ctx):
                op.read("spec")
                op.read("dispatch.json")
        self.assertEqual(self.trace, [("spec", 122)])

    def test_pinned_limit_survives_reentry_and_resets_on_failure(self):
        other = NS(site_member=dict(at=self.epoch+123, through=self.epoch+150), site_mandate_until=self.epoch+200)
        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            with control.reading(self.ctx):
                self.clock = 123
                with control.reading(other), site_window.part():
                    self.take("other", None)
                self.ctx.site_member = dict(self.ctx.site_member, through=self.epoch+150)
                with control.bound_reading(self.ctx):
                    self.take("stale", None)
        self.assertEqual(self.trace, [("other", 123)])
        with patch.object(control, "now_ms", side_effect=AssertionError), control.bound_reading(NS()):
            with site_window.part():
                pass

    def test_new_shorter_mandate_applies_inside_last_receipt(self):
        ctx = self.ctx
        ctx.site_receipt = sha("receipt")
        log = NS(head=sha("head"))
        archive = dict(mandate=dict(through=self.epoch+123))

        def receive(order, *args, until):
            self.assertEqual(until, self.epoch+123)
            for item in ("ready", "request"):
                with control.bound_reading(order):
                    self.take(item, None)
            return ctx.site_receipt

        for at in (122, 123, 124):
            self.begin(199, 199)
            self.cross, self.finish = 1, at
            with patch.object(control, "trusted", return_value=(archive, {}, ctx.site_member)), \
                    patch.object(control, "receipt", side_effect=receive):
                if at < 123:
                    control.recheck_read(ctx, log)
                else:
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        control.recheck_read(ctx, log)
                self.assertEqual(self.trace, [("ready", 122)] + ([("request", 122)] if at < 123 else []))

    def test_manifest_reads_and_independent_bytes(self):
        child = wire(dict(schemaVersion=2, config=dict(digest=sha("config")), layers=[]))
        index = wire(dict(schemaVersion=2, manifests=[dict(platform=dict(os="linux", architecture="arm64"),
                                                          digest=sha256(child), size=len(child))]))
        data = {"previous-index.oci": index, "previous-manifest.oci": child}
        baseline = dict(image=sha256(child), index=sha256(index), platform="linux/arm64")
        self.patch(public_baseline, "raw_file", side_effect=lambda p: self.take(p.name, data[p.name]))

        def check():
            with control.reading(self.ctx):
                public_baseline.verify_manifest(self.ctx.root, baseline)
        self.sweep(list(data), check)
        with patch.object(control, "now_ms", side_effect=AssertionError):
            public_baseline.verify_manifest_bytes(index, child, baseline)

    def test_bound_file_checks_before_open_and_before_decoding(self):
        raw = wire(dict(example=1))
        fake = NS(O_RDONLY=1, O_NOFOLLOW=2, O_NONBLOCK=4,
                  open=lambda *args: self.take("open", 7),
                  fdopen=lambda fd, mode: nullcontext(NS(fileno=lambda: fd,
                      read=lambda *args: self.take("read", raw))))
        for module in (flow, peers):
            with self.subTest(module=module.__name__), patch.object(module, "os", new=fake), \
                    patch.object(module, "private", return_value=NS(st_size=len(raw))):
                def check():
                    with control.reading(self.ctx):
                        if module is flow:
                            self.assertEqual(flow.raw_file(self.ctx.root / "input"), raw)
                        else:
                            item = peers.original(self.ctx.root, "validator.mapping.json", sha256(raw))
                            self.assertEqual(item, {"example": 1})
                self.sweep(["open", "read"], check)

    def test_reattachment_retains_its_shorter_bound_only_for_its_prefix(self):
        ctx, head = self.ctx, sha("driver")
        ctx.site_receipt = sha("receipt")
        for wake in (False, True):
            for at in (122, 123, 124):
                with self.subTest(wake=wake, at=at):
                    self.begin(199, 199)
                    ctx.site_member["mode"] = "resume"
                    ctx.goal = NS(last=dict(next_at=self.epoch+123 if wake else None))
                    ctx.site_attachment = (fingerprint(ctx.site_member), ctx.site_receipt, head,
                                           self.epoch+110, self.epoch+(150 if wake else 123))
                    reason = "stale-goal-checkpoint" if wake else control.PAUSED
                    self.clock = at
                    expected = nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, reason)
                    with expected, control.reattaching(ctx, head), control.bound_reading(ctx):
                        self.take("driver", None)
                    self.assertEqual(len(self.trace), int(at < 123))
                    # A separate status reader needs no attachment or execution lease.
                    reader = NS(site_member=dict(ctx.site_member, mode="status"),
                                site_mandate_until=ctx.site_mandate_until)
                    with control.reading(reader):
                        self.assertEqual(control.read_clock(reader), self.epoch + at)

    def test_fixed_reader_gate_before_port_and_before_decode(self):
        op = self.worker()
        self.patch(validation, "environment", side_effect=lambda name: self.take("prepare", {}))
        body = validation.response_bytes(dict(example=1), True)
        reply = NS(returncode=0, stdout=body, stderr=b"")
        self.patch(validation, "subprocess", new=NS(SubprocessError=RuntimeError,
                   run=lambda *args, **kw: self.take("port", reply)))

        def check():
            with control.reading(self.ctx):
                self.assertEqual(validation.read_original(op, None), dict(example=1))
        self.sweep(["prepare", "port"], check)
