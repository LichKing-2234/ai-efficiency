"""Offline GitHub transport matrix. Inject process outcomes, never live credentials."""
import os
import subprocess
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from delivery_support import sha
from delivery import github, native_process, public_baseline, public_order
from delivery.common import Blocked
from delivery.flow import wire
import test_delivery_controller as fixtures
import test_delivery_public as public_samples


class ReadFailures(unittest.TestCase):
    def setUp(self):
        fixtures.Controls.setUp(self)
        self.ctx.repo = self.ctx.root
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(native_process, "program", return_value="/offline/program"))
        self.child = self.stack.enter_context(patch.object(subprocess, "run"))

    @staticmethod
    def reply(code=1, *, stdout=b"", stderr=b""):
        return subprocess.CompletedProcess([], code, stdout, stderr)

    def test_denials_stop_before_endpoint_specific_handling(self):
        reads = ("user", "activity?ref=sample", "pulls?state=all", "pulls/9", "git/commits/" + "c"*40,
                 "branches/sample/protection", "git/matching-refs/heads/sample", "hooks?per_page=100",
                 "actions/runs?branch=sample", "actions/runs?event=push", "actions/runs/44",
                 "actions/runs/44/jobs?filter=all&per_page=100", "actions/jobs/45", "graphql")
        failures = (
            (self.reply(4), "github-auth"),
            (self.reply(stderr=b"gh: HTTP 418"), "github-read-failed"),
            (self.reply(0, stdout=b'{}', stderr=b"gh: HTTP 418"), "github-read-failed"),
            (self.reply(0, stdout=b'{}', stderr=b"gh: HTTP 403"), "github-auth"),
            (self.reply(0, stdout=b'{}', stderr=b"gh: HTTP 429"), "github-quota"),
            (self.reply(0, stdout=b'{}', stderr=b"gh: HTTP 503"), "github-read-failed"),
            (self.reply(0, stdout=b'{}', stderr=b"gh: private-response"), "github-read-failed"),
            (self.reply(stderr=b"gh: HTTP 401"), "github-auth"),
            (self.reply(stderr=b"gh: Forbidden (HTTP 403)"), "github-auth"),
            (self.reply(stdout=b'{"status": "403","message":"private-response"}'), "github-auth"),
            (self.reply(stdout=b"HTTP/2 403"), "github-auth"),
            (self.reply(stderr=b"gh: Resource not accessible (HTTP 404)"), "github-auth"),
            (self.reply(stdout=b'{"errors":[{"type":"FORBIDDEN"}]}'), "github-auth"),
            (self.reply(stderr=b"gh: secondary rate limit (HTTP 403)"), "github-quota"),
            (self.reply(stdout=b'{"errors":[{"type":"RATE_LIMITED"}]}'), "github-quota"),
            (self.reply(stdout=b'{"status":429}'), "github-quota"),
            (self.reply(stderr=b"gh: HTTP 429"), "github-quota"),
        )
        for path in reads:
            endpoint = path if path in ("user", "graphql") else "repos/" + public_order.REPOSITORY + "/" + path
            args = dict(method="POST", data=dict(query="query { viewer { id } }")) if path == "graphql" else {}
            for index, (reply, reason) in enumerate(failures):
                with self.subTest(endpoint=path, outcome=index):
                    self.child.reset_mock()
                    self.child.return_value = reply
                    with self.assertRaises(Blocked) as denied:
                        github.api(self.ctx, endpoint, **args)
                    self.child.assert_called_once()
                    self.assertEqual((str(denied.exception), denied.exception.details), (reason, {}))

    def test_timeout_cannot_hide_a_refusal_and_permission_errors_are_not_missing_reads(self):
        errors = ((subprocess.TimeoutExpired("offline", 1, stderr=b"HTTP 403"), "github-auth"),
                  (subprocess.TimeoutExpired("offline", 1, output=b'{"status":"429"}'), "github-quota"),
                  (subprocess.TimeoutExpired("offline", 1, stderr=b"HTTP 410"), "github-read-failed"),
                  (subprocess.TimeoutExpired("offline", 1, stderr=b"gh: unknown error"), "github-read-failed"),
                  (subprocess.TimeoutExpired("offline", 1), "native-read-unavailable"),
                  (FileNotFoundError("private-response"), "native-program-unavailable"),
                  (PermissionError("private-response"), "native-program-unavailable"))
        for error, reason in errors:
            with self.subTest(reason=reason), self.assertRaisesRegex(Blocked, reason):
                self.child.side_effect = error
                github.repo_api(self.ctx, "/activity?ref=sample")

    def test_direct_native_calls_keep_the_same_denial_boundary(self):
        for code, reason in ((401, "github-auth"), (403, "github-auth"), (429, "github-quota")):
            self.child.return_value = self.reply(stderr=f"gh: HTTP {code}".encode())
            with self.subTest(code=code), self.assertRaisesRegex(Blocked, reason):
                native_process.invoke(self.ctx, "gh", ["api", "user"])

    def test_scope_errors_without_http_status_and_timeout_diagnostics_remain_private(self):
        for text in (b'{"errors":[{"type":"INSUFFICIENT_SCOPES"}]}',
                     b"GraphQL: Your token has not been granted the required scopes to execute this query.",
                     b"gh: Insufficient permissions"):
            self.child.return_value = self.reply(stdout=text)
            with self.subTest(message=text), self.assertRaisesRegex(Blocked, "github-auth"):
                github.api(self.ctx, "graphql", method="POST", data=dict(query="query { viewer { id } }"))
        self.child.side_effect = subprocess.TimeoutExpired("private-command", 1, stderr=b"HTTP 403")
        with self.assertRaisesRegex(Blocked, "github-auth") as stopped:
            github.repo_api(self.ctx, "/activity?ref=sample")
        self.assertTrue(stopped.exception.__suppress_context__)

    def test_plain_unavailability_is_distinct_from_access_denial(self):
        for code in (404, 500, 502, 503, 504):
            for path in ("/activity?ref=sample", "/pulls?state=all", "/actions/runs/44"):
                self.child.return_value = self.reply(stderr=f"gh: HTTP {code}".encode())
                with self.subTest(code=code, path=path), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                    github.repo_api(self.ctx, path)
        self.child.return_value = self.reply(stderr=b"HTTP 404\nHTTP 403")
        with self.assertRaisesRegex(Blocked, "github-auth"):
            github.repo_api(self.ctx, "/activity?ref=sample")
        for code, reason in ((409, "github-write-denied"), (418, "github-write-denied"),
                             (503, "native-read-unavailable")):
            self.child.reset_mock()
            self.child.return_value = self.reply(stderr=f"HTTP {code}".encode())
            with self.assertRaisesRegex(Blocked, reason):
                github.repo_api(self.ctx, "/pulls/9/merge", method="PUT", data={})
            self.child.assert_called_once()

    def test_only_recognizable_transport_diagnostics_are_temporary_without_http(self):
        reset = b"read: connection reset by peer"
        failures = (
            (self.reply(stderr=reset), "native-read-unavailable"),
            (self.reply(stderr=b"gh: connection reset by peer\n"), "native-read-unavailable"),
            (self.reply(stderr=b"read tcp 127.0.0.1:1->127.0.0.1:2: " + reset), "native-read-unavailable"),
            (self.reply(stderr=b"gh: i/o timeout"), "native-read-unavailable"),
            (self.reply(stderr=b"HTTP 403\n" + reset), "github-auth"),
            (self.reply(stderr=reset, stdout=b'{"status":429}'), "github-quota"),
            (self.reply(stderr=b"HTTP 503\nHTTP 410"), "github-read-failed"),
            (self.reply(stderr=b"HTTP 410\n" + reset), "github-read-failed"),
            (self.reply(stderr=b"gh: unknown error\n" + reset), "github-read-failed"),
            (self.reply(stderr=b"gh: x509: certificate signed by unknown authority"), "github-read-failed"),
            (self.reply(stderr=reset, stdout=b'{"id":'), "github-read-failed"),
            (self.reply(2, stderr=reset), "github-read-failed"),
            (self.reply(stdout=reset), "github-read-failed"),
            (self.reply(), "github-read-failed"),
        )
        for path in ("/activity?ref=sample", "/pulls/9", "/actions/runs?event=push", "/actions/runs/44",
                     "/actions/runs/44/jobs?filter=all&per_page=100"):
            for index, (reply, reason) in enumerate(failures):
                with self.subTest(path=path, outcome=index):
                    self.child.reset_mock()
                    self.child.return_value = reply
                    with self.assertRaisesRegex(Blocked, reason):
                        github.repo_api(self.ctx, path)
                    self.child.assert_called_once()

    def test_job_logs_do_not_disclose_failures_or_interpret_successful_text_as_a_refusal(self):
        ctx = self.ctx
        ctx.order["scm"] = public_order.REPOSITORY
        ctx.baseline = dict(index=sha("offline index"))
        provider = object.__new__(public_samples.Providers)
        def read(argv, **options):
            endpoint = argv[-1]
            if "--allow-escape-sequences" in argv:
                self.assertEqual(endpoint, f"repos/{public_order.REPOSITORY}/actions/jobs/{public_baseline.JOB}/logs")
                return log
            return self.reply(0, stdout=wire(provider.api(ctx, endpoint)))
        self.child.side_effect = read
        for code, reason in ((403, "github-auth"), (429, "github-quota"), (418, "github-read-failed"),
                             (503, "native-read-unavailable")):
            log = self.reply(stdout=b"private-response", stderr=f"gh: HTTP {code}".encode())
            with self.assertRaises(Blocked) as denied:
                github.verify_red_build(ctx)
            self.assertEqual((str(denied.exception), denied.exception.details), (reason, {}))
        raw = b"test output: HTTP 403, HTTP 418 and rate limit\n" + public_samples.build_log(ctx.baseline["index"])
        log = self.reply(0, stdout=raw, stderr=b"gh: HTTP 418")
        with self.assertRaisesRegex(Blocked, "github-read-failed"):
            github.verify_red_build(ctx)
        log = self.reply(0, stdout=raw)
        github.verify_red_build(ctx)

    def test_git_reads_also_stop_on_explicit_access_failures(self):
        ctx = self.ctx
        with patch.object(github, "git", return_value=os.fsencode(ctx.root)), \
                patch.object(github, "program", return_value="/offline/gh"):
            for inspect, verb in ((True, "ls-remote"), (False, "fetch")):
                for code, reason in ((403, "github-auth"), (429, "github-quota")):
                    self.child.reset_mock()
                    denial = self.reply(128, stderr=f"fatal: The requested URL returned error: {code}".encode())
                    self.child.side_effect = [self.reply(0), denial]
                    with self.assertRaisesRegex(Blocked, reason):
                        github.transfer(ctx, ctx.config["default"]["commit"], inspect=inspect)
                    self.assertEqual(self.child.call_count, 2)
                    self.assertIn(verb, self.child.call_args.args[0])
                    self.assertNotIn("push", self.child.call_args.args[0])
