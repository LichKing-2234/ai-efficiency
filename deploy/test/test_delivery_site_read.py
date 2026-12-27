"""Exercise the post-admission read boundaries in memory, without a controller or a validator process."""
import unittest
from contextlib import ExitStack, contextmanager
from copy import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from delivery_support import sha
from delivery import site_control as control, site_validation as validation
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import wire


class Reached(Exception):
    """The next read would start here. Never open an external port."""


class ReadWindow(unittest.TestCase):
    second = 1704067200
    deadline = second * 1000 + 800

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(control, "now_ms", side_effect=lambda: self.now))
        self.ctx = ctx = SimpleNamespace(site_required=True, anchor=sha("order"), grant=sha("grant"),
            site_receipt=fingerprint("receipt"), config=dict(run="run_example", generation=1),
            field=dict(prepare=dict(freeze=dict(inspector=fingerprint("inspector")))),
            policy=dict(expires_at=self.second), active=Mock(side_effect=AssertionError))
        self.auth = SimpleNamespace(events=[])
        self.queue = SimpleNamespace(ctx=ctx, authority=self.auth)
        self.op = op = SimpleNamespace(ctx=ctx, queue=self.queue, action=validation.ACTION, key=fingerprint("request"),
            permit=fingerprint("permit"), operation=fingerprint("operation"), terminal=None,
            request=dict(action=validation.ACTION), args=dict(measurements=[fingerprint("A")], acceptance={}),
            items={"dispatch.json": fingerprint("dispatch")}, read=Mock(side_effect=Reached("local")),
            retain=Mock(side_effect=AssertionError))
        self.queue.jobs, self.queue.last = {op.key: op}, op
        self.measure = self.stack.enter_context(patch.object(validation, "measurement", return_value=(
            SimpleNamespace(), dict(at=self.second-1), fingerprint("instance"))))
        self.fact = self.stack.enter_context(patch.object(control, "fact", side_effect=Reached("host")))
        self.private = self.stack.enter_context(patch.object(validation, "read_original", side_effect=Reached("original")))
        self.snapshot = self.stack.enter_context(patch.object(control, "snapshot", side_effect=Reached("ledger")))
        self.start("member")

    def start(self, first):
        self.now = self.deadline - 1
        self.ctx.site_member = dict(at=self.deadline-100, mode="status",
                                    through=self.deadline if first == "member" else self.deadline+100)
        self.ctx.site_mandate_until = self.deadline if first == "mandate" else self.deadline+100
        for reader in (self.measure, self.fact, self.private, self.snapshot, self.op.read):
            reader.reset_mock()

    def cases(self):
        for first in ("member", "mandate"):
            for delta in (-1, 0, 1):
                self.start(first)
                yield first, self.deadline + delta

    def gate(self, at, next_read):
        if at < self.deadline:
            return self.assertRaisesRegex(Reached, next_read)
        return self.assertRaisesRegex(Blocked, control.UNAVAILABLE)

    def replay(self):
        validation.replay(self.ctx, self.queue, self.auth, status=True)

    def test_each_measurement_return_must_precede_the_next_read(self):
        for first, at in self.cases():
            with self.subTest(first=first, at=at):
                def finish(*args):
                    self.now = at
                    return self.measure.return_value

                self.measure.side_effect = finish
                with self.gate(at, "host"):
                    validation.lookup(self.op)
                self.assertEqual(self.fact.call_count, int(at < self.deadline))
                if self.fact.called:
                    self.fact.assert_called_with("assignment-" + self.op.key[7:])
                self.private.assert_not_called()
                self.ctx.active.assert_not_called()

    def test_assignment_in_flight_does_not_open_the_next_original(self):
        op, ctx = self.op, self.ctx
        task = dict(run_id=ctx.config["run"], created_by_run_generation=1, task_title="AE " + op.key[7:],
                    status="dispatched", spec=validation.spec(op).decode())
        record = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt, request=op.key,
                      operation=op.operation, inspector=ctx.field["prepare"]["freeze"]["inspector"],
                      task=task, show=dict(dispatch=dict(status="dispatched")))
        for first, at in self.cases():
            with self.subTest(first=first, at=at):
                def assignment(name):
                    self.assertEqual(name, "assignment-" + op.key[7:])
                    self.now = at
                    return record

                self.fact.side_effect = assignment
                with self.gate(at, "local"):
                    self.replay()
                self.fact.assert_called_once()
                self.assertEqual(op.read.call_count, int(at < self.deadline))
                self.private.assert_not_called()
                op.retain.assert_not_called()

    def test_consumption_witness_before_and_during_read(self):
        op = self.op
        assigned = dict(created_at="2024-01-01 00:00:00.100", dispatched_at="2024-01-01 00:00:00.123")
        value = dict(at=self.second*1000+700, reportPath="/example/report", report={})
        clocks = dict(task="2024-01-01T00:00:00.700Z")
        op.site_seen = self.deadline-20
        done = wire({"from": "example", "payload": dict(reportPath=value["reportPath"], outcome="succeeded")})
        op.items = {"task.json": fingerprint("task"), "validator.mapping.json": fingerprint("mapping"),
                    "validator.done.json": sha256(done)}
        original = dict(order=op.ctx.anchor, grant=op.ctx.grant, request=op.key, assignment=fingerprint(assigned),
                        result=fingerprint(value), report=sha256(wire(value["report"])), task=op.items["task.json"],
                        mapping=op.items["validator.mapping.json"], message=op.items["validator.done.json"],
                        original=fingerprint("host"))
        for during in (False, True):
            for first, at in self.cases():
                with self.subTest(first=first, at=at):
                    def read(name):
                        self.assertEqual(name, "validator.done.json")
                        if not during:
                            self.now = at
                        return done

                    def witness(name):
                        self.assertEqual(name, "completion-" + op.key[7:])
                        self.now = at
                        return original

                    op.read.side_effect, self.fact.side_effect = read, witness
                    if at < self.deadline:
                        validation.completion(op, assigned, clocks, value, False)
                    else:
                        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                            validation.completion(op, assigned, clocks, value, False)
                    self.assertEqual(self.fact.call_count, int(during or at < self.deadline))
                    op.retain.assert_not_called()

        op.items["site-consumption.json"] = sha256(wire(original))
        op.read.side_effect = lambda name: done
        self.fact.side_effect = lambda name: original
        for first, at in self.cases():
            with self.subTest(first=first, at=at, registered=True):
                def compare(name, raw):
                    self.assertEqual((name, raw), ("site-consumption.json", wire(original)))
                    self.now = at

                op.retain.reset_mock()
                op.retain.side_effect = compare
                if at < self.deadline:
                    validation.completion(op, assigned, clocks, value, False)
                else:
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        validation.completion(op, assigned, clocks, value, False)
                op.retain.assert_called_once()

    def test_membership_must_cover_the_first_read_and_cannot_be_switched(self):
        for change in ("future", "expired", "mandate", "absent"):
            with self.subTest(change=change):
                self.start("member")
                if change == "future":
                    self.ctx.site_member["at"] = self.deadline
                elif change == "expired":
                    self.now = self.deadline
                elif change == "mandate":
                    self.ctx.site_mandate_until = self.now
                else:
                    del self.ctx.site_member
                with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                    self.replay()
                self.measure.assert_not_called()
                self.fact.assert_not_called()
                self.private.assert_not_called()

    def test_partial_replay_and_reentry_do_not_fabricate_a_dispatch(self):
        self.op.items.clear()
        for _ in range(2):
            self.replay()
        self.fact.assert_not_called()
        self.private.assert_not_called()
        self.op.retain.assert_not_called()
        self.ctx.active.assert_not_called()

    def test_an_independent_reader_cannot_extend_a_suspended_read(self):
        # Interleave two already bound contexts on the same immutable request.
        other = copy(self.op)
        other.ctx, other.queue = copy(self.ctx), copy(self.queue)
        other.ctx.site_member = dict(self.ctx.site_member, at=self.deadline, through=self.deadline+50)
        other.queue.ctx, other.queue.jobs, other.queue.last = other.ctx, {other.key: other}, other

        def overlap(queue, auth, request):
            if queue is self.queue:
                self.now = self.deadline
                with self.assertRaisesRegex(Reached, "host"):
                    validation.lookup(other)
            return self.measure.return_value

        self.measure.side_effect = overlap
        with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
            validation.lookup(self.op)
        self.fact.assert_called_once_with("assignment-" + other.key[7:])
        self.private.assert_not_called()
        self.op.retain.assert_not_called()

    def test_authority_snapshot_cannot_open_the_next_ledger_after_expiry(self):
        for path in ("closed", "before", "lookup"):
            for first, at in self.cases():
                with self.subTest(first=first, at=at):
                    def authority(ctx, name):
                        self.assertIs(ctx, self.ctx)
                        if name == "executor":
                            raise Reached("ledger")
                        self.assertEqual(name, "authority")
                        self.now = at
                        return self.auth

                    self.snapshot.side_effect = authority
                    self.queue.authority = None
                    with self.gate(at, "host" if path == "lookup" else "ledger"):
                        if path == "closed":
                            validation.closed(self.ctx, {})
                        elif path == "before":
                            validation.before(self.ctx, self.op.request)
                        else:
                            validation.lookup(self.op)
                    self.assertEqual(self.snapshot.call_count, 1 + int(at < self.deadline and path != "lookup"))
                    if at >= self.deadline:
                        self.measure.assert_not_called()
                        self.fact.assert_not_called()

    def test_recheck_is_not_an_extension_of_the_original_window(self):
        log = SimpleNamespace(head=fingerprint("driver"))
        for during in ("trusted", "receipt"):
            for first, at in self.cases():
                with self.subTest(first=first, at=at):
                    def trusted(ctx, mode, previous):
                        self.assertEqual((ctx, mode, previous), (self.ctx, "status", log.head))
                        if during == "trusted":
                            self.now = at
                        return dict(mandate=dict(through=ctx.site_mandate_until)), {}, ctx.site_member

                    def receipt(ctx, *args, until):
                        self.assertEqual(until, self.deadline)
                        self.now = at
                        return ctx.site_receipt

                    with patch.object(control, "trusted", trusted), patch.object(control, "receipt", side_effect=receipt) as read:
                        if at < self.deadline:
                            control.recheck_read(self.ctx, log)
                        else:
                            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                                control.recheck_read(self.ctx, log)
                        self.assertEqual(read.call_count, int(during == "receipt" or at < self.deadline))
                    self.ctx.active.assert_not_called()

    def test_lookup_reads_registered_bytes_only_in_the_current_window(self):
        op = self.op
        assigned = dict(task="task_example", dispatch="ctx_example", created_at="2024-01-01 00:00:00.100",
                        dispatched_at="2024-01-01 00:00:00.123", previous_seal=self.second-1, opened=self.second)
        op.issued = dict(dispatch=self.second)
        saved = {"dispatch.json": wire(assigned),
                 "completion.json": wire(dict(source="task", clock="2024-01-01T00:00:00.610Z"))}
        op.items = {name: sha256(raw) for name, raw in saved.items()}
        op.items["spec"] = sha256(validation.spec(op))
        op.retained_at = dict.fromkeys(saved, self.second)
        op.site_seen = None
        with patch.object(validation, "assignment", return_value=assigned):
            for first, at in self.cases():
                with self.subTest(first=first, at=at):
                    def read(name):
                        if name == "dispatch.json":
                            self.now = at
                        return saved[name]

                    op.read.side_effect = read
                    with self.gate(at, "original"):
                        validation.lookup(op)
                    self.assertEqual([c.args[0] for c in op.read.call_args_list],
                                     list(saved) if at < self.deadline else ["dispatch.json"])
                    self.assertEqual(self.private.call_count, int(at < self.deadline))
                    op.retain.assert_not_called()

    def test_late_locate_or_reopen_reply_cannot_be_used_or_retained(self):
        op = self.op
        for prior in (None, sha("saved")):
            for first, at in self.cases():
                with self.subTest(first=first, at=at):
                    if prior:
                        raw = wire(dict(receipt=prior))
                        op.items[validation.ITEM] = sha256(raw)
                        op.read.side_effect = lambda name: raw

                    def reader(job, wanted):
                        self.assertIs(job, op)
                        self.assertEqual(wanted, prior)
                        self.now = at
                        return {}  # A partial reply, never a valid result.

                    self.private.side_effect = reader
                    with patch.object(validation, "assignment", return_value={}), \
                            patch.object(validation, "native_prefix", return_value=(0, {})), \
                            patch.object(validation, "identity", side_effect=Reached("use")), self.gate(at, "use"):
                        validation.lookup(op, retain=True)
                    self.private.assert_called_once()
                    op.retain.assert_not_called()

    def test_interrupted_reader_conflicts_and_no_retry(self):
        for reason in (validation.PENDING, validation.CHANGED):
            with self.subTest(reason=reason):
                self.start("member")
                self.fact.side_effect = Blocked(reason)
                with self.assertRaisesRegex(Blocked, reason):
                    self.replay()
                self.fact.assert_called_once()
                self.op.read.assert_not_called()
                self.private.assert_not_called()
                self.op.retain.assert_not_called()

    def test_custody_recheck_respects_the_current_member_even_before_loading_its_replacement(self):
        log = SimpleNamespace(head=sha("driver"))
        self.ctx.order = dict(lane=control.LANE)
        self.ctx.requirement = {}
        self.ctx.root = Path("/example")
        for first, at in self.cases():
            with self.subTest(first=first, at=at, port="guard"):
                self.ctx.guard = lambda: setattr(self, "now", at)
                with patch.object(control, "raw_file", side_effect=Reached("local")) as read, self.gate(at, "local"):
                    control.recheck_read(self.ctx, log)
                self.assertEqual(read.call_count, int(at < self.deadline))
                self.fact.assert_not_called()

        for port in ("order", "member"):
            for first, at in self.cases():
                with self.subTest(port=port, first=first, at=at):
                    def originals(ctx):
                        self.now = at
                        return {}

                    def archive(ctx):
                        self.now = at
                        return dict(mandate=dict(through=ctx.site_mandate_until)), {}

                    stub = ("originals", originals) if port == "order" else ("archive_for", archive)
                    with patch.object(control, *stub), self.gate(at, "host"):
                        control.recheck_read(self.ctx, log)
                    self.assertEqual(self.fact.call_count, int(at < self.deadline))
                    if self.fact.called:
                        self.assertTrue(self.fact.call_args.args[0].startswith(port + "-"))

    def test_crossing_while_opening_the_executor_stops_before_reconstructing_its_files(self):
        from delivery import controller

        for first, at in self.cases():
            with self.subTest(first=first, at=at):
                self.ctx.internal = set()

                @contextmanager
                def ledger(ctx, name):
                    if name == "executor":
                        self.now = at
                    yield SimpleNamespace(head=sha(name), events=[dict(action="open", at=self.second,
                                                                      previous=sha("start"), data={})])

                with patch.object(controller, "ledger", ledger), \
                        patch.object(controller, "Queue", side_effect=Reached("files")) as queue, \
                        self.gate(at, "files"):
                    controller.checkpoint(self.ctx, {}, entering=True, status=True)
                self.assertEqual(queue.call_count, int(at < self.deadline))
                self.assertIsNone(self.ctx.site_prefix)

    def test_memory_only_inputs_preserve_their_own_authority(self):
        for first, at in self.cases():
            with self.subTest(first=first, at=at):
                self.now = at
                if at < self.deadline:
                    validation.before(self.ctx, self.op.request, queue=self.queue, auth=self.auth)
                else:
                    with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        validation.before(self.ctx, self.op.request, queue=self.queue, auth=self.auth)
                self.assertEqual(self.measure.call_count, int(at < self.deadline))
                self.snapshot.assert_not_called()
                self.ctx.active.assert_not_called()

    def test_unrelated_and_ordinary_paths_do_not_consume_a_site_read(self):
        self.now = self.deadline + 1
        validation.before(self.ctx, {"action": "provision"})
        self.ctx.site_required = False
        validation.before(self.ctx, self.op.request)
        control.recheck_read(self.ctx, None)
        self.snapshot.assert_not_called()
        self.measure.assert_not_called()
        self.fact.assert_not_called()
