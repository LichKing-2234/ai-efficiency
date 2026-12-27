"""Keep the actual native reader and stop every external command at subprocess.run."""
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_investigation_deadline
import test_path
from delivery import assurance, github, native_process, orca
from delivery.common import Blocked
from delivery.flow import frame, wire
from intake import goal_link, investigation, issuer, oneshot, peer, sources


class NativeReads(unittest.TestCase):
    def answer(self, args, data):
        self.assertEqual(args[:5], ["gh", "api", "--hostname", "github.com", "--method"])
        method, endpoint = args[5:7]
        reply = test_path.PathTests.github_read(self, None, endpoint, method=method,
                                                data=frame(data) if data is not None else None)
        return subprocess.CompletedProcess(args, 0, wire(reply), b"")

    @contextmanager
    def trial(self, mode, where, delta, *, other=None):
        c = test_investigation_deadline.Boundary()
        with c.fixture(mode, where, delta, other=other, native_reads=True):
            c.c.permit["protection"] = "public-exclusive"
            self.calls = []

            def resolve(ctx, name):
                self.assertEqual(name, "gh")
                if not self.calls:
                    c.delay("program")
                return name

            def run(args, *, cwd, input, **kw):
                domain = "survey" if cwd == c.archive else "execution"
                endpoint = args[6]
                self.calls.append((domain, endpoint, c.t.now - c.due))
                reply = self.answer(args, input)
                c.delay("reply-" + str(len(self.calls)))
                if "matching-refs" in endpoint:
                    c.delay("refs")
                    if where == "denied":
                        c.delay("denied")
                        return subprocess.CompletedProcess(args, 1, b"", b"HTTP 401")
                elif "workflows?" in endpoint:
                    if domain == "execution" or sum(row[1] == endpoint for row in self.calls) == 2:
                        c.delay(domain + "-workflows")
                elif endpoint == "graphql":
                    c.delay(domain + "-protection")
                elif "/rules/branches/" in endpoint:
                    c.delay(domain + ("-first" if endpoint.endswith("candidate") else "-last"))
                return reply

            with patch.object(native_process, "program", resolve), patch.object(subprocess, "run", run):
                yield c

    def test_each_nested_query_launches_before_the_cutoff_even_after_program_resolution(self):
        # Vacant issues nine reads. Workflow and hook discovery precede both
        # five-command inventories (workflows, hooks, protection and two rules).
        stops = {"program": 0, "refs": 1, "survey-workflows": 12, "survey-protection": 14,
                 "survey-first": 15, "survey-last": 16, "execution-workflows": 17,
                 "execution-protection": 19, "execution-first": 20, "execution-last": 21}
        for stop in range(1, 22):
            if stop not in stops.values():
                stops["reply-" + str(stop)] = stop
        for mode in ("prepare", "accept"):
            for where, stop in stops.items():
                for delta in ((0,) if where.startswith("reply-") else (-1, 0, 1)):
                    with self.subTest(mode=mode, where=where, delta=delta), self.trial(mode, where, delta) as c:
                        ok = "prepared" if mode == "prepare" else "before-signing"
                        self.assertEqual(c.run_one(mode), ok if delta < 0 else goal_link.STALE)
                        self.assertEqual(c.t.now, c.due + delta)
                        self.assertEqual(len(self.calls), 21 if delta < 0 else stop)
                        self.assertTrue(all(when < 0 for _, _, when in self.calls))
                        self.assertEqual("sent-issue" in c.actions(), delta < 0 and mode == "accept")
                        self.assertEqual("prepared" in c.c.rows, delta < 0)
                        if delta < 0 or stop >= 16:
                            self.assertTrue(c.archived)
                            self.assertEqual(c.c.rows["receipt-inspect-0"], dict(original=c.archived))
                        else:
                            self.assertIsNone(c.archived)
                            self.assertNotIn("receipt-inspect-0", c.c.rows)
                            self.assertEqual(c.c.rows["refused-inspect-0"], dict(reason=goal_link.STALE))

    def test_only_an_original_can_survive_reopening_with_another_active_assignment(self):
        for where in ("program", "survey-first", "survey-last", "execution-workflows"):
            with self.subTest(where=where), self.trial("prepare", where, 0, other="intake") as c:
                self.assertEqual(c.run_one("prepare"), goal_link.STALE)
                self.assertTrue((c.archive / ("started-" + c.c.key[7:])).is_file())
                original = c.archived
                self.calls.clear()
                c.c.release_first()
                self.assertEqual(c.run_one("resume"), "prepared" if original else "unknown-intake-effect")
                self.assertEqual(c.archived, original)
                self.assertNotIn("sent-inspect", c.actions())
                self.assertEqual(c.actions().count("sent-original-inspection"), int(not original))
                self.assertEqual([role for role, _, _ in self.calls], ["execution"] * (5 if original else 0))
        with self.trial("accept", "denied", 0) as c:
            self.assertEqual(c.run_one("accept"), "github-auth")
            self.assertEqual(c.c.rows["refused-inspect-0"], dict(reason="github-auth"))
            self.assertEqual(len(self.calls), 1)

    def test_native_preparation_reads_use_the_same_post_validation_clock(self):
        ctx = SimpleNamespace(root=Path.cwd(), config={}, order=dict(scm=github.REPOSITORY))
        for read in (lambda: investigation.live(ctx, next_at=42),
                     lambda: investigation.live(ctx, coordinator=False, next_at=42),
                     lambda: investigation.budget(goal_link.NativeReads(ctx, 42)),
                     lambda: orca.call(goal_link.NativeReads(ctx, 42), "run-current")):
            with self.subTest(read=read), patch.object(goal_link.goal, "now_ms", return_value=41) as clock, \
                    patch.object(subprocess, "run", side_effect=AssertionError("no launch")):
                def slow_program(ctx, name):
                    clock.return_value = 42
                    return name
                with patch.object(native_process, "program", slow_program), self.assertRaisesRegex(Blocked, goal_link.STALE):
                    read()

    def test_interpreter_declining_a_new_guard_cannot_proceed(self):
        with patch.object(sys, "addaudithook"), self.assertRaisesRegex(Blocked, goal_link.UNAVAILABLE):
            goal_link._watch_commands.__wrapped__()

    def test_shared_local_reads_stop_on_the_next_launch_without_gating_receipts(self):
        # Emit the interpreter's Popen event without launching a command.
        launches = []
        head, tree = "1"*40, "2"*40

        def read(args, **kw):
            sys.audit("subprocess.Popen", "synthetic", args, None, None)
            launches.append(args)
            clock.return_value = 42
            return subprocess.CompletedProcess(args, 0, f"{head}\n{tree}\n".encode())

        with patch.object(goal_link.goal, "now_ms", return_value=41) as clock, \
                patch.object(subprocess, "run", read):
            with goal_link.commands(42):
                with goal_link.commands(43), self.assertRaisesRegex(Blocked, goal_link.STALE):
                    assurance.check_source(dict(commit=head, tree=tree))
                self.assertEqual(len(launches), 1)
                sys.audit("intake.synthetic.readback")
                with self.assertRaisesRegex(Blocked, goal_link.STALE):
                    sys.audit("subprocess.Popen", "synthetic", [], None, None)
            self.assertEqual(assurance.git(Path.cwd(), "rev-parse", "HEAD"), f"{head}\n{tree}\n".encode())
            self.assertEqual(len(launches), 2)

    def test_policy_tree_resolution_stops_for_a_new_issue_but_not_original_grant(self):
        endpoint = SimpleNamespace(ports=None, home=None, facts=None, archive=None, identity=dict(through=9))
        caller = dict(role="coordinator", session="synthetic", through=4)
        query = dict(key="synthetic")
        reads = []

        def resolve(*args, **kw):
            clock.return_value = 4000  # hashing the approved program cost the last millisecond
            sys.audit("subprocess.Popen", "synthetic", [], None, None)
            reads.append("tree")
            return dict(through=10, coordinator=caller["session"])

        with patch.object(goal_link.goal, "now_ms", return_value=3999) as clock, \
                patch.object(issuer, "resolve", resolve), patch.object(issuer, "issue") as issue, \
                patch.object(issuer, "original", return_value="retained"):
            with self.assertRaisesRegex(Blocked, goal_link.STALE):
                peer.Peer.policy(endpoint, "issue", query, "synthetic", caller, next_at=5000)
            issue.assert_not_called()
            self.assertFalse(reads)
            self.assertEqual(peer.Peer.policy(endpoint, "original-grant", query, "synthetic",
                                              dict(role="monitor", through=8)), "retained")
            self.assertEqual(reads, ["tree"])

    def test_shorter_launch_or_report_cannot_be_extended_by_the_wire_window(self):
        # seconds for the launch and report, milliseconds for the sealed goal.
        permit = dict(goal="bound", through=6)
        with patch.object(goal_link.goal, "now_ms", return_value=3999) as clock:
            for sender, receiver in ((4, 6), (6, 4)):
                members = dict(through=sender), dict(through=receiver)
                self.assertEqual(peer.check_window(permit, 5500, *members), 4000)
                self.assertEqual(peer.check_window(permit, 4000, *members), 4000)
                with self.assertRaisesRegex(Blocked, goal_link.WRONG):
                    peer.check_window(permit, 6001, *members)
                clock.return_value = 4000
                with self.assertRaisesRegex(Blocked, goal_link.STALE):
                    peer.check_window(permit, 5500, *members)
                clock.return_value = 3999

            def inventory(ctx):
                self.assertEqual(ctx.root, "local")
                clock.return_value = 4000
                return ctx.root

            with patch.object(github, "public_inventory", inventory), self.assertRaisesRegex(Blocked, goal_link.STALE):
                investigation.inventory(SimpleNamespace(root="local"), 5500, 4)

    def test_both_transports_keep_the_shorter_launch_window_and_original_request(self):
        # Move time while encoding a still-current wire intent. Neither sender
        # may replace the wire cutoff, or fail to check the earlier local one.
        for sender, receiver in ((4, 6), (6, 4)):
            caller, target = dict(through=sender, launch="original"), dict(through=receiver)
            sock = MagicMock()
            sock.__enter__.return_value = sock
            request = dict(action="inspect", next_at=5500, launch=caller["launch"])
            ports = SimpleNamespace(locate=lambda _: ("synthetic", target),
                                    identity=lambda pid, role=None: target if role else caller)
            with self.subTest(sender=sender), patch.object(goal_link.goal, "now_ms", return_value=3999) as clock:
                def encode(data):
                    self.assertEqual(data["next_at"], 5500)
                    clock.return_value = 4000
                    return wire(data)

                with patch.object(oneshot, "wire", encode), self.assertRaises(sources.Unsent):
                    oneshot.send(sock, request, next_at=4000)
                clock.return_value = 3999
                with patch.object(sources, "wire", encode), patch.object(sources, "peer_pid", return_value=17), \
                        patch.object(sources.socket, "socket", return_value=sock), self.assertRaises(sources.Unsent):
                    sources.Sources.exchange(ports, request, "inspector")
                clock.return_value = 3999
                with patch.dict(caller, launch="replacement"), patch.object(sources, "peer_pid", return_value=17), \
                        patch.object(sources.socket, "socket", return_value=sock), \
                        self.assertRaisesRegex(Blocked, "unverified-intake-peer"):
                    sources.Sources.exchange(ports, request, "inspector")
                sock.sendall.assert_not_called()
                self.assertEqual(request["next_at"], 5500)

    def test_policy_inventory_stops_before_an_expired_followup_or_reservation(self):
        # The CLI fixture normally intercepts every API call at github.api. Move
        # only the policy's last inventory to the subprocess boundary here.
        api, inventory = github.api, github.public_inventory
        command = test_cli.CommandTests()
        self.addCleanup(command.doCleanups)
        command.setUp()
        host = command.hst
        calls = []

        def limited(ctx):
            if getattr(ctx, "ports", None) is not host.clients[sources.POLICY]:
                return inventory(ctx)
            with patch.object(goal_link.goal, "now_ms", return_value=host.now * 1000) as clock:
                def run(args, *, input, **kw):
                    calls.append(args[6])
                    clock.return_value = host.until * 1000
                    return self.answer(args, input)
                with patch.object(github, "api", api), patch.object(github, "invoke", native_process.invoke), \
                        patch.object(native_process, "program", return_value="gh"), patch.object(subprocess, "run", run):
                    return inventory(ctx)

        with patch.object(github, "public_inventory", limited), \
                patch.object(issuer.Holder, "sign_reserved", side_effect=AssertionError("no signing")):
            self.assertEqual(command.run_intake("accept")["reason"], goal_link.STALE)
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].endswith("/actions/workflows?per_page=100"))
            self.assertFalse((host.archives[sources.POLICY] / host.key[7:]).exists())
            self.assertFalse(host.signed or host.argv)
