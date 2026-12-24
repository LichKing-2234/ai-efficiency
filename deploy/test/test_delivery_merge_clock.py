"""Isolated GitHub writes through the real acceptance, launch, verification and receipt clocks."""
import os
import subprocess
import time
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from delivery_support import sha
from delivery import controller, github, native_process, operations, private_order, public_order
from delivery.common import Blocked, decode, fingerprint, sha256
from delivery.flow import wire
from delivery.journal import locked
import test_delivery_controller as samples
import test_delivery_public as exposed
import test_delivery_receipt_clock as clocks


class MergeClock(unittest.TestCase):
    @contextmanager
    def order(self, *, public=True, lifetime=3600):
        samples.Controls.setUp(self)
        ctx = self.ctx
        self.now = int(time.time())
        self.calls, self.fault = [], None
        ctx.repo, ctx.check_app = ctx.root, lambda oid: None
        ctx.order.update(id="clock-order", lane=public_order.LANE if public else "private")
        ctx.order["intent"]["target"]["platform"] = "linux/arm64"
        if public:
            ctx.order["scm"] = github.REPOSITORY
            exposed.configuration(ctx.config)
            rows, hooks = exposed.inventory()
            ctx.investigations = dict(applications=dict(data=dict(workflows=fingerprint(rows), hooks=fingerprint(hooks))))
        (ctx.root / "flow.json").write_bytes(wire(ctx.order))
        ctx.anchor = sha256(wire(ctx.order))
        ctx.policy = samples.grant(ctx.order, ctx.anchor)
        ctx.policy["expires_at"] = self.end = self.now + lifetime
        if public:
            ctx.policy.update(mode=public_order.LANE, version=2)
        private_order.verify_grant(ctx.policy, ctx.order, ctx.anchor)
        ctx.grant = sha256(wire(ctx.policy))
        self.scope = dict(samples.request(ctx)["scope"], lane=ctx.order["lane"], suite=sha("suite"))
        self.state = ctx.root / "state"
        self.state.mkdir(mode=0o700)
        self.remote = r = (exposed.Providers if public else samples.SyntheticProviders)(ctx.root, ctx.repo)
        r.artifact = dict(images={"linux/arm64": sha("image")})
        r.head, r.tree, r.events = self.scope["candidate"], self.scope["tree"], [10]
        self.landed, self.tested = "e"*40, "b"*40
        self.revisions = {r.main: ("1"*40, []), r.head: (r.tree, [r.main]),
                          self.tested: (r.tree, [r.main, r.head]), self.landed: (r.tree, [r.main])}
        r.git = lambda *args: self.tested if args.count("-p") == 2 else self.landed
        with ExitStack() as stack:
            for mod, name, value in (
                    (time, "time", lambda: self.now), (operations, "check_source", lambda *a: None),
                    (public_order, "verify_publication", lambda op: None),
                    (github.Github, "preflight", staticmethod(lambda ctx: None)),
                    (github, "revision", lambda repo, oid: self.revisions[oid]),
                    (github, "git", lambda *a: os.fsencode(ctx.root)),
                    (github, "program", lambda ctx, name: "/offline/" + name),
                    (native_process, "program", lambda ctx, name: "/offline/" + name),
                    (github, "invoke", self.invoke), (subprocess, "run", self.command)):
                stack.enter_context(patch.object(mod, name, value))
            for name in ("executor", "authority"):
                with operations.ledger(ctx, name, create=True):
                    pass
            for name in ("flow", "stops"):
                with locked(self.state / name, create=True) as log:
                    log.append("open", ctx.anchor)
            yield

    def invoke(self, ctx, name, args, **kw):
        # Vary the time of the real command preparation independently of
        # authorization, provider completion and receipt. Do not issue here.
        if name == "gh" and args[4] == "PUT" and self.fault in ("slow-setup", "prepare"):
            def program(ctx, name):
                self.now = self.permit if self.fault == "slow-setup" else self.permit - 4
                return "/offline/" + name
            with patch.object(native_process, "program", program):
                return native_process.invoke(ctx, name, args, **kw)
        return native_process.invoke(ctx, name, args, **kw)

    def command(self, argv, **kw):
        r = self.remote
        if argv[0] == "/offline/git":
            if "init" in argv:
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            self.assertIn("push", argv)
            oid, ref = argv[-1].split(":refs/heads/")
            if self.fault == "late-creation":
                self.now += 300
            with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                r.transfer(self.ctx, oid, branch=ref)
            return subprocess.CompletedProcess(argv, 0, b"*\t[new branch]\n", b"")
        self.assertEqual(argv[:5], ["/offline/gh", "api", "--hostname", "github.com", "--method"])
        method, endpoint = argv[5:7]
        self.calls.append((method, endpoint))
        data = decode(kw["input"]) if kw["input"] is not None else None
        if "/git/commits/" in endpoint:
            oid = endpoint.split("/")[-1]
            tree, parents = self.revisions[oid]
            if oid == self.landed and self.fault == "wrong-tree":
                tree = "3"*40
            if oid == self.landed and self.fault == "wrong-parent":
                parents = [r.head]
            row = dict(sha=oid, tree=dict(sha=tree), parents=[dict(sha=k) for k in parents],
                       message=self.message if oid == self.landed else "candidate")
        elif method == "PUT":
            self.assertTrue(endpoint.endswith("/pulls/5/merge"))
            self.assertEqual((data["sha"], data["merge_method"]), (r.head, "squash"))
            with (self.state / "put").open("xb") as f:
                f.write(wire(dict(at=self.now, data=data)))
            if self.fault == "denied":
                return subprocess.CompletedProcess(argv, 1, b"", b"HTTP 409")
            self.now = self.merged
            self.message = data["commit_title"] + "\n\n" + data["commit_message"]
            with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                r.api(self.ctx, endpoint, method=method, data=data)
            if self.fault in ("lost", "index"):
                # Model external state across an executor exit, never edit its ledger.
                (self.state / "provider").write_bytes(wire(dict(pr=r.pr, main=r.main, at=r.started[11],
                                                              message=self.message, writes=r.writes)))
                if self.fault == "lost":
                    os._exit(73)
            if self.fault == "unknown":
                return subprocess.CompletedProcess(argv, 1, b"", b"HTTP 503")
            row = dict(merged=True, sha=self.tested if self.fault == "wrong-response" else self.landed)
        elif endpoint.endswith("/pulls") and method == "POST":
            if self.fault == "late-creation":
                self.now += 300
            with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                r.api(self.ctx, endpoint, method=method, data=data)
            row = r.pr
        else:
            row = r.api(self.ctx, endpoint, method=method, data=data)
            if endpoint.endswith("/pulls/5") and row["merged"]:
                if self.fault == "cross-read":
                    self.now = self.end
                if self.fault == "wrong-actor":
                    row = dict(row, merged_by=dict(id=102))
                if self.fault == "wrong-ref":
                    row = dict(row, base=dict(row["base"], ref="main"))
                if self.fault == "wrong-head":
                    row = dict(row, head=dict(row["head"], sha=self.tested))
                if self.fault == "before-launch":
                    row = dict(row, merged_at=samples.iso(self.permit - 2))
            if "/activity?" in endpoint and len(row) == 2:
                if self.fault == "index":
                    row = row[1:]
                if self.fault == "wrong-activity":
                    row = [dict(row[0], after=self.tested), row[1]]
        return subprocess.CompletedProcess(argv, 0, wire(row), b"")

    def previous(self, action, **arguments):
        req = dict(samples.request(self.ctx, action), arguments=arguments, scope=self.scope.copy())
        tail = dict(action="request", previous=req["previous"], data=req)
        with patch.object(controller, "flow_tail", return_value=tail):
            approval = controller.authority(self.ctx, dict(op="authorize", request=req))
        with operations.ledger(self.ctx, "executor") as exe:
            ack = operations.Queue(self.ctx, exe).enqueue(req, approval)
        controller.settle(self.ctx, ack["request"])
        return controller.authority(self.ctx, dict(op="seal", request=ack["request"], approval=ack["approval"]))["anchor"]

    def accept_merge(self):
        ctx, c = self.ctx, self.ctx.config
        change = dict(repository=ctx.order["scm"], head=self.remote.head, base=ctx.order["main"],
                      tree=self.remote.tree, base_ref=c["integration"], head_ref=c["branch"])
        self.scope["seed"] = self.previous("seed-integration", repository=change["repository"],
                                           branch=c["integration"], base=change["base"], tree="1"*40,
                                           protection=c["protection"])
        self.scope["push"] = self.previous("push-branch", **change, branch=c["branch"])
        opened = self.previous("open-pr", **change)
        change.update(number=5)
        ci = self.previous("pr-ci", pr=opened, trigger=dict(change, event="pull_request"))
        self.action, self.arguments = "integrate", dict(change, ci=ci, pr=opened)
        with self.assertRaisesRegex(Blocked, "operation-accepted") as pending:
            self.advance()
        self.key = pending.exception.details["request_hash"]
        self.permit = self.job().approval["expires_at"]
        self.now, self.merged = self.permit - 1, self.permit

    def advance(self, **options):
        return clocks.ReceiptClock.advance(self, arguments=self.arguments, **options)

    def job(self):
        with operations.ledger(self.ctx, "executor") as exe:
            return operations.Queue(self.ctx, exe, read_only=True).last

    def history(self, *, issued=1, terminal=0, seal=None, received=0):
        with operations.ledger(self.ctx, "executor") as exe, operations.ledger(self.ctx, "authority") as auth, \
                locked(self.state / "flow") as flow:
            jobs = operations.Queue(self.ctx, exe, read_only=True).jobs
            self.assertEqual(list(jobs)[-1], self.key)
            job = jobs[self.key]
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             ["approved"] + ([seal] if seal else []))
            events = [e["action"] for e in exe.events if e["data"].get("operation") == job.operation]
            self.assertEqual((events.count("issued"), events.count("terminal")), (issued, terminal))
            self.assertEqual(sum(e["action"] == "received" for e in flow.events), received)
            self.assertEqual(sum(e["action"] == "request" for e in flow.events), 1)
            return exe.head, auth.head, flow.head

    def receive(self):
        receipt = self.advance()
        self.history(terminal=1, seal="sealed", received=1)
        job = self.job()
        sent = decode((self.state / "put").read_bytes())["at"]
        self.assertLess(sent, self.permit)
        self.assertEqual(job.issued, {"merge": sent})
        self.assertEqual((job.terminal["started_at"], job.terminal["at"]), (sent, self.merged))
        self.assertEqual(receipt.data["commit"], self.landed)
        self.assertEqual(decode(job.read("merge.json"))["merged_at"], samples.iso(self.merged))
        self.assertEqual(decode(job.read("main-activity.json"))["after"], self.landed)
        self.assertEqual(self.remote.writes, ["seed", "push", "pr", "merge"])
        return receipt

    def stopped(self, reason, *, issued=1):
        with self.assertRaisesRegex(Blocked, reason):
            controller.settle(self.ctx, self.key)
        before = self.history(issued=issued)
        self.assertEqual(self.job().failure, reason)
        self.fault, self.now = None, self.permit - 1
        with patch.object(subprocess, "run", side_effect=AssertionError("repeated provider command")):
            with self.assertRaisesRegex(Blocked, reason):
                controller.settle(self.ctx, self.key)
        self.assertEqual(self.history(issued=issued), before)

    def test_matching_merge_can_complete_on_either_side_of_the_start_permit(self):
        for public in (True, False):
            for offset in (-1, 0, 1):
                with self.subTest(public=public, offset=offset), self.order(public=public):
                    self.accept_merge()
                    self.now, self.fault = self.permit - 8, "prepare"
                    self.merged += offset
                    controller.settle(self.ctx, self.key)
                    self.receive()
                    self.assertEqual(self.job().issued, {"merge": self.permit - 4})

    def test_creation_activities_and_opened_pr_can_also_finish_at_expiry(self):
        with self.order():
            self.fault = "late-creation"
            self.accept_merge()
            with operations.ledger(self.ctx, "executor") as exe:
                jobs = list(operations.Queue(self.ctx, exe, read_only=True).jobs.values())
                self.assertEqual([j.action for j in jobs[:3]], ["seed-integration", "push-branch", "open-pr"])
                for j in jobs[:3]:
                    self.assertEqual(j.terminal["at"], j.approval["expires_at"])
                    self.assertEqual(j.terminal["started_at"], j.terminal["at"] - 300)

    def test_expiry_before_dispatch_during_preparation_or_after_fence_forbids_launch(self):
        write = operations.Operation.write

        def persist(op, name, value):
            write(op, name, value)
            if name == "issued" and self.fault == "slow-fence":
                self.now = self.permit

        for public in (True, False):
            for fault in ("start-p", "slow-setup", "slow-fence"):
                with self.subTest(public=public, fault=fault), self.order(public=public):
                    self.accept_merge()
                    self.fault = fault
                    if fault == "start-p":
                        self.now = self.permit
                    with patch.object(operations.Operation, "write", persist):
                        self.stopped("expired-or-unapproved-effect", issued=int(fault == "slow-fence"))
                    self.assertFalse((self.state / "put").exists())
                    self.assertEqual(self.remote.writes, ["seed", "push", "pr"])

    def test_interrupted_issuance_is_neither_a_transport_error_nor_permission_to_try_again(self):
        write = operations.Operation.write

        def interrupt(op, name, value):
            write(op, name, value)
            if name == "issued":
                raise OSError("interrupted after sync")

        with self.order():
            self.accept_merge()
            with patch.object(operations.Operation, "write", interrupt), self.assertRaises(OSError):
                controller.settle(self.ctx, self.key)
            before = self.history()
            self.now = self.permit + 1
            with patch.object(time, "sleep"), self.assertRaisesRegex(Blocked, "unconfirmed-effect"):
                controller.settle(self.ctx, self.key)
            self.assertEqual(self.history(), before)
            self.assertFalse((self.state / "put").exists())

    def interrupt(self, fault):
        pid = os.fork()
        if pid == 0:
            try:
                self.fault = fault
                with patch.object(time, "sleep", side_effect=lambda _: os._exit(74)):
                    controller.settle(self.ctx, self.key)
            finally:
                os._exit(75)
        self.assertEqual(os.waitpid(pid, 0)[1], (73 if fault == "lost" else 74) << 8)
        self.now = self.merged + 1
        self.history()

    def reveal(self):
        original = decode((self.state / "provider").read_bytes())
        r = self.remote
        r.pr, r.main, r.started[11] = original["pr"], original["main"], original["at"]
        r.writes, self.message = original["writes"], original["message"]

    def test_lost_merge_reply_after_one_write_allows_only_matching_readback(self):
        for public in (True, False):
            with self.subTest(public=public), self.order(public=public):
                self.accept_merge()
                self.merged += 1
                self.interrupt("lost")
                with patch.object(time, "sleep") as wait, self.assertRaisesRegex(Blocked, "unconfirmed-effect"):
                    controller.settle(self.ctx, self.key)
                self.assertEqual(wait.call_count, 3)
                self.assertIsNone(self.job().failure)
                self.assertNotIn("merge.json", self.job().items)
                self.history()
                self.reveal()
                controller.settle(self.ctx, self.key)
                receipt = self.receive()
                self.assertNotIn("merge-response.json", self.job().items)
                self.now += 1801
                self.previous("read-main", integration=receipt.anchor, number=5)
                self.assertEqual(self.job().terminal["at"], self.now)
                self.assertFalse(any(method == "PUT" for method, _ in self.calls))

    def test_interrupted_activity_wait_keeps_the_original_merge_clock(self):
        for offset in (300, 301):
            with self.subTest(offset=offset), self.order():
                self.accept_merge()
                self.interrupt("index")
                before = self.job()
                self.assertIn("merge-response.json", before.items)
                self.assertNotIn("main-activity.json", before.items)
                original = before.read("merge.json")
                self.reveal()
                self.now = self.merged + offset
                if offset == 300:
                    controller.settle(self.ctx, self.key)
                    self.receive()
                else:
                    self.stopped("stale-flow-receipt")
                self.assertEqual(self.job().read("merge.json"), original)
                self.assertFalse(any(method == "PUT" for method, _ in self.calls))

    def test_order_cutoff_retains_observed_facts_without_late_terminal(self):
        for crossed in ("response", "cross-read"):
            with self.subTest(crossed=crossed), self.order(lifetime=301):
                self.accept_merge()
                self.fault = crossed
                if crossed == "response":
                    self.merged = self.end
                self.stopped("expired-private-grant")
                self.assertIn("merge-response.json", self.job().items)
                self.assertEqual("merge.json" in self.job().items, crossed == "cross-read")
                self.assertEqual(self.calls[-1][0], "PUT" if crossed == "response" else "GET")
                self.assertEqual(self.remote.writes.count("merge"), 1)

    def test_timely_merge_and_seal_do_not_extend_first_receipt(self):
        # Flow checks receipt age first when both clocks have expired.
        for lifetime, delay, reason in ((601, 300, None), (601, 301, "stale-flow-receipt"),
                                        (600, 300, "expired-private-grant"), (602, 301, "stale-flow-receipt")):
            with self.subTest(lifetime=lifetime, delay=delay), self.order(lifetime=lifetime):
                self.accept_merge()
                controller.settle(self.ctx, self.key)
                self.now = self.merged + 299
                if not reason:
                    self.advance(receive=self.merged + delay)
                    self.history(terminal=1, seal="sealed", received=1)
                else:
                    with self.assertRaisesRegex(Blocked, reason):
                        self.advance(receive=self.merged + delay)
                    before = self.history(terminal=1, seal="sealed")
                    self.now = self.merged + 299
                    with self.assertRaisesRegex(Blocked, reason):
                        self.advance()
                    self.assertEqual(self.history(terminal=1, seal="sealed"), before)
                self.assertEqual(self.remote.writes.count("merge"), 1)

    def test_uncertain_transport_can_reconcile_but_conflicts_remain_final(self):
        with self.order():
            self.accept_merge()
            self.fault = "unknown"
            with patch.object(time, "sleep"):
                controller.settle(self.ctx, self.key)
            self.receive()
            self.assertNotIn("merge-response.json", self.job().items)
        for fault, reason in (("denied", "github-write-denied"), ("wrong-response", "wrong-integration"),
                              ("wrong-actor", "wrong-integration"), ("wrong-ref", "wrong-flow-pr"),
                              ("wrong-head", "wrong-flow-pr"), ("before-launch", "wrong-integration"),
                              ("wrong-tree", "wrong-github-tree"), ("wrong-parent", "wrong-github-tree"),
                              ("wrong-activity", "wrong-github-activity")):
            with self.subTest(fault=fault), self.order():
                self.accept_merge()
                self.fault = fault
                self.stopped(reason)
                self.assertEqual(sum(m == "PUT" for m, _ in self.calls), 1)
                self.assertEqual(self.remote.writes.count("merge"), int(fault != "denied"))

    def test_independent_verifier_cannot_replace_a_refusal_after_actual_merge(self):
        with self.order():
            self.accept_merge()
            controller.settle(self.ctx, self.key)
            original = self.job().terminal
            self.fault = "wrong-tree"
            with self.assertRaisesRegex(Blocked, "wrong-github-tree"):
                self.advance()
            heads = self.history(terminal=1, seal="refused")
            self.fault = None
            with patch.object(subprocess, "run", side_effect=AssertionError("repeated provider command")):
                with self.assertRaisesRegex(Blocked, "wrong-github-tree"):
                    controller.authority(self.ctx, dict(op="seal", request=self.key, approval=self.job().permit))
            self.assertEqual(self.history(terminal=1, seal="refused"), heads)
            self.assertEqual(self.job().terminal, original)
            self.assertEqual(self.remote.writes.count("merge"), 1)
