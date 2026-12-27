"""Anonymous framing only. The original issuer, archive and driver locks are exercised in test_goal_link."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
from delivery import goal
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import wire
from delivery.private_order import PrivateOrder, put
from intake import goal_link, oneshot, relay, site_link


def sample(root, *, write=False):
    # Incomplete public fragments, no real order, secret, credential or signer.
    header = dict(version=1, source={"test": 1}, commission=h("decision"), anchor=h("packet"),
                  oracle=h("oracle"), promoted=h([]), inspector=h("independent"))
    freeze = dict(references={"oracle.json": header["oracle"]}, inspector=header["inspector"])
    field = wire(dict(prepare=dict(freeze=freeze), bindings=dict(promoted=[])))
    control = dict(field=sha256(field), requirement=sha256(b"example"))
    intent = dict(previous_release=dict(evidence=sha256(b"older")))
    order = dict(control=control, intent=intent, source=header["source"])
    files = {"flow.json": wire(order), "field.json": field, "requirement.json": b"example", "previous.json": b"older"}
    if write:
        for name, raw in files.items():
            put(root / name, raw, exclusive=True)
    ctx = object.__new__(PrivateOrder)
    ctx.root, ctx.order, ctx.grant, ctx.guard = root, order, h("fake"), Mock()
    ctx.inputs = {name: sha256(raw) for name, raw in files.items()}
    ctx.anchor = ctx.inputs["flow.json"]
    ctx.policy = dict(issued_at=1, expires_at=int(time.time()) + 120)
    bound = site_link.projection(header, files)
    return ctx, header, dict(bound, binding=sha256(wire(bound)))


CHILD = """
import os,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from test_relay import sample,relay,Blocked
ctx, _, expected = sample(Path.cwd())
fd = int(sys.argv[-1])
os.set_inheritable(fd,False)
watch = relay.Observer(fd,ctx.anchor)
watch.attach(ctx)
try:
    assert relay.association(ctx) == expected and sys.argv[2] == 'ok'
except Blocked:
    assert sys.argv[2] == 'lost'
else:
    pid = os.fork()
    if not pid:
        os._exit(int(watch.channel.fileno() >= 0))
    assert os.waitpid(pid,0)[1] == 0
try:
    relay.association(ctx)
except Blocked:
    pass
else:
    raise AssertionError('second read')
watch.boundary('before-return')
watch.close()
"""


class Transfer(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ctx, self.header, self.value = sample(Path(directory.name), write=True)
        self.expires = self.ctx.policy["expires_at"]
        self.origin = dict(key=h("single claim"))
        self.permit = dict(origin=self.origin, through=self.expires, goal=h("goal"), pin=dict(source=self.header["source"]))
        comm = SimpleNamespace(action="accept", proof=self.origin, key=self.origin["key"], policy=self.permit,
                               local_role=Mock(), recheck=Mock())
        self.answer = dict(grant=self.ctx.grant, association=self.value)
        self.ports = SimpleNamespace(commission=comm, registration={}, ask=Mock(return_value=self.answer))
        self.order = self.ctx.anchor
        self.read = dict(read="association", order=self.order, challenge=h("challenge"))
        self.opening = dict(event="admitted", order=self.order)
        for target in (patch.object(goal_link, "check", return_value=dict(next_at=None)),
                       patch.object(site_link, "held", return_value=dict(projection=self.header))):
            self.addCleanup(target.stop)
            target.start()

    def test_real_pair_only_once_even_when_reply_is_lost(self):
        ctx = SimpleNamespace(ports=self.ports, supervised=self.permit, grant_expires=self.expires)
        base = str(self.ctx.root)
        options = dict(cwd=base, env=dict(HOME=base, TMPDIR=base, LC_ALL="C"),
                       stdin=subprocess.DEVNULL, close_fds=True)
        for mode in ("ok", "lost"):
            self.ports.ask.reset_mock()
            if mode == "lost":
                self.ports.ask.side_effect = Blocked(site_link.PENDING)
            argv = [sys.executable, "-IBS", "-c", CHILD, str(Path(__file__).parent.resolve()), mode]
            result, failure = relay.run(ctx, argv, options, self.order)
            self.assertEqual((result.returncode, result.stdout), (0, b""))
            self.assertEqual(failure, None if mode == "ok" else site_link.PENDING)
            self.ports.ask.assert_called_once_with("lookup", dict(key=self.origin["key"], kind="association",
                                                                until=self.expires * 1000))

    def test_no_foreign_late_or_repeated_selector(self):
        start, read = self.opening, self.read
        wake = dict(start, event="native")
        for action, messages, count in (
            ("accept", [read], 0), ("accept", [start, wake, read], 0),
            ("accept", [start, dict(read, key=h("other"))], 0),
            ("accept", [start, dict(read, order=h("other"))], 0),
            ("accept", [start, dict(read, read="authorization")], 0),
            ("accept", [start, read, read], 1), ("resume", [start, read], 0), ("status", [start, read], 0),
        ):
            self.ports.commission.action = action
            self.ports.ask.reset_mock()
            left, right = socket.socketpair()
            with left, right, self.subTest(mode=action, count=count):
                for body in messages:
                    oneshot.send(right, body)
                right.shutdown(socket.SHUT_WR)
                with self.assertRaises(Blocked):
                    relay.exchange(left, self.ports, self.permit, self.order, expires=self.expires)
                self.assertEqual(self.ports.ask.call_count, count)

    def test_no_extension_after_slow_check_and_no_private_reply(self):
        until = self.expires * 1000 - 1
        with patch.object(goal, "now_ms", return_value=until - 1) as clock:
            def slow(*args):
                clock.return_value = until
                return self.answer

            self.ports.ask.side_effect = slow
            with self.assertRaisesRegex(Blocked, goal_link.STALE):
                relay._read(self.ports, self.permit, self.order, self.read, until)
            self.assertEqual(self.ports.ask.call_count, 1)
            self.ports.ask.side_effect = None
            clock.return_value = until - 1
            replacement = {k: v for k, v in self.value.items() if k != "binding"}
            replacement.update(commission=h("different decision"), anchor=h("different packet"))
            for changed in (dict(self.value, private={}), dict(self.value, version=True),
                            dict(self.value, binding=h("other")), dict(self.value, order=h("other")),
                            dict(replacement, binding=sha256(wire(replacement)))):
                with patch.dict(self.answer, association=changed), self.assertRaises(Blocked):
                    relay._read(self.ports, self.permit, self.order, self.read, until)

    def test_cutoff_during_encoding_stops_both_outbound_reads(self):
        until = self.expires * 1000 - 1
        for role, target, action, query in (
            ("coordinator", "monitor", "lookup", dict(kind="association", key=self.origin["key"], until=until)),
            ("monitor", "origin", "current", dict(key=self.origin["key"], cursor=h("cursor"))),
        ):
            channel = Mock()
            comm = self.ports.commission
            comm.role = role
            self.ports.channels = {target: channel}
            with self.subTest(role=role), patch.object(goal, "now_ms", return_value=until - 1) as clock:
                def late_wire(data):
                    clock.return_value = until
                    return wire(data)

                with patch.object(oneshot, "wire", side_effect=late_wire), goal_link.commands(until), \
                        self.assertRaisesRegex(Blocked, goal_link.STALE):
                    oneshot.Bound.exchange(self.ports, dict(action=action, query=query), target)
                channel.sendall.assert_not_called()

    def test_receiver_checks_grant_originals_and_deadline_after_return(self):
        until = self.expires * 1000 - 1
        with self.assertRaises(Blocked):
            relay.association(self.ctx)
        for failure in ("ok", "grant", "original", "at", "after", "fork", "lost-parent"):
            with self.subTest(failure=failure), patch.object(goal, "now_ms", return_value=until - 1) as clock, \
                    patch.object(relay.sources, "peer_pid", return_value=os.getppid()):
                left, right = socket.socketpair()
                with left, right:
                    watch = relay.Observer(right.detach(), self.order)
                    self.addCleanup(watch.close)
                    oneshot.send(left, dict(request=h(self.opening), next_at=until))
                    watch.attach(self.ctx)
                    self.assertEqual(oneshot.receive(left), self.opening)
                    grant = h("other") if failure == "grant" else self.ctx.grant
                    oneshot.send(left, dict(request=h([self.read, grant]), association=self.value))
                    ctx = self.ctx
                    guards = []

                    def guard():
                        guards.append(1)
                        if len(guards) == 2 and failure in ("at", "after"):
                            clock.return_value = until + int(failure == "after")
                        if len(guards) == 2 and failure == "lost-parent":
                            relay.sources.peer_pid.return_value = os.getppid() + 1

                    with patch.object(relay, "nonce", return_value=self.read["challenge"]), \
                            patch.object(ctx, "guard", guard), patch.dict(ctx.inputs):
                        if failure == "original":
                            ctx.inputs["previous.json"] = h("other")
                        if failure == "fork":
                            pid = os.fork()
                            if not pid:
                                os._exit(int(watch.channel.fileno() >= 0))
                            self.assertEqual(os.waitpid(pid, 0)[1], 0)
                        if failure == "ok":
                            self.assertEqual(relay.association(ctx), self.value)
                        else:
                            with self.assertRaises(Blocked):
                                relay.association(ctx)
                        with self.assertRaises(Blocked):
                            relay.association(ctx)
                    watch.close()
