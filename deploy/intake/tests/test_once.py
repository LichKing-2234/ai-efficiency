"""No real key, signature, sandbox, IPC, process inspection, credential path or native caller."""
import os
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_handoff
from delivery.common import Blocked, fingerprint as h, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.operations import seal_record
from delivery.private_order import folder, put
from intake import commission, continuity, custody, entry, investigation, issuer, monitor, observer
from intake import oneshot, peer, policy, sources, transient
from samples import BOUND, CALLER, Simulated, coverage

POLICY = sources.POLICY
FAKE = b"ae-rehearsal not-a-public-key\n"
STUB = b"invalid-offline-proof"


def access(authority, subjects, through):
    profiles = {}
    for role, rights in commission.LIMITS.items():
        identity = subjects.get("monitor" if role == "custodian" else role, h([role, "actor"]))
        profiles[role] = dict(principal=identity, domain=h([role, "domain"]), default="deny",
                              effective=sorted(rights), original=h([role, "test"]))
    return dict(authority=authority, at=int(time.time()) - 1, through=through, profiles=profiles,
                controls={k: h(["synthetic", k]) for k in commission.CONTROLS.split()})


class DummyDevice:
    """Only invalid text in the private synthetic directory. Real OpenSSH must reject it."""
    def __init__(self, base, activate):
        self.calls = []
        self.location = folder(base / "dummy")
        activate(patch.object(transient, "inbox", return_value=self.location))
        activate(patch.object(transient, "keygen", side_effect=self.tool))
        activate(patch.object(transient, "public_bytes", side_effect=self.fake))
        activate(patch.object(transient.PublicRoot, "verify", side_effect=self.verify))

    @staticmethod
    def fake(raw, role):
        require(role == POLICY and raw == FAKE, "wrong-intake-trust")
        return raw, b"invalid"

    @staticmethod
    def verify(role, kind, raw, signature):
        require(kind == "possession" and role == POLICY and signature == STUB
                and frame(raw)["signer"] == sha256(FAKE), "unverified-intake-original")

    def tool(self, path, namespace=None, *, data=None):
        assert path.parent == self.location
        self.calls.append((namespace, data))
        if namespace is None:
            put(path / "identity", b"this is not a key", exclusive=True)
            put(path / "identity.pub", b"not-a-public-key ae-rehearsal\n", exclusive=True)
            return b""
        assert namespace in (transient.POSSESSION, transient.GRANT)
        return STUB if namespace == transient.POSSESSION else b"test-only-no-signature"


class EnrollmentTests(unittest.TestCase):
    def activate(self, stub):
        result = stub.start()
        self.addCleanup(stub.stop)
        return result

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = folder(self.base / "trust")
        self.mail = test_handoff.Mail()
        self.proof = self.mail.resolve()
        self.pin = dict(source=dict(commit="1"*40), workflow=h("test"))
        self.native = Simulated(folder(self.base / "home"), self.pin, h("recipe"))
        self.paths = dict(home=self.native.home, monitor=self.native.vault, inspector=self.native.inspector,
                          exchange=folder(self.base / "public"), **{POLICY: self.native.authority})
        self.subjects = {k: h([k, "principal"]) for k in commission.ROLES}
        self.roles = dict(scope=h(self.mail.route), subjects=self.subjects, python=h("interpreter"),
                          paths={k: str(v) for k, v in self.paths.items()},
                          storage={k: directory(v) for k, v in self.paths.items()})
        rule = {k: v for k, v in self.native.permit.items() if k not in ("pin", "location", "origin", "boundary")}
        self.rule = dict(rule, scope=self.roles["scope"], version=h(self.pin), owner_decision=issuer.mandate(self.proof))
        self.rule["binaries"]["orca"] = self.mail.route["orca"]
        authority = h(["ae-one-order-v1", self.roles, self.rule, policy.BOUNDARY])
        self.facts = dict(roles=self.roles, policy=self.rule,
                          access=access(authority, self.subjects, self.rule["through"]))
        self.facts["custody"] = coverage(self.roles["scope"], self.subjects["monitor"], self.proof, self.rule,
                                          self.paths["home"], self.paths["monitor"])
        self.activate(patch.object(continuity, "fact", side_effect=lambda r, k, _: deepcopy(self.facts[k])))
        self.activate(patch.object(commission, "fact", side_effect=lambda r, k, _: deepcopy(self.facts[k])))
        self.activate(patch.object(commission.seed, "contract", return_value=True))
        self.activate(patch.object(commission.seed, "inspect_source", return_value=self.pin))
        self.activate(patch.object(commission, "program", return_value=None))
        self.activate(patch.object(commission, "executable", return_value=(Path("/no/binary"), h("interpreter"))))
        self.activate(patch.object(commission, "program_of", return_value=Path("/no/binary")))
        self.activate(patch.dict(os.environ, {}, clear=True))
        self.activate(patch.object(transient.subprocess, "run", side_effect=AssertionError("no external program")))
        self.device = DummyDevice(self.base, self.activate)
        self.site = self.activate(patch.object(transient.product, "recipe", return_value=Mock(digest=h("recipe"))))
        self.activate(patch.object(transient.site_custody, "enroll", return_value=h("offline-only")))
        self.activate(patch.object(transient.site_link, "challenge"))
        self.mon = self.load("monitor")
        self.signer = self.load(POLICY)
        self.mon.members[POLICY] = self.signer.members[POLICY]

    def load(self, role):
        comm = commission.Commission(self.root, role)
        comm.enroll(self.proof)
        members = {r: oneshot.member(comm, r, os.getpid() if role == r else os.getpid() + i + 1,
                                     session=CALLER if r == "coordinator" else None)
                   for i, r in enumerate(commission.ROLES)}
        members["origin"]["session"] = h(self.mail.route["session"])
        comm.attach(members)
        return comm

    def invoke(self, request, *, original):
        return transient.enrollment(self.signer, request, original=original)

    def test_version_refusal_precedes_any_one_shot_enrollment(self):
        with patch.object(commission.seed, "inspect_source",
                          side_effect=Blocked("control-outside-public-overlay")) as inspect, \
                patch.object(commission.Commission, "enroll", side_effect=AssertionError("enrollment")):
            for role in sorted(commission.ROLES):
                with self.subTest(role=role), self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                    self.load(role)
                inspect.assert_called_once_with(red_source=None)
                inspect.reset_mock()
        self.assertFalse(self.device.calls)

    def test_new_key_only_from_preapproved_holder_and_no_replay(self):
        ticket = transient.provision(self.mon, "accept", self.invoke)
        comm = self.mon
        self.assertEqual([k for k, _ in self.device.calls], [None, transient.POSSESSION])
        body = frame(self.device.calls[1][1])
        self.assertEqual(body["authority"], comm.authority)
        self.assertEqual(body["binding"], BOUND)
        self.assertEqual(body["holder"], h(comm.members[POLICY]))
        self.assertEqual(body["order"], h(ticket["request"]["registration"]))
        self.assertEqual(body["key"], self.proof["key"])
        self.assertEqual(raw_file(self.paths["exchange"] / POLICY), FAKE)
        with self.assertRaisesRegex(Blocked, "wrong-intake-trust"):
            sources.public_bytes(FAKE, POLICY)
        for mode in ("status", "accept", "resume"):
            recovered = transient.provision(comm, mode, Mock(side_effect=AssertionError("no new proof")))
            self.assertEqual(ticket, recovered)
        with self.assertRaises(Blocked):
            self.invoke(ticket["request"], original=False)
        self.assertEqual(len(self.device.calls), 2)

    def test_lost_proof_response_is_recovered_from_exact_reservation(self):
        def lose(*a, **kw):
            self.invoke(*a, **kw)
            raise Blocked("lost")
        with self.assertRaisesRegex(Blocked, "lost"):
            transient.provision(self.mon, "accept", lose)
        self.assertFalse((self.paths["exchange"] / POLICY).exists())
        read = Mock(side_effect=self.invoke)
        ticket = transient.provision(self.mon, "resume", read)
        read.assert_called_once_with(ticket["request"], original=True)
        self.assertEqual(len(self.device.calls), 2)

    def test_unknown_enrollment_is_not_reissued(self):
        with self.assertRaisesRegex(Blocked, "lost"):
            transient.provision(self.mon, "accept", Mock(side_effect=Blocked("lost")))
        with self.assertRaises((OSError, Blocked)):
            transient.provision(self.mon, "accept", self.invoke)
        self.assertFalse(self.device.calls)

    def test_incomplete_custody_or_mixed_recipe_stops_before_challenge(self):
        original = self.facts["custody"]
        for change in (dict(prior=dict(state="unknown")), dict(principal=h("unbound")), dict(through=1),
                       dict(key=h("other")), dict(mandate=h("different")), dict(holder=h("not-holder")),
                       dict(prior=dict(state="registered", head=h("lost")))):
            with patch.dict(original, change), self.assertRaises(Blocked):
                transient.provision(self.mon, "accept", self.invoke)
        with patch.object(continuity, "fact", side_effect=Blocked(continuity.UNKNOWN)), self.assertRaises(Blocked):
            transient.provision(self.mon, "accept", self.invoke)
        self.site.assert_not_called()
        self.site.return_value.digest = h("not-approved")
        with self.assertRaisesRegex(Blocked, "field-recipe-drift"):
            transient.provision(self.mon, "accept", self.invoke)
        self.assertFalse(self.device.calls)
        for role in ("monitor", "exchange", POLICY, "home"):
            self.assertEqual(list(self.paths[role].iterdir()), [])

    def test_expiry_revocation_wrong_owner_or_interpreter_before_material(self):
        with patch.dict(self.rule, owner_decision=h("changed")):
            with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
                transient.provision(self.mon, "accept", self.invoke)
        with patch.object(commission, "program_of", return_value=Path("/other")):
            with self.assertRaisesRegex(Blocked, "unverified-intake-peer"):
                self.load("monitor")
        with patch.dict(self.rule, through=int(time.time())):
            with self.assertRaisesRegex(Blocked, "expired-preparation"):
                self.load("monitor")
        with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
            self.mon.enroll(dict(self.proof, answer=h("another")))
        self.assertFalse(self.device.calls)

    def test_grant_cannot_come_from_self_appointed_holder_or_changed_subject(self):
        req = transient.challenge_for(self.mon, self.mon.members[POLICY], site=h("offline-only"))
        for field, value in (("principal", h("coordinator")), ("program", h("other")),
                             ("binding", dict(BOUND, consumer_generation=5)), ("key", h("second")),
                             ("mandate", h("foreign")), ("role", "human"), ("through", int(time.time()))):
            with patch.dict(req["challenge"], {field: value}), self.assertRaises(Blocked):
                self.invoke(req, original=False)
        with self.assertRaises(Blocked):
            transient.enrollment(self.mon, req, original=False)
        self.assertFalse(self.device.calls)

    def test_missing_or_cross_role_kernel_evidence_cannot_become_approval(self):
        record = self.facts["access"]
        for field in commission.CONTROLS.split():
            with patch.dict(record["controls"]):
                del record["controls"][field]
                with self.assertRaises(Blocked):
                    self.mon.recheck()
        for change in (dict(default="allow"), dict(effective=["sign-reserved"]),
                       dict(principal=self.subjects["monitor"]), dict(domain=record["profiles"]["second"]["domain"])):
            with patch.dict(record["profiles"]["first"], change), self.assertRaises(Blocked):
                self.mon.recheck()
        with patch.dict(self.roles["storage"], home=h("new-location")), self.assertRaises(Blocked):
            self.mon.recheck()
        self.assertFalse(self.device.calls)

    def test_cage_is_an_extra_deny_layer_never_executed(self):
        with patch.object(oneshot.sys, "platform", "darwin"):
            args = oneshot.cage(self.mon, "coordinator", ["fixed-controller"])
        self.assertEqual(args[0], "/usr/bin/sandbox-exec")
        self.assertEqual(args[-1], "fixed-controller")
        profile = args[args.index("-p") + 1]
        for path in (self.paths["monitor"], self.paths[POLICY], self.device.location):
            label = next(p.split("=", 1)[0] for p in args if p.endswith("=" + str(path)))
            self.assertIn(f'(deny file-read* file-write* (subpath (param "{label}")))', profile)
        with patch.object(oneshot.sys, "platform", "unsupported"), self.assertRaises(Blocked):
            oneshot.cage(self.mon, "coordinator", ["never"])
        self.assertFalse(self.device.calls)

    def test_no_key_agent_shell_command_or_input_on_new_path(self):
        with self.assertRaises(Blocked):
            entry.parse(["accept", "--home", "x", "--trust", "y", "--once", "--key", "key"])
        with self.assertRaises(Blocked):
            peer.parse(["once", "--trust", "original", "--command", "never"])
        with self.assertRaises(Blocked):
            peer.parse(["once", "--trust", "original", "--facts", "claim"])
        with self.assertRaises(Blocked):
            peer.parse(["role-report", "--request", h("k"), "--output", "another"])
        with self.assertRaises(Blocked):
            peer.parse(["_peer", "shell"])
        with self.assertRaises(Blocked):
            oneshot.child(["shell", "2", "/"])
        with self.assertRaises(Blocked):
            transient.provision(self.mon, "status", self.invoke)
        self.assertFalse(self.device.calls)


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.subject = dict(order=h("order"), github_actor=3, repository_id=1205014340,
                            branch="ae-rehearsal/0123456789abcdef/candidate",
                            integration="ae-rehearsal/0123456789abcdef/integration")
        self.controls = dict(refs=["refs/heads/ae-rehearsal/*/candidate", "refs/heads/ae-rehearsal/*/integration"],
                             writer=3, since=self.now - 20, through=self.now + 1000, drained_at=self.now - 1,
                             pending=[], scope="all-effective-channels", enforcement=h("guard"), source=h("drain"),
                             exclusions={r: "excluded" for r in investigation.RACES[1:]})

    def branches(self):
        raw = dict(repository_id=1205014340, order=self.subject["order"], actor=3, controls=self.controls)
        return investigation.exclusive(raw, self.subject, self.now + 100, self.now)

    def test_scoped_coverage_with_prior_drain_without_a_lease_product(self):
        obj = observer.Observer(Path("/not-used"), h("scope"))
        original = dict(scope=obj.scope, repository_id=1205014340, at=self.now, through=self.now + 400,
                        data=self.controls)
        with patch.object(observer.os.path, "lexists", side_effect=lambda p: p.name == "ref-controls"), \
                patch.object(observer, "fact", return_value=original):
            evidence = obj.branches(self.subject)
            self.assertEqual(evidence["facts"]["controls"], self.controls)
            self.assertNotIn("leases", evidence["facts"])
        self.assertEqual(self.branches()["refs"], [self.subject["branch"], self.subject["integration"]])
        self.controls["refs"] = ["refs/heads/" + self.subject[k] for k in ("branch", "integration")]
        self.branches()
        for change in (dict(writer=4), dict(drained_at=self.now-21), dict(since=self.now+1),
                       dict(pending=[h("inflight")]), dict(through=self.now+99), dict(scope="head-only"),
                       dict(source=h("guard")), dict(refs=["refs/heads/*"]*2)):
            with patch.dict(self.controls, change), self.assertRaises(Blocked):
                self.branches()
        for race in investigation.RACES[1:]:
            with patch.dict(self.controls["exclusions"], {race: "unknown"}), self.assertRaises(Blocked):
                self.branches()

    def test_both_ci_seal_clocks_use_last_job_not_later_observation(self):
        for action in ("pr-ci", "main-ci"):
            request, done = dict(action=action), self.now-300
            value = dict(request=h(request), at=self.now-5, data=dict(completed_at=done))
            accepted = dict(action="accepted", data=dict(request=request))
            terminal = dict(action="terminal", at=self.now-4, data=dict(request=h(request), value=value))
            sealed = dict(action="sealed", at=self.now, data=seal_record(value, self.now))
            custody.check_seals([accepted, terminal], [sealed])
            value["data"]["completed_at"] -= 1
            sealed["data"] = seal_record(value, self.now)
            with self.assertRaisesRegex(Blocked, "missing-independent-seal"):
                custody.check_seals([accepted, terminal], [sealed])

    def test_old_checkpoint_prevents_removed_seal_and_rewound_head(self):
        first, head, next_head = h("first"), h("sealed"), h("after")
        old = dict(order=h("order"), seals=[h("receipt")], originals={"spec": h("spec")},
                   journals={"executor": dict(first=first, head=head)})
        saved = {"checkpoint-" + h(old)[7:]: old}
        current = dict(old, seals=[*old["seals"], h("later")])
        chains = dict(executor=[first, head, next_head])
        monitor.check_prefixes(saved, current, chains)
        for change in (dict(seals=[]), dict(originals={}), dict(order=h("another"))):
            with self.assertRaises(Blocked):
                monitor.check_prefixes(saved, dict(current, **change), chains)
        with self.assertRaises(Blocked):
            monitor.check_prefixes(saved, current, dict(executor=[first]))
