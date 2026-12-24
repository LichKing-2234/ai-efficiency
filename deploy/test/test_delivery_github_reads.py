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


def annotated_watch(message, *, number=44, event="push"):
    # gh 2.107.0, --compact, no TTY. The annotation message is emitted verbatim.
    header = (f"✓ branch CI · {number}\nTriggered via {event} about 1 minute ago\n\n"
              "JOBS\n✓ backend in 45s (ID 100)\n\nANNOTATIONS\n! ").encode()
    return header + message + b"\nbackend: .github#1\n\n- Details\nmore details\nbackend: unit/sample.py#7\n\n"


GO_ERROR = (b'Get "https://api.github.com/repos/example/project/actions/runs/44": '
            b'tls: failed to verify certificate: x509: certificate signed by unknown authority')
JOB_TEXT = (b"Checking authentication, permissions and rate limits.\n"
            b"HTTP 403 handling is covered by tests.\nA TLS certificate may need renewal.")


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

    def test_mixed_diagnostics_cannot_be_reduced_to_an_http_code(self):
        bad = "github-read-failed"
        pairs = (
            (b"gh: HTTP 503\nx509: certificate signed by unknown authority", b"", bad),
            (b"gh: x509: certificate error\nHTTP 502", b"", bad),
            (b"gh: HTTP 500: unknown error", b"", bad),
            (b"unknown failure (HTTP 404)", b"", bad),
            (b"gh: Gateway Timeout (HTTP 504)", b"gh: other failure", bad),
            (b"gh: HTTP 503", b'{"status":"503","message":"unknown error"}', bad),
            (b"gh: HTTP 502", b'{"status":502,"status":502}', bad),
            (b"HTTP 404", b'{"message":"Not Found","errors":[]}', bad),
            (b"HTTP 500", b'{"status":', bad),
            (b"HTTP 503", b"private-response", bad),
            (b"HTTP 504\nHTTP 504", b"", bad),
            (b"HTTP 502", b"HTTP 503", bad),
            (b"HTTP 503", b"gh: Forbidden (HTTP 403)", "github-auth"),
            (b"gh: Bad credentials\nHTTP 500", b"", "github-auth"),
            (b"HTTP 502\nAPI rate limit exceeded", b"", "github-quota"),
            (b"HTTP 503", b'{"status":429}', "github-quota"),
        )
        for index, (error, output, reason) in enumerate(pairs):
            for result in (self.reply(stderr=error, stdout=output), self.reply(0, stderr=error, stdout=output),
                           subprocess.TimeoutExpired("offline", 1, output=output, stderr=error)):
                with self.subTest(index=index, code=getattr(result, "returncode", "timeout")):
                    self.child.reset_mock()
                    self.child.side_effect = [result, self.reply(0, stdout=b"{}")]
                    with self.assertRaises(Blocked) as stopped:
                        github.repo_api(self.ctx, "/actions/runs/44")
                    self.assertEqual((str(stopped.exception), stopped.exception.details), (reason, {}))
                    self.child.assert_called_once()

    def test_unambiguous_http_failure_and_matching_api_envelope_are_temporary(self):
        missing = b'{"message":"Not Found","documentation_url":"https://docs.github.com/rest","status":"404"}'
        pure = (self.reply(stderr=b"gh: Not Found (HTTP 404)", stdout=missing),
                self.reply(stderr=b"gh: HTTP 500: Internal Server Error"),
                self.reply(stderr=b"HTTP/2 502 Bad Gateway"),
                self.reply(stderr=b"gh: Unavailable (HTTP 503)"),
                self.reply(stderr=b"HTTP 504", stdout=b'{"status":504,"message":"Gateway Timeout"}'),
                subprocess.TimeoutExpired("offline", 1, stderr=b"HTTP 502"))
        for result in pure:
            self.child.side_effect = [result]
            with self.subTest(result=result), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                github.repo_api(self.ctx, "/actions/runs/44")

    def test_watch_requires_a_clean_stream_including_unprefixed_and_late_errors(self):
        args = ["run", "watch", "44", "--repo", "example/project", "--interval", "45",
                "--compact", "--exit-status=false"]
        progress = b"Refreshing run status every 45 seconds. Press Ctrl+C to quit.\n"
        url = b'Get "https://api.github.com/repos/example/project/actions/runs/44": '
        tls = url + b"tls: failed to verify certificate: x509: certificate signed by unknown authority"
        stop = "github-read-failed"
        failures = ((tls, stop), (b"unrecognized process output", stop), (url + b"EOF", stop),
                    (b"unknown failure\n" + tls, stop), (b"permission denied", "github-auth"),
                    (b"rate limit exceeded", "github-quota"), (tls + b"\nHTTP 503", stop),
                    (b"HTTP 503\n" + tls, stop), (b"HTTP 502: " + tls, stop),
                    (b"\xff", stop), (b"Run CI (45) has already completed with 'success'", stop))
        for index, (failure, reason) in enumerate(failures):
            for output, error in ((failure, b""), (progress + failure, b""), (progress, failure),
                                  (failure, b"HTTP 503")):
                for result in (self.reply(0, stdout=output, stderr=error), self.reply(stdout=output, stderr=error),
                               subprocess.TimeoutExpired("offline", 1, output=output, stderr=error)):
                    with self.subTest(index=index, exit_code=getattr(result, "returncode", None)):
                        self.child.reset_mock()
                        self.child.side_effect = [result, self.reply(0)]
                        with self.assertRaises(Blocked) as denied:
                            reply, codes = github.github_command(self.ctx, "gh", args)
                            github.check_read(reply, codes, watch=args[2])
                        self.assertEqual((denied.exception.reason, denied.exception.details), (reason, {}))
                        self.child.assert_called_once()

    def test_compact_watch_and_already_finished_output_are_hints_for_the_pinned_run(self):
        # Shapes captured with gh 2.107.0 over a private Unix socket and synthetic data.
        args = ["run", "watch", "44", "--repo", "example/project", "--interval", "45",
                "--compact", "--exit-status=false"]
        refresh = b"Refreshing run status every 45 seconds. Press Ctrl+C to quit.\n\n"
        header = "example/sub CI · 44\nTriggered via push about 1 minute ago\n\n".encode()
        jobs = "JOBS\n✓ backend in 1m37s (ID 100)\n".encode()
        notes = (b"\nANNOTATIONS\n! ordinary warning.\nsecond line\nbackend: .github#1\n\n"
                 b"- notice\nbackend: deploy/test/example.py#4\n\n")
        active = refresh + b"* " + header + jobs + b"* deploy-static (ID 103)\n  * Run tests\n" + notes
        red = b"X " + header + jobs + b"X deploy-static in 1m37s (ID 103)\n  X Run tests\n" + notes
        green = "✓ ".encode() + header + jobs + notes
        missing = (b"failed to get annotations: HTTP 503: Service Unavailable "
                   b"(https://api.github.com/repos/example/project/check-runs/100/annotations)")
        reset = b'failed to get run: Get "https://api.github.com/repos/example/project/actions/runs/44": read: connection reset by peer'
        for output in (b"", b"Run CI (44) has already completed with 'success'\n",
                       b"Run CI (44) has already completed with 'failure'\n", green, red, active + active + green):
            self.child.side_effect = [self.reply(0, stdout=output)]
            reply, codes = github.github_command(self.ctx, "gh", args)
            github.check_read(reply, codes, watch=args[2])
        for result in (self.reply(stderr=reset), self.reply(stdout=active, stderr=missing),
                       subprocess.TimeoutExpired("offline", 1, output=active + active)):
            with self.subTest(code=getattr(result, "returncode", None)), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                self.child.side_effect = [result]
                reply, codes = github.github_command(self.ctx, "gh", args)
                github.check_read(reply, codes, watch=args[2])

    def check_watch(self, result, reason):
        args = ["run", "watch", "44", "--repo", "example/project", "--interval", "45",
                "--compact", "--exit-status=false"]
        self.child.reset_mock()
        self.child.side_effect = [result, self.reply(0)]
        try:
            reply, codes = github.github_command(self.ctx, "gh", args)
            github.check_read(reply, codes, watch=args[2])
        except Blocked as error:
            self.assertEqual((error.reason, error.details), (reason, {}))
        else:
            self.assertIsNone(reason)
            self.assertEqual(codes, set())
        self.child.assert_called_once()

    def test_watch_annotations_are_job_text_and_not_process_diagnostics(self):
        temporary = b"failed to get run: HTTP 503: Service Unavailable (https://api.github.com/repos/example/project/actions/runs/44)"
        ordinary = annotated_watch(JOB_TEXT)
        warning = annotated_watch(b"ordinary warning.\nAuthentication helper will be removed in the next release.")
        for output in (ordinary, ordinary.replace(b"\n", b"\r\n"),
                       warning.replace(b".github#1", b".github/workflows/ci.yml#53"),
                       annotated_watch(b"second line").replace(b"branch CI", b"feature/authentication-helper CI"),
                       annotated_watch(b'GET "https://example.org" is an example\nWe expect HTTP 403'),
                       annotated_watch(b'TLS: rotation tests passed.\nSee "https://example.org"'),
                       annotated_watch(b"first\n\n- a list\nsecond: detail") + ordinary):
            with self.subTest(output=output):
                self.check_watch(self.reply(0, stdout=output), None)
                self.check_watch(self.reply(1, stdout=output), "github-read-failed")
                self.check_watch(self.reply(stdout=output, stderr=temporary), "native-read-unavailable")
                self.check_watch(subprocess.TimeoutExpired("offline", 1, output=output), "native-read-unavailable")
                self.check_watch(subprocess.TimeoutExpired("offline", 1, output=output, stderr=temporary),
                                 "native-event-unavailable")
                self.check_watch(self.reply(stdout=output, stderr=b"HTTP 403"), "github-auth")
                self.check_watch(self.reply(0, stdout=output, stderr=GO_ERROR), "github-read-failed")

    def test_watch_ambiguous_or_incomplete_annotations_stop_even_with_a_temporary_error(self):
        good = annotated_watch(b"ordinary warning.\nsecond line")
        prefix, tail = good.split(b"! ordinary warning.")
        permission = b"requesting annotations returned 403 Forbidden as the token does not have sufficient permissions."
        for index, output in enumerate((
                annotated_watch(GO_ERROR), annotated_watch(b"ordinary warning.\n" + GO_ERROR),
                annotated_watch(b"warning: " + GO_ERROR + b"\nnext"), good + GO_ERROR,
                annotated_watch(b'first\n\n  Get "https://api.github.com/checks": EOF\nfollow-up'),
                annotated_watch(b'first\nPost "https://api.github.com/graphql": context canceled'),
                annotated_watch(b'first\nGet "https://api.github.com/checks'),
                annotated_watch(b"first\ngh: unknown failure"), annotated_watch(b"first\nHTTP 502: Bad Gateway"),
                annotated_watch(b"first\nHTTP 503 Service Unavailable"),
                annotated_watch(b"first\nread: connection reset by peer"),
                annotated_watch(b"first\nx509: certificate signed by unknown authority"),
                annotated_watch(JOB_TEXT + b"\n" + GO_ERROR),
                annotated_watch(b"first\n" + GO_ERROR + b"\nHTTP 503"),
                annotated_watch(b"first\nHTTP 503\n" + GO_ERROR),
                good.replace(b".github#1", GO_ERROR + b"#1"),
                prefix, prefix + b"! first\n", prefix + b"! first\nother: source#1\n",
                prefix + b"! first\n" + good, good.splitlines()[0] + b"\n" + good,
                good.rstrip() + b"\x0b", good + b"\xff",
                prefix + b"! broken\nANNOTATIONS\n! again" + tail)):
            for code, stderr in ((0, b""), (1, b"gh: HTTP 503"), (None, b""), (None, b"gh: HTTP 503")):
                with self.subTest(index=index, code=code, stderr=stderr):
                    result = (subprocess.TimeoutExpired("offline", 1, output=output, stderr=stderr)
                              if code is None else self.reply(code, stdout=output, stderr=stderr))
                    self.check_watch(result, "github-read-failed")
        for output, reason in ((prefix + permission, "github-auth"),
                               (annotated_watch(b"note\nHTTP 403: Forbidden"), "github-auth"),
                               (annotated_watch(b"note\nHTTP 403 Forbidden"), "github-auth"),
                               (annotated_watch(b"note\npermission denied"), "github-auth"),
                               (annotated_watch(b"note\nrate limit exceeded"), "github-quota"),
                               (annotated_watch(b"note\ngh: HTTP 429"), "github-quota")):
            self.check_watch(self.reply(0, stdout=output), reason)

    def test_watch_progress_and_timeout_are_not_authoritative_results(self):
        progress = (b"Refreshing run status every 45 seconds. Press Ctrl+C to quit.\n\n"
                    b"* example CI #9 \xc2\xb7 44\nTriggered via pull_request 2 minutes ago\n\n"
                    b"JOBS\n* backend (ID 100)\n  * Run tests\n")
        args = ["run", "watch", "44", "--compact", "--exit-status=false"]
        cases = ((progress, b"", None), (progress, b"HTTP 418", "github-read-failed"),
                 (progress + b"gh: unknown failure", b"HTTP 503", "github-read-failed"),
                 (progress, b"HTTP 502\nbad response", "github-read-failed"),
                 (progress + b"HTTP 401", b"HTTP 503", "github-auth"),
                 (progress + b"gh: HTTP 429", b"HTTP 503", "github-quota"))
        for index, (output, error, reason) in enumerate(cases):
            for result in (self.reply(0, stdout=output, stderr=error),
                           subprocess.TimeoutExpired("offline", 1, output=output, stderr=error)):
                with self.subTest(index=index, timed_out=isinstance(result, subprocess.TimeoutExpired)):
                    self.child.side_effect = [result]
                    if not reason and not isinstance(result, subprocess.TimeoutExpired):
                        self.assertEqual(github.github_command(self.ctx, "gh", args), (result, set()))
                    else:
                        with self.assertRaisesRegex(Blocked, reason or "native-read-unavailable"):
                            github.github_command(self.ctx, "gh", args)

    def test_temporary_watch_must_not_hide_diagnostics_inside_progress(self):
        progress = (b"* branch CI \xc2\xb7 44\nTriggered via push about 1 minute ago\nJOBS\n"
                    b"\xe2\x9c\x93 backend in 43s (ID 100)\n* deploy-static (ID 101)\n  * Run tests\n")
        args = ["run", "watch", "44", "--compact", "--exit-status=false"]
        for suffix in (b"", b"! unexpected failure", b"* gh: invalid response", b"* backend (ID 100) gh: bad data",
                       b"Triggered via push 3 minutes ago: transport failed", b"  * test\x00"):
            for timed_out in (False, True):
                result = (subprocess.TimeoutExpired("offline", 1, output=progress + suffix, stderr=b"gh: HTTP 502")
                          if timed_out else self.reply(stderr=b"gh: HTTP 502", stdout=progress + suffix))
                reason = ("github-read-failed" if suffix else
                          "native-event-unavailable" if timed_out else "native-read-unavailable")
                with self.subTest(suffix=suffix, timed_out=timed_out), self.assertRaisesRegex(Blocked, reason):
                    self.child.side_effect = [result]
                    reply, codes = github.github_command(self.ctx, "gh", args)
                    github.check_read(reply, codes, watch=args[2])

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
                             (503, "github-read-failed")):
            log = self.reply(stdout=b"private-response", stderr=f"gh: HTTP {code}".encode())
            with self.assertRaises(Blocked) as denied:
                github.verify_red_build(ctx)
            self.assertEqual((str(denied.exception), denied.exception.details), (reason, {}))
        log = self.reply(stderr=b"gh: HTTP 503")
        with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
            github.verify_red_build(ctx)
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
