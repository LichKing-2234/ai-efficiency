"""Bounded reconciliation with byte-exact local ledgers and synthetic native services."""
import fcntl
import io
import os
import subprocess
import time
import unittest
from contextlib import ExitStack, nullcontext
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

from delivery_support import sha
from delivery import controller, github, native_process, operations, orca
from delivery.common import Blocked, decode, sha256
from delivery.flow import Flow, wire
from delivery.journal import locked
from delivery.private_order import put
import test_delivery_controller as samples
from test_delivery_github_reads import GO_ERROR, JOB_TEXT, annotated_watch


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

    def child_read(self, success, failure, invalid=b""):
        """A real, offline child fails once, then has a valid reply ready."""
        root = self.ctx.root
        child = root / "gh"
        child.write_text("""#!/bin/sh
set -eu
test "$#" -eq 6 && test "$1" = api && test "$5" = GET || exit 2
printf '%s\\n' "$6" >> observations
if test -s failure; then
    /bin/cat failure >&2
    : > failure
    exit 1
fi
if test -s invalid; then
    /bin/cat invalid
    : > invalid
    exit 0
fi
/bin/cat success
""")
        child.chmod(0o700)
        (root / "success").write_bytes(wire(success))
        (root / "failure").write_bytes(failure)
        (root / "invalid").write_bytes(invalid)
        self.stack.enter_context(patch.object(native_process, "program", return_value=str(child)))
        return root / "observations"

    def read_landing(self, ctx, path, *, method="GET", **kw):
        self.assertEqual(method, "GET")
        if path.startswith(self.target):
            return github.api(ctx, "repos/" + ctx.order["scm"] + path)
        return self.get(ctx, path)

    def drive_accepted(self, sleep, *, resume=False):
        """Enter at the original request. Use the actual driver, ledgers and authority frames."""
        ctx = self.ctx
        if not resume:
            (ctx.root / "state").mkdir(mode=0o700)
            with locked(ctx.root / "state/flow", create=True) as log:
                log.append("open", ctx.anchor)
        self.replies_sent = []
        def advance(args):
            reply = controller.adapter(ctx, self.lookup)
            if reply == self.ack:
                raise Blocked("operation-accepted", head=args.head, request_hash=self.key)
            request = wire(dict(self.lookup, op="seal"))
            peer = SimpleNamespace(makefile=lambda mode: io.BytesIO(request), sendall=self.replies_sent.append)
            controller.serve(ctx, peer, controller.authority)
            answer = decode(self.replies_sent[-1])
            if "refused" in answer:
                raise Blocked(answer["refused"], head=args.head, request_hash=self.key)
            return answer
        # A real child can cause subprocess.wait to sleep while reaping it.
        # Record only the controller's retry decisions.
        clock = SimpleNamespace(time=lambda: self.clock, sleep=sleep)
        with operations.ledger(ctx, "driver", create=not resume) as driver, \
                patch.object(controller, "connected", return_value=nullcontext((None, None))), \
                patch.object(controller, "advance", side_effect=advance), patch.object(controller, "time", clock):
            return controller.drive(ctx, SimpleNamespace(status=False, resume=resume, head=None), driver)

    def prepare_landing(self, read_main, verify):
        self.landing(response=False)
        self.history = [self.merged, self.seed]
        ctx = self.ctx
        if read_main:
            controller.settle(ctx, self.key)
            seal = controller.authority(ctx, dict(op="seal", request=self.key, approval=self.ack["approval"]))
            self.clock += 1
            self.ack = self.accept("read-main", integration=seal["anchor"], number=9)
            self.key = self.ack["request"]
        if verify:
            controller.settle(ctx, self.key)
        self.lookup = dict(op="original", request=self.key, approval=self.ack["approval"])

    def denied_landing(self, target, *, read_main=False, verify=False):
        self.prepare_landing(read_main, verify)
        ctx = self.ctx
        before = controller.adapter(ctx, self.lookup)
        self.target = target
        reads = self.child_read(self.pr if target == "/pulls/9" else self.history,
                                b"gh: Forbidden (HTTP 403) private-response\n")
        waits = []
        with patch.object(github, "repo_api", side_effect=self.read_landing):
            try:
                self.drive_accepted(waits.append)
            except Blocked as error:
                reason = error.reason
            else:
                reason = "completed"
        with operations.ledger(ctx, "authority") as auth, operations.ledger(ctx, "executor") as log:
            job = operations.Queue(ctx, log, read_only=True).last
            result = (reason, len(reads.read_text().splitlines()), waits, auth.events[-1]["action"])
            self.assertEqual(result, ("github-auth", 1, [], "refused" if verify else "approved"))
            self.assertEqual(job.terminal or job.ack, before)
            self.assertEqual(bool(job.terminal), verify)
            self.assertEqual(job.issued, {"read": self.start + 1} if read_main else {"merge": self.start})
            merged = job.previous("integrate") if read_main else job
            self.assertNotIn("merge-response.json", merged.items)
            if target == "/activity?":
                self.assertEqual(decode(merged.read("merge.json"))["sha"], self.landed)
        if verify:
            self.assertEqual(controller.adapter(ctx, self.lookup), before)
            with self.assertRaisesRegex(Blocked, "github-auth"):
                controller.authority(ctx, dict(self.lookup, op="seal"))
        else:
            with self.assertRaisesRegex(Blocked, "github-auth"):
                controller.adapter(ctx, self.lookup)
        self.assertEqual(len(reads.read_text().splitlines()), 1)
        self.assertEqual(self.replies_sent, [wire(dict(refused="github-auth"))] if verify else [])
        for path in ctx.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"private-response", path.read_bytes())

    def test_forbidden_merge_activity_stops_on_first_read_without_replaying_lost_write(self):
        self.denied_landing("/activity?")

    def test_authority_activity_denial_neither_reconnects_nor_seals_nor_echoes_the_response(self):
        self.denied_landing("/activity?", verify=True)

    def test_forbidden_read_main_activity_cannot_use_a_later_success(self):
        self.denied_landing("/activity?", read_main=True)

    def test_authority_read_main_activity_denial_cannot_use_a_later_success(self):
        self.denied_landing("/activity?", read_main=True, verify=True)

    def test_forbidden_pull_detail_cannot_use_a_later_success(self):
        self.denied_landing("/pulls/9")

    def test_authority_pull_detail_denial_cannot_use_a_later_success(self):
        self.denied_landing("/pulls/9", verify=True)

    def test_reopening_same_merge_after_executor_refusal_cannot_seal_a_later_success(self):
        self.reopen_denied_merge(verify=False)

    def test_reopening_same_merge_after_authority_refusal_cannot_seal_a_later_success(self):
        self.reopen_denied_merge(verify=True)

    def test_exit_after_executor_refusal_before_driver_stop_never_reopens_the_channels(self):
        self.reopen_denied_merge(verify=False, crash=True)

    def test_exit_after_authority_refusal_before_peer_reply_never_reopens_the_channels(self):
        self.reopen_denied_merge(verify=True, crash=True)

    def reopen_denied_merge(self, *, verify, crash=False, read_main=False, invalid=False):
        self.prepare_landing(read_main, verify)
        self.target = "/pulls/9" if read_main else "/activity?"
        reads = self.child_read(self.pr if read_main else self.history,
                                b"" if invalid else b"gh: Forbidden (HTTP 403)\n",
                                b'{"private-response":' if invalid else b"")
        with patch.object(github, "repo_api", side_effect=self.read_landing):
            job = self.assert_stopped_after_restart("invalid-native-original" if invalid else "github-auth",
                                                    reads, verify, crash=crash)
        self.assertEqual(job.issued, {"read": self.start + 1} if read_main else {"merge": self.start})
        merge = job.previous("integrate") if read_main else job
        self.assertEqual(decode(merge.read("merge.json"))["sha"], self.landed)
        self.assertNotIn("merge-response.json", merge.items)

    def assert_stopped_after_restart(self, expected, reads, verify, *, crash=False, elapsed=1):
        failed_at = self.clock
        result = self.ctx.root / "first-reason"
        pid = os.fork()
        if pid == 0:
            try:
                if crash:
                    append = controller.Journal.append
                    def interrupt(log, action, *args, **kwargs):
                        append(log, action, *args, **kwargs)
                        if action in ("blocked", "refused"):
                            os._exit(76)
                    controller.Journal.append = interrupt
                self.drive_accepted(self.tick)
            except Blocked as error:
                result.write_text(error.reason)
                os._exit(73)
            finally:
                os._exit(75)
        self.assertEqual(os.waitpid(pid, 0)[1], (76 if crash else 73) << 8)
        originals = {p: sha256(p.read_bytes()) for p in self.ctx.home.rglob("*") if p.is_file()}
        with operations.ledger(self.ctx, "driver") as driver:
            self.assertEqual(driver.events[-1]["action"], ("advance" if verify else "waiting") if crash else "stop")
        self.clock += elapsed
        try:
            self.drive_accepted(self.tick, resume=True)
        except Blocked as error:
            reason = error.reason
        else:
            reason = "completed"
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.ack, self.ack)
            self.assertEqual((reason, len(reads.read_text().splitlines()), bool(job.terminal),
                              any(e["action"] == "sealed" and e["data"]["request"] == self.key for e in auth.events)),
                             (expected, 1, verify, False))
            event = (auth if verify else log).events[-1]
            self.assertEqual(event["action"], "refused" if verify else "blocked")
            self.assertEqual(event["at"], failed_at)
            data = event["data"]
            self.assertEqual((data["request"], data["operation"]), (self.key, self.ack["operation"]))
            self.assertEqual(data["reason" if verify else "value"], expected)
            if verify:
                self.assertEqual((data["phase"], data["approval"]), ("seal", job.permit))
            else:
                self.assertEqual(job.failure, expected)
        if not crash:
            self.assertEqual(result.read_text(), expected)
        self.assertEqual({p: sha256(p.read_bytes()) for p in self.ctx.home.rglob("*") if p.is_file()}, originals)
        self.assertFalse(any(b"private-response" in p.read_bytes() for p in originals))
        self.assertEqual(self.replies_sent, [])
        return job

    def test_torn_refusal_is_never_repaired_into_a_success(self):
        self.prepare_landing(False, True)
        self.target = "/activity?"
        reads = self.child_read(self.history, b"gh: HTTP 403\n")
        append = controller.Journal.append
        def tear(log, action, *args, **kwargs):
            if action == "refused":
                with patch.object(os, "replace", side_effect=InterruptedError):
                    return append(log, action, *args, **kwargs)
            return append(log, action, *args, **kwargs)
        path = self.ctx.home / "authority"
        with patch.object(github, "repo_api", side_effect=self.read_landing):
            with patch.object(controller.Journal, "append", tear), self.assertRaisesRegex(Blocked, "incomplete-state"):
                self.drive_accepted(self.tick)
            raw = {p.name: p.read_bytes() for p in path.iterdir()}
            self.assertIn("pending", raw)
            event = decode(raw["events"].splitlines()[-1])
            self.assertEqual((event["action"], event["data"]["reason"]), ("refused", "github-auth"))
            with self.assertRaisesRegex(Blocked, "incomplete-state"):
                self.drive_accepted(self.tick, resume=True)
        self.assertEqual({p.name: p.read_bytes() for p in path.iterdir()}, raw)
        self.assertEqual(len(reads.read_text().splitlines()), 1)

    def test_executor_rejects_invalid_activity_json_across_restart(self):
        self.reopen_denied_merge(verify=False, invalid=True)

    def test_authority_rejects_invalid_activity_json_across_restart(self):
        self.reopen_denied_merge(verify=True, invalid=True)

    def test_executor_rejects_denied_postmerge_pr_across_restart(self):
        self.reopen_denied_merge(verify=False, read_main=True)

    def test_authority_rejects_denied_postmerge_pr_across_restart(self):
        self.reopen_denied_merge(verify=True, read_main=True)

    def reopen_ci(self, *, verify, jobs=False, invalid=False):
        failure = b"gh: HTTP 429" if jobs else b"gh: HTTP 403"
        reads, endpoint = self.pinned_read(b"" if invalid else failure, verify=verify, push=jobs, jobs=jobs,
                                           invalid=b'{"private-response":' if invalid else b"")
        expected = "invalid-ci-response" if invalid else ("github-quota" if jobs else "github-auth")
        job = self.assert_stopped_after_restart(expected, reads, verify)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(decode(job.read("completed.json"))["id"], self.run_id)

    def test_executor_rejects_pr_detail_403_across_restart(self):
        self.reopen_ci(verify=False)

    def test_authority_rejects_pr_detail_403_across_restart(self):
        self.reopen_ci(verify=True)

    def test_executor_rejects_push_jobs_429_across_restart(self):
        self.reopen_ci(verify=False, jobs=True)

    def test_authority_rejects_push_jobs_429_across_restart(self):
        self.reopen_ci(verify=True, jobs=True)

    def test_executor_rejects_invalid_pr_run_json_across_restart(self):
        self.reopen_ci(verify=False, invalid=True)

    def test_authority_rejects_invalid_pr_run_json_across_restart(self):
        self.reopen_ci(verify=True, invalid=True)

    def test_executor_stops_on_unknown_http_for_pinned_pr_detail_across_restart(self):
        reads, endpoint = self.pinned_read(b"gh: HTTP 418", verify=False)
        job = self.assert_stopped_after_restart("github-read-failed", reads, False)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(decode(job.read("completed.json"))["id"], self.run_id)

    def test_authority_stops_on_unknown_http_for_push_jobs_across_restart(self):
        reads, endpoint = self.pinned_read(b"gh: HTTP 418", verify=True, push=True, jobs=True)
        job = self.assert_stopped_after_restart("github-read-failed", reads, True)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))

    def test_executor_never_retries_a_mixed_detail_after_reopen(self):
        reads, endpoint = self.pinned_read(b"gh: HTTP 503\nx509: certificate error", verify=False)
        job = self.assert_stopped_after_restart("github-read-failed", reads, False)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(decode(job.read("completed.json"))["updated_at"], self.row["updated_at"])
        self.assertNotIn("jobs.json", job.items)

    def test_authority_never_seals_after_a_mixed_push_jobs_response(self):
        reads, endpoint = self.pinned_read(b"gh: private-response (HTTP 502)", verify=True, push=True, jobs=True)
        job = self.assert_stopped_after_restart("github-read-failed", reads, True)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))

    def authorization(self):
        req = samples.request(self.ctx)
        self.stack.enter_context(patch.object(controller, "flow_tail", return_value=dict(
            action="request", previous=req["previous"], data=req)))
        return dict(op="authorize", request=req)

    def test_bound_authorization_denial_survives_reopen_without_issuing_a_permit(self):
        message = self.authorization()
        first = self.clock
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.ctx.config["coordinator"]), \
                patch.object(orca, "call", return_value=dict(run=None)) as call, \
                patch.object(self.ctx, "runner", side_effect=lambda: orca.binding(self.ctx)), \
                self.assertRaisesRegex(Blocked, "wrong-orca-run"):
            controller.authority(self.ctx, message)
        call.assert_called_once_with(self.ctx, "run-current", "--from", self.ctx.config["coordinator"])
        self.clock += 1
        with patch.object(self.ctx, "runner") as verify, self.assertRaisesRegex(Blocked, "wrong-orca-run"):
            controller.authority(self.ctx, message)
        verify.assert_not_called()
        with operations.ledger(self.ctx, "authority") as log:
            self.assertEqual(log.events[-1]["at"], first)
            self.assertEqual(controller.authority_refusal(log), dict(
                phase="authorize", request=self.ctx.check(message["request"]), approval=None,
                operation=None, reason="wrong-orca-run"))
        with patch.object(self.ctx, "grant", sha("another-grant")), \
                self.assertRaisesRegex(Blocked, "native-history-conflict"):
            controller.authority(self.ctx, message)

    def test_clean_authorization_retry_cannot_replace_a_lost_or_expired_permit(self):
        message = self.authorization()
        with patch.object(self.ctx, "runner", side_effect=Blocked("native-read-unavailable")), \
                self.assertRaisesRegex(Blocked, "native-read-unavailable"):
            controller.authority(self.ctx, message)
        permit = controller.authority(self.ctx, message)
        self.clock = permit["expires_at"] - 1
        self.assertEqual(controller.authority(self.ctx, message), permit)
        for _ in range(2):
            self.clock += 1
            with self.assertRaisesRegex(Blocked, "expired-or-unapproved-effect"):
                controller.authority(self.ctx, message)
        with operations.ledger(self.ctx, "authority") as log:
            self.assertEqual([e["action"] for e in log.events if e["data"].get("request") == permit["request"]],
                             ["approved", "refused"])
            self.assertEqual(log.events[-1]["at"], permit["expires_at"])
            self.assertEqual(controller.authority_refusal(log)["approval"], sha256(wire(permit)))

    def test_expired_unissued_approval_cannot_reenter_the_provider(self):
        ack = self.accept("integrate", issue=False, number=9)
        self.clock += 300
        cutoff = self.clock
        with patch.object(github.Github, "observe", side_effect=Blocked("provider-called")) as observe:
            for _ in range(2):
                with self.assertRaisesRegex(Blocked, "expired-or-unapproved-effect"):
                    controller.settle(self.ctx, ack["request"])
                self.clock += 1
            observe.assert_not_called()
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual((job.failure, log.events[-1]["at"]), ("expired-or-unapproved-effect", cutoff))
            self.assertFalse(job.issued)
            self.assertFalse((job.path / "issued.json").exists())

    def test_denial_before_merge_fence_forbids_issuance_and_reapproval(self):
        ctx = self.ctx
        ack = self.accept("integrate", issue=False, number=9)
        reads = self.child_read({}, b"gh: HTTP 403\n")
        with patch.object(github, "identity"), self.assertRaisesRegex(Blocked, "github-auth"):
            controller.settle(ctx, ack["request"])
        self.clock += 1
        with operations.ledger(ctx, "executor") as log:
            queue = operations.Queue(ctx, log)
            job = queue.last
            with self.assertRaisesRegex(Blocked, "github-auth"):
                queue.enqueue(job.request, job.approval)
            with self.assertRaisesRegex(Blocked, "github-auth"):
                job.issue("merge")
            self.assertFalse(job.issued)
            self.assertFalse((job.path / "issued.json").exists())
        with self.assertRaisesRegex(Blocked, "github-auth"):
            controller.authority(ctx, dict(op="authorize", request=job.request))
        with self.assertRaisesRegex(Blocked, "github-auth"):
            controller.settle(ctx, ack["request"])
        self.assertEqual(reads.read_text().splitlines(), ["repos/" + ctx.order["scm"] + "/pulls/9"])

    def test_unknown_merge_only_reconciles_when_the_same_pr_reports_success(self):
        self.prepare_landing(False, False)
        with patch.dict(self.pr, merged=False, state="open"), self.assertRaisesRegex(Blocked, "unconfirmed-effect"):
            self.drive_accepted(self.tick)
        self.assertEqual(self.clock, self.start + 2 + 4 + 8)
        with operations.ledger(self.ctx, "executor") as log:
            pending = operations.Queue(self.ctx, log).last
            self.assertEqual(pending.issued, {"merge": self.start})
            self.assertNotIn("merge.json", pending.items)
            self.assertIsNone(pending.failure)
            self.assertIsNone(pending.terminal)
        self.drive_accepted(self.tick, resume=True)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.issued, pending.issued)
            self.assertEqual(job.ack, pending.ack)
            self.assertEqual(job.terminal["data"]["commit"], self.landed)
            self.assertEqual(job.terminal["at"], self.start)
            self.assertNotIn("merge-response.json", job.items)

    def test_lost_merge_reply_and_interrupted_lookup_only_reread_the_original(self):
        self.prepare_landing(False, False)
        self.target = "/activity?"
        reads = self.child_read(self.history, b"gh: connection reset by peer\n")
        def interrupt(seconds):
            self.tick(seconds)
            raise InterruptedError
        with patch.object(github, "repo_api", side_effect=self.read_landing):
            with self.assertRaisesRegex(Blocked, controller.UNAVAILABLE):
                self.drive_accepted(interrupt)
            with operations.ledger(self.ctx, "executor") as log:
                job = operations.Queue(self.ctx, log).last
                merged = job.read("merge.json")
                self.assertEqual(decode(merged)["sha"], self.landed)
                self.assertNotIn("merge-response.json", job.items)
                self.assertIsNone(job.failure)
            self.clock += 27
            self.drive_accepted(self.tick, resume=True)
            controller.authority(self.ctx, dict(self.lookup, op="seal"))
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.issued, {"merge": self.start})
            self.assertEqual(job.read("merge.json"), merged)
            self.assertEqual(job.terminal["at"], self.start)
            self.assertEqual(job.terminal["data"]["commit"], self.landed)
        observed = reads.read_text().splitlines()
        self.assertEqual(observed, [observed[0]] * 3)  # reset, executor, independent reread

    def test_watch_quota_stops_the_same_request_after_a_later_success_becomes_visible(self):
        self.start_ci()
        running = dict(self.row, status="in_progress", conclusion=None)
        def invoke(ctx, program, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                self.clock += 5
                return subprocess.CompletedProcess([], 1, b"", b"HTTP 429")
            return self.github_get(ctx, program, args, **kwargs)
        with patch.object(github, "invoke", side_effect=invoke), \
                patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running), \
                self.assertRaisesRegex(Blocked, "github-quota"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(self.reads, ["index", "detail"])
        self.clock += 1
        with self.assertRaisesRegex(Blocked, "github-quota"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(self.reads, ["index", "detail"])
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual((job.failure, log.events[-1]["at"]), ("github-quota", self.began + 5))
            self.assertNotIn("completed.json", job.items)
            self.assertIsNone(job.terminal)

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

    def test_activity_can_postdate_the_merge_but_cannot_move_its_seal_deadline(self):
        self.landing(response=False)
        self.merged["timestamp"] = samples.iso(self.start + 27)
        self.clock = self.start + 26
        def delay(seconds):
            self.tick(seconds)
            self.history = [self.merged, self.seed]
        with patch.object(time, "sleep", side_effect=delay):
            controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.terminal["at"], self.start)
            self.assertEqual(decode(job.read("main-activity.json"))["at"], samples.iso(self.start + 27))
            self.assertEqual(job.finished, self.start + 28)
            self.assertEqual(job.issued, {"merge": self.start})
        self.clock = self.start + 300
        seal = dict(op="seal", request=self.key, approval=self.ack["approval"])
        self.assertEqual(controller.authority(self.ctx, seal)["anchor"], sha256(wire(job.terminal)))

    def test_delayed_activity_can_arrive_on_the_last_second_but_not_extend_reverification(self):
        self.landing()
        self.clock = self.start + 299
        def last_second(seconds):
            self.assertEqual(seconds, 1)
            self.tick(seconds)
            self.history = [dict(self.merged, timestamp=samples.iso(self.start + 299)), self.seed]
        with patch.object(time, "sleep", side_effect=last_second) as pause:
            controller.settle(self.ctx, self.key)
        pause.assert_called_once_with(1)
        self.assertEqual(self.clock, self.start + 300)
        self.clock += 1
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.authority(self.ctx, dict(op="seal", request=self.key, approval=self.ack["approval"]))
        with operations.ledger(self.ctx, "authority") as log:
            self.assertEqual([e["action"] for e in log.events[-2:]], ["approved", "refused"])
            self.assertEqual(log.events[-1]["data"]["reason"], "stale-flow-receipt")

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
        self.merged["timestamp"] = samples.iso(self.start + 27)
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)

    def missing_at_cutoff(self, action, *, verify=False, crash=False):
        """The only missing read in the child is already green in the reopening process."""
        reads = self.ctx.root / "last-read"
        parent = os.getpid()
        def visible():
            with reads.open("a") as stream:
                stream.write(action + "\n")
            return os.getpid() == parent
        if action in ("pr-ci", "main-ci"):
            self.prepare_ci(action == "main-ci", False)
            self.lookup = dict(self.seal, op="original")
            # Align the last job and run clock so a second read in this same
            # second would still be inside both windows without a durable stop.
            for item in self.jobs:
                item["completed_at"] = samples.iso(self.began)
            if verify:
                controller.settle(self.ctx, self.key)
            else:
                with operations.ledger(self.ctx, "executor") as log:
                    operations.Queue(self.ctx, log).last.issue("observe")
            self.clock = self.began + 300
            self.replies["jobs"] = lambda: dict(total_count=4, jobs=self.jobs if visible() else self.jobs[:3])
        else:
            self.prepare_landing(action == "read-main", verify)
            self.clock = self.start + 300
            def get(ctx, path, **kw):
                if path.startswith("/activity?") and not visible():
                    return [self.seed]
                return self.get(ctx, path, **kw)
            self.stack.enter_context(patch.object(github, "repo_api", side_effect=get))
        job = self.assert_stopped_after_restart("stale-flow-receipt", reads, verify, crash=crash, elapsed=0)
        self.assertEqual(job.action, action)
        self.assertEqual(list(job.issued), [operations.EFFECTS[action]])
        if action == "read-main":
            self.assertIn("main-activity.json", job.previous("integrate").items)
            self.assertEqual("main-activity.json" in job.items, verify)
        else:
            self.assertIn("merge.json" if action == "integrate" else "completed.json", job.items)
        self.assertEqual(bool(job.terminal), verify)

    def test_read_main_missing_at_cutoff_cannot_reopen_in_the_same_second(self):
        self.missing_at_cutoff("read-main")

    def test_read_main_authority_refuses_before_losing_the_cutoff_reply(self):
        self.missing_at_cutoff("read-main", verify=True, crash=True)

    def test_unacknowledged_merge_with_missing_activity_keeps_its_stop_and_write_fence(self):
        self.missing_at_cutoff("integrate", crash=True)

    def test_merge_verification_missing_at_cutoff_cannot_reopen_in_the_same_second(self):
        self.missing_at_cutoff("integrate", verify=True)

    def test_pr_jobs_missing_at_cutoff_cannot_reopen_in_the_same_second(self):
        self.missing_at_cutoff("pr-ci")

    def test_push_job_verification_missing_at_cutoff_cannot_reopen_in_the_same_second(self):
        self.missing_at_cutoff("main-ci", verify=True)

    def test_pending_seal_reaches_cutoff_between_channel_reply_and_next_wait(self):
        self.prepare_landing(True, True)
        self.clock = self.start + 299
        self.history = [self.seed]
        serve = controller.serve
        def reply(*args):
            serve(*args)
            self.assertEqual(decode(self.replies_sent[-1]), {"refused": "native-evidence-pending"})
            self.clock += 1
        with patch.object(controller, "serve", side_effect=reply), self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(self.fail)
        self.assertEqual(self.clock, self.start + 300)
        self.assert_expired_seal()

    def test_seal_wait_budget_is_final_even_if_the_provider_clock_stalls(self):
        self.prepare_landing(True, True)
        self.clock = self.start + 2
        self.history = [self.seed]
        waits = []
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(waits.append)
        self.assertEqual(sum(waits), 300)
        self.assert_expired_seal()

    def assert_expired_seal(self):
        self.history = [self.merged, self.seed]
        original = controller.adapter(self.ctx, self.lookup)
        with patch.object(github, "repo_api", wraps=self.get) as read, self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(self.fail, resume=True)
        read.assert_not_called()
        self.assertEqual(controller.adapter(self.ctx, self.lookup), original)
        with operations.ledger(self.ctx, "authority") as auth:
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             ["approved", "activity-wait", "refused"])
            self.assertEqual(auth.events[-1]["at"], self.clock)
            self.assertEqual(auth.events[-1]["data"]["reason"], "stale-flow-receipt")

    def test_read_main_cannot_complete_after_the_same_read_waited_past_its_window(self):
        self.interrupted_read(1, 302)

    def test_read_main_wait_at_merge_plus_three_cannot_reopen_at_plus_301(self):
        self.interrupted_read(3, 301)

    def interrupted_read(self, entered, resumed):
        self.prepare_landing(True, False)
        self.clock = self.start + entered
        self.history = [self.seed]
        pid = os.fork()
        if pid == 0:
            try:
                self.drive_accepted(lambda seconds: os._exit(78))
            finally:
                os._exit(79)
        self.assertEqual(os.waitpid(pid, 0)[1], 78 << 8)
        self.clock = self.start + resumed
        self.history = [self.merged, self.seed]
        with patch.object(github, "repo_api") as read:
            for _ in range(2):
                job = self.assert_no_new_terminal_or_seal("stale-flow-receipt", resume=True)
            read.assert_not_called()
        self.assertEqual(job.issued, {"read": self.start + 1})
        waits = [e["at"] for e in job.queue.log.events if e["action"] == "activity-wait"]
        self.assertEqual(waits, [self.start + entered])
        self.assertEqual(job.activity_until, self.start + 300)
        self.assertNotIn("ref.json", job.items)

    def assert_no_new_terminal_or_seal(self, reason, *, resume=False):
        try:
            self.drive_accepted(self.tick, resume=resume)
        except Blocked as error:
            observed = error.reason
        else:
            observed = "completed"
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.ack, self.ack)
            effects = [e["action"] for e in log.events if e["data"].get("request") == self.key]
            approvals = [e["action"] for e in auth.events if e["data"].get("request") == self.key]
            self.assertEqual((observed, effects.count("issued"), effects.count("terminal"),
                              approvals.count("approved"), approvals.count("sealed")), (reason, 1, 0, 1, 0))
            return job

    def test_watch_ambiguous_annotation_cannot_seal_a_later_green_pr_after_restart(self):
        output = annotated_watch(b"ordinary warning.\n" + GO_ERROR, event="pull_request")
        self.watch_error(0, b"", "github-read-failed", stdout=output)

    def test_watch_annotation_with_transport_error_and_503_stops_the_push_across_restart(self):
        output = annotated_watch(b"ordinary warning.\n" + GO_ERROR, number=45)
        self.watch_error(1, b"gh: HTTP 503\n", "github-read-failed", stdout=output, push=True)

    def test_watch_ambiguous_annotation_before_timeout_survives_restart(self):
        # Expire only after collecting both actual pipes, without racing a wall-clock sleep.
        run = subprocess.run
        def expire(argv, **kwargs):
            result = run(argv, **kwargs)
            if argv[1:3] == ["run", "watch"]:
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"], output=result.stdout, stderr=result.stderr)
            return result
        with patch.object(subprocess, "run", side_effect=expire):
            self.watch_error(0, b"HTTP 503\n", "github-read-failed",
                             stdout=annotated_watch(b"first\n" + GO_ERROR, event="pull_request"))

    def test_watch_annotation_is_not_valid_on_the_authority_api_error_stream(self):
        # Only the executor watches. The independent channel re-reads the exact API detail.
        reads, endpoint = self.pinned_read(b"HTTP 503\n" + annotated_watch(b"note\n" + GO_ERROR), verify=True)
        job = self.assert_stopped_after_restart("github-read-failed", reads, True, elapsed=0)
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))

    def test_watch_normal_annotation_only_wakes_the_pinned_run_and_requires_both_reads(self):
        self.start_ci()
        self.lookup = dict(self.seal, op="original")
        queued = dict(self.row, status="queued", conclusion=None)
        watches = []
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                watches.append(args[2])
                return subprocess.CompletedProcess([], 0, annotated_watch(JOB_TEXT, event="pull_request"), b"")
            if not watches:
                with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[queued]), detail=queued):
                    return self.github_get(ctx, name, args, **kwargs)
            return self.github_get(ctx, name, args, **kwargs)
        with patch.object(github, "invoke", side_effect=invoke):
            receipt = self.drive_accepted(self.tick)
        self.assertEqual(watches, [str(self.run_id)])
        self.assertEqual(self.reads, ["index", "detail", "detail"] + ["index", "detail", "jobs"]*2)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual((job.issued, job.ack), ({"observe": self.began}, self.ack))
            self.assertEqual(set(job.events), {("github-actions", str(self.run_id))})
            self.assertEqual(receipt["anchor"], sha256(wire(job.terminal)))

    def test_watch_zero_with_go_url_diagnostic_is_not_a_wakeup_after_reopening(self):
        self.watch_error(0, b"", "github-read-failed", stdout=(
            b'Get "https://api.github.com/repos/example/project/actions/runs/44": '
            b'tls: failed to verify certificate: x509: certificate signed by unknown authority\n'))

    def test_watch_late_unknown_stdout_cannot_override_a_pinned_push_after_reopening(self):
        self.watch_error(0, b"", "github-read-failed", push=True, stdout=(
            b"Refreshing run status every 45 seconds. Press Ctrl+C to quit.\n\n"
            b"unclassified error from upstream\n"))

    def test_watch_unknown_http_cannot_be_replaced_by_healthy_detail(self):
        self.watch_error(1, b"gh: HTTP 418\n", "github-read-failed")

    def test_watch_zero_with_unknown_http_is_not_a_wakeup(self):
        self.watch_error(0, b"gh: HTTP 418\n", "github-read-failed")

    def test_watch_zero_with_denial_is_not_a_wakeup(self):
        self.watch_error(0, b"gh: HTTP 403\n", "github-auth", push=True)

    def test_watch_zero_with_quota_on_stdout_is_not_a_wakeup(self):
        self.watch_error(0, b"", "github-quota", stdout=b'{"status":429}')

    def test_watch_unclassified_failure_is_not_an_event(self):
        self.watch_error(1, b"gh: private-response\n", "github-read-failed", push=True)

    def test_watch_contradictory_success_is_not_an_event(self):
        self.watch_error(0, b"", "github-read-failed", stdout=b"refreshing\ngh: unknown error\n")

    def test_watch_mixed_transport_and_http_cannot_reopen_on_a_green_result(self):
        self.watch_error(1, b"gh: HTTP 503\nx509: certificate signed by unknown authority", "github-read-failed")

    def test_watch_certificate_before_service_error_is_also_terminal(self):
        self.watch_error(1, b"x509: certificate signed by unknown authority\ngh: HTTP 503",
                         "github-read-failed", push=True)

    def test_watch_mixed_stdout_cannot_reopen_on_a_green_result(self):
        self.watch_error(1, b"gh: Not Found (HTTP 404)", "github-read-failed", stdout=b"private-response", push=True)

    def watch_error(self, code, diagnostic, reason, *, stdout=b"", push=False):
        """A real offline watch child. Every GET after it would be green."""
        self.prepare_ci(push, False)
        self.lookup = dict(self.seal, op="original")
        root = self.ctx.root
        program = root / "gh-watch"
        program.write_text("""#!/bin/sh
set -eu
test "$1" = run && test "$2" = watch
printf '%s\\n' "$3" >> watches
/bin/cat watch-stdout
/bin/cat watch-stderr >&2
exit "$(/bin/cat watch-exit)"
""")
        program.chmod(0o700)
        (root / "watch-stdout").write_bytes(stdout)
        (root / "watch-stderr").write_bytes(diagnostic)
        (root / "watch-exit").write_text(str(code))
        watches = root / "watches"
        reads = root / "read-order"
        running = dict(self.row, status="in_progress", conclusion=None)
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                return native_process.invoke(ctx, name, args, **kwargs)
            with reads.open("a") as stream:
                stream.write(args[-1] + "\n")
            if watches.exists():
                return self.github_get(ctx, name, args, **kwargs)
            with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                return self.github_get(ctx, name, args, **kwargs)
        with patch.object(native_process, "program", return_value=str(program)), \
                patch.object(github, "invoke", side_effect=invoke):
            job = self.assert_stopped_after_restart(reason, watches, False)
        self.assertEqual(watches.read_text().splitlines(), [str(self.run_id)])
        seen = reads.read_text().splitlines()
        self.assertEqual(len(seen), 2)
        self.assertIn("/actions/runs?", seen[0])
        self.assertTrue(seen[1].endswith("/actions/runs/" + str(self.run_id)))
        self.assertEqual(job.issued, {"observe": self.began})
        self.assertEqual(job.events, {})
        self.assertEqual(decode(job.read("run.json"))["id"], self.run_id)
        self.assertNotIn("completed.json", job.items)
        self.assertNotIn("jobs.json", job.items)

    def test_interrupted_read_main_wait_keeps_the_last_second_on_both_channels(self):
        self.prepare_landing(True, False)
        self.clock = self.start + 3
        self.history = []
        with patch.object(time, "sleep", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            first = log.events[-1]
            self.assertEqual(job.issued, {"read": self.start + 1})
            self.assertEqual((first["action"], first["at"]), ("activity-wait", self.start + 3))
            self.assertEqual(first["data"]["value"], dict(request=self.key, operation=job.operation,
                             approval=self.ack["approval"], integration=job.args["integration"], until=self.start + 300))
            self.assertNotIn("ref.json", job.items)
            self.assertNotIn("main-activity.json", job.items)
            self.assertIsNone(job.terminal)
        self.clock = self.start + 299
        self.history = [self.seed]
        def deliver(seconds):
            self.assertEqual(seconds, 1)
            self.tick(seconds)
            self.history = [self.merged, self.seed]
        self.drive_accepted(deliver)
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual([e for e in log.events if e["action"] == "activity-wait"], [first])
            self.assertEqual(job.terminal["at"], self.start + 300)
            self.assertEqual(decode(job.read("ref.json"))["at"], self.start + 300)
            self.assertEqual(job.finished, self.start + 300)
            self.assertEqual(auth.events[-1]["action"], "sealed")
            self.assertEqual(auth.events[-1]["at"], self.start + 300)
            self.assertEqual(auth.events[-1]["data"]["anchor"], sha256(wire(job.terminal)))

    def test_slow_read_main_activity_response_cannot_move_the_original_clock(self):
        self.prepare_landing(True, False)
        self.clock = self.start + 297
        reads = []
        def slow(ctx, path="", **kw):
            if path.startswith("/activity?"):
                reads.append(self.clock)
                if len(reads) == 1:
                    return [self.seed]
                self.clock += 2
            return self.get(ctx, path, **kw)
        with patch.object(github, "repo_api", side_effect=slow):
            job = self.assert_no_new_terminal_or_seal("stale-flow-receipt")
        self.assertEqual(reads, [self.start + 297, self.start + 299])
        self.assertEqual(job.issued, {"read": self.start + 1})
        self.assertEqual(job.activity_until, self.start + 300)
        self.assertNotIn("ref.json", job.items)

    def test_late_first_read_after_a_long_gap_is_not_a_new_merge(self):
        self.prepare_landing(False, False)
        controller.settle(self.ctx, self.key)
        sealed = controller.authority(self.ctx, dict(self.lookup, op="seal"))
        self.clock += 1900
        self.ack = self.accept("read-main", integration=sealed["anchor"], number=9)
        self.key = self.ack["request"]
        self.lookup = dict(op="original", request=self.key, approval=self.ack["approval"])
        first = self.clock
        self.drive_accepted(self.fail)
        self.assertEqual(self.clock, first)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            merge = job.previous("integrate")
            self.assertEqual(merge.terminal["at"], self.start)
            self.assertEqual(job.terminal["at"], first)
            self.assertEqual(job.issued, {"read": first})
            self.assertIsNone(job.activity_until)
            self.assertEqual(job.read("main-activity.json"), merge.read("main-activity.json"))
            # Later validation of a sealed prerequisite must still compare the
            # original. It neither issues a second read nor grants a new seal.
            self.clock += 301
            self.assertEqual(job.obtain(verify=True), job.terminal)
            with patch.dict(self.merged, id=88), self.assertRaisesRegex(Blocked, "wrong-github-activity"):
                job.obtain(verify=True)

    def test_first_seal_cannot_restart_a_read_main_window_after_a_late_index(self):
        self.prepare_landing(True, False)
        first = self.clock
        self.history = [self.seed]
        def delayed(seconds):
            self.tick(seconds)
            self.history = [self.merged, self.seed]
        with patch.object(time, "sleep", side_effect=delayed):
            controller.settle(self.ctx, self.key)
        self.clock = self.start + 301
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(self.tick)
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual((job.terminal["at"], job.finished), (first+2, first+2))
            self.assertEqual(auth.events[-1]["action"], "refused")
            self.assertEqual(auth.events[-1]["data"]["reason"], "stale-flow-receipt")
        with patch.object(github, "repo_api") as read, self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(self.tick, resume=True)
        read.assert_not_called()

    def test_authority_only_activity_wait_survives_exit_to_last_merge_second(self):
        self.interrupt_authority_wait(300)

    def test_authority_only_activity_wait_cannot_reopen_one_second_late(self):
        self.interrupt_authority_wait(301)

    def interrupt_authority_wait(self, elapsed):
        self.prepare_landing(True, True)
        first = controller.adapter(self.ctx, self.lookup)
        self.clock = self.start + 3
        self.history = [self.seed]
        pid = os.fork()
        if pid == 0:
            try:
                self.drive_accepted(lambda seconds: os._exit(78))
            finally:
                os._exit(79)
        self.assertEqual(os.waitpid(pid, 0)[1], 78 << 8)
        with operations.ledger(self.ctx, "authority") as auth:
            pending = auth.events[-1]
            self.assertEqual((pending["action"], pending["at"]), ("activity-wait", self.start + 3))
            self.assertEqual(pending["data"]["until"], self.start + 300)
        self.clock = self.start + elapsed
        self.history = [self.merged, self.seed]
        if elapsed == 300:
            self.drive_accepted(self.fail, resume=True)
        else:
            with patch.object(github, "repo_api") as read:
                for _ in range(2):
                    with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                        self.drive_accepted(self.fail, resume=True)
                read.assert_not_called()
        self.assertEqual(controller.adapter(self.ctx, self.lookup), first)
        with operations.ledger(self.ctx, "authority") as auth, operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertIsNone(job.activity_until)  # the executor never needed a wait
            self.assertEqual(job.issued, {"read": self.start + 1})
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             ["approved", "activity-wait", "sealed" if elapsed == 300 else "refused"])
            self.assertEqual(auth.events[-2], pending)
            self.assertEqual(auth.events[-1]["at"], self.clock)
            self.assertEqual([e["action"] for e in log.events if e["data"].get("request") == self.key
                              and e["action"] != "retained"], ["issued", "terminal"])

    def test_flow_receives_an_original_seal_on_the_last_activity_second(self):
        self.seal_reply(300)

    def test_lost_seal_reply_cannot_extend_the_read_main_receipt_deadline(self):
        self.seal_reply(301)

    def seal_reply(self, elapsed):
        """Replay the accepted native prefix through Flow.external after a lost seal reply."""
        ctx = self.ctx
        request = samples.request
        with locked(ctx.root / "flow-receipt", create=True) as journal:
            journal.append("open", ctx.anchor)
            with patch.object(samples, "request", side_effect=lambda c, a: dict(request(c, a), previous=journal.head)):
                self.prepare_landing(True, True)
            self.clock = self.start + 3
            self.history = [self.seed]
            def available(seconds):
                self.tick(seconds)
                self.history = [self.seed, self.merged]
            self.drive_accepted(available)
            with operations.ledger(ctx, "executor") as log:
                job = operations.Queue(ctx, log, read_only=True).last
                req = job.request
            for name, value in (("request", req), ("sent", job.approval), ("seen", sha256(wire(job.ack))),
                                ("accepted", job.ack)):
                journal.append(name, value, at=job.ack["at"])
            journal.append("seen", sha256(wire(job.terminal)), at=job.finished)
            flow = object.__new__(Flow)
            flow.journal, flow.cursor, flow.stops, flow.stop_cursor = journal, 1, SimpleNamespace(events=[]), 0
            flow.args, flow.native, flow.order = SimpleNamespace(status=False), ctx, dict(lane="private")
            flow.scope, flow.head, flow.references = req["scope"], req["v1"], {}
            flow.spent, flow.facts = set(), set()
            flow.bind_status = flow.bind = flow.fact = flow.receive_previous = flow.ready = lambda *args: None
            flow.adapter, flow.authority = controller.adapter, controller.authority
            flow.exchange = lambda peer, message: wire(peer(ctx, message))
            self.clock = self.start + elapsed
            with patch.object(github, "repo_api") as read:
                if elapsed == 300:
                    self.assertEqual(flow.external("read-main", req["arguments"]).data, job.terminal["data"])
                    self.assertEqual((journal.events[-1]["action"], journal.events[-1]["at"]), ("received", self.clock))
                else:
                    with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                        flow.external("read-main", req["arguments"])
                    self.assertEqual(journal.events[-1]["action"], "seen")
                read.assert_not_called()
            with operations.ledger(ctx, "authority") as auth:
                self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                                 ["approved", "activity-wait", "sealed"])

    def test_interrupted_complete_read_cannot_redate_the_first_full_history(self):
        self.prepare_landing(True, False)
        proof = operations.Operation.proof
        def interrupt(op, name, record):
            if name == "ref":
                raise InterruptedError
            return proof(op, name, record)
        with patch.object(operations.Operation, "proof", interrupt), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.clock += 301
        with patch.object(github, "repo_api") as read:
            job = self.assert_no_new_terminal_or_seal("stale-flow-receipt")
        read.assert_not_called()
        self.assertEqual(job.retained_at["main-activity.json"], self.start + 1)
        self.assertNotIn("ref.json", job.items)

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

    def test_read_main_stops_on_quota_during_an_existing_activity_wait(self):
        self.landing(response=False)
        self.target = "/activity?"
        self.history = [self.merged, self.seed]
        ctx = self.ctx
        controller.settle(ctx, self.key)
        seal = controller.authority(ctx, dict(op="seal", request=self.key, approval=self.ack["approval"]))
        self.clock += 1
        ack = self.accept("read-main", integration=seal["anchor"], number=9)
        replies = [subprocess.CompletedProcess([], 0, wire([self.seed]), b""),
                   subprocess.CompletedProcess([], 1, b"private-response", b"gh: Rate limit exceeded (HTTP 403)")]
        with patch.object(github, "repo_api", side_effect=self.read_landing), \
                patch.object(native_process, "program", return_value="/offline/gh"), \
                patch.object(subprocess, "run", side_effect=replies) as child, \
                patch.object(time, "sleep", side_effect=self.tick) as wait, self.assertRaisesRegex(Blocked, "github-quota"):
            controller.settle(ctx, ack["request"])
        wait.assert_called_once_with(2)
        self.assertEqual(child.call_count, 2)
        with operations.ledger(ctx, "executor") as log:
            job = operations.Queue(ctx, log, read_only=True).last
            self.assertEqual(job.ack, ack)
            self.assertEqual(job.issued, {"read": self.start + 1})
            self.assertIsNone(job.terminal)
            self.assertEqual(sha256(wire(job.previous("integrate").terminal)), seal["anchor"])

    def test_incomplete_or_contradictory_history_never_confirms_a_merge(self):
        self.landing()
        with operations.ledger(self.ctx, "executor") as log, patch.object(time, "sleep") as pause:
            op = operations.Queue(self.ctx, log).last
            for rows in ([dict(self.seed, id=43)], [self.seed, self.seed], [self.merged],
                         [self.seed, dict(self.merged, id=41)], [self.seed, dict(self.merged, activity_type="push")],
                         [self.seed, dict(self.merged, ref="refs/heads/main")],
                         [self.seed, dict(self.merged, timestamp=samples.iso(self.start-1))],
                         [self.seed, dict(self.merged, timestamp=samples.iso(self.clock+1))],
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

    def test_replaced_worker_original_cannot_be_healed_by_a_later_matching_read(self):
        message = self.implementation()
        controller.settle(self.ctx, self.key)
        self.clock += 11
        with patch.dict(self.row, id="msg_replacement"), self.assertRaises(Blocked) as first:
            controller.authority(self.ctx, message)
        self.clock += 3
        with self.assertRaises(Blocked) as reopened:
            controller.authority(self.ctx, message)
        self.assertEqual(first.exception.reason, reopened.exception.reason)
        with operations.ledger(self.ctx, "authority") as log:
            self.assertEqual([e["action"] for e in log.events[-2:]], ["approved", "refused"])
            self.assertEqual(log.events[-1]["at"], self.clock - 3)

    def test_authority_seals_only_after_reread_and_preserves_both_times_on_resume(self):
        message = self.implementation()
        controller.settle(self.ctx, self.key)
        received = self.clock
        self.clock += 14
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

    def test_goal_deadline_precedes_missing_worker_mail_and_duplicate_wait(self):
        import test_delivery_goal as goals
        g = goals.Continuity()
        g.setUp()
        self.stack.callback(g.doCleanups)
        g.config["owner"] = g.config["coordinator"]
        g.anchor = goals.store(g.root / "mandate.json", wire(g.config), replace=True)
        self.implementation()
        self.ctx.goal = goals.goal.Goal(g.root, g.anchor)
        self.ctx.goal.boundary("admitted")
        g.now += 899750
        self.mail = []
        waits = []

        def wake(seconds):
            waits.append(seconds)
            self.assertGreater(seconds, 0)
            if len(waits) == 1:
                self.assertEqual(g.events("check")[-1]["event"], "task-exit")
                self.assertEqual(seconds, 0.25)
            else:
                self.assertEqual([r["event"] for r in g.events("check")][-2:], ["native", "resume"])
                self.assertEqual(len(g.events("foreground")), 1)
                self.mail.append(self.row)
            self.clock += seconds
            g.now += round(1000 * seconds)

        with patch.object(time, "sleep", side_effect=wake):
            controller.settle(self.ctx, self.key)
        self.assertEqual(len(waits), 2)
        self.assertEqual([row["event"] for row in g.events("check")].count("task-exit"), 1)
        self.assertEqual(g.events("issue")[0]["issued_at"], goals.START + 900000)
        self.assertFalse(g.sent)
        with operations.ledger(self.ctx, "executor") as log:
            self.assertEqual([e["action"] for e in log.events if e["action"] in ("issued", "terminal")
                              and e["data"].get("request") == self.key], ["issued", "terminal"])

    def test_goal_rechecks_partial_worker_and_report_after_interruption(self):
        self.implementation()
        with operations.ledger(self.ctx, "executor") as log:
            report = operations.Queue(self.ctx, log).last.path / "implementation.report.json"
        raw = report.read_bytes()
        report.unlink()
        trace = []
        self.ctx.goal = SimpleNamespace(boundary=trace.append, wait_limit=lambda: 1)
        first = self.clock

        def interrupt(seconds):
            trace.append(seconds)
            raise InterruptedError()

        with patch.dict(self.show["dispatch"], status="dispatched", completedAt=None), \
                patch.object(time, "sleep", side_effect=interrupt), self.assertRaises(InterruptedError):
            controller.settle(self.ctx, self.key)
        self.assertEqual(trace, ["task-exit", 1])
        self.clock += 3
        def wake(seconds):
            trace.append(seconds)
            self.clock += seconds
            put(report, raw)
        with patch.object(time, "sleep", side_effect=wake):
            controller.settle(self.ctx, self.key)
        self.assertEqual(trace, ["task-exit", 1, "task-exit", 1, "native"])
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.terminal["at"], first - 5)
            self.assertEqual(job.terminal["data"]["source"]["received_at"], first + 3)
            self.assertEqual(job.issued.keys(), {"dispatch"})

    def test_goal_caps_transient_reads_without_making_unverified_mail_a_terminal(self):
        self.implementation()
        trace = []
        self.ctx.goal = SimpleNamespace(boundary=trace.append, wait_limit=lambda: 1)
        with patch.object(orca.Orca, "task", side_effect=[Blocked("native-read-unavailable"), self.task]), \
                patch.object(time, "sleep", side_effect=trace.append):
            controller.settle(self.ctx, self.key)
        self.assertEqual(trace, [1, "native", "task-exit"])

    def test_goal_rechecks_verified_worker_failure_without_new_dispatch(self):
        self.implementation()
        trace = []
        self.ctx.goal = SimpleNamespace(boundary=trace.append, wait_limit=lambda: 1)
        with patch.dict(self.task, status="failed"), patch.object(time, "sleep", side_effect=self.fail):
            for _ in range(2):
                with self.assertRaisesRegex(Blocked, "worker-rejected"):
                    controller.settle(self.ctx, self.key)
        self.assertEqual(trace, ["task-exit"])
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertIsNone(job.terminal)
            self.assertEqual(job.issued.keys(), {"dispatch"})
            self.assertEqual(job.failure, "worker-rejected")

    def test_goal_repeated_worker_done_peek_yields_to_the_original_wait(self):
        self.implementation()
        trace = []
        self.ctx.goal = SimpleNamespace(boundary=trace.append, wait_limit=lambda: 1)
        old = orca.call

        def peek(ctx, verb, *args, **kwargs):
            if verb != "check":
                return old(ctx, verb, *args, **kwargs)
            self.assertIn("--peek", args)
            self.assertEqual(args[args.index("--timeout-ms") + 1], "1000")
            trace.append("peek")
            if trace.count("peek") > 2:
                self.fail("the same unread message kept waking a pending task")
            return dict(messages=[self.row])

        def tick(delay):
            trace.append(delay)
            self.clock += delay
            self.show["dispatch"]["status"] = self.task["status"] = "completed"
            self.show["dispatch"]["completedAt"] = self.task["completed_at"] = self.row["created_at"]

        self.show["dispatch"]["status"] = self.task["status"] = "dispatched"
        self.show["dispatch"]["completedAt"] = self.task["completed_at"] = None
        with patch.object(orca, "call", side_effect=peek), patch.object(time, "sleep", side_effect=tick), \
                patch.object(time, "monotonic", return_value=0):
            controller.settle(self.ctx, self.key)
        self.assertEqual(trace, ["peek", "native", "peek", 1, "native", "task-exit"])

    def test_goal_does_not_renew_seal_window_or_handle_the_event_in_the_peer(self):
        self.prepare_landing(True, True)
        self.clock = self.start + 298
        self.history = [self.seed]
        trace = []
        self.ctx.goal = SimpleNamespace(boundary=trace.append, wait_limit=lambda: 1)
        def missing(delay):
            trace.append(delay)
            self.clock += delay
        with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            self.drive_accepted(missing)
        self.assertEqual(trace, [1, "native", 1, "native"])
        self.assertEqual(self.clock, self.start + 300)
        self.assert_expired_seal()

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
        self.mail = [self.row]
        with operations.ledger(self.ctx, "executor") as log:
            self.assertEqual(operations.Queue(self.ctx, log).last.failure, "stale-flow-receipt")
            self.assertEqual(log.events[-1]["at"], self.clock)
        with patch.object(orca.Orca, "observe") as read, self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, self.key)
        read.assert_not_called()
        self.clock += 10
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
            self.assertEqual([e["action"] for e in log.events[-2:]], ["approved", "refused"])
            self.assertEqual(log.events[-1]["data"]["reason"], "stale-flow-receipt")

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

    def test_both_ci_phases_stop_on_the_denied_get_without_reissuing_or_sealing(self):
        # Give every refusal its own order. Restore a healthy provider only
        # after that order's first decision and then reopen both ledgers.
        reads = ["index", "detail", "jobs"]
        failures = ((b"gh: HTTP 403", "github-auth"), (b"gh: HTTP 429", "github-quota"),
                    (b"gh: HTTP 418", "github-read-failed"))
        for push, verify, name, (denial, reason) in product((False, True), (False, True), reads, failures):
            with self.subTest(push=push, verify=verify, endpoint=name, reason=reason), ExitStack() as setup:
                case = Reconciliation()
                setup.callback(case.doCleanups)
                case.setUp()
                case.prepare_ci(push, verify)
                lookup = dict(case.seal, op="original")
                before = controller.adapter(case.ctx, lookup)
                case.reads.clear()
                def run():
                    if verify:
                        controller.authority(case.ctx, case.seal)
                    else:
                        controller.settle(case.ctx, case.key)
                with patch.object(time, "sleep") as wait:
                    with patch.dict(case.replies, {name: denial}), self.assertRaisesRegex(Blocked, reason):
                        run()
                    case.clock += 4
                    with self.assertRaisesRegex(Blocked, reason):
                        run()
                    wait.assert_not_called()
                self.assertEqual(case.reads, reads[:reads.index(name) + 1])
                with operations.ledger(case.ctx, "authority") as auth, operations.ledger(case.ctx, "executor") as log:
                    job = operations.Queue(case.ctx, log, read_only=True).last
                    self.assertEqual(job.issued, {"observe": case.began})
                    self.assertEqual(job.ack, case.ack)
                    self.assertEqual(job.terminal or job.ack, before)
                    self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == case.key],
                                     ["approved", "refused"] if verify else ["approved"])
                    self.assertEqual((auth if verify else log).events[-1]["at"], case.began)
                if verify:
                    self.assertEqual(controller.adapter(case.ctx, lookup), before)
                    self.assertEqual(before["approval"], case.ack["approval"])
                else:
                    with self.assertRaisesRegex(Blocked, reason):
                        controller.adapter(case.ctx, lookup)

    def prepare_ci(self, push, verify):
        self.start_ci()
        if push:
            controller.settle(self.ctx, self.key)
            controller.authority(self.ctx, self.seal)
            self.start_ci(push=True)
        if verify:
            controller.settle(self.ctx, self.key)

    def pinned_read(self, failure, *, verify, push=False, jobs=False, invalid=b""):
        """Route only the exact run detail or jobs through an offline gh subprocess."""
        self.prepare_ci(push, verify)
        self.lookup = dict(self.seal, op="original")
        reads = self.child_read(self.replies["jobs" if jobs else "detail"], failure, invalid)
        endpoint = "repos/" + self.ctx.order["scm"] + "/actions/runs/" + str(self.run_id)
        if jobs:
            endpoint += "/jobs?filter=all&per_page=100"
        def route(ctx, program, args, **kwargs):
            if args[-1] == endpoint:
                return native_process.invoke(ctx, program, args, **kwargs)
            return self.github_get(ctx, program, args, **kwargs)
        self.stack.enter_context(patch.object(github, "invoke", side_effect=route))
        return reads, endpoint

    def reset_detail(self, *, verify, push, expire=False):
        reset = b'gh: Get "https://api.github.com/": read: connection reset by peer\n'
        reads, endpoint = self.pinned_read(reset, verify=verify, push=push)
        waits = []
        def wait(seconds):
            self.tick(seconds)
            waits.append(seconds)
            if expire or self.clock < self.began+18:
                (self.ctx.root / "failure").write_bytes(reset)
        if expire:
            self.clock += 298
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                self.drive_accepted(wait)
            # A known last job ended one second before the run's updated_at.
            self.assertEqual(waits, [1] if verify else [2])
            self.assertEqual(self.clock, self.began + (299 if verify else 300))
            (self.ctx.root / "failure").write_bytes(b"")
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                self.drive_accepted(self.fail, resume=True)
            self.assertEqual(reads.read_text().splitlines(), [endpoint]*2)
        else:
            result = self.drive_accepted(wait)
            self.assertEqual(waits, [2, 4, 8, 16])
            self.assertEqual(reads.read_text().splitlines(), [endpoint]*(5 if verify else 6))
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.ack, self.ack)
            self.assertEqual(job.issued, {"observe": self.began + (298 if expire and not verify else 0)})
            self.assertEqual(job.retained_at["completed.json"], job.issued["observe"])
            self.assertEqual(decode(job.read("completed.json"))["updated_at"], self.row["updated_at"])
            expected = ["approved", "refused"] if verify else ["approved"]
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             expected if expire else ["approved", "sealed"])
            self.assertEqual(bool(job.terminal), verify or not expire)
            if expire:
                self.assertEqual((auth if verify else log).events[-1]["at"], self.clock)
                self.assertEqual(auth.events[-1]["data"]["reason"] if verify else job.failure, "stale-flow-receipt")
            else:
                self.assertEqual(job.terminal["data"]["completed_at"], self.began-1)
                self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))
                self.assertEqual(result["anchor"], sha256(wire(job.terminal)))

    def test_executor_recovers_reset_of_the_pinned_pr_run(self):
        self.reset_detail(verify=False, push=False)

    def test_authority_recovers_reset_of_the_pinned_push_run(self):
        self.reset_detail(verify=True, push=True)

    def test_executor_cannot_move_the_push_run_deadline_on_reset(self):
        self.reset_detail(verify=False, push=True, expire=True)

    def test_authority_cannot_move_the_pr_jobs_deadline_on_reset(self):
        self.reset_detail(verify=True, push=False, expire=True)

    def stop_detail(self, failure, reason, *, verify):
        reads, endpoint = self.pinned_read(failure, verify=verify)
        waits = []
        with self.assertRaisesRegex(Blocked, reason):
            self.drive_accepted(waits.append)
        self.assertEqual(waits, [])
        self.assertEqual(reads.read_text().splitlines(), [endpoint])
        with operations.ledger(self.ctx, "authority") as auth:
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             ["approved", "refused"] if verify else ["approved"])
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual(job.issued, {"observe": self.began})
            self.assertEqual(bool(job.terminal), verify)
            self.assertIn("completed.json", job.items)

    def test_executor_does_not_retry_a_denied_pinned_detail(self):
        self.stop_detail(b"gh: Forbidden (HTTP 403)\n", "github-auth", verify=False)

    def test_authority_does_not_retry_a_rate_limited_pinned_detail(self):
        self.stop_detail(b"gh: Rate limit exceeded (HTTP 403)\n", "github-quota", verify=True)

    def test_executor_cannot_treat_an_unknown_failure_as_a_reset(self):
        self.stop_detail(b"gh: unknown transport failure\n", "github-read-failed", verify=False)

    def test_authority_cannot_treat_an_unknown_failure_as_a_reset(self):
        self.stop_detail(b"gh: unknown transport failure\n", "github-read-failed", verify=True)

    def test_watch_denial_cannot_fall_back_to_another_read(self):
        self.start_ci()
        running = dict(self.row, status="in_progress", conclusion=None)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                self.assertIsNone(job.obtain())
            for code, service, reason in ((1, b"HTTP 403", "github-auth"), (4, b"", "github-auth"),
                                          (1, b"API rate limit exceeded (HTTP 403)", "github-quota")):
                result = subprocess.CompletedProcess([], code, b"", service)
                with patch.object(github, "invoke", return_value=result) as invoke, self.assertRaisesRegex(Blocked, reason):
                    job.wait(30)
                invoke.assert_called_once()
                self.assertEqual(invoke.call_args.args[2][:3], ["run", "watch", str(self.run_id)])
                self.assertNotIn("completed.json", job.items)
                self.assertEqual(job.events, {})

    def test_failed_watch_only_reconciles_the_pinned_run_and_is_never_a_receipt(self):
        self.start_ci()
        running = dict(self.row, status="in_progress", conclusion=None)
        def invoke(ctx, program, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                self.assertIn("--exit-status=false", args)
                return subprocess.CompletedProcess([], 0, b"Run CI (44) has already completed with 'success'\n", b"")
            return self.github_get(ctx, program, args, **kwargs)
        with operations.ledger(self.ctx, "executor") as log, patch.object(github, "invoke", side_effect=invoke):
            job = operations.Queue(self.ctx, log).last
            with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                self.assertIsNone(job.obtain())
            for code, message, reason in ((1, b"", "github-read-failed"), (2, b"", "github-read-failed"),
                                          (1, b"HTTP 503\nHTTP 418", "github-read-failed"),
                                          (1, b"HTTP 503", "native-read-unavailable"),
                                          (1, b"gh: connection reset by peer", "native-read-unavailable")):
                outcome = subprocess.CompletedProcess([], code, b"", message)
                with patch.object(github, "invoke", return_value=outcome) as call, \
                        self.assertRaisesRegex(Blocked, reason):
                    job.wait(30)
                call.assert_called_once()
                self.assertFalse(job.events)
            for change in (dict(id=47), dict(conclusion="failure"), dict(run_attempt=2)):
                with patch.dict(self.replies["detail"], change), self.assertRaises(Blocked):
                    job.wait(30)
            self.assertNotIn("completed.json", job.items)
            job.wait(30)
            self.assertIsNone(job.terminal)
            self.assertIn("completed.json", job.items)
            self.assertNotIn("jobs.json", job.items)
            self.assertEqual(job.obtain()["evidence"], sha256(job.read("completed.json")))

    def test_completed_watch_detail_is_pinned_before_the_next_list_after_restart(self):
        self.start_ci()
        self.lookup = dict(self.seal, op="original")
        queued = dict(self.row, status="queued", conclusion=None)
        awake = []
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                awake.append(True)
                return subprocess.CompletedProcess([], 0, b"", b"")
            if not awake:
                with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[queued]), detail=queued):
                    return self.github_get(ctx, name, args, **kwargs)
            if "/actions/runs?" in args[-1]:
                os._exit(71)  # first list after the good detail, before its response
            return self.github_get(ctx, name, args, **kwargs)
        pid = os.fork()
        if pid == 0:
            try:
                with patch.object(github, "invoke", side_effect=invoke):
                    controller.settle(self.ctx, self.key)
            finally:
                os._exit(72)
        self.assertEqual(os.waitpid(pid, 0)[1], 71 << 8)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            original = job.read("completed.json")
            self.assertEqual(decode(original)["updated_at"], self.row["updated_at"])
            self.assertEqual(job.retained_at["completed.json"], self.began)
            self.assertEqual(set(job.events), {("github-actions", str(self.run_id))})
            self.assertIsNone(job.terminal)
        self.clock += 20
        with patch.dict(self.row, updated_at=samples.iso(self.clock)):
            job = self.assert_no_new_terminal_or_seal("native-original-conflict")
        self.assertEqual(job.read("completed.json"), original)
        self.assertEqual(self.reads, ["index"])
        self.assertNotIn("jobs.json", job.items)

    def test_watch_progress_timeout_and_temporary_errors_have_distinct_budgets(self):
        self.start_ci()
        queued = dict(self.row, status="queued", conclusion=None)
        progress = b"Refreshing run status every 45 seconds. Press Ctrl+C to quit.\n"
        watches = []
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                watches.append(args[2])
                self.assertLessEqual(len(watches), 5)
                error = subprocess.TimeoutExpired("offline", 1, output=progress,
                                                  stderr=b"gh: HTTP 502" if len(watches) > 1 else b"")
                with patch.object(native_process, "program", return_value="/offline/gh"), \
                        patch.object(subprocess, "run", side_effect=error):
                    return native_process.invoke(ctx, name, args, **kwargs)
            with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[queued]), detail=queued):
                return self.github_get(ctx, name, args, **kwargs)
        with patch.object(github, "invoke", side_effect=invoke), patch.object(time, "sleep", side_effect=self.tick), \
                self.assertRaisesRegex(Blocked, "native-event-unavailable"):
            controller.settle(self.ctx, self.key)
        self.assertEqual(watches, [str(self.run_id)]*5)
        self.assertEqual(self.clock, self.began + 2 + 4 + 8)
        self.assertEqual(self.reads, ["index", "detail"]*5)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertNotIn("completed.json", job.items)
            self.assertEqual((job.events, job.failure, job.terminal), ({}, None, None))
        controller.settle(self.ctx, self.key)
        controller.authority(self.ctx, self.seal)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.ack, self.ack)
            self.assertEqual(job.issued, {"observe": self.began})
            self.assertEqual(job.terminal["evidence"], sha256(job.read("completed.json")))

    def test_watch_reset_reconciles_the_same_run_without_inventing_an_event(self):
        self.start_ci()
        self.lookup = dict(self.seal, op="original")
        running = dict(self.row, status="in_progress", conclusion=None)
        watches = []
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                watches.append(args[2])
                return subprocess.CompletedProcess([], 1, b"", b"gh: connection reset by peer")
            if not watches:
                with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                    return self.github_get(ctx, name, args, **kwargs)
            return self.github_get(ctx, name, args, **kwargs)
        with patch.object(github, "invoke", side_effect=invoke):
            receipt = self.drive_accepted(self.tick)
        self.assertEqual(watches, [str(self.run_id)])
        self.assertEqual(self.clock, self.began + 2)
        self.assertEqual(self.reads, ["index", "detail"] + ["index", "detail", "jobs"]*2)
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log, read_only=True).last
            self.assertEqual((job.events, job.issued, job.ack), ({}, {"observe": self.began}, self.ack))
            self.assertEqual(decode(job.read("completed.json"))["id"], self.run_id)
            self.assertEqual(receipt["anchor"], sha256(wire(job.terminal)))

    def test_clean_watch_of_a_failed_run_cannot_use_later_green_jobs(self):
        self.start_ci()
        self.lookup = dict(self.seal, op="original")
        running = dict(self.row, status="in_progress", conclusion=None)
        def invoke(ctx, name, args, **kwargs):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                self.replies["detail"] = dict(self.row, conclusion="failure")
                return subprocess.CompletedProcess([], 0, b"Run CI (44) has already completed with 'failure'\n", b"")
            return self.github_get(ctx, name, args, **kwargs)
        with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running), \
                patch.object(github, "invoke", side_effect=invoke):
            job = self.assert_no_new_terminal_or_seal("ci-not-green")
        self.assertFalse(job.events)
        self.assertNotIn("jobs.json", job.items)
        self.assertEqual(self.reads, ["index", "detail", "detail"])
        with patch.object(github, "invoke") as provider, self.assertRaisesRegex(Blocked, "ci-not-green"):
            self.drive_accepted(self.fail, resume=True)
        provider.assert_not_called()

    def test_long_push_can_be_sealed_on_its_last_job_deadline(self):
        self.long_push(300)

    def test_long_push_cannot_be_sealed_one_second_after_its_last_job_deadline(self):
        self.long_push(301)

    def long_push(self, elapsed):
        self.prepare_ci(True, False)
        running = dict(self.row, status="in_progress", conclusion=None)
        # Six bounded watches expire before the actual completion. The job
        # clock precedes updated_at and the observation by one second.
        finished = self.began + 1900
        for row in (self.row, self.replies["detail"]):
            row["updated_at"] = samples.iso(finished + 1)
        for job in self.jobs:
            job["completed_at"] = samples.iso(finished)
        watches = []
        def invoke(ctx, program, args, **kw):
            if args[:2] == ["run", "watch"]:
                self.assertEqual(args[2], str(self.run_id))
                self.assertIn("--exit-status=false", args)
                watches.append(kw["timeout"])
                self.assertLessEqual(len(watches), 7)
                if len(watches) <= 6:
                    self.clock += kw["timeout"]
                    raise Blocked("native-read-unavailable")
                self.clock = finished + 1
                return subprocess.CompletedProcess([], 0, b"Run CI (45) has already completed with 'success'\n", b"")
            if self.clock < finished:
                with patch.dict(self.replies, index=dict(total_count=1, workflow_runs=[running]), detail=running):
                    return self.github_get(ctx, program, args, **kw)
            return self.github_get(ctx, program, args, **kw)
        with patch.object(github, "invoke", side_effect=invoke):
            controller.settle(self.ctx, self.key)
        self.assertEqual(watches, [300]*7)
        self.clock = finished + elapsed
        if elapsed == 300:
            anchor = controller.authority(self.ctx, self.seal)
            self.clock += 1
            self.assertEqual(controller.authority(self.ctx, self.seal), anchor)
        else:
            for _ in range(2):
                with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                    controller.authority(self.ctx, self.seal)
        with operations.ledger(self.ctx, "executor") as log, operations.ledger(self.ctx, "authority") as auth:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual(job.issued, {"observe": self.began})
            self.assertEqual(job.terminal["data"]["completed_at"], finished)
            self.assertEqual(job.terminal["data"]["tested"], self.tested)
            self.assertEqual(set(job.terminal["data"]["jobs"]), github.JOBS)
            self.assertEqual(job.finished, finished + 1)
            self.assertEqual([e["action"] for e in auth.events if e["data"].get("request") == self.key],
                             ["approved", "sealed" if elapsed == 300 else "refused"])
            self.assertEqual(auth.events[-1]["at"], finished + elapsed)
            self.assertEqual([e["action"] for e in log.events if e["data"].get("request") == self.key
                              and e["action"] != "retained"], ["issued", "event", "terminal"])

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
        with patch.object(github.Github, "observe") as read, self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
            controller.settle(self.ctx, ack["request"])
        read.assert_not_called()
        self.clock += 1
        with operations.ledger(self.ctx, "executor") as log:
            job = operations.Queue(self.ctx, log).last
            self.assertEqual((job.failure, log.events[-1]["at"]), ("stale-flow-receipt", start + 11))
            with self.assertRaisesRegex(Blocked, "expired-or-unapproved-effect"):
                operations.validate_permit(self.ctx, job.request, job.approval, self.clock)
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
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
