"""One synthetic command through the fourth public controller's real CLI, locks and bootstrap.

Transport/OS identity, native devices, observations and key verification are in-process doubles.
P1 compiles synthetic inputs. No socket, real approval, run, online request, v1 start or driver step.
"""
import io
import os
import runpy
import subprocess
import sys
import time
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_origin
import test_path
from delivery import controller, public_order as public
from delivery.common import Blocked, fingerprint as h, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.journal import locked
from intake import continuity, entry, issuer, keeper, monitor, observer, origin, peer, seed, sources
from samples import BOUND, CALLER, coverage, host, independent

INVALID_PUBLIC = b"ae-rehearsal test-only-no-valid-key\n"


class LocalPort(sources.Sources):
    """Only the process credentials, transport and cryptographic device are replaced here."""
    def __init__(self, harness, role):
        self.harness, self.role, self.red_source = harness, role, None
        self.root = harness.case.trust
        self.signers = self.root / sources.POLICY
        self.storage = {"home": directory(harness.case.home)}
        self.scope = h("one-host-subject")
        self.subjects = {r: h(["custodian" if r == "monitor" else r, "principal"])
                         for r in sources.ISSUERS | {"coordinator"}}
        self.keys = {role: self.subjects[role] for role in sources.ISSUERS}
        self.keys[sources.POLICY] = sha256(INVALID_PUBLIC)
        self.proofs = []
        self.client = dict(role=role, subject=self.subjects[role], pid=os.getpid(),
                           launch=h([role, "launch"]), scope=self.scope, dispatch=None,
                           session=test_origin.SESSION if role == "origin" else CALLER,
                           at=harness.now-1, through=harness.until)

    def identity(self, pid, role=None):
        assert pid == os.getpid()
        return self.harness.clients[role].client if role else self.client

    def exchange(self, request, destination):
        self.harness.calls.append((self.role, destination, request["action"]))
        endpoint = self.harness.peers[destination]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=endpoint.identity["session"]):
            return endpoint.respond(wire(request), self.client), endpoint.identity

    def verify(self, role, kind, raw, signature):
        require(role == sources.POLICY and kind == "grant" and signature == b"test-only-no-signature",
                "unverified-intake-original")


class Harness:
    def __init__(self, case):
        self.case, self.calls = case, []
        self.native = test_origin.Direct()
        self.proof = self.native.resolve()
        self.now, self.until = int(time.time()), case.port.permit["through"]
        self.clients = {r: LocalPort(self, r) for r in sources.ISSUERS | {"coordinator"}}
        for port in self.clients.values():
            port.storage["monitor"] = directory(case.port.vault)
        self.scope = self.clients["coordinator"].scope
        self.key = self.proof["key"]
        self.order = case.home / "r"
        self.archives = {sources.POLICY: case.port.authority, "monitor": case.port.vault,
                         "inspector": case.port.inspector}
        self.peers = {r: peer.Peer(r, self.clients[r], case.original, home=case.home,
                                   archive=self.archives.get(r)) for r in sources.ISSUERS}
        self.approved = {k: v for k, v in case.port.permit.items() if k not in ("origin", "pin", "location", "boundary")}
        self.approved.update(version=h(case.pin), scope=self.scope, owner_decision=issuer.mandate(self.proof),
                             signer=self.clients[sources.POLICY].keys[sources.POLICY])
        self.data = self.observed()
        self.signed, self.exits, self.argv = [], [], []
        self.overrides = {}

    def observed(self):
        # The two pre-existing managed patterns are already restricted to this single subject.
        subject = dict(branch="ae-rehearsal/*/candidate", integration="ae-rehearsal/*/integration",
                       repository_id=public.REPOSITORY_ID, order=h("not-known-before-accept"),
                       owner_id=2, github_actor=3, budget=dict(workflow_id=15))
        raw = independent(subject, h("reader"), self.until, checked=self.now)
        rows = {k: v["facts"] for k, v in raw["records"].items()}
        leases = list(rows["idle"]["branches"].values())
        for lease in leases:
            for check in lease["checks"].values():
                del check["scope"]
        recipients = rows["applications"]
        for name in ("workflows", "hooks"):
            del recipients[name], recipients["inventory_evidence"][name]
        rates = rows["billing"]
        del rates["repository_id"]
        captures = {"ref-leases": dict(actor=3, leases=leases), "recipients": recipients, "tariffs": rates}
        return {k: dict(repository_id=public.REPOSITORY_ID, scope=self.scope,
                        at=self.now, through=self.until, data=data) for k, data in captures.items()}

    def access(self):
        probes = host({}, self.until)
        observed = [dict(control=k, result="enforced", event=v) for k, v in probes["observed"].items()]
        checks = []
        for name, profile in probes["profiles"].items():
            for cap, row in profile["checks"].items():
                checks.append(dict(role=name, capability=cap, principal=profile["principal"],
                                   domain=profile["domain"], kernel_event=row["kernel_event"], outcome=row["outcome"]))
        return dict(scope=self.scope, launch=self.clients["coordinator"].client["launch"],
                    mechanism=probes["mechanism"], at=self.now, through=self.until, observed=observed, checks=checks)

    def controller_barrier(self):
        tips = {}
        for k in ("native/driver", "native/authority", "native/executor", "state/flow", "state/stops"):
            with locked(self.order / k) as log:
                tips[k] = dict(head=log.head, first=h(log.events[0]))
        rows = keeper.registry(self.archives["monitor"], self.key, contents=True)["rows"]
        opening = {k: sha256(raw_file(self.order / k)) for k in ("initializing.json", "ready.json", "opened")}
        return dict(scope=self.scope, launch=h(rows["launch"]), journals=tips, bootstrap=opening,
                    state="stopped", event=h("synthetic-controller-barrier"))

    def fact(self, root, name, reason):
        assert root == self.case.original
        if name in self.overrides:
            return deepcopy(self.overrides[name])
        if name in self.data:
            return deepcopy(self.data[name])
        if name == "policy":
            return deepcopy(self.approved)
        if name == "custody":
            return coverage(self.scope, self.clients["monitor"].subjects["monitor"], self.proof,
                            self.approved, self.case.home, self.archives["monitor"])
        if name == "route":
            return dict(scope=self.scope, route=self.native.route)
        if name == "access":
            return self.access()
        if name == "native":
            workers = self.case.port.placements
            native = {k: dict(id=v["worktree"], instanceId=v["instance"], hostId="local",
                              isMainWorktree=False, isArchived=False) for k, v in workers.items()}
            return dict(scope=self.scope, coordinator=CALLER, at=self.now, binding=BOUND, workers=native, operations=[])
        if name == "controller":
            return self.controller_barrier()
        raise AssertionError("unexpected host input " + name)

    def sign(self, key):
        assert key == self.key and not self.signed
        grant = frame(raw_file(self.archives[sources.POLICY] / key[7:] / "grant.json"))
        assert grant["method"] == "policy" and grant["order"] == sha256(raw_file(self.order / "flow.json"))
        self.signed.append(key)
        return b"test-only-no-signature"


def invoke(argv):
    out = io.BytesIO()
    with patch.object(sys, "stdout", SimpleNamespace(buffer=out)), patch.object(sys, "argv", argv), \
            patch.object(sys, "path", sys.path.copy()), patch.object(sys, "pycache_prefix", None), \
            patch.object(sys, "dont_write_bytecode", True):
        try:
            runpy.run_path(argv[0], run_name="__main__")
        except SystemExit as done:
            return done.code, out.getvalue()
    raise AssertionError("missing CLI exit")


@unittest.skipUnless(seed.contract(), "requires the actual fourth public controller")
class CommandTests(unittest.TestCase):
    def test_single_capture_clock_across_second_boundary(self):
        sample = SimpleNamespace(scope=h("clock"), now=1700000100, until=1700000500)
        with patch("samples.time.time", return_value=sample.now + 1):
            captured = Harness.observed(sample)["ref-leases"]
        self.assertEqual([row["since"] for row in captured["data"]["leases"]], [sample.now, sample.now])
        self.assertEqual(captured["at"], sample.now)

    def setUp(self):
        case = self.case = test_path.PathTests()
        self.addCleanup(case.doCleanups)
        case.setUp(stub_driver=False)
        case.activate(patch.dict(os.environ, {"PATH": os.environ["PATH"], "HOME": str(case.home),
                                              "ORCA_AGENT_SESSION_ID": CALLER}, clear=True))
        hst = self.hst = Harness(case)
        case.custodian.hold(hst.clients["monitor"], hst.proof)
        for module in (issuer, observer, monitor, peer, continuity):
            case.activate(patch.object(module, "fact", side_effect=hst.fact))
        case.activate(patch.object(origin, "invoke", side_effect=hst.native.invoke))
        case.activate(patch.object(issuer, "pin_file", return_value=(INVALID_PUBLIC, b"non-admissible")))
        case.activate(patch.object(issuer, "signing_socket", return_value=case.original / "no-device"))
        case.activate(patch.object(entry, "Sources", return_value=hst.clients["coordinator"]))
        case.activate(patch.object(sources.socket, "socket", side_effect=AssertionError("no socket in tests")))
        self.process = subprocess.run
        case.activate(patch.object(subprocess, "run", side_effect=self.run_child))
        case.activate(patch.object(controller, "drive", side_effect=self.stop))

    def run_child(self, argv, **kwargs):
        if argv[0] == "git":
            return self.process(argv, **kwargs)
        if argv[0] == "/usr/bin/ssh-keygen":
            self.assertEqual(argv[1:5], ["-Y", "sign", "-U", "-f"])
            self.assertEqual(argv[6:], ["-n", "ae-public-rehearsal-v1"])
            self.assertEqual(raw_file(Path(argv[5])), INVALID_PUBLIC.split(b" ", 1)[1])
            self.assertEqual(kwargs["env"]["SSH_AUTH_SOCK"], str(self.case.original / "no-device"))
            slot = self.hst.archives[sources.POLICY] / self.hst.key[7:]
            self.assertEqual(kwargs["input"], raw_file(slot / "grant.json"))
            return SimpleNamespace(returncode=0, stdout=self.hst.sign(self.hst.key))
        self.assertEqual(argv[:6], [sys.executable, "-IBS", str(entry.CLI),
                                    "flow", "--controller", "--public-rehearsal"])
        self.assertEqual(kwargs["cwd"], self.case.test_repo.root)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["close_fds"])
        self.hst.argv.append(argv[2:])
        code, raw = invoke(argv[2:])
        self.hst.exits.append(frame(raw))
        return SimpleNamespace(returncode=code, stdout=raw)

    def stop(self, ctx, args, log):
        self.assertFalse(args.status or args.resume or (ctx.root / "state/v1").exists())
        self.assertTrue((ctx.root / "ready.json").is_file())
        expected = ["open"]
        if ctx.site_required:
            expected += ["site-intent", "site-observed", "site-received"]
        self.assertEqual([e["action"] for e in log.events], expected)
        self.assertEqual(ctx.root, self.hst.order)
        self.assertEqual(ctx.anchor, sha256(raw_file(ctx.root / "flow.json")))
        raise Blocked("synthetic-stop-before-first-step")

    def run_intake(self, verb):
        args = [str(seed.ENTRY), verb, "--home", str(self.case.home), "--trust", str(self.case.trust)]
        code, raw = invoke(args)
        result = frame(raw)
        self.assertNotIn(str(self.case.home).encode(), raw)
        self.assertNotIn(test_origin.SESSION.encode(), raw)
        self.assertFalse(result["deployment_authorized"])
        self.assertEqual(result["ok"], code == 0)
        return result

    def test_accept_reaches_real_cli_bootstrap_and_never_advances(self):
        hst = self.hst
        self.assertEqual(self.run_intake("accept").get("reason"), "controller-stopped")
        self.assertEqual(len(hst.argv), 1)
        self.assertEqual(hst.signed, [hst.key])
        self.assertEqual(hst.exits[0]["reason"], "synthetic-stop-before-first-step")
        self.assertTrue((hst.order / "ready.json").is_file())
        self.assertFalse((hst.order / "state/v1").exists())
        self.assertFalse(any((hst.order / "native/jobs").iterdir()))
        rows = keeper.registry(hst.archives["monitor"], hst.key, contents=True)["rows"]
        self.assertIn("launch", rows)
        self.assertIn("stopped", rows)
        self.assertTrue(any(k.startswith("checkpoint-") for k in rows))
        self.assertEqual(self.run_intake("accept")["reason"], "controller-stopped")
        self.assertEqual(len(hst.argv), 1)
        self.assertEqual([a for _, _, a in hst.calls].count("issue"), 1)

    def test_no_approval_from_an_answer_pointer_a_changed_pin_or_a_worker(self):
        hst = self.hst
        bad = hst.clients["coordinator"].client
        bad["dispatch"] = "ctx_example"
        self.assertEqual(self.run_intake("accept")["reason"], "unverified-intake-peer")
        bad["dispatch"] = None
        hst.approved["version"] = h("different-version")
        self.assertEqual(self.run_intake("accept")["reason"], "unapproved-intake-or-version")
        hst.approved["version"] = h(self.case.pin)
        hst.native.rows[-1]["data"]["text"] = "changed"
        self.assertFalse(self.run_intake("accept")["ok"])
        self.assertFalse(hst.argv or hst.signed or list(self.case.home.iterdir()))

    def test_non_replayable_exit_cannot_authorize_a_second_action(self):
        # P1's independent comparison is deliberately not an intake input.
        # This is the P0 exit when a required observation is missing, even
        # when a different relation is independently known to have failed.
        with patch.object(controller, "drive", side_effect=Blocked("non-replayable")) as drive:
            for verb in ("accept", "status", "resume", "accept"):
                self.assertEqual(self.run_intake(verb)["reason"], "controller-stopped")
            drive.assert_called_once()
        hst = self.hst
        self.assertEqual(hst.exits[0]["reason"], "non-replayable")
        self.assertEqual(len(hst.argv), 1)
        self.assertEqual(hst.signed, [hst.key])
        self.assertEqual([a for _, _, a in hst.calls].count("issue"), 1)
        rows = keeper.registry(hst.archives["monitor"], hst.key, contents=True)["rows"]
        self.assertEqual(rows["stopped"], dict(mode="start", reason="controller-stopped"))
        self.assertFalse(any(name.startswith("resume-") for name in rows))

    def test_revocation_during_preparation_prevents_grant(self):
        hst = self.hst
        self.assertEqual(self.run_intake("prepare").get("result"), "prepared")
        hst.native.rows.append(dict(id="e53", at=1700000000053, kind="revoked",
                                    actor={"kind": "owner"}, data={}))
        self.assertEqual(self.run_intake("accept")["reason"], "revoked-or-changed-delegation")
        self.assertFalse(hst.argv or hst.signed or (hst.order / "grant.json").exists())

    def test_last_owner_recheck_refuses_a_reserved_but_unsigned_order(self):
        hst = self.hst
        def change_before_use(*_):
            hst.native.rows.append(dict(id="e53", at=1700000000053, kind="commented",
                                        actor={"kind": "owner"}, data={"text": "withdraw"}))
            return self.case.original / "no-device"
        with patch.object(issuer, "signing_socket", side_effect=change_before_use):
            self.assertEqual(self.run_intake("accept")["reason"], "revoked-or-changed-delegation")
        slot = hst.archives[sources.POLICY] / hst.key[7:]
        self.assertTrue((slot / "intent").exists() and (slot / "grant.json").exists())
        self.assertFalse((slot / "grant.sig").exists() or hst.argv or hst.signed)
        self.assertFalse(self.run_intake("resume")["ok"])
        self.assertFalse(hst.argv or hst.signed)

    def test_lost_policy_output_uses_original_after_peer_restart(self):
        hst = self.hst
        client = hst.clients["coordinator"]
        exchange = client.exchange
        def lose(request, target):
            reply = exchange(request, target)
            if request["action"] == "issue":
                raise Blocked("simulated-loss")
            return reply
        with patch.object(client, "exchange", side_effect=lose):
            self.assertEqual(self.run_intake("accept")["reason"], "simulated-loss")
        self.assertFalse(hst.argv)
        self.assertEqual(hst.signed, [hst.key])
        for role in ("monitor", sources.POLICY):
            hst.peers[role] = peer.Peer(role, hst.clients[role], self.case.original, home=self.case.home,
                                        archive=hst.archives[role])
        self.assertEqual(self.run_intake("resume")["reason"], "controller-stopped")
        self.assertEqual([a for _, _, a in hst.calls].count("original-grant"), 1)
        self.assertEqual([a for _, _, a in hst.calls].count("issue"), 1)
        self.assertEqual(hst.signed, [hst.key])
        self.assertEqual(len(hst.argv), 1)


if __name__ == "__main__":
    unittest.main()
