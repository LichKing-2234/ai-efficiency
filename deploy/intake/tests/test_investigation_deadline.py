"""Delegated preparation with real request packing, host recheck and two in-memory peers."""
import copy
import os
import struct
import subprocess
import sys
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_once
import test_prepare_deadline
from delivery import github, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import directory, frame, wire
from intake import commission, entry, goal_link, investigation, issuer, monitor, native, observer, oneshot, peer, sources
from intake.sources import Sources


class Channel:
    def __init__(self, case, role):
        self.case, self.role, self.reply = case, role, b""

    def sendall(self, data):
        c = self.case
        c.assertEqual(struct.unpack("!I", data[:4])[0], len(data)-4)
        request = frame(data[4:])
        action = request["action"]
        if self.role == sources.POLICY:
            c.assertEqual(request["query"], dict(key=c.c.key))
            c.note("sent-issue")
            raise Blocked("before-signing")
        actor = c.host.peers[self.role]
        if self.role == "inspector":
            c.note("sent-" + action)
            if action == "inspect":
                c.assertIn("intent-inspect-0", c.c.rows)
                if c.where == "lost-in-transit":
                    raise Blocked("independent-port-unavailable")
            c.delay("transit")
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor.identity["session"]):
            raw = actor.respond(data[4:], c.ports.client)
        if self.role == "inspector":
            if c.where == "lost-after-reply" and action == "inspect":
                raise Blocked("independent-port-unavailable")
            c.delay("inspection-reply")
            c.note("reply-" + action)
        elif action == "goal-check" and c.ready:
            c.delay("goal-reply")
        self.reply = struct.pack("!I", len(raw)) + raw

    def recv(self, n):
        chunk, self.reply = self.reply[:n], self.reply[n:]
        return chunk


class Boundary(unittest.TestCase):
    def note(self, event):
        self.trace.append((event, self.t.now - self.due))

    def delay(self, where):
        if self.where == where:
            self.where = None
            self.t.now = self.due + self.delta
            self.note(where)

    def fact(self, root, name, reason):
        if name == "access":
            if self.current == "inspect":
                self.delay("access")
            elif self.current == "issue":
                self.delay("issue-access")
        return self.facts[name]

    def exchange(self, request, role):
        self.current = request["action"]
        return oneshot.Bound.exchange(self.ports, request, role)

    def ask(self, action, query, **kw):
        if action == "goal-check":
            self.events.append(query["event"])
            if query["event"] == "before-return" and self.where == "release-at-return":
                self.delay("release-at-return")
                self.c.release_first()
        if action in ("inspect", "original-inspection", "issue"):
            return self.c.ask(action, query, **kw)
        return self.c.route(action, query)

    def lookup(self, action, query):
        self.assertEqual((action, query), ("lookup", dict(key=self.c.key, kind="subject")))
        self.note("received")
        self.delay("lookup")
        keeper = monitor.Monitor(None, None, self.c.home, None)
        keeper.enrolled = Mock(return_value=(dict(rows=self.c.rows), self.c.permit))
        return keeper.lookup(query, self.host.clients["inspector"].client)

    def assemble(self, ctx, permit, site, registration, oid, bound, workers, budget, refs):
        ctx.compilation = {}
        ctx.config.update(local={}, budget=budget)
        ctx.order.update(control=ctx.config, source=ctx.pin["source"], main=oid, intent={"target": "synthetic"})
        self.subject = investigation.scope(ctx.order)
        return {"flow.json": wire(ctx.order)}, b"synthetic recovery"

    def inventory(self, ctx):
        step = "inspector-inventory" if ctx.root == self.archive else "execution-inventory"
        self.note(step)
        self.delay(step)

    def budget(self, ctx):
        if ctx.root == self.archive:
            self.note("investigate")
            self.delay("budget")
        return dict(workflow_id=15)

    @contextmanager
    def fixture(self, mode, where, delta, *, other=None, waiting=False, native_reads=False):
        c = self.c = test_prepare_deadline.Preparation()
        with c.trial(mode, other=other, waiting=waiting), ExitStack() as stack:
            self.due, self.t, self.ports = c.due, c.t, c.ports
            self.delta, self.where, self.trace, self.ready = delta, where, [], False
            self.events = []
            c.change = self.delay
            p = self.ports
            host = self.host = p.harness
            host.scope = p.scope
            c.permit.update(owner_id=2, github_actor=3, issued_at=host.now-5, through=host.until)
            p.registration["prefix"] = "ae-rehearsal/example-public-01"
            self.archive = c.t.root / "i"
            self.archive.mkdir(mode=0o700)
            ip = host.clients["inspector"] = test_cli.LocalPort(host, "inspector")
            ip.scope = ip.client["scope"] = host.scope
            ip.ask, ip.current = self.lookup, lambda _: self.delay("current")
            host.peers["inspector"] = peer.Peer("inspector", ip, c.t.trust, archive=self.archive)
            table = test_cli.Harness.observed(host)
            p.channels = {role: Channel(self, role) for role in ("origin", "inspector", sources.POLICY)}
            p.ask, p.exchange = self.ask, self.exchange
            comm = p.commission = object.__new__(commission.Commission)
            comm.role, comm.root, comm.subjects = "coordinator", p.root, p.subjects
            comm.members = {role: port.client for role, port in host.clients.items()}
            comm.visible, comm.paths, comm.storage = {"home"}, {"home": c.home}, {"home": directory(c.home)}
            comm.policy, comm.roles, comm.authority = {"through": host.until, "goal": c.permit["goal"]}, {}, h("authority")
            access = test_once.access(comm.authority, p.subjects, host.until)
            comm.evidence = h(access)
            self.facts = dict(access=access, policy=comm.policy, roles=comm.roles)
            def replace(obj, name, value):
                stack.enter_context(patch.object(obj, name, value))
            replace(subprocess, "run", Mock(side_effect=AssertionError("no process")))
            replace(commission, "fact", self.fact)
            replace(observer, "fact", lambda root, name, *a: copy.deepcopy(table[name]))
            replace(native, "workspaces", lambda *a: {})
            replace(native, "detach", lambda ctx, *a: setattr(ctx, "repo", c.home))
            replace(entry.product, "freeze", lambda *a: {})
            replace(entry.product, "assemble", self.assemble)
            # The clock fixture above deliberately compiles only a miniature flow.
            replace(entry.site_link, "bind", Mock())
            replace(entry.site_link, "original", Mock())
            replace(monitor.site_custody, "evidence", Mock())
            replace(orca.Orca, "preflight", lambda *a: setattr(self, "ready", True))
            replace(investigation, "budget", self.budget)
            if not native_reads:
                replace(github, "public_inventory", self.inventory)
                replace(github, "vacant", lambda ctx: self.note("vacant"))
                pages = {"/actions/workflows?per_page=100": dict(workflows=[
                    dict(id=15, path=investigation.WORKFLOW, state="active")], total_count=1), "/hooks?per_page=100": []}
                replace(github, "repo_api", lambda ctx, name: pages[name])
                if where != "issue-access":
                    replace(entry, "seal", Mock(side_effect=Blocked("before-signing")))
            replace(entry, "delivery", Mock(side_effect=AssertionError("no controller")))
            yield

    def run_one(self, action):
        self.c.args.action = action
        self.ready = False
        self.trace.clear()
        self.events = []
        try:
            outcome = entry.operate(self.c.args, self.ports)["result"]
        except Blocked as exc:
            outcome = exc.reason
        original = self.archive / self.c.key[7:]
        self.assertEqual(self.events[-1], "before-return")
        self.archived = sha256(original.read_bytes()) if original.exists() else None
        return outcome

    def actions(self):
        return [name for name, _ in self.trace]


    def test_bound_exchange_and_both_replies_across_the_last_millisecond(self):
        for mode in ("prepare", "accept"):
            for where in ("goal-reply", "access", "inspection-reply"):
                for delta in (-1, 0, 1):
                    with self.subTest(mode=mode, where=where, delta=delta), self.fixture(mode, where, delta):
                        ok = "prepared" if mode == "prepare" else "before-signing"
                        self.assertEqual(self.run_one(mode), ok if delta < 0 else goal_link.STALE)
                        self.assertEqual(self.t.now, self.due + delta)
                        sent = delta < 0 or where == "inspection-reply"
                        self.assertEqual(self.actions().count("sent-inspect"), int(sent))
                        self.assertEqual(self.actions().count("investigate"), int(sent))
                        self.assertEqual(bool(self.archived), sent)
                        self.assertEqual("execution-inventory" in self.actions(), delta < 0)
                        self.assertEqual("prepared" in self.c.rows, delta < 0)
                        if sent:
                            self.assertEqual(self.c.rows["receipt-inspect-0"], dict(original=self.archived))
                        elif where == "access":
                            self.assertEqual(self.c.rows["receipt-inspect-0"], dict(unsent=True))
                        if delta >= 0:
                            self.assertEqual(self.events[-2:], ["blocked", "before-return"])
                            self.assertLess(len(self.events), 16)
                            self.assertEqual(self.run_one("resume"), "independent-goal-check-unavailable")
                            self.assertFalse(self.trace)

    def test_same_root_rechecks_a_different_eligible_assignment_only_on_reentry(self):
        for where in ("intent-inspect-0", "access", "inspection-reply", "inspector-inventory",
                      "receipt-inspect-0", "execution-inventory"):
            with self.subTest(where=where), self.fixture("prepare", where, 0, other="intake"):
                self.assertEqual(self.run_one("prepare"), goal_link.STALE)
                first, archived = self.c.first, self.archived
                sent = self.actions().count("sent-inspect")
                self.assertNotIn("prepared", self.c.rows)
                self.c.release_first()
                self.assertEqual(self.run_one("resume"), "prepared")
                self.assertEqual(self.c.first, first)
                self.assertEqual(sent + self.actions().count("sent-inspect"), 1)
                self.assertEqual(self.actions().count("investigate"), 1-sent)
                self.assertEqual(self.archived, archived or self.c.rows["receipt-inspect-1"]["original"])
        with self.fixture("prepare", "access", 0, other="other"):
            self.assertEqual(self.run_one("prepare"), goal_link.STALE)
            self.c.release_first()
            self.assertEqual(self.run_one("resume"), "goal-not-available")
            self.assertFalse(self.trace)

    def test_in_flight_is_not_unsent_and_a_missing_result_cannot_start_another_survey(self):
        for where in ("transit", "lookup", "current", "budget", "lost-in-transit", "lost-after-reply"):
            with self.subTest(where=where), self.fixture("prepare", where, 0, other="intake"):
                lost = where.startswith("lost")
                self.assertEqual(self.run_one("prepare"), "independent-port-unavailable" if lost else goal_link.STALE)
                self.assertIn("sent-inspect", self.actions())
                self.assertNotIn("receipt-inspect-0", self.c.rows)
                if not lost:
                    self.assertNotIn("vacant", self.actions())
                    self.assertEqual("investigate" in self.actions(), where == "budget")
                    self.assertEqual(self.c.rows["refused-inspect-0"], dict(reason=goal_link.STALE))
                original = self.archived
                self.c.args.action = "status"
                self.assertTrue(entry.operate(self.c.args, self.ports)["pending"])
                if not lost:
                    self.c.release_first()
                self.assertEqual(self.run_one("resume"), "prepared" if original else "unknown-intake-effect")
                self.assertEqual(self.actions().count("sent-original-inspection"), 1)
                self.assertNotIn("sent-inspect", self.actions())
                self.assertNotIn("investigate", self.actions())
                self.assertEqual(self.archived, original)
                if original:
                    self.assertEqual(self.c.rows["receipt-inspect-0"], dict(original=original))
                    self.assertEqual(self.run_one("resume"), "prepared")
                    self.assertNotIn("sent-original-inspection", self.actions())

    def test_issue_keeps_the_key_only_query_and_cannot_refresh_an_expired_prepare(self):
        for delta in (-1, 0, 1):
            with self.subTest(delta=delta), self.fixture("accept", "issue-access", delta):
                self.assertEqual(self.run_one("accept"), "before-signing" if delta < 0 else goal_link.STALE)
                self.assertEqual("sent-issue" in self.actions(), delta < 0)
                self.assertIn("intent-grant", self.c.rows)
                self.assertNotIn("receipt-grant", self.c.rows)
                self.assertEqual("unsent-grant" in self.c.rows, delta >= 0)
                self.assertNotIn("launch", self.c.rows)

    def test_different_head_does_not_extend_a_window_or_open_a_policy_reservation(self):
        with self.fixture("prepare", "never", 0):
            check = goal_link.Preparation(self.ports, self.c.permit, "entrusted")
            later = dict(check.state, head=h("second"), next_at=self.due+100)
            with patch.object(goal_link, "check", return_value=later):
                self.assertEqual(check.confirm(), self.due)
            self.t.now = self.due-1

            def delayed(*args, **kwargs):
                self.t.now = self.due
                return dict(later, head=h("third"))

            with patch.object(goal_link, "check", side_effect=delayed):
                with self.assertRaisesRegex(Blocked, goal_link.STALE):
                    check.confirm()
                self.t.now = self.due-1
                raw = wire(dict(issued_at=self.host.now, expires_at=self.host.until))
                holder = Mock()
                with patch.object(issuer, "_signable", return_value=({}, raw)), self.assertRaisesRegex(
                        Blocked, goal_link.STALE):
                    issuer.issue(dict(key=self.c.key), archive=self.archive, ports=self.ports, home=self.c.home,
                                 permit=self.c.permit, holder=holder, next_at=self.due)
                holder.sign_reserved.assert_not_called()
                self.assertFalse(list(self.archive.iterdir()))

    def test_managed_and_foreground_last_encoding_and_identity_checks(self):
        with self.fixture("prepare", "never", 0):
            target = self.host.clients["inspector"].client
            sock = MagicMock()
            sock.__enter__.return_value = sock
            request = dict(action="inspect", next_at=self.due, launch=self.ports.client["launch"])

            def encode(data):
                raw = wire(data)
                self.t.now = self.due
                return raw

            with patch.object(oneshot, "wire", encode), self.assertRaises(sources.Unsent):
                oneshot.send(sock, request)
            self.t.now = self.due-1
            with patch.object(sources, "wire", encode), patch.object(sources, "peer_pid", return_value=os.getpid()), \
                    patch.object(self.ports, "locate", return_value=("synthetic", target)), \
                    patch.object(sources.socket, "socket", return_value=sock), self.assertRaises(sources.Unsent):
                Sources.exchange(self.ports, request, "inspector")
            sock.sendall.assert_not_called()
            # Neither replies nor custody records have an active-action cutoff.
            oneshot.send(sock, dict(request=h("reply"), next_at=self.due))
            sock.sendall.assert_called_once()

    def test_bound_receiver_refuses_a_missing_or_invalid_deadline(self):
        with self.fixture("prepare", "never", 0):
            self.subject = {}
            caller = self.ports.client
            actor = self.host.peers["inspector"]
            actor.ports.ask = Mock(return_value=dict(permit=self.c.permit, subject=self.subject,
                                                      inspection_until=self.due))
            for i, view in enumerate(({}, dict(next_at=False), dict(next_at=None),
                                      dict(next_at=self.host.until*1000+1), dict(next_at=self.t.now),
                                      dict(next_at=self.due+1), dict(next_at=self.due-1))):
                request = dict(version=2, action="inspect", query=dict(key=self.c.key, subject=self.subject),
                               nonce=h(i), at=self.host.now, scope=caller["scope"], launch=caller["launch"], **view)
                with self.subTest(view=view):
                    refusal = frame(actor.respond(wire(request), caller))["result"]
                    self.assertIn(refusal["refused"], (goal_link.STALE, goal_link.WRONG))
            self.assertFalse(list(self.archive.iterdir()))

    def test_lost_request_and_policy_read_cannot_recreate_a_missing_report(self):
        with self.fixture("prepare", "lost-in-transit", 0):
            self.assertEqual(self.run_one("prepare"), "independent-port-unavailable")
            policy = test_cli.LocalPort(self.host, sources.POLICY)
            policy.scope = policy.client["scope"] = self.ports.scope
            query = dict(key=self.c.key, subject=self.subject)
            with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
                policy.ask("inspect", query, next_at=self.due)
            self.assertFalse(list(self.archive.iterdir()))
            self.assertNotIn("investigate", self.actions())
        with self.fixture("prepare", "budget", 0):
            self.assertEqual(self.run_one("prepare"), goal_link.STALE)
            actor = self.host.peers["inspector"]
            with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
                investigation.collect(dict(key=self.c.key, subject=self.subject), permit=self.c.permit,
                                      inspector=self.ports.keys["inspector"], archive=self.archive,
                                      observer=actor.observer, next_at=self.due+1)
            self.assertEqual(self.actions().count("investigate"), 1)

    def test_custodian_rejects_rebinding_and_pending_overlaps(self):
        with self.fixture("prepare", "lost-in-transit", 0):
            self.assertEqual(self.run_one("prepare"), "independent-port-unavailable")
            key, rows = self.c.key, self.c.rows
            claim = rows["intent-inspect-0"]
            self.assertEqual(monitor.inspection_window(rows, key, self.subject), self.due)
            for identity, scope in ((h("other"), self.subject), (key, dict(self.subject, target="other"))):
                with self.assertRaises(Blocked):
                    monitor.inspection_window(rows, identity, scope)
            overlapping = {**rows, "intent-inspect-1": dict(claim, action="inspect-1")}
            with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
                monitor.inspection_window(overlapping, key, self.subject)

    def test_later_return_head_does_not_renew_a_finished_preparation(self):
        with self.fixture("prepare", "release-at-return", 0, other="intake"):
            self.assertEqual(self.run_one("prepare"), goal_link.STALE)
            self.assertIn("prepared", self.c.rows)
            self.assertEqual(self.events.count("before-return"), 1)
            self.assertEqual(self.run_one("resume"), "prepared")
            self.assertNotIn("sent-inspect", self.actions())

    def test_a_live_observer_wait_cannot_start_an_investigation(self):
        with self.fixture("prepare", "never", 0, waiting=True), \
                patch.object(goal_link.goal.native, "probe", return_value=True):
            self.assertEqual(self.run_one("prepare"), "goal-not-available")
            self.assertEqual(self.events[-2:], ["blocked", "before-return"])
            self.assertFalse(self.c.rows or self.trace)

    def test_descriptor_and_enrollment_writes_recheck_after_framing(self):
        with self.fixture("prepare", "never", 0):
            channel, sock = Mock(), Mock()
            def late():
                self.t.now = self.due
                return 5
            channel.fileno.side_effect = late
            with patch.object(oneshot.socket, "send_fds") as transmit, self.assertRaisesRegex(Blocked, goal_link.STALE):
                oneshot.transmit(sock, {"role": channel}, next_at=self.due)
            transmit.assert_not_called()
            with self.assertRaises(sources.Unsent):
                oneshot.send(sock, dict(action="enroll", request={}), next_at=self.due)
            sock.sendall.assert_not_called()
            oneshot.send(sock, dict(action="original", request={}))
            sock.sendall.assert_called_once()
