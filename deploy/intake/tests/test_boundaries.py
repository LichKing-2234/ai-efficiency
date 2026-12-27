"""No native service, real key, network, VM, signer, sandbox, worktree or port."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
from delivery.common import Blocked, ROOT, fingerprint as h, verify_intake
from delivery.flow import directory, wire
from delivery.private_order import folder
from intake import continuity, custody, entry, oneshot, peer, sources
from isolated.profile import Profile
from samples import CALLER, Simulated


class Boundaries(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.base = Path(root.name).resolve()
        self.home = folder(self.base / "h")
        self.trust = folder(self.base / "t")
        self.ports = Simulated(self.home, {}, h("site"))
        self.cert = self.ports.certificate
        self.key = self.cert["key"]

    def book(self):
        return custody.registry(self.home, self.ports, self.ports.origin, self.ports.permit, create=True)

    def probe(self, **changes):
        paths = dict(home=str(self.home), monitor=str(self.ports.vault))
        roles = dict(scope=self.cert["scope"], paths=paths, subjects=dict(monitor=self.cert["principal"]),
                     storage={k: directory(Path(v)) for k, v in paths.items()})
        identity = dict(role="monitor", subject=self.cert["principal"], pid=os.getpid(),
                        session=None, at=self.cert["at"], through=self.cert["through"],
                        scope=roles["scope"], launch=h("read"), dispatch=None)
        identity.update(changes)
        records = {"roles": roles, "custody": self.cert, "launch-" + str(os.getpid()): identity}
        def read(root, name, failure):
            self.assertEqual(root, self.trust)
            return records[name]
        with patch.object(sources, "protected"), patch.object(continuity, "fact", side_effect=read), \
                patch.object(sources, "fact", side_effect=read), \
                patch.object(sources.Sources, "exchange", side_effect=AssertionError("no IPC")), \
                patch.object(sources, "pin_file", side_effect=AssertionError("no issuer")), \
                patch.object(custody, "put", side_effect=AssertionError("no repair")), \
                patch.object(continuity.keeper, "retain", side_effect=AssertionError("no re-consumption")):
            return peer.run(peer.parse(["reconcile", "--trust", str(self.trust)]))

    def test_read_only_probe_checks_both_copies_and_unknown_effect_without_repair(self):
        self.assertEqual(self.probe()["state"], "unused")
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(self.ports.vault.iterdir()), [])
        with self.book() as book:
            first = book.log.head
            with self.assertRaises(BlockingIOError):
                self.probe()
            with self.assertRaisesRegex(Blocked, "unknown"):
                book.once("slot-judge", dict(seed="a"*40), Mock(side_effect=Blocked("unknown")))
            latest = book.log.head
        self.cert["prior"] = dict(state="registered", head=latest)
        result = self.probe()
        self.assertFalse(result["admitted"])
        self.assertEqual((result["first"], result["head"], result["pending"]), (first, latest, ["slot-judge"]))
        self.assertNotIn(str(self.home).encode(), wire(result))
        self.assertNotIn(CALLER.encode(), wire(result))
        with patch.dict(self.cert["prior"], head=h("newer")), self.assertRaisesRegex(Blocked, "lost-intake"):
            self.probe()
        location = self.ports.vault / self.key[7:]
        location.rename(self.ports.vault / "disconnected")
        with self.assertRaisesRegex(Blocked, "lost-intake"):
            self.probe()
        self.assertFalse(location.exists())

    def test_empty_directories_alone_or_wrong_holder_never_allow_first_consumption(self):
        for change in (dict(session=CALLER), dict(pid=1), dict(role="coordinator"), dict(scope=h("other")),
                       dict(dispatch="ctx_other"), dict(subject=h("unknown"))):
            with self.assertRaises(Blocked):
                self.probe(**change)
        for change in (dict(prior=dict(state="unknown")), dict(archive=h("other-vault")),
                       dict(prior=dict(state="registered", head=h("original"))),
                       dict(through=int(time.time())), dict(at=int(time.time()) + 120),
                       dict(coverage=self.cert["exclusive"]), dict(exclusive=False), dict(append_only=False)):
            with patch.dict(self.cert, change), self.assertRaises(Blocked):
                self.probe()
        with patch.object(continuity, "fact", side_effect=Blocked(continuity.UNKNOWN)), self.assertRaises(Blocked):
            continuity.reconcile(self.trust)
        with patch.dict(self.cert, holder=h("unbound")), self.assertRaises(Blocked), self.book():
            self.fail("unbound holder")
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(self.ports.vault.iterdir()), [])

    def test_lost_claim_legacy_location_and_collision_never_reuse_short_root(self):
        old = folder(self.home / ("order-" + self.key[7:]))
        with self.assertRaisesRegex(Blocked, "legacy-intake"), self.book():
            self.fail("adopted legacy location")
        self.assertEqual(list(self.home.iterdir()), [old])
        old.rename(self.base / "old")
        cabinet = folder(self.home / "custody")
        claim = cabinet / "root"
        raw = custody.reservation(self.home, h("different"))
        claim.write_bytes(raw)
        with self.assertRaisesRegex(Blocked, "lost-intake"), self.book():
            self.fail("reclaimed")
        self.assertEqual(claim.read_bytes(), raw)
        self.assertFalse((self.home / "r").exists())

    def test_socket_limits_match_p1_in_filesystem_bytes(self):
        def sized(size):
            prefix = "/例"
            return Path(prefix + "x" * (size - len(os.fsencode(prefix))))
        short = sized(47)
        self.assertEqual(len(os.fsencode(custody.order_root(short))), 49)
        Profile(short / "r", h("order"), {})
        for home in (sized(48), Path("/x y"), Path("/x{y")):
            with self.assertRaisesRegex(Blocked, "private-profile-path-too-long"):
                custody.order_root(home)
            with self.assertRaisesRegex(Blocked, "private-profile-path-too-long"):
                Profile(home / "r", h("order"), {})
        limit = 103 - len("/implementation-" + "x"*12 + ".sock")
        oneshot.check_paths(dict(home=short, exchange=sized(limit)))
        with self.assertRaisesRegex(Blocked, "intake-socket-path-too-long"):
            oneshot.check_paths(dict(home=short, exchange=sized(limit+1)))
        ports = object.__new__(sources.Sources)
        ports.scope, ports.root = h("test"), sized(90)
        with self.assertRaisesRegex(Blocked, "intake-socket-path-too-long"):
            ports.endpoint(dict(role="monitor", scope=ports.scope, pid=1, launch=h("example")))

    def test_only_a_fixed_outer_inventory_is_permitted_and_never_exported(self):
        target = folder(self.base / "deploy")
        root = folder(target / "delivery")
        shutil.copyfile(ROOT / "intake-v1.json", root / "intake-v1.json")
        verify_intake(root, application=True)
        for launcher in ("ae-intake", "ae-intake-peer"):
            shutil.copy2(ROOT.parent / launcher, target / launcher)
        with self.assertRaisesRegex(Blocked, "intake-in-application"):
            verify_intake(root, application=True)
        shutil.copytree(ROOT.parent / "intake", target / "intake")
        self.assertEqual(verify_intake(root), verify_intake())
        entrypoint = target / "ae-intake"
        entrypoint.chmod(0o600)
        with self.assertRaises(Blocked):
            verify_intake(root)
        entrypoint.chmod(0o700)
        extra = target / "intake/extra.py"
        extra.write_bytes(b"")
        with self.assertRaises(Blocked):
            verify_intake(root)
        extra.unlink()
        sample = target / "intake/tests/samples.py"
        sample.write_bytes(b"# changed")
        with self.assertRaises(Blocked):
            verify_intake(root)

    def test_foreground_cannot_choose_mode_for_other_context_or_supply_identity(self):
        args = ["foreground", "--trust", str(self.trust), "--mode", "status"]
        for extra in (["--from", CALLER], ["--home", str(self.home)], ["--mode", "accept"], ["--command", "foo"]):
            with self.assertRaises(Blocked):
                entry.parse(args + extra)
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER, clear=True), \
                patch.object(oneshot, "fact", return_value={"coordinator": CALLER.replace("300", "400")}), \
                patch.object(oneshot, "connect", side_effect=AssertionError("wrong role")), \
                patch.object(oneshot, "sponsor", return_value={"admitted": False}) as start:
            self.assertFalse(entry.run(entry.parse(args))["admitted"])
            self.assertEqual(start.call_args.args[0].mode, "status")
        selection = dict(action="accept", authority=h("auth"), binding={}, challenge=h("current"))
        comm = Mock(action="status", authority=selection["authority"], binding={})
        with patch.object(oneshot, "receive", return_value=selection), patch.object(oneshot, "send"), \
                patch.object(oneshot, "peer_pid", return_value=1), \
                patch.object(oneshot, "spawn", side_effect=AssertionError("must reject before launch")), \
                self.assertRaisesRegex(Blocked, "unverified-intake-peer"):
            oneshot.supervise(comm, object(), {})


if __name__ == "__main__":
    unittest.main()
