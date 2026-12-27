"""Fixed-port routing, host evidence, observer reads and anti-replay using in-memory devices only."""
import os
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
from delivery.common import Blocked, fingerprint as h
from delivery.flow import directory, frame, wire
from delivery.private_order import folder
from intake import issuer, monitor, observer, peer, policy, sources
from samples import BOUND, CALLER, Simulated, workers


class PeerTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = folder(self.base / "home")
        self.trust = folder(self.base / "trust")
        self.original = folder(self.base / "native")
        self.pin = dict(source=dict(commit="1"*40), workflow=h("test-ci"))
        self.port = Simulated(self.home, self.pin, h("field"))
        self.port.placements = workers()
        self.hst = test_cli.Harness(self)
        self.client = self.hst.clients["coordinator"]
        self.caller = self.client.client
        self.monitor = self.hst.peers["monitor"].monitor
        self.observer = self.hst.peers["inspector"].observer
        self.permit = dict(self.port.permit, origin=self.hst.proof)
        self.subject = dict(order=h("order"), github_actor=3, owner_id=2, repository_id=1205014340,
                            branch="ae-rehearsal/test-only-subject/candidate",
                            integration="ae-rehearsal/test-only-subject/integration", budget=dict(workflow_id=15))
        for m in (monitor, peer, issuer, observer):
            p = patch.object(m, "fact", side_effect=self.hst.fact)
            p.start()
            self.addCleanup(p.stop)

    def test_no_worker_source_missing_subject_or_arbitrary_rpc(self):
        endpoint = self.hst.peers["origin"]
        request = dict(version=2, action="resolve", query={}, nonce=h("challenge"), at=self.hst.now,
                       launch=self.caller["launch"], scope=self.client.scope)
        with patch.object(endpoint, "handle", return_value=self.hst.proof) as handle:
            for change in (dict(action="issue"), dict(action="shell"), dict(scope=h("unrelated")),
                           dict(launch=h("other-client")), dict(at=self.hst.now-65), dict(version=True)):
                with self.assertRaises(Blocked):
                    endpoint.respond(wire(dict(request, **change)), self.caller)
            for caller in (dict(self.caller, dispatch="ctx_test"), dict(self.caller, role="implementation")):
                with self.assertRaises(Blocked):
                    endpoint.respond(wire(request), caller)
            result = endpoint.respond(wire(request), self.caller)
            self.assertEqual(frame(result)["result"], self.hst.proof)
            with self.assertRaisesRegex(Blocked, "replayed"):
                endpoint.respond(wire(request), self.caller)
            handle.assert_called_once()
        with patch.object(peer.origin, "resolve", side_effect=AssertionError("untrusted locator")):
            bad = dict(request, query={"item": 42, "from": CALLER}, nonce=h("new"))
            self.assertIn("refused", frame(endpoint.respond(wire(bad), self.caller))["result"])

    def test_peer_process_and_immutable_roots_are_checked_independently(self):
        live = object.__new__(sources.Sources)
        live.root, live.scope = self.trust, self.client.scope
        live.subjects = self.client.subjects
        live.storage = dict(home=directory(self.home), monitor=directory(self.port.vault))
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER):
            with patch.object(sources, "fact", return_value=self.caller):
                live.authorize_local("coordinator", home=self.home)
                with self.assertRaisesRegex(Blocked, "changed-registration"):
                    live.authorize_local("coordinator", home=self.original)
                with self.assertRaisesRegex(Blocked, "wrong-custody-subject"):
                    self.changed_vault(live)
            for change in (dict(scope=h("unrelated")), dict(dispatch="ctx_test"), dict(through=self.hst.now),
                           dict(subject=h("unrelated")), dict(role="monitor"), dict(pid=self.caller["pid"]+1),
                           dict(session=CALLER.replace("300", "400"))):
                with patch.object(sources, "fact", return_value=dict(self.caller, **change)), self.assertRaises(Blocked):
                    live.authorize_local("coordinator", home=self.home)
        with self.assertRaisesRegex(Blocked, "writable-intake-trust"):
            sources.protected(self.trust)
        self.assertEqual(peer.run(peer.parse(["inspect-root", "--root", str(self.home)]))["location"],
                         live.storage["home"])

    def changed_vault(self, live):
        with patch.object(live, "identity", return_value=self.hst.clients["monitor"].client):
            live.authorize_local("monitor", archive=self.original)

    def test_kernel_peer_id_is_mandatory_and_never_taken_from_the_frame(self):
        channel = Mock(family=sources.socket.AF_UNIX, type=sources.socket.SOCK_STREAM)
        channel.getsockopt.return_value = 32
        with patch.object(sources.sys, "platform", "darwin"):
            self.assertEqual(sources.peer_pid(channel), 32)
            channel.getsockopt.return_value = 0
            with self.assertRaises(Blocked):
                sources.peer_pid(channel)
        with patch.object(sources.sys, "platform", "unsupported"), self.assertRaisesRegex(Blocked, "unverified"):
            sources.peer_pid(channel)

    def test_restarted_endpoint_ignores_stale_generation_but_never_replaces_it(self):
        role = "monitor"
        live = self.hst.clients[role].client
        old = dict(live, launch=h("old-generation"))
        other = dict(live, pid=live["pid"] + 1, launch=h("another-owner"))
        parent = folder(self.trust / "ports")
        for row in (live, old, other):
            self.client.endpoint(row).write_bytes(b"not a socket")
        def identity(pid, expected):
            self.assertEqual(expected, role)
            return live if pid == live["pid"] else other
        with self.assertRaisesRegex(Blocked, "independent-port-unavailable"):
            self.client.locate(role)
        with patch.object(sources.stat, "S_ISSOCK", return_value=True), \
                patch.object(self.client, "identity", return_value=live):
            self.assertEqual(self.client.locate(role), (self.client.endpoint(live), live))
            with patch.object(self.client, "identity", side_effect=identity), \
                    self.assertRaisesRegex(Blocked, "independent-port-unavailable"):
                self.client.locate(role)
        self.assertEqual(len(list(parent.iterdir())), 3)

    def test_effective_host_probes_and_current_placement_are_necessary(self):
        query = dict(pid=self.caller["pid"], workers=self.port.placements, key=self.hst.key, permit=h(self.permit))
        guard = lambda: self.monitor.guard(query, self.permit, self.caller)
        self.assertEqual(guard()["scope"], h(query))
        for field in ("launch", "mechanism", "observed", "checks", "domain"):
            raw = self.hst.access()
            if field in ("launch", "mechanism"):
                raw[field] = h("unrelated")
            elif field == "observed":
                raw[field][0]["result"] = "reported"
            elif field == "checks":
                raw[field][0]["outcome"] = "unknown"
            else:
                raw["checks"][0]["domain"] = h("unrelated")
            self.hst.overrides["access"] = raw
            with self.assertRaises(Blocked):
                guard()
        self.hst.overrides.clear()
        raw = self.hst.fact(self.original, "native", "")
        raw["workers"]["judge"]["isMainWorktree"] = True
        self.hst.overrides["native"] = raw
        with self.assertRaisesRegex(Blocked, "wrong-orca-placement"):
            guard()

    def test_monitor_can_read_five_original_placements_no_other_session_or_run(self):
        base = folder(self.home / ("checkout-" + self.hst.key[7:]))
        store = folder(base / "store")
        saved = dict(rows={"receipt-register": dict(store=str(store))})
        places, selected = {}, workers()
        for role in policy.ROLES:
            path = folder(self.base / role)
            key = selected[role]["worktree"] = "example::" + str(path)
            places[key] = dict(id=key, path=str(path), instanceId=selected[role]["instance"], hostId="local",
                               isMainWorktree=False, isArchived=False, environment={"id": "local"})
            saved["rows"]["receipt-slot-" + role] = dict(worktree=key, instance=selected[role]["instance"])
        def read(ctx, verb, *args, group, full):
            self.assertEqual(verb, "show")
            self.assertFalse(full)
            if group == "repo":
                self.assertEqual(args, ("--repo", "path:" + str(store)))
                return {"repo": dict(id="example", path=str(store))}
            self.assertEqual((group, args[0]), ("worktree", "--worktree"))
            return {"worktree": places[args[1].removeprefix("id:")]}
        raw = self.hst.fact(self.original, "native", "")
        del raw["workers"], raw["operations"]
        self.hst.overrides["native"] = raw
        with patch.object(self.monitor, "enrolled", return_value=(saved, self.permit)), \
                patch.object(monitor, "program"), patch.object(monitor, "git", return_value=b"example-git"), \
                patch.object(monitor.orca, "call", side_effect=read) as calls:
            self.assertEqual(self.monitor.placements(self.permit, selected), BOUND)
            self.assertEqual(calls.call_count, 6)
            selected["validator"]["worktree"] = "other::/not-approved"
            with self.assertRaisesRegex(Blocked, "wrong-orca-placement"):
                self.monitor.placements(self.permit, selected)
            self.assertEqual(calls.call_count, 7)

    def test_monitor_correlates_only_exact_pending_native_operation(self):
        inputs = dict(objective="example run", coordinator=CALLER)
        intent = dict(action="run", key=self.hst.key, inputs=inputs)
        query = dict(key=self.hst.key, kind="original", operation=h(intent))
        saved = dict(rows={"intent-run": intent})
        evidence = self.hst.fact(self.original, "native", "")
        receipt = dict(operation=h(intent), action="run", inputs=inputs, event=h("host read"),
                       at=self.hst.now, response=dict(ok=True, result=dict(run=BOUND)))
        self.hst.overrides["native"] = evidence
        with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
            self.monitor.original(query, saved, self.permit)
        evidence["operations"].append(receipt)
        self.assertEqual(self.monitor.original(query, saved, self.permit)["original"], BOUND)
        receipt["request"] = "req_example"
        self.assertEqual(self.monitor.original(query, saved, self.permit)["outcome"], "read-original")
        for fake in (dict(inputs=dict(objective="elsewhere")), dict(operation=h("wrong")),
                     dict(action="register"), dict(at=self.hst.now + 100)):
            evidence["operations"] = [dict(receipt, **fake)]
            with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
                self.monitor.original(query, saved, self.permit)

    def test_lease_conflicts_old_activity_cost_and_drift_cannot_be_hidden(self):
        extracted = self.observer.branches(self.subject)
        self.assertEqual(extracted["facts"]["branches"].keys(),
                         {self.subject["branch"], self.subject["integration"]})
        original = self.hst.data["ref-leases"]
        for change in ("main", "other-repository", "pending", "scope", "expired"):
            lease = deepcopy(original)
            first = lease["data"]["leases"][0]
            if change == "main":
                first["ref"] = "refs/heads/main"
            elif change == "other-repository":
                lease["repository_id"] += 1
            elif change == "pending":
                first["checks"]["inflight"]["conflicts"] = 1
            elif change == "scope":
                lease["scope"] = h("another-authorization")
            else:
                lease["through"] = int(time.time())
            self.hst.overrides["ref-leases"] = lease
            with self.assertRaises(Blocked):
                self.observer.branches(self.subject)
        self.hst.overrides.clear()
        rows = dict(idle=extracted, applications=self.observer.receivers(self.subject, [], []),
                    billing=self.observer.billing(self.subject))
        report = dict(through=self.hst.until, records={k: {n: item for n, item in v.items() if n != "through"}
                                                      for k, v in rows.items()})
        self.observer.recheck(self.subject, report)
        self.hst.data["tariffs"]["data"]["units"]["storage"]["additional_microusd"] = 1
        with self.assertRaisesRegex(Blocked, "unknown-or-paid-usage"):
            self.observer.recheck(self.subject, report)
        self.hst.data["tariffs"]["data"]["units"]["storage"]["additional_microusd"] = 0
        self.hst.data["recipients"]["data"]["applications"] = []
        with self.assertRaisesRegex(Blocked, "expired-or-changed-investigation"):
            self.observer.recheck(self.subject, report)

    def test_trusted_policy_is_an_exact_nonhuman_interpretation(self):
        port = self.hst.clients[sources.POLICY]
        rules = issuer.rules(port, self.original, self.home, self.hst.proof)
        self.assertEqual(rules["history"], h(self.hst.proof))
        for change in ("signer", "scope", "owner_decision"):
            self.hst.overrides["policy"] = dict(self.hst.approved, **{change: h("changed")})
            with self.assertRaisesRegex(Blocked, "revoked-or-changed-delegation"):
                issuer.rules(port, self.original, self.home, self.hst.proof)
        for args in (["origin", "--command", "anything"],
                     ["monitor", "--home", "x", "--facts", "x", "--archive", "x", "--trust", "x", "--from", "x"],
                     ["ae-rehearsal", "--sign", "x"]):
            with self.assertRaisesRegex(Blocked, "usage"):
                peer.parse(args)

    def test_private_holder_never_uses_an_inherited_or_unbound_agent(self):
        port = self.hst.clients[sources.POLICY]
        real = self.base / "absent-agent"
        device = dict(scope=self.hst.scope, subject=port.subjects[sources.POLICY],
                      signer=port.keys[sources.POLICY], agent=str(real))
        with patch.dict(os.environ, SSH_AUTH_SOCK=str(self.base / "different")):
            for row in (device, dict(device, signer=h("foreign")), dict(device, agent="relative")):
                self.hst.overrides["holder"] = row
                with self.assertRaisesRegex(Blocked, "policy-holder-unavailable"):
                    issuer.signing_socket(port, self.original)


if __name__ == "__main__":
    unittest.main()
