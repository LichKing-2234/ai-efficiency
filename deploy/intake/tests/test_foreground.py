"""Synthetic foreground bindings. The only real IPC is anonymous, with a credential-free child."""
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
from delivery.common import Blocked, fingerprint as h
from intake import commission, native, oneshot, origin, peer
from samples import CALLER
from test_handoff import Mail, SESSION


def window(role):
    comm = object.__new__(commission.Commission)
    comm.root = Path("synthetic-origin-view")
    comm.role, comm.action = role, "accept"
    comm.scope, comm.authority, comm.evidence = h("example"), h("policy"), h("enforcement")
    comm.subjects = {name: h(name) for name in oneshot.ROLES}
    comm.policy = dict(coordinator=CALLER, issued_at=int(time.time())-1, through=int(time.time())+60)
    comm.binding = dict(id="run_dedicated", consumer_generation=7)
    comm.proof = dict(key=h("original"))
    # No process lookup outside the test, policy evaluation, enrollment or launch.
    comm.authenticate = Mock()
    comm.recheck = Mock()
    comm.enroll = Mock()
    return comm


class BindingTests(unittest.TestCase):
    def test_origin_retains_its_session_locally_and_rejects_shared_or_substituted_identity(self):
        comm = window("origin")
        members = {name: oneshot.member(comm, name, os.getpid()+index+1)
                   for index, name in enumerate(sorted(oneshot.ROLES))}
        members["coordinator"]["session"] = CALLER
        row = members["origin"] = oneshot.member(comm, "origin", os.getpid(), session=h(SESSION))
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION, clear=True):
            comm.attach(members)
            ports = object.__new__(oneshot.Bound)
            ports.commission = comm
            self.assertEqual(ports.identity(os.getpid(), "origin")["session"], SESSION)
            self.assertEqual(row["session"], h(SESSION))
            for change in (dict(session=SESSION), dict(session=h(CALLER)), dict(session=h("other")),
                           dict(dispatch="ctx_example"), dict(pid=members["coordinator"]["pid"]),
                           dict(launch=members["monitor"]["launch"]), dict(through=1)):
                with patch.dict(row, change), self.assertRaises(Blocked):
                    comm.attach(members)

    def test_prebound_chat_checks_own_run_and_generation_even_with_null_handle(self):
        comm = window("coordinator")
        mail = Mail()
        mail.route["session"] = CALLER
        mail.chat["orcaSessionId"] = CALLER.split(":")[1]
        mail.request["run"] = comm.binding["id"]
        mail.run.update(comm.binding)
        comm.policy.update(binaries=dict(orca=mail.route["orca"]), binding=comm.binding)
        ctx = SimpleNamespace(ports=SimpleNamespace(commission=comm))
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER, clear=True), \
                patch.object(origin, "invoke", mail.invoke), patch.object(oneshot, "invoke", mail.invoke), \
                patch.object(native.policy, "guard"), patch.object(native, "program"), \
                patch.object(native.orca, "call", side_effect=AssertionError("no fallback or Run creation")):
            self.assertEqual(native.bind(ctx, comm.policy, None), comm.binding)
            self.assertEqual([call[1] for call in mail.calls], ["show", "run-current", "run-show"])
            mail.calls.clear()
            with patch.object(oneshot, "Commission", return_value=comm), \
                    patch.object(oneshot, "rendezvous", side_effect=AssertionError("not read-only")):
                result = peer.run(peer.parse(["probe-coordinator", "--trust", "synthetic"]))
            self.assertEqual(result, dict(result="verified-coordinator-binding", admitted=False))
            self.assertEqual([call[1] for call in mail.calls], ["show", "run-current", "run-show"])
            comm.enroll.assert_not_called()
            with self.assertRaises(Blocked):
                peer.parse(["probe-coordinator", "--trust", "synthetic", "--from", SESSION])
            for change in (dict(consumer_generation=8), dict(id="run_sibling"), dict(coordinator_handle=SESSION)):
                mail.calls.clear()
                with patch.dict(mail.run, change), self.assertRaisesRegex(Blocked, "wrong-orca-run"):
                    native.bind(ctx, comm.policy, None)
                self.assertEqual([call[1] for call in mail.calls], ["show", "run-current"])
            mail.calls.clear()
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION), self.assertRaises(Blocked):
                oneshot.coordinator(comm)
            self.assertEqual(mail.calls, [])

    def test_coordinator_never_acknowledges_a_different_action_run_or_peer(self):
        comm = window("coordinator")
        comm.attach = Mock()
        hello = dict(members=dict(origin=dict(pid=17)), action=comm.action, proof=comm.proof, challenge=h("fresh"))
        for change, run, pid in ((dict(action="resume"), "run", 17), (dict(challenge=h("old")), "run", 17),
                                 ({}, "stale", 17), ({}, "run", 18), ({}, "run", 17)):
            sent = []
            with patch.object(oneshot, "peer_pid", side_effect=[17, pid]), \
                    patch.object(oneshot, "nonce", return_value=h("fresh")), \
                    patch.object(oneshot, "coordinator", return_value=run), \
                    patch.object(oneshot, "receive", side_effect=[dict(authority=comm.authority),
                                                                dict(hello, **change)]), \
                    patch.object(oneshot, "send", side_effect=lambda sock, row: sent.append(row)):
                if not change and (run, pid) == ("run", 17):
                    oneshot.join(comm, None, "run")
                    self.assertEqual(sent[0]["challenge"], h("fresh"))
                    self.assertEqual(sent[-1], oneshot.confirm(comm, hello))
                else:
                    with self.assertRaises(Blocked):
                        oneshot.join(comm, None, "run")
                    self.assertEqual(len(sent), 1)
                    self.assertNotIn("ready", sent[0])

    def test_replayed_ack_or_revocation_stops_before_opening_any_registration_channel(self):
        comm = window("origin")
        route = dict(session=SESSION)
        selection = dict(action="accept", authority=comm.authority, binding=comm.binding, challenge=h("new"))
        for stale in (True, False):
            sent = []
            def receive(_sock):
                if len(sent) == 1:
                    return selection
                return oneshot.confirm(comm, dict(sent[-1], action="status") if stale else sent[-1])

            def launch(_comm, role):
                return nullcontext((os.getpid()+oneshot.CHILDREN.index(role)+2, object()))

            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION, clear=True), \
                    patch.object(oneshot, "peer_pid", return_value=os.getpid()+1), \
                    patch.object(oneshot, "spawn", launch), patch.object(oneshot, "receive", receive), \
                    patch.object(oneshot, "send", side_effect=lambda sock, row: sent.append(row)), \
                    patch.object(origin, "resolve", side_effect=[comm.proof, dict(key=h("withdrawn"))]), \
                    patch.object(socket, "socketpair", side_effect=AssertionError("enrollment opened")), \
                    self.assertRaisesRegex(Blocked, oneshot.INVALID if stale else "revoked"):
                oneshot.supervise(comm, object(), route)
            self.assertEqual(len(sent), 2)

    def test_initial_wait_is_bounded_by_authority_and_rechecks_revocation(self):
        comm = window("coordinator")
        comm.paths = dict(exchange=Mock())
        comm.paths["exchange"].glob.return_value = []
        with ExitStack() as stack, patch.object(oneshot.time, "sleep") as sleep:
            comm.recheck.side_effect = [None, Blocked("revoked")]
            with self.assertRaisesRegex(Blocked, "revoked"):
                oneshot.rendezvous(comm, stack)
            sleep.assert_called_once()
            comm.recheck.side_effect = None
            comm.policy["through"] = 1
            with self.assertRaisesRegex(Blocked, oneshot.CLOSED):
                oneshot.rendezvous(comm, stack)
            sleep.assert_called_once()


CHILD = r"""
import os, socket, sys
from contextlib import ExitStack
sys.path.insert(0, sys.argv[1])
from intake import commission, oneshot, peer
with ExitStack() as stack:
    link = stack.enter_context(socket.socket(fileno=int(sys.argv[2])))
    link.settimeout(4)
    assert oneshot.peer_pid(link) == os.getppid()
    assert oneshot.receive(link) == {"stage": "before"}
    channels = oneshot.channels_for(link, "coordinator", stack)
    assert oneshot.receive(link) == {"stage": "after"}
    for role, channel in channels.items():
        assert not channel.get_inheritable()
        oneshot.send(channel, {"role": role})
    if sys.platform == "darwin":
        probe = peer.run(peer.parse(["inspect-runtime"]))
        image, anchor = commission.executable()
        assert commission.program_of(os.getppid()) == image
        assert probe["python"] == anchor and probe["admitted"] is False
    oneshot.send(link, {"complete": True})
"""


@unittest.skipUnless(hasattr(socket, "send_fds") and (sys.platform == "darwin" or sys.platform.startswith("linux")),
                     "requires Unix descriptor passing and local peer credentials")
class Channels(unittest.TestCase):
    def test_private_child_framing_and_one_noninheritable_descriptor_per_peer(self):
        with tempfile.TemporaryDirectory() as base, ExitStack() as stack:
            parent, child = (stack.enter_context(s) for s in socket.socketpair())
            parent.settimeout(5)
            local, remote = {}, {}
            for name in sorted(oneshot.ROLES - {"coordinator"}, reverse=True):
                local[name], remote[name] = (stack.enter_context(s) for s in socket.socketpair())
                local[name].settimeout(5)
            # Small enough to buffer before spawn. No ambient environment, filesystem socket or listener.
            oneshot.send(parent, dict(stage="before"))
            oneshot.transmit(parent, remote)
            for sock in remote.values():
                sock.close()
            oneshot.send(parent, dict(stage="after"))
            environment = dict(HOME=base, TMPDIR=base, LC_ALL="C", GIT_NO_LAZY_FETCH="1",
                               GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
            run = subprocess.run([sys.executable, "-IBS", "-c", CHILD, str(Path(__file__).resolve().parents[2]),
                                  str(child.fileno())], env=environment, pass_fds=(child.fileno(),), cwd=base,
                                 stdin=subprocess.DEVNULL, capture_output=True, timeout=8, close_fds=True)
            self.assertEqual(run.returncode, 0, run.stderr.decode(errors="replace"))
            self.assertEqual(run.stdout, b"")
            self.assertEqual(oneshot.receive(parent), dict(complete=True))
            for name, sock in local.items():
                self.assertEqual(oneshot.receive(sock), dict(role=name))

    def test_missing_extra_or_unusable_channels_and_partial_frames_fail_closed(self):
        count = len(oneshot.ROLES)-1
        for n, kind in ((count-1, socket.SOCK_STREAM), (count+1, socket.SOCK_STREAM), (count, socket.SOCK_DGRAM)):
            with self.subTest(n=n, kind=kind), ExitStack() as stack:
                sender, receiver = (stack.enter_context(s) for s in socket.socketpair())
                ends = [stack.enter_context(s) for _ in range(n) for s in socket.socketpair(type=kind)]
                socket.send_fds(sender, [b"F"], [end.fileno() for end in ends[::2]])
                with self.assertRaises(Blocked):
                    oneshot.channels_for(receiver, "origin", stack)
        for size in (0, 4, oneshot.LIMIT + 1):
            with ExitStack() as stack:
                sender, receiver = (stack.enter_context(s) for s in socket.socketpair())
                sender.sendall(struct.pack("!I", size) + b"{")
                sender.close()
                with self.assertRaises(Blocked):
                    oneshot.receive(receiver)
