"""Offline P0/P1 receipt circuit. Host, authority inputs, timing, admission, platform and guest are synthetic."""
import os
import sys
import time
import unittest
from contextlib import ExitStack, contextmanager
from copy import copy, deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_controller as controls
import test_delivery_site_control as admission
from delivery import controller, flow, operations, orca, private_order, promotion, site_control, site_judge
from delivery import private_field, site_validation as validation
from delivery.common import Blocked, canonical, fingerprint, response_bytes, sha256
from delivery.field_port import FieldJob
from delivery.flow import frame, raw_file, wire
from delivery.journal import locked
from isolated import field, formal, promotion as station, site_check, store


class Circuit(unittest.TestCase):
    def setUp(self):
        base = self.base = admission.Linked()
        self.addCleanup(base.doCleanups)
        base.setUp()
        with self.assertRaisesRegex(Blocked, site_control.PAUSED):
            base.enter()
        base.released = True
        self.ctx = ctx = base.attached
        self.fixture = base.fixture
        self.stack = stack = ExitStack()
        self.addCleanup(stack.close)
        self.driver = os.getpid()
        self.ports = {"authority": self.driver+1, "executor": self.driver+2, "validator": self.driver+3}
        self.privilege = None
        self.consumed = True
        self.reads, self.starts = [], []
        self.context = deepcopy(base.member)
        self.now = int(time.time()) + 1

        def matches(seen, packet):
            return (seen["complete"] is True and seen["size"] == len(packet) and sha256(packet) == seen["digest"])

        stack.enter_context(patch.dict(sys.modules, {"intake.sighting": SimpleNamespace(matches=matches)}))
        stack.enter_context(patch.object(site_control, "fact", side_effect=self.fact))
        stack.enter_context(patch.object(site_judge, "verify_intake"))
        stack.enter_context(patch.object(site_judge, "_adapter"))
        def independent(args):
            # Only the original order is shared. A new validator process
            # never inherits the driver's installed member or read window.
            order = copy(self.ctx)
            for name in ("site_member", "site_mandate_until", "site_receipt", "site_attachment", "site_prefix", "goal"):
                vars(order).pop(name, None)
            return order

        stack.enter_context(patch.object(site_judge, "PrivateOrder", side_effect=independent))
        stack.enter_context(patch.object(operations, "check_source"))
        stack.enter_context(patch.object(controller, "field_adapter"))
        stack.enter_context(patch.object(orca, "placement", return_value=(ctx.repo, "test-station")))
        stack.enter_context(patch.object(orca, "binding"))
        stack.enter_context(patch.object(orca, "call", side_effect=self.native))
        stack.enter_context(patch.object(orca, "completed", side_effect=self.mail))
        stack.enter_context(patch.object(validation.subprocess, "run", side_effect=self.reader))
        # Keep real serialization, program checks at P0's request/receipt boundary,
        # actual journals and original job order. Earlier build and provisioning predate the fixture.
        old = operations.Operation.prior

        def prior(op, anchor, actions):
            for kind in ("build", "provision", "inspect-artifact"):
                if actions == {kind}:
                    self.assertEqual(anchor, self.scope["artifact" if kind == "inspect-artifact" else kind])
                    return self.preceding[kind]
            return old(op, anchor, actions)

        stack.enter_context(patch.object(operations.Operation, "prior", prior))

    def fact(self, name):
        if name.startswith("judge-"):
            self.assertEqual(name, "judge-" + str(self.ports["validator"]))
            if self.privilege is None:
                raise Blocked("test-role-not-assigned")
            return deepcopy(self.privilege)
        if name.startswith("completion-"):
            self.assertEqual(name, "completion-" + self.worker.key[7:])
            if self.consumed is False:
                raise Blocked("missing-test-consumption")
            # A separate host witness that this actual completion used the original report.
            task = raw_file(self.worker.path / "task.json")
            complete = frame(store.read(self.location / "completion.json"))
            return dict(order=self.ctx.anchor, grant=self.ctx.grant, request=self.worker.key,
                        assignment=self.privilege["assignment"], result=complete["result"],
                        report=sha256(store.read(self.location / "validator.report.json")),
                        task=sha256(task), mapping=sha256(wire(orca.mapping(self.show))),
                        message=sha256(self.mail(self.ctx, self.task["id"], self.show["dispatch"])[1]),
                        original=fingerprint(["host-observed-consumption", self.consumed]))
        if name.startswith("assignment-"):
            self.assertEqual(name, "assignment-" + self.worker.key[7:])
            return deepcopy(self.assignment)
        if name.startswith("execution-") and os.getpid() != self.driver:
            role = next(k for k, pid in self.ports.items() if os.getpid() == pid)
            return dict(pid=os.getpid(), parent=self.driver, role=role, order=self.ctx.anchor, grant=self.ctx.grant,
                        member=fingerprint(self.context), receipt=self.ctx.site_receipt, endpoint=self.context["endpoint"],
                        access=fingerprint(role), at=max(self.start, self.context["at"]), through=self.context["through"])
        if name.startswith("member-"):
            self.assertEqual(name, "member-" + str(self.driver))
            return deepcopy(self.context)
        return self.base.fact(name)

    @contextmanager
    def role(self, role):
        with patch.object(os, "getpid", return_value=self.ports[role]), patch.object(os, "getppid", return_value=self.driver):
            yield

    def authorize(self, action, args):
        ctx = self.ctx
        with locked(ctx.root / "state/flow") as log:
            request = dict(controls.request(ctx, action), scope=self.scope, previous=log.head,
                           arguments=args, until=self.now + 90 if action == "promote" else None)
            log.append("request", request)
        with self.role("authority"):
            approval = controller.authority(ctx, dict(op="authorize", request=request))
        with locked(ctx.root / "state/flow") as log:
            log.append("sent", approval)
        with self.role("executor"):
            ack = controller.adapter(ctx, dict(op="perform", request=request, approval=approval))
        with locked(ctx.root / "state/flow") as log:
            log.append("accepted", ack)
        return request, approval, ack

    def record(self, action, args):
        ctx = self.ctx
        request, approval, ack = self.authorize(action, args)
        with operations.ledger(ctx, "executor") as log:
            op = operations.Queue(ctx, log).last
            private_order.put(op.path / "issued.json", op.fence(), exclusive=True)
            op.write("issued", "field")
            if action == "promote":
                # The acknowledgement precedes issuance and can be in an
                # earlier second. Simulate an immediate result at the fence.
                issued = op.issued["field"]
                result = dict(ack, outcome="done", started_at=issued, at=issued,
                              evidence=fingerprint("launch-evidence"), data=dict(subject=promotion.subject(self.scope)))
            else:
                job = FieldJob(ctx.root, ctx.repo, request, approval, ack, ctx.field)
                field.Scope.return_value.job = job
                field.Scope.return_value.args = args
                result = field.perform(job)  # Anonymous in-memory guest, no platform or live requests.
                self.assertEqual(result["outcome"], "done", result["data"])
            op.proof("field-receipt", result)
            terminal = dict(result)
            del terminal["operation"]
            op.write("terminal", terminal)
        with operations.ledger(ctx, "authority") as log:
            log.append("sealed", operations.seal_record(terminal, int(time.time())))
        with locked(ctx.root / "state/flow") as log:
            log.append("received", terminal)
        return op

    def arrange(self, **changes):
        ctx, fixture = self.ctx, self.fixture
        fixture.arrange(**dict({"notice": 403, "source": "A"}, **changes))
        ctx.baseline = fixture.job.request["arguments"]["baseline"]
        self.start = site_control.now_ms()
        scope = self.scope = fixture.job.request["scope"]
        for k, v in controls.request(ctx)["scope"].items():
            scope.setdefault(k, v)
        scope.update(grant=ctx.grant, integrated="a"*40)
        inspected = formal.inspected(field.Scope.return_value, fixture.proof)
        artifact = fixture.proof["artifact"]
        self.preceding = dict(build=SimpleNamespace(terminal=dict(data=artifact, actor=fingerprint("builder"))),
            provision=SimpleNamespace(terminal=dict(data=dict(environment=scope["environment"], fixture=scope["fixture"],
                                                              target=scope["target"], local=scope["site"]["local"]))),
            **{"inspect-artifact": SimpleNamespace(args=dict(build=scope["build"]),
                    terminal=dict(actor=fingerprint("independent"), data=inspected))})
        wanted = promotion.subject(scope)
        self.promotion = self.record("promote", dict(subject=wanted, prepared=fingerprint("preparation")))
        self.inspection = self.record("inspect-promotion", dict(subject=wanted, baseline=ctx.baseline,
                                      promotion=sha256(wire(self.promotion.terminal))))
        self.now = int(time.time()) + 2
        self.stack.enter_context(patch.object(time, "time", side_effect=lambda: self.now))
        self.stack.enter_context(patch.object(time, "time_ns", side_effect=lambda: self.now * 10**9))
        self.measurements = [sha256(wire(self.inspection.terminal))]
        self.arguments = dict(acceptance=wanted, measurements=self.measurements)
        store.put(fixture.custody / ("site-packet-" + fixture.secret["anchor"][7:]), fixture.secret["packet"])
        fixture.guest.calls.clear()

    def worker_start(self):
        ctx = self.ctx
        request, _, _ = self.authorize(validation.ACTION, self.arguments)
        with operations.ledger(ctx, "executor") as log:
            self.worker = op = operations.Queue(ctx, log).last
            self.assertEqual(op.key, fingerprint(request))
            self.assertIsNone(op.obtain())
            self.assertEqual(self.starts, [op.key])
        self.location = self.fixture.custody / ("native-" + op.key[7:])

    def native(self, ctx, command, *args, **kwargs):
        if command == "worker-start":
            self.starts.append(self.worker.key)
            spec = kwargs["data"]
            self.assertNotIn(self.fixture.private["nonce"].encode(), spec)
            self.assertNotIn(str(self.fixture.custody).encode(), spec)
            self.assertIn(b"site-judge", spec)
            self.assertIn(b"worker_done", spec)
            worker = ctx.config["workers"]["validator"]
            self.actor = controls.uid(976)
            self.clock = controls.iso(self.now)
            self.runtime = dict(source="admitted", model=worker["model"], effort=worker["effort"])
            sender, instance = "structworker_" + controls.uid(977), "structured:" + self.actor
            task = self.task = dict(id="task_local", dispatch_id="ctx_local", run_id=ctx.config["run"],
                        task_title="AE " + self.worker.key[7:], created_by_run_generation=ctx.config["generation"],
                        status="dispatched", created_at=self.clock, spec=spec.decode(), assignee_handle=sender)
            dispatch = dict(id=task["dispatch_id"], taskId=task["id"], runId=task["run_id"],
                            hostScope=dict(kind="local", hostId="local"), assigneeHandle=sender,
                            processIncarnation=instance, dispatchedAt=self.clock[:-1].replace("T", " "), status="dispatched")
            self.show = dict(coordinatedFrom=None, dispatch=dispatch,
                         worker=dict(startOptions=dict(agent=worker["agent"], runtime=self.runtime), worktreeId=worker["worktree"],
                                     dispatchId=dispatch["id"], agentTerminalHandle=sender),
                         terminalResource=dict(endpointIncarnation=instance, terminalHandle=sender, worktreeId=worker["worktree"]))
            self.assignment = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt,
                    request=self.worker.key, operation=self.worker.operation, inspector=self.fixture.inspector,
                    task=deepcopy(task), show=deepcopy(self.show))
            return 0, {"ok": True}
        if command == "task-list":
            return dict(runId=ctx.config["run"], tasks=[self.task])
        self.assertEqual(command, "worker-show")
        return self.show

    def mail(self, ctx, task, dispatch):
        self.assertEqual(task, self.task["id"])
        row = dict(id="msg_local", type="worker_done", created_at=self.clock, run_id=ctx.config["run"],
                   to_handle="run:"+ctx.config["run"], from_handle=self.task["assignee_handle"],
                   payload=dict(outcome="succeeded", taskId=task, dispatchId=dispatch["id"],
                                workerSettings=dict(runtime=self.runtime),
                                reportPath=str(self.location / "validator.report.json")))
        return row, canonical(row)

    def permit(self, mode):
        ctx, op = self.ctx, self.worker
        return dict(pid=self.ports["validator"], parent=self.driver, role="validator", purpose=mode, order=ctx.anchor,
                    grant=ctx.grant, request=op.key, pin=fingerprint(self.base.archive),
                    domain=self.base.archive["mandate"]["judge"], inspector=self.fixture.inspector,
                    assignment=fingerprint(frame(op.read("dispatch.json"))), access=fingerprint(["validator", mode]),
                    root=str(ctx.root), repo=str(ctx.repo), signers="anonymous", custody=str(self.fixture.custody),
                    at=self.now*1000, through=self.now*1000+5000, origin=None if mode == "seal" else
                    fingerprint(frame(store.read(self.location / "intent.json"))))

    def run_entry(self, mode, query=None, **change):
        self.privilege = dict(self.permit(mode), **change)
        with self.role("validator"), patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": self.actor}):
            return site_judge.entry(query)

    def reader(self, argv, **options):
        self.assertEqual(argv[-1], "site-original")
        self.assertTrue(options["close_fds"])
        self.assertNotIn("ORCA_AGENT_SESSION_ID", options["env"])
        query = frame(options["input"])
        self.assertEqual(query.keys(), {"order", "grant", "request", "receipt"})
        mode = "locate" if query["receipt"] is None else "reopen"
        self.reads.append(mode)
        value = self.run_entry(mode, query)
        return SimpleNamespace(stdout=response_bytes(value, True), stderr=b"", returncode=0)

    def complete(self, *, task=None, dispatch=None):
        self.task.update(status="completed", completed_at=task or self.clock)
        self.show["dispatch"].update(status="completed", completedAt=dispatch or self.clock)
        controller.settle(self.ctx, self.worker.key)
        with self.role("authority"):
            return controller.authority(self.ctx, dict(op="seal", request=self.worker.key, approval=self.worker.permit))

    def test_site_check_originals_drive_native_receipt_and_restore(self):
        self.arrange()
        self.worker_start()
        out = self.run_entry("seal")
        self.assertEqual(out["verdict"], "accept")
        self.assertEqual(out["reportPath"], str(self.location / "validator.report.json"))
        answer = self.complete()
        self.assertEqual(self.reads, ["locate", "reopen"])
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.fixture.guest.calls, [])
        self.assertEqual(answer["request"], self.worker.key)

        before = {name: site_control.snapshot(self.ctx, name).head for name in ("driver", "executor", "authority")}
        restore = dict(action="restore", scope=self.scope, arguments=dict(validation=answer["anchor"]))
        validation.before(self.ctx, restore)
        controller.checkpoint(self.ctx, {}, entering=True, status=True)
        self.assertEqual(self.reads[-2:], ["reopen", "reopen"])
        self.assertEqual(before, {name: site_control.snapshot(self.ctx, name).head for name in before})
        with self.assertRaises(Blocked):
            validation.before(self.ctx, dict(restore, arguments=dict(validation=fingerprint("another"))))
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.fixture.guest.calls, [])

    def test_judge_cannot_borrow_the_drivers_later_cutoff_for_the_next_ledger(self):
        self.arrange()
        self.worker_start()
        end = self.now * 1000 + 900
        self.assertLess(end, self.ctx.site_member["through"])
        read, opened = site_control.snapshot, []

        def cross(ctx, name):
            self.assertFalse(hasattr(ctx, "site_member"))
            opened.append(name)
            snapshot = read(ctx, name)
            if name == "authority":
                clock.return_value = end
            return snapshot

        with patch.object(site_control, "now_ms", return_value=end-1) as clock, \
                patch.object(site_control, "snapshot", side_effect=cross), \
                self.assertRaisesRegex(Blocked, site_judge.DENIED):
            self.run_entry("seal", through=end)
        self.assertEqual(opened, ["driver", "authority"])
        self.assertFalse(self.location.exists())

    def test_late_report_read_cannot_open_the_next_original(self):
        self.arrange()
        self.worker_start()
        self.run_entry("seal")
        query = dict(order=self.ctx.anchor, grant=self.ctx.grant, request=self.worker.key, receipt=None)
        located = self.run_entry("locate", query)
        end = self.now * 1000 + 900
        read = store.read

        def delayed(path, *args, **kw):
            raw = read(path, *args, **kw)
            if path.parent == self.location:
                opened.append(path.name)
                if path.name == "validator.report.json":
                    clock.return_value = end
            return raw

        for mode, receipt in (("locate", None), ("reopen", located["receipt"])):
            opened = []
            with self.subTest(mode=mode), patch.object(site_control, "now_ms", return_value=end-1) as clock, \
                    patch.object(store, "read", side_effect=delayed), \
                    patch.object(site_check, "seal", side_effect=AssertionError), \
                    self.assertRaisesRegex(Blocked, site_judge.DENIED):
                self.run_entry(mode, dict(query, receipt=receipt), through=end)
            self.assertEqual(opened[-1], "validator.report.json")
        self.assertEqual(self.run_entry("reopen", dict(query, receipt=located["receipt"])), located)

    def test_loss_after_private_seal_does_not_repeat_it_or_fill_a_partial_report(self):
        self.arrange()
        self.worker_start()
        first = site_check.seal
        def lost(**args):
            first(**args)
            raise Blocked("lost")
        with patch.object(site_check, "seal", side_effect=lost) as once:
            with self.assertRaisesRegex(Blocked, "lost"):
                self.run_entry("seal")
            with self.assertRaises(Blocked):
                self.run_entry("seal")
            self.assertEqual(once.call_count, 1)
        with patch.object(site_check, "locate", wraps=site_check.locate) as lookup:
            with self.assertRaises((Blocked, FileNotFoundError)):
                validation.lookup(self.worker)
            self.assertEqual(lookup.call_count, 1)
        self.assertFalse((self.location / "completion.json").exists())
        self.assertFalse((self.location / "validator.report.json").exists())
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.fixture.guest.calls, [])

    def test_no_cross_domain_seal_or_measurement_substitution(self):
        self.arrange()
        with self.assertRaises(Blocked):
            validation.before(self.ctx, dict(controls.request(self.ctx, validation.ACTION), scope=self.scope,
                arguments=dict(self.arguments, measurements=[self.inspection.key])))
        self.worker_start()
        for change in (dict(domain=self.context["domain"]), dict(through=self.now*1000),
                       dict(assignment=fingerprint("other")), dict(request=self.inspection.key)):
            with self.subTest(change), self.assertRaises(Blocked):
                self.run_entry("seal", **change)
        self.assertFalse(self.location.exists())
        self.assertEqual(self.starts, [self.worker.key])

    def exact(self, at=400):
        self.arrange()
        iso = controls.iso(self.now)[:-1]
        with patch.object(controls, "iso", return_value=iso + ".200Z"):
            self.worker_start()
        self.clock = iso + ".700Z"
        with patch.object(time, "time_ns", return_value=(1000*self.now+at)*10**6):
            self.run_entry("seal")
        self.now += 2

    def test_judge_cannot_start_one_millisecond_before_its_dispatch(self):
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.exact(199)
        self.assertFalse(self.location.exists())
        self.assertEqual(self.starts, [self.worker.key])

    def test_judge_cannot_report_one_millisecond_after_native_completion(self):
        self.exact(701)
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.complete()
        self.assertEqual(self.starts, [self.worker.key])
        self.assertFalse((self.worker.path / "site-receipt.json").exists())

    def test_native_endpoints_can_finish_in_either_order_after_the_actual_report(self):
        self.exact()
        self.complete(task=self.clock.replace(".700", ".800"), dispatch=self.clock.replace(".700", ".600"))
        controller.checkpoint(self.ctx, {}, entering=True, status=True)
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.reads, ["locate", "reopen", "reopen"])

    def test_earlier_task_clock_cannot_be_covered_by_later_dispatch_and_message(self):
        self.exact()
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.complete(task=self.clock.replace(".700", ".399"))

    def test_earlier_message_cannot_be_covered_by_later_task_and_dispatch(self):
        self.exact()
        later = self.clock
        self.clock = self.clock.replace(".700", ".399")
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.complete(task=later, dispatch=later)

    def test_equal_clocks_require_protected_consumption_on_the_same_dispatch(self):
        self.exact(700)
        self.consumed = False
        with self.assertRaisesRegex(Blocked, "missing-test-consumption"):
            self.complete()

    def test_seconds_overlap_cannot_be_ordered_by_a_report_path(self):
        self.arrange()
        self.worker_start()
        self.run_entry("seal")
        self.consumed = False
        with self.assertRaisesRegex(Blocked, "missing-test-consumption"):
            self.complete()

    def test_exact_ties_use_the_original_handoff_and_recheck_it_on_status(self):
        self.exact(700)
        self.complete()
        self.consumed = "another"
        with self.assertRaises(Blocked):
            controller.checkpoint(self.ctx, {}, entering=True, status=True)
        self.assertEqual(self.starts, [self.worker.key])

    def stamp(self, digits):
        return controls.iso(self.now)[:-1] + ("." + digits if digits else "") + "Z"

    def tick(self, ms):
        return patch.object(time, "time_ns", return_value=(self.now * 1000 + ms) * 10**6)

    def native_start(self, created, dispatched):
        def native(ctx, command, *args, **kwargs):
            answer = self.native(ctx, command, *args, **kwargs)
            if command == "worker-start":
                self.task["created_at"] = self.assignment["task"]["created_at"] = self.stamp(created)
                stamp = self.stamp(dispatched)[:-1].replace("T", " ")
                self.show["dispatch"]["dispatchedAt"] = self.assignment["show"]["dispatch"]["dispatchedAt"] = stamp
            return answer
        with patch.object(orca, "call", side_effect=native):
            self.worker_start()

    def partial(self, source, stamp, reason="native-evidence-pending"):
        if source == "task":
            self.task.update(status="completed", completed_at=stamp)
        else:
            self.show["dispatch"].update(status="completed", completedAt=stamp)
        with operations.ledger(self.ctx, "executor") as log:
            op = operations.Queue(self.ctx, log).last
            with self.assertRaisesRegex(Blocked, reason):
                op.obtain()
            self.assertEqual(frame(op.read("completion.json")), dict(source=source, clock=stamp))
            self.assertIsNone(op.site_seen)
            return log.head

    def test_exit_must_cover_the_registered_dispatch_before_any_completion(self):
        self.arrange()
        ctx = self.ctx
        with locked(ctx.home / "driver") as log:
            tips = controller.checkpoint(ctx, {})[0]
            writer = dict(pid=self.driver, endpoint=self.context["endpoint"], member=fingerprint(self.context),
                          at=self.now*1000+99)
            log.append("advance", dict(tips=tips, writer=writer), self.now)
        self.native_start("100", "123")
        with self.tick(199):
            self.prove_interruption()
            with locked(ctx.home / "driver") as log:
                tips = controller.checkpoint(ctx, {}, entering=True)[0]
                self.assertEqual(ctx.site_prefix, (tips, self.now, self.now*1000+123))
                for ms in (122, 123, 124):
                    proof = self.base.interruption
                    proof["at"] = self.now*1000 + ms
                    self.base.member.update(mode="resume", previous=log.head, interruption=fingerprint(proof))
                    self.context = deepcopy(self.base.member)
                    ctx.site_member = deepcopy(self.context)
                    site_control.guard(ctx, before_attach=True)
                    if ms == 122:
                        with self.assertRaisesRegex(Blocked, site_control.CHANGED):
                            site_control.interrupted(ctx, tips, log)
                    else:
                        site_control.interrupted(ctx, tips, log)
                proof["at"] -= 1  # Same head and compatible clock, different witness.
                with self.assertRaisesRegex(Blocked, site_control.CHANGED):
                    site_control.interrupted(ctx, tips, log)
        self.assertEqual(self.reads, [])

    def test_known_one_sided_exit_allows_only_lookup_even_with_a_first_permission(self):
        self.arrange()
        self.native_start("100", "123")
        with self.tick(199):
            head = self.partial("dispatch", self.stamp("150"))
            tips = controller.checkpoint(self.ctx, {}, entering=True)[0]
            self.assertEqual(tips["executor"], head)
            self.assertEqual(self.ctx.site_prefix[2], self.now*1000+150)
            with self.assertRaisesRegex(Blocked, site_judge.DENIED):
                self.run_entry("seal")
        self.assertFalse(self.location.exists())
        self.assertEqual(self.starts, [self.worker.key])

    def test_one_sided_reversal_persists_without_waiting_for_a_message(self):
        self.arrange()
        self.native_start("100", "123999999")
        head = self.partial("task", self.stamp("123000001"), "worker-out-of-order")
        for status in (True, False):
            with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
                controller.checkpoint(self.ctx, {}, entering=True, status=status)
        self.assertEqual(site_control.snapshot(self.ctx, "executor").head, head)
        self.assertEqual(self.reads, [])

    def test_single_clock_is_bounded_by_its_own_retention_even_on_later_read(self):
        self.arrange()
        self.native_start("100", "123")
        head = self.partial("dispatch", controls.iso(self.now+1), "worker-out-of-order")
        self.now += 2
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            controller.checkpoint(self.ctx, {}, entering=True, status=True)
        self.assertEqual(site_control.snapshot(self.ctx, "executor").head, head)
        self.assertEqual(self.reads, [])

    def test_earlier_prefix_is_never_redated_by_later_task_mapping_or_message(self):
        self.arrange()
        self.native_start("123", "1")
        # The original non-associated dispatch contract still compares tuples.
        assignment = frame(self.worker.read("dispatch.json"))
        with patch.object(self.ctx, "site_required", False), self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            orca.Orca(self.worker).dispatch_proof(self.task, self.show, self.ctx.config["workers"]["validator"],
                                                  assignment["previous_seal"])
        with self.tick(123):
            self.run_entry("seal")
        with self.tick(140):
            self.partial("dispatch", self.stamp("130"))
        self.clock = self.stamp("134")
        with self.tick(150):
            self.complete(task=self.stamp("127"), dispatch=self.stamp("130"))
            controller.checkpoint(self.ctx, {}, entering=True, status=True)
        # All files now exist. Earlier tips still cover only their own registered bytes.
        log = site_control.snapshot(self.ctx, "executor")
        bounds = {"dispatch.json": 123, "completion.json": 130, "task.json": 130,
                  "validator.mapping.json": 130, "validator.done.json": 150}
        for i, event in enumerate(log.events):
            if event["action"] != "retained":
                continue
            name = event["data"]["value"]["name"]
            if name in bounds:
                op = operations.Queue(self.ctx, SimpleNamespace(events=log.events[:i+1]), read_only=True).last
                self.assertEqual(validation.native_prefix(op)[0], self.now*1000 + bounds.pop(name))
        self.assertFalse(bounds)
        self.assertEqual(self.starts, [self.worker.key])

    def test_same_source_must_repeat_its_original_clock_spelling(self):
        self.arrange()
        self.native_start("100", "123")
        with self.tick(130):
            self.run_entry("seal")
        with self.tick(160):
            self.partial("task", self.stamp("150"))
            with self.assertRaisesRegex(Blocked, "native-original-conflict"):
                self.complete(task=self.stamp("1500"), dispatch=self.stamp("155"))
        self.assertEqual(self.reads, [])

    def test_creation_definitely_after_dispatch_still_stops(self):
        self.arrange()
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.native_start("124", "123")
        self.assertIn("dispatch.json", self.worker.items)
        self.assertEqual(self.starts, [self.worker.key])

    def finish_with_fine_clocks(self, dispatched, task, message, mapped="124"):
        self.arrange()
        self.native_start("100", dispatched)
        with self.tick(123):
            self.run_entry("seal")
        self.clock = self.stamp(message)
        with self.tick(126):
            self.complete(task=self.stamp(task), dispatch=self.stamp(mapped))
            controller.checkpoint(self.ctx, {}, entering=True, status=True)

    def test_host_witness_cannot_erase_native_task_reversal_inside_the_result_tick(self):
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.finish_with_fine_clocks("123999999", "123000001", "125")
        self.assertTrue((self.worker.path / "task.json").exists())
        self.assertFalse((self.worker.path / validation.ITEM).exists())

    def test_host_witness_cannot_erase_native_message_reversal_inside_the_result_tick(self):
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.finish_with_fine_clocks("123999999", "125", "123000001")
        self.assertTrue((self.worker.path / "validator.done.json").exists())
        self.assertFalse((self.worker.path / validation.ITEM).exists())
        self.assertEqual(self.reads, [])

    def test_forward_submillisecond_pair_still_needs_consumption_on_reopen(self):
        self.finish_with_fine_clocks("123000001", "123999999", "123000002")
        self.assertEqual(self.reads, ["locate", "reopen", "reopen"])
        self.consumed = False
        with self.tick(127), self.assertRaisesRegex(Blocked, "missing-test-consumption"):
            controller.checkpoint(self.ctx, {}, entering=True, status=True)

    def test_business_overlap_does_not_replace_generic_dispatch_order(self):
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.finish_with_fine_clocks("123", "125", "124", mapped="")
        self.assertEqual(self.reads, ["locate"])
        self.assertTrue((self.worker.path / validation.ITEM).exists())
        self.assertIsNone(operations.Queue(self.ctx, site_control.snapshot(self.ctx, "executor")).last.terminal)

    def test_consumption_read_must_not_outlive_current_read_permission(self):
        self.exact(700)
        self.complete()
        before = self.heads()
        deadline = min(self.ctx.site_member["through"], self.ctx.site_mandate_until)
        finished = []

        def read(name):
            result = self.fact(name)
            if name.startswith("completion-"):
                finished.append(name)
            return result

        with patch.object(site_control, "fact", side_effect=read), \
                patch.object(site_control, "now_ms", side_effect=lambda: deadline if finished else self.now*1000), \
                self.assertRaisesRegex(Blocked, site_control.UNAVAILABLE):
            controller.checkpoint(self.ctx, {}, entering=True, status=True)
        self.assertEqual(finished, ["completion-" + self.worker.key[7:]])
        self.assertEqual(self.heads(), before)
        self.assertEqual(self.starts, [self.worker.key])

    def recovery_port(self, prior, dependency):
        """Carry real field journals, dependencies and projections over anonymous station state."""
        ctx, stack = self.ctx, self.stack
        model = field.Scope.return_value
        original = model.originals["previous"]
        original.update(config=fingerprint("old-config"), binary=fingerprint("old-binary"), version="old")
        runtime = deepcopy(self.fixture.guest.runtime)
        runtime.update(commit=ctx.baseline["commit"], image=ctx.baseline["image"], config=original["config"],
                       binary=original["binary"], instance=fingerprint("old-instance"))
        for item in runtime["health"].values():
            item["version"] = dict(version=original["version"], commit=runtime["commit"])
        host = dict(live="promoted")
        self.effects, self.verified, self.lookups = [], [], []
        earlier, before = store.Facts.prior, station.state.return_value
        compare = station.red_baseline

        def scope(job):
            return SimpleNamespace(**dict(vars(model), job=job, action=job.request["action"],
                                          args=job.request["arguments"], scope=job.request["scope"]))

        def previous(facts, effect):
            if effect[0] in validation.FOLLOWING | {"inspect-promotion"}:
                return prior(facts, effect)
            return earlier(facts, effect)

        def predecessor(context, facts, proof):
            if context.action in validation.FOLLOWING:
                dependency(context, facts, proof)

        def state(context, facts, old, proof, candidate, *, action):
            if host["live"] == "promoted":
                return before
            if host["live"] == "previous":
                return dict(runtime=runtime, inventory={})
            self.assertEqual(host["live"], "absent")
            return dict(inventory={})

        def restore(*_):
            self.assertEqual(host["live"], "promoted")
            host["live"] = "previous"
            return dict(id="old-instance")

        def retire(*_):
            self.assertEqual(host["live"], "previous")
            host["live"] = "absent"

        def baseline(context, facts, proof=None, *, collect=False, verify=False):
            if facts.intent["action"] != "inspect-restore":
                return compare(context, facts, proof, collect=collect, verify=verify)
            if collect:
                self.assertEqual(host["live"], "previous")
                b = context.baseline
                common = dict(request=facts.key, operation=facts.intent["operation"], instance=runtime["instance"],
                              at=self.now, environment=self.scope["environment"], fixture=self.scope["fixture"])
                facts.save("runtime.json", dict(common, source="colima-inspect", **{
                    k: b[k] for k in ("commit", "index", "image", "configuration", "platform")}))
                facts.save("probe.json", dict(common, source="read-only-probe", actual=ctx.config["red"]["defect"],
                                              **{k: b[k] for k in ("case", "step", "executor")}))
                audit = fingerprint("unchanged")
                facts.save("saves.json", dict(common, source="business-save-audit", since=self.now,
                                               attempts=0, committed=0, before=audit, after=audit))
            return formal.comparison(facts)

        def route(name, log):
            def result(job):
                action = job.request["action"]
                self.assertIn(action, validation.FOLLOWING)
                log.append(action)
                if action == "restore" and name == "perform" and self.loss == "before":
                    raise admission.Stopped
                value = getattr(field, name)(job)
                if action == "restore" and name == "perform" and self.loss == "after":
                    raise admission.Stopped
                return value
            return result

        def no_original(job, seconds):
            self.assertEqual((job.request["action"], self.loss), ("restore", "before"))
            raise Blocked("unconfirmed-field-effect")

        adapter = SimpleNamespace(perform=route("perform", self.effects), verify=route("verify", self.verified),
                                  original=route("original", self.lookups), wait=no_original)
        for change in (patch.object(private_field, "_adapter", return_value=adapter),
                       patch.object(field, "Scope", side_effect=scope), patch.object(store.Facts, "prior", previous),
                       patch.object(station, "dependency", side_effect=predecessor),
                       patch.object(station, "state", side_effect=state),
                       patch.object(station.Station, "park", return_value={}),
                       patch.object(station.Station, "restore", side_effect=restore),
                       patch.object(station.Station, "verify_executable", return_value=None),
                       patch.object(station, "close", side_effect=retire),
                       patch.object(station, "red_baseline", side_effect=baseline)):
            stack.enter_context(change)

    def resume_fixture(self, loss=None):
        """Model the original admitted prefix and transport, through the real supervised controller."""
        prior, dep = store.Facts.prior, station.dependency
        self.loss = loss
        base = self.base
        self.context = base.member
        with locked(self.ctx.home / "driver") as log:
            tips, _ = controller.checkpoint(self.ctx, {})
            at = site_control.now_ms()
            base.member["at"] = at
            base.interruption = dict(order=self.ctx.anchor, grant=self.ctx.grant, receipt=self.ctx.site_receipt,
                driver=log.head, tips=tips, run=self.ctx.config["run"], generation=self.ctx.config["generation"],
                endpoint=base.member["endpoint"], writer=self.driver, at=at, original=fingerprint("original-exit"))
        reached = []

        @contextmanager
        def channels(ctx):
            yield "authority", "executor"

        def native(ctx, command, *args, **kwargs):
            if command != "check":
                return self.native(ctx, command, *args, **kwargs)
            # The independently launched worker sees only the already issued request.
            self.assertEqual(reached, [validation.ACTION])
            self.worker = operations.Queue(ctx, site_control.snapshot(ctx, "executor"), read_only=True).last
            self.assertEqual(self.run_entry("seal")["verdict"], "accept")
            self.task.update(status="completed", completed_at=self.clock)
            self.show["dispatch"].update(status="completed", completedAt=self.clock)
            return dict(messages=[self.mail(ctx, self.task["id"], self.show["dispatch"])[0]])

        def step(args):
            ctx = self.ctx = args.native
            if not reached:
                self.arrange()
                self.cursor = len(site_control.snapshot(ctx, "flow").events)
                self.recovery_port(prior, dep)
                ctx.green = self.inspection.terminal["data"]["comparison"]["actual"]
                # Every synthetic PrivateOrder reopening sees its original public baseline.
                base.ctx.green, base.ctx.baseline = ctx.green, ctx.baseline
            with locked(ctx.root / "state/flow") as journal, locked(ctx.root / "state/stops") as stops:
                # Start at the anonymous post-merge fixture. Preserve real Flow.external,
                # queue, acceptance, independent sealing, clocks and replay of this suffix.
                run = object.__new__(flow.Flow)
                run.args, run.order, run.scope, run.native = args, ctx.order, self.scope, ctx
                run.authority, run.adapter = args.authority_fd, args.adapter_fd
                run.journal, run.stops, run.cursor, run.stop_cursor = journal, stops, self.cursor, 1
                run.head, run.steps = controls.request(ctx)["v1"], 0
                run.spent, run.facts, run.application_facts, run.native_sessions = set(), set(ctx.internal), set(), set()
                run.responses = flow.ResponseIndex(ctx.order["source"]["tool"])
                run.references, run.review_rounds, run.tool_facts = {}, {}, set()
                run.receive_previous = run.guard = run.bind_status = lambda: None

                def exchange(role, request):
                    fn = controller.authority if role == "authority" else controller.adapter
                    with self.role(role):
                        raw = wire(fn(ctx, frame(wire(request))))
                    if request["op"] == "perform":
                        key = fingerprint(request["request"])
                        run.append("receiving", key)
                        run.consume("receiving", key)
                        run.append("seen", sha256(raw))
                    return raw
                run.exchange = exchange

                def external(action, arguments, **kw):
                    if action in validation.FOLLOWING | {validation.ACTION}:
                        return flow.Flow.external(run, action, arguments, **kw)
                    self.assertIn(action, ("prepare-promotion", "promote", "inspect-promotion"))
                    if action == "inspect-promotion":
                        data = self.inspection.terminal["data"]
                        return flow.Receipt(data, ctx.actor(action), self.measurements[0], data["observed_at"],
                                            self.inspection.terminal["at"])
                    active = dict(commit=self.scope["candidate"], image=self.scope["image"])
                    data = dict(subject=arguments["subject"], observed_at=self.now, active=active)
                    anchor = sha256(wire(self.promotion.terminal))
                    if action == "prepare-promotion":
                        old = ctx.order["intent"]["previous_release"]
                        data.update(active={k: old[k] for k in active}, candidate=active, isolated=True,
                                    available=self.scope["site"]["capacity"])
                        anchor = fingerprint("preparation")
                    return flow.Receipt(data, ctx.actor(action), anchor, self.now, self.now)

                run.external = external
                try:
                    with patch.object(flow, "check_idle"):
                        result = promotion.finish_private(run, ctx.order["intent"], ctx.requirement["oracle"], set())
                    self.assertIsNone(run.peek())
                    return dict(run.summary(), **result)
                except Blocked as ex:
                    if args.status and ex.reason == "flow-paused":
                        return run.summary()
                    if ex.reason == "flow-step-limit":
                        return dict(run.summary(), reason=ex.reason)
                    if ex.reason != "operation-accepted":
                        raise
                    reached.append(run.stage)
                    job = operations.Queue(ctx, site_control.snapshot(ctx, "executor"), read_only=True).last
                    if run.stage == validation.ACTION:
                        self.worker = job
                        self.location = self.fixture.custody / ("native-" + job.key[7:])
                    if run.stage == "restore" and self.loss == "accepted":
                        raise admission.Stopped
                    return dict(reason=ex.reason, request_hash=job.key, head=journal.head)

        self.stack.enter_context(patch.object(orca, "call", side_effect=native))
        self.reached, self.ports_pair = reached, (channels, step)
        return self.reenter(resume=True)

    def reenter(self, **options):
        return self.base.enter(ports=self.ports_pair, **options)

    def test_supervised_resume_drives_the_real_validator_request_through_restore_acceptance(self):
        with self.assertRaises(admission.Stopped):
            self.resume_fixture("accepted")
        base = self.base
        self.assertEqual(self.reached, [validation.ACTION, "restore"])
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(base.calls.count("association"), 1)
        self.assertEqual(self.reads[0], "locate")
        self.assertTrue(all(r == "reopen" for r in self.reads[1:]))
        self.assertEqual(self.fixture.guest.calls, [])
        queue = operations.Queue(self.ctx, site_control.snapshot(self.ctx, "executor"), read_only=True)
        worker = validation.only(queue, validation.ACTION)
        self.assertEqual(queue.last.args["validation"], sha256(wire(worker.terminal)))
        self.assertEqual(queue.last.issued, {})
        self.assertEqual(queue.last.action, "restore")

    def test_recovery_reaches_close_once_and_reopens_without_reissuing(self):
        result = self.resume_fixture()
        self.assertEqual(result["result"], "public-rehearsal-restored-and-closed")
        actions = ["restore", "inspect-restore", "close", "inspect-close"]
        self.assertEqual(self.reached, [validation.ACTION, *actions])
        self.assertEqual(self.effects, actions)
        self.assertEqual(self.verified, actions)
        heads = self.heads()
        for options in (dict(status=True), dict(resume=True)):
            self.assertEqual(self.reenter(**options)["result"], result["result"])
            self.assertEqual(self.heads(), heads)
        self.assertEqual(self.base.calls.count("association"), 1)
        self.assertEqual(self.effects, actions)
        self.assertEqual(self.verified, actions)
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.fixture.guest.calls, [])

        auth = site_control.snapshot(self.ctx, "authority")
        queue = operations.Queue(self.ctx, site_control.snapshot(self.ctx, "executor"),
                                 read_only=True, authority=auth)
        worker = validation.only(queue, validation.ACTION)
        receipts = {op.action: sha256(wire(op.terminal)) for op in queue.jobs.values()}
        validation.recovery(queue, auth, worker, receipts=receipts)
        with self.assertRaisesRegex(Blocked, "missing-independent-seal"):
            validation.recovery(queue, SimpleNamespace(events=auth.events[:-1]), worker, receipts=receipts)
        with self.assertRaisesRegex(Blocked, validation.CHANGED):
            validation.recovery(queue, auth, worker, receipts=dict(receipts, restore=fingerprint("other")))
        self.assertEqual(self.heads(), heads)

    def heads(self):
        with locked(self.ctx.home / "driver") as log:
            return log.head, controller.checkpoint(self.ctx, {})[0]

    def prove_interruption(self):
        driver, tips = self.heads()
        with locked(self.ctx.home / "driver") as log:
            pid, endpoint, _ = site_control.last_writer(log)
        now = site_control.now_ms()
        self.base.member.update(at=now)
        self.base.interruption = dict(order=self.ctx.anchor, grant=self.ctx.grant, receipt=self.ctx.site_receipt,
            driver=driver, tips=tips, run=self.ctx.config["run"], generation=self.ctx.config["generation"],
            endpoint=endpoint, writer=pid, at=now, original=fingerprint(["host-exit", driver]))

    def test_lost_restore_reply_reopens_existing_original_and_never_applies_twice(self):
        with self.assertRaises(admission.Stopped):
            self.resume_fixture("after")
        heads = self.heads()
        status = self.reenter(status=True)
        self.assertEqual((status["stage"], status["pending"]), ("restore", "original"))
        self.assertEqual(self.heads(), heads)
        self.assertEqual(self.effects, ["restore"])
        self.assertEqual(self.lookups, [])
        self.prove_interruption()
        self.assertEqual(self.reenter(resume=True)["result"], "public-rehearsal-restored-and-closed")
        self.assertEqual(self.lookups, ["restore"])
        self.assertEqual(self.verified, ["restore", "inspect-restore", "close", "inspect-close"])
        self.assertEqual(self.effects, self.verified)
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.base.calls.count("association"), 1)

    def test_restore_fence_without_original_stays_unresolved(self):
        with self.assertRaises(admission.Stopped):
            self.resume_fixture("before")
        self.prove_interruption()
        with self.assertRaisesRegex(Blocked, "unconfirmed-field-effect"):
            self.reenter(resume=True)
        heads = self.heads()
        with self.assertRaises(Blocked):
            self.reenter(resume=True)
        self.assertEqual(self.heads(), heads)
        self.assertEqual(self.lookups, ["restore"])
        self.assertEqual(self.effects, ["restore"])
        self.assertFalse(self.verified)
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.base.calls.count("association"), 1)

    def test_linked_completion_and_receipt_clocks_are_distinct_even_before_seal(self):
        self.exact()
        self.now -= 1
        self.task.update(status="completed", completed_at=self.clock)
        self.show["dispatch"].update(status="completed", completedAt=self.clock)
        controller.settle(self.ctx, self.worker.key)
        auth = site_control.snapshot(self.ctx, "authority")
        self.assertEqual(auth.events[-1]["action"], "approved")
        log = site_control.snapshot(self.ctx, "executor")
        terminal = log.events[-1]["data"]["value"]
        self.assertEqual((terminal["at"], terminal["data"]["source"]["received_at"]), (self.now-1, self.now))

        def replay(events):
            queue = operations.Queue(self.ctx, SimpleNamespace(events=events), read_only=True)
            validation.replay(self.ctx, queue, auth, status=True)
            return queue.last

        job = replay(log.events)
        self.assertEqual(job.site_seen, self.now*1000)
        with self.assertRaisesRegex(Blocked, "missing-independent-seal"):
            validation.verify(job, auth, final=True)
        for field, at in (("at", self.now-2), ("at", self.now), ("received_at", self.now-1)):
            events = deepcopy(log.events)
            value = events[-1]["data"]["value"]
            (value if field == "at" else value["data"]["source"])[field] = at
            with self.subTest(field=field, at=at), self.assertRaises(Blocked):
                replay(events)
        events = deepcopy(log.events)
        done = next(e["data"]["value"] for e in events if e["action"] == "retained"
                    and e["data"]["value"]["name"] == "validator.done.json")
        del done["seen"]
        with self.assertRaises(Blocked):
            replay(events)
        self.assertEqual(self.starts, [self.worker.key])

    def test_private_conflicts_and_unknowns_coexist_without_a_success_projection(self):
        self.arrange(source=None, preload=True)
        self.worker_start()
        self.assertEqual(self.run_entry("seal")["verdict"], "reject")
        self.task.update(status="completed", completed_at=self.clock)
        self.show["dispatch"].update(status="completed", completedAt=self.clock)
        query = dict(order=self.ctx.anchor, grant=self.ctx.grant, request=self.worker.key, receipt=None)
        record = self.run_entry("locate", query)
        self.assertEqual(record["reasons"], ["business-failure", "unproven"])
        self.assertEqual((record["checks"], record["report"]["checks"]), ({}, {}))
        with self.assertRaisesRegex(Blocked, "independent-rejection"):
            self.complete()
        self.assertEqual(self.starts, [self.worker.key])

    def test_different_item_or_wire_spelling_cannot_replace_the_two_projections(self):
        self.exact()
        query = dict(order=self.ctx.anchor, grant=self.ctx.grant, request=self.worker.key, receipt=None)
        answer = self.run_entry("locate", query)
        columns = answer["report"]["checks"]
        key = next(iter(columns))
        row, summary = columns[key], answer["checks"][key]
        original = self.inspection.terminal["data"]["checks"]
        with patch.dict(summary, evidence=fingerprint(dict(ac=key, **row))), self.assertRaises(Blocked):
            validation.columns(self.worker, original, answer["checks"], columns)
        with patch.dict(row, observed=row["observed"]+"\n"), self.assertRaises(Blocked):
            validation.columns(self.worker, original, answer["checks"], columns)
        locate = site_check.locate

        def changed(**kwargs):
            item = locate(**kwargs)
            pair = item["validator_checks"][key]
            pair["check"] = fingerprint("unrelated")
            item["checks"][key]["evidence"] = sha256(wire(dict(ac=key, **pair)))
            return item
        with patch.object(site_check, "locate", side_effect=changed), self.assertRaises(Blocked):
            self.run_entry("locate", query)
        self.assertEqual(self.starts, [self.worker.key])
        self.assertEqual(self.fixture.guest.calls, [])
