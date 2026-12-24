"""First flow receipt vs. order, execution and independent seal clocks."""
import os
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_support import sha
from delivery import controller, github, operations, orca, private_order, public_order
from delivery.common import Blocked, decode, sha256
from delivery.flow import Flow, channels, wire
from delivery.journal import locked
import test_delivery_controller as samples


def preflight_clock(root, repo, anchor, grant, mode):
    """Run the real control entry in a disposable checkout, stopping before provision."""
    assert os.environ["GIT_ALLOW_PROTOCOL"] == ""
    os.umask(0o077)
    root, repo = Path(root), Path(repo)
    expiry = decode((root / "grant.json").read_bytes())["expires_at"]
    now = expiry - 1 if mode in ("start", "interrupt", "rewind", "empty") else expiry

    class Provider(samples.SyntheticProviders):
        def perform(self, job):
            assert job.request["action"] == "preflight"
            with (root / "performed").open("xb") as f:
                f.write(wire(job.accepted))
            return super().perform(job)

        def verify(self, job):
            assert job.request["action"] == "preflight"
            with (root / "verified").open("xb") as f:
                f.write(wire(job.accepted))
            return decode((root / "native/jobs" / job.accepted["request"][7:] / "field-receipt.json").read_bytes())

    provider = Provider(root, repo)
    bootstrap, settle, summary = controller.bootstrap, controller.settle, controller.summary

    def initialize(ctx, args):
        nonlocal now
        bootstrap(ctx, args)
        if mode == "empty":
            now = expiry

    def finish(ctx, key):
        nonlocal now
        if (root / "performed").exists():
            os._exit(78)  # a subsequent acceptance, never execute its effect
        settle(ctx, key)
        if mode == "interrupt":
            os._exit(77)  # no expiry has been observed
        now = expiry

    def respond(output, ctx, log):
        if mode == "lose-reply":
            os._exit(79)  # the driver must have synced the decision before responding
        return summary(output, ctx, log)

    args = SimpleNamespace(order=root / "flow.json", state=root / "state", repo=repo, anchor=anchor,
                           grant=sha("other") if mode == "wrong-grant" else grant,
                           head=sha("other") if mode == "wrong-head" else None,
                           resume=mode not in ("start", "interrupt", "empty", "status"), status=mode == "status",
                           timeout=30, max_steps=2, authority_fd=None, adapter_fd=None, record=None, seal=None)
    with patch.object(time, "time", lambda: now), patch.object(controller, "bootstrap", initialize), \
            patch.object(controller, "summary", respond), \
            patch.object(controller, "settle", finish), patch.object(orca, "binding", lambda ctx: None), \
            patch.object(orca.Orca, "preflight", staticmethod(lambda ctx: None)), \
            patch.object(github.Github, "preflight", staticmethod(lambda ctx: None)), \
            patch.object(controller, "field_adapter", lambda: provider), \
            patch.object(operations, "field_adapter", lambda: provider):
        if args.status:
            status = controller.control(args)
            assert (status["stage"], status["pending"]) == ("preflight", "original")
            return
        try:
            controller.control(args)
        except Blocked as error:
            expected = {"wrong-grant": "unanchored-original", "wrong-head": "wrong-flow-head"}
            assert error.reason == expected.get(mode, "expired-private-grant"), error.reason
            return
        raise AssertionError("unexpected completion")


class DriverExpiry(unittest.TestCase):
    def setUp(self):
        self.sample, self.anchor, self.grant = samples.ControllerChain.prepare_order(self)
        self.root = self.sample.root

    def invoke(self, mode, code=0):
        script = ("import sys;sys.path.insert(0,sys.argv[1]);"
                  "from test_delivery_receipt_clock import preflight_clock;preflight_clock(*sys.argv[2:])")
        command = [sys.executable, "-IBS", "-c", script, self.sample.tools.repo / "deploy/test",
                   self.root, self.sample.app.repo, self.anchor, self.grant, mode]
        child = subprocess.run(command, cwd=self.root, env=self.sample.app.env, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=45)
        self.assertEqual(child.returncode, code, (mode, child.stdout, child.stderr))
        return {p: sha256(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}

    def test_expiry_between_terminal_and_next_drive_is_final_across_processes(self):
        first = self.invoke("start")
        for mode in ("status", "resume", "rewind"):
            self.assertEqual(self.invoke(mode), first)
        end = decode((self.root / "grant.json").read_bytes())["expires_at"]
        ack = decode((self.root / "performed").read_bytes())
        with locked(self.root / "native/driver") as driver, locked(self.root / "native/executor") as exe:
            self.assertEqual([e["action"] for e in driver.events], ["open", "advance", "waiting", "stop"])
            stop = driver.events[-1]
            self.assertEqual((stop["at"], stop["data"]["reason"]), (end, "expired-private-grant"))
            self.assertEqual(stop["data"]["last_accepted"], ack)
            self.assertEqual(stop["data"]["tips"]["executor"], exe.head)
            self.assertEqual([e["action"] for e in exe.events], ["open", "accepted", "issued", "retained", "terminal"])
            self.assertEqual(exe.events[-1]["at"], end - 1)
        with locked(self.root / "native/authority") as auth, locked(self.root / "state/flow") as flow:
            self.assertEqual([e["action"] for e in auth.events], ["open", "approved"])
            self.assertEqual((flow.events[-1]["action"], flow.events[-1]["data"]), ("accepted", ack))
            self.assertEqual(stop["data"]["tips"]["flow"], flow.head)
        self.assertFalse((self.root / "verified").exists())

    def test_expiry_first_seen_on_resume_survives_a_lost_driver_reply(self):
        self.invoke("interrupt", 77)
        first = self.invoke("lose-reply", 79)
        for mode in ("resume", "rewind"):
            self.assertEqual(self.invoke(mode), first)
        with locked(self.root / "native/driver") as driver:
            self.assertEqual([e["action"] for e in driver.events], ["open", "advance", "waiting", "stop"])
            self.assertEqual(driver.events[-1]["data"]["last_accepted"], decode((self.root / "performed").read_bytes()))
        self.assertFalse((self.root / "verified").exists())

    def test_interruption_and_mismatched_input_do_not_record_an_expiry(self):
        first = self.invoke("interrupt", 77)
        for mode in ("wrong-grant", "wrong-head", "status"):
            self.assertEqual(self.invoke(mode), first)
        self.invoke("rewind", 78)
        self.assertEqual((self.root / "verified").read_bytes(), (self.root / "performed").read_bytes())
        with locked(self.root / "state/flow") as flow:
            self.assertEqual(sum(e["action"] == "received" for e in flow.events), 1)
        with locked(self.root / "native/executor") as log:
            self.assertEqual(sum(e["action"] == "issued" for e in log.events), 1)

    def test_expiry_without_an_acceptance_does_not_create_a_driver_refusal(self):
        first = self.invoke("empty")
        self.assertEqual(self.invoke("resume"), first)
        with locked(self.root / "native/driver") as log:
            self.assertEqual([e["action"] for e in log.events], ["open"])
        self.assertFalse((self.root / "performed").exists())


class ReceiptClock(unittest.TestCase):
    """Use both local peers, the real issuance fence and a synthetic provider."""

    def setUp(self):
        samples.Controls.setUp(self)
        self.state = self.ctx.root / "state"
        self.state.mkdir(mode=0o700)
        self.ctx.check_app = lambda oid: None
        self.start = self.now = self.ctx.policy["issued_at"] + 60
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(time, "time", side_effect=lambda: self.now))
        self.stack.enter_context(patch.object(operations, "check_source"))
        self.stack.enter_context(patch.object(public_order, "verify_publication"))
        self.stack.enter_context(patch.object(github.Github, "public_merge_guard"))
        self.stack.enter_context(patch.object(github.Github, "observe", autospec=True, side_effect=self.observe))

    def observe(self, provider, *, verify):
        job = provider.op
        if verify:
            self.now = self.seal
        else:
            self.assertTrue(job.issue(operations.EFFECTS[job.action]))
            # A second effect fails even in a different process.
            with (self.state / "effect").open("xb") as stream:
                stream.write(wire(job.issued))
            self.now = self.finish
        data = {"completed_at": self.completed}
        return job.result(data, job.proof("result", data), completed_at=self.completed)

    def open_order(self, lifetime, *, public=False, action="integrate", duration=0):
        ctx = self.ctx
        ctx.order["lane"] = public_order.LANE if public else "private"
        ctx.policy["expires_at"] = self.end = self.start + lifetime
        if public:
            ctx.policy.update(mode=public_order.LANE, version=2)
        private_order.verify_grant(ctx.policy, ctx.order, ctx.anchor)
        ctx.grant = sha256(wire(ctx.policy))
        self.action = action
        self.completed = self.start + duration
        self.finish = max(self.start, self.completed)
        self.scope = dict(samples.request(ctx, action)["scope"], lane=ctx.order["lane"])
        for name in ("executor", "authority"):
            with operations.ledger(ctx, name, create=True):
                pass
        for name in ("flow", "stops"):
            with locked(self.state / name, create=True) as log:
                log.append("open", ctx.anchor)
        with self.assertRaisesRegex(Blocked, "operation-accepted") as accepted:
            self.advance()
        self.key = accepted.exception.details["request_hash"]

    def advance(self, *, receive=None, next_request=None, status=False, peers=None, arguments=None):
        """Move the clock at Journal.append, after all channel and seal checks."""
        with ExitStack() as stack:
            run = object.__new__(Flow)
            run.native, run.order = self.ctx, self.ctx.order
            run.scope, run.head, run.references = self.scope.copy(), sha("v1"), {}
            run.spent, run.facts = set(), set()
            run.guard = run.receive_previous = run.bind = lambda *args: None
            run.journal = log = stack.enter_context(locked(self.state / "flow"))
            run.stops = stack.enter_context(locked(self.state / "stops"))
            run.cursor = run.stop_cursor = 1
            run.steps, run.deadline = 0, time.monotonic() + 10
            if peers is None:
                peers = (None, None) if status else stack.enter_context(controller.connected(self.ctx))
            run.args = SimpleNamespace(status=status, max_steps=5, timeout=10, record=None, seal=None,
                                       authority_fd=peers[0], adapter_fd=peers[1])
            run.authority, run.adapter = channels(run.args, stack)
            append = log.append

            def persist(action, *args, **kwargs):
                if action == "received" and receive is not None:
                    self.now = receive
                if action == "request" and next_request is not None:
                    self.now = next_request
                append(action, *args, **kwargs)

            log.append = persist
            try:
                result = run.external(self.action, {"number": 9} if arguments is None else arguments)
                if next_request is not None:
                    run.external("read-main", dict(integration=result.anchor, number=9))
                return result
            except Blocked as error:
                raise run.blocked(error.reason) from None

    def snapshot(self, *, received, last="sealed"):
        with locked(self.state / "flow") as log, operations.ledger(self.ctx, "executor") as exe, \
                operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, exe, read_only=True).last
            self.assertEqual([e["action"] for e in log.events],
                             ["open", "request", "sent", "receiving", "seen", "accepted", "seen"]
                             + (["received"] if received else []))
            self.assertEqual([e["action"] for e in exe.events],
                             ["open", "accepted", "issued", "retained", "terminal"])
            self.assertEqual([e["action"] for e in auth.events], ["open", "approved", last])
            self.assertEqual((auth.events[-1]["at"], job.key), (self.seal, self.key))
            self.assertEqual((self.state / "effect").read_bytes(), wire(job.issued))
            self.assertEqual(log.events[6]["data"], sha256(wire(job.terminal)))
            self.assertEqual(job.read("result.json"), wire(job.terminal["data"]))
            if received:
                self.assertEqual((log.events[-1]["at"], log.events[-1]["data"]), (received, job.terminal))
            return log.head, exe.head, auth.head

    def receive(self, lifetime, seal, receipt, rejection=None, **options):
        self.open_order(lifetime, **options)
        controller.settle(self.ctx, self.key)
        self.seal = self.completed + seal
        self.now = min(self.seal, self.end - 1)
        received = self.completed + receipt
        # Reopen all three ledgers in the parent after the receiving process exits.
        pid = os.fork()
        if pid == 0:
            try:
                try:
                    self.advance(receive=received)
                except Blocked as error:
                    (self.state / "result").write_text(error.reason)
                else:
                    (self.state / "result").write_text("ok")
            finally:
                os._exit(0)
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        self.assertEqual((self.state / "result").read_text(), rejection or "ok")
        args = dict(received=None if rejection else received, last="refused" if self.seal >= self.end else "sealed")
        before = self.snapshot(**args)
        self.now = received
        if rejection:
            with locked(self.state / "stops") as stops:
                self.assertEqual(stops.events[-1]["data"]["reason"], rejection)
                stopped = stops.head
            for self.now in (received, self.seal - 1):
                with self.assertRaisesRegex(Blocked, rejection):
                    self.advance()
            with locked(self.state / "stops") as stops:
                self.assertEqual(stops.head, stopped)
        else:
            self.now = self.end + 1
            self.assertEqual(self.advance(status=True).at, max(self.start, self.completed))
            with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                self.advance(next_request=self.now)
        self.assertEqual(self.snapshot(**args), before)

    def test_public_receipt_last_order_second_and_replay_after_expiry(self):
        self.receive(193, 192, 192, public=True)

    def test_public_flow_cannot_receive_at_expiry_after_an_earlier_seal(self):
        self.receive(193, 192, 193, "expired-private-grant", public=True)

    def check_expired_driver(self, job):
        args = SimpleNamespace(status=False, resume=True, head=None)
        self.ctx.internal = set()
        with operations.ledger(self.ctx, "driver", create=True):
            pass
        with patch.object(controller, "connected", side_effect=AssertionError("reopened channels")):
            before, _ = controller.checkpoint(self.ctx, {})
            for self.now in (self.end, self.end + 1, self.end - 1):
                with operations.ledger(self.ctx, "driver") as driver:
                    with self.assertRaisesRegex(Blocked, "expired-private-grant") as blocked:
                        controller.drive(self.ctx, args, driver)
                    if public_order.public(self.ctx):
                        self.assertEqual(blocked.exception.details, {})
                    self.assertEqual([e["action"] for e in driver.events], ["open", "stop"])
                    self.assertEqual(driver.events[-1]["at"], self.end)
                    self.assertEqual(driver.events[-1]["data"]["last_accepted"], job.ack)
                    self.assertEqual(controller.checkpoint(self.ctx, before), (before, None))

    def test_public_driver_holds_the_existing_seal_and_terminal_after_expiry(self):
        self.open_order(1300, duration=1299, public=True)
        controller.settle(self.ctx, self.key)
        self.seal = self.now
        with operations.ledger(self.ctx, "executor") as exe:
            job = operations.Queue(self.ctx, exe, read_only=True).last
        controller.authority(self.ctx, dict(op="seal", request=self.key, approval=job.permit))
        self.check_expired_driver(job)
        with operations.ledger(self.ctx, "authority") as auth:
            self.assertEqual([e["action"] for e in auth.events], ["open", "approved", "sealed"])
            self.assertEqual(auth.events[-1]["at"], self.end - 1)
        self.assertEqual((self.state / "effect").read_bytes(), wire(job.issued))

    def test_driver_does_not_retry_or_resolve_an_unknown_write_after_expiry(self):
        self.open_order(193)
        with operations.ledger(self.ctx, "executor") as exe:
            job = operations.Queue(self.ctx, exe).last
            self.assertTrue(job.issue(operations.EFFECTS[job.action]))
        self.check_expired_driver(job)
        self.assertEqual((job.path / "issued.json").read_bytes(), job.fence())
        with operations.ledger(self.ctx, "executor") as exe:
            self.assertEqual([e["action"] for e in exe.events], ["open", "accepted", "issued"])

    def test_authority_cannot_first_seal_at_expiry(self):
        self.receive(193, 193, 193, "expired-private-grant")

    def test_order_expiry_wins_at_exactly_completion_plus_300(self):
        self.receive(300, 299, 300, "expired-private-grant")

    def test_open_pr_uses_the_same_order_bound_as_merge(self):
        self.receive(193, 192, 193, "expired-private-grant", action="open-pr")

    def test_long_action_can_be_received_at_plus_300_after_start_permit_expires(self):
        self.receive(1300, 299, 300, action="main-ci", duration=930)

    def test_plus_301_is_stale_even_with_unexpired_order(self):
        self.receive(400, 299, 301, "stale-flow-receipt")

    def test_driver_reopens_a_definite_flow_expiry_without_another_write(self):
        self.open_order(400)
        controller.settle(self.ctx, self.key)
        self.now = self.seal = self.start + 299

        def advance(args):
            return self.advance(receive=self.start + 301, peers=(args.authority_fd, args.adapter_fd))

        args = SimpleNamespace(status=False, resume=True, head=None)
        with operations.ledger(self.ctx, "driver", create=True) as driver, \
                patch.object(controller, "advance", side_effect=advance):
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                controller.drive(self.ctx, args, driver)
            head, tips = driver.head, driver.events[-1]["data"]["tips"]
        self.now = self.start + 300
        with operations.ledger(self.ctx, "driver") as driver, \
                patch.object(controller, "connected", side_effect=AssertionError("reopened channels")) as connect:
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                controller.drive(self.ctx, args, driver)
            connect.assert_not_called()
            self.assertEqual(driver.head, head)
            self.assertEqual(controller.checkpoint(self.ctx, tips), (tips, "stale-flow-receipt"))
        self.snapshot(received=None)

    def test_ci_finished_before_observation_keeps_the_actual_job_deadline(self):
        self.receive(400, 299, 301, "stale-flow-receipt", action="pr-ci", duration=-10)

    def test_no_first_provider_recheck_after_order_expiry(self):
        self.open_order(193)
        controller.settle(self.ctx, self.key)
        self.now = self.end
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
        query = dict(op="seal", request=job.key, approval=job.permit)
        with patch.object(github.Github, "observe") as verify:
            for _ in range(2):
                with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                    controller.authority(self.ctx, query)
            verify.assert_not_called()

    def test_next_request_must_still_be_in_the_order_window_at_append(self):
        self.open_order(193)
        controller.settle(self.ctx, self.key)
        self.now = self.seal = self.end - 1
        with self.assertRaisesRegex(Blocked, "expired-private-grant"):
            self.advance(receive=self.now, next_request=self.end)
        self.snapshot(received=self.end - 1)

    def test_order_must_still_be_active_before_launching_an_intended_v1_call(self):
        run = object.__new__(Flow)
        run.native, run.state = self.ctx, self.state
        self.now = self.ctx.policy["expires_at"]
        with patch("delivery.flow.subprocess.Popen") as launch:
            with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                run.invoke("status", {}, {})
            launch.assert_not_called()

    def test_slow_executor_cannot_commit_a_new_terminal_at_expiry(self):
        self.open_order(193)
        self.finish = self.end
        for _ in range(2):
            with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            self.assertEqual([e["action"] for e in log.events],
                             ["open", "accepted", "issued", "retained", "blocked"])
            self.assertEqual(operations.Queue(self.ctx, log, read_only=True).last.read("result.json"),
                             wire({"completed_at": self.completed}))
