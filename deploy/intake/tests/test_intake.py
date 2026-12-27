"""Boundary checks with synthetic events only. No endpoints, signing operations or worker launches."""
import os
import sys
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import directory, frame, wire
from delivery.private_order import folder, put
from intake import custody, entry, investigation, issuer, keeper, native, policy, product, seed, sources
from samples import CALLER, BOUND, Simulated, catalog, host, independent, receiver_write


class Checks(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = folder(Path(home.name).resolve() / "home")
        self.pin = dict(source=dict(commit="1"*40), workflow=h("ci"))
        self.ports = Simulated(self.home, self.pin, h("site"))
        self.permit = self.ports.permit
        self.origin = self.ports.origin
        self.subject = dict(repository_id=1205014340, order=h("order"), owner_id=2, github_actor=3,
                            branch="ae-rehearsal/example-public-01/candidate", budget=dict(workflow_id=15),
                            integration="ae-rehearsal/example-public-01/integration")
        self.until = self.permit["through"]
        self.now = int(time.time())
        self.proof = independent(self.subject, h("inspector"), self.until)
        self.facts = {k: v["facts"] for k, v in self.proof["records"].items()}
        caller = patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER)
        caller.start()
        self.addCleanup(caller.stop)

    def expect_block(self, f, *args):
        with self.assertRaises(Blocked):
            f(*args)

    def book(self, **kwargs):
        return custody.registry(self.home, self.ports, self.origin, self.permit, **kwargs)

    def test_no_test_or_arbitrary_entry(self):
        for args in (["run"], ["inspect", "--command", "test"], ["accept", "--test"],
                     ["import", "--source", "a", "--source", "b", "--trust", "x"],
                     ["resume", "--controller", "example"]):
            self.expect_block(entry.parse, args)
        with patch("intake.sources.os.access", return_value=True):
            self.expect_block(sources.Sources, self.home)

    def recipe(self, record, contents):
        from isolated import intake, policy as field_policy
        adapter = Mock()
        adapter.intake_inventory.return_value = (intake.RELEASES, field_policy.RED)
        adapter.read_intake.side_effect = AssertionError("no compilation before registration")
        with patch.object(product.field_port, "field_adapter", return_value=adapter), \
                patch.object(sources, "fact", return_value=record), \
                patch.object(sources, "original", side_effect=lambda root, name, _: contents.get(name)):
            return product.recipe(self.home, self.pin["source"])

    def test_approval_and_execution_inputs_separate(self):
        data, blobs = catalog(self.pin["source"])
        site = self.recipe(data, blobs)
        self.assertEqual(len(site.references), 9)
        self.assertNotIn("plan.json", site.references)
        self.assertEqual(site.digest, h(data))
        self.assertNotIn("expect", str(site.settings))
        for change in (dict(candidate="a"*40), dict(merged="b"*40), dict(order={}),
                       dict(executor=h("outside")), dict(images={}), dict(command="unused")):
            edited = dict(data, settings=dict(data["settings"], **change))
            self.expect_block(self.recipe, edited, blobs)

    def test_private_recipe_hash_is_diagnostic_only_and_needs_the_same_tree(self):
        args = entry.parse(["inspect", "--field-input", str(self.home)])
        result = dict(blockers=[], unchecked=["field-intake", "clean-checkout", "main"],
                      admitted=False, version=h(self.pin))
        with patch.object(entry, "inspect", return_value=deepcopy(result)), \
                patch.object(seed, "inspect_source", return_value=self.pin), \
                patch.object(product, "recipe", return_value=SimpleNamespace(digest=h("site"))):
            observed = entry.run(args)
            self.assertEqual(observed["recipe"], h("site"))
            self.assertFalse(observed["admitted"])
            self.assertEqual(observed["unchecked"], ["field-intake", "main"])
        with patch.object(entry, "inspect", return_value=result), \
                patch.object(seed, "inspect_source", return_value={"drift": True}), \
                patch.object(product, "recipe", side_effect=AssertionError("do not open an unpinned input")), \
                self.assertRaisesRegex(Blocked, "changed-intake-version"):
            entry.run(args)

    def test_unverified_field_missing_wrong_manifest_and_wrong_source(self):
        data, blobs = catalog(self.pin["source"])
        self.expect_block(self.recipe, dict(data, source=dict(commit="2"*40)), blobs)
        self.expect_block(self.recipe, dict(data, references=dict(data["references"], future=h("bad"))), blobs)
        for name in blobs:
            edited = blobs.copy()
            del edited[name]
            self.expect_block(self.recipe, data, edited)
            self.expect_block(self.recipe, data, dict(blobs, **{name: blobs[name] + b" "}))
        def replace(name, raw):
            data["references"][name] = sha256(raw)
            blobs["field-" + sha256(raw)[7:]] = raw
        prev = frame(blobs["field-" + data["references"]["previous-source.json"][7:]])
        for change in (dict(platform="linux/amd64"), dict(source={}), dict(origin={})):
            replace("previous-source.json", wire(dict(prev, **change)))
            self.expect_block(self.recipe, data, blobs)
        invalid = wire(dict(schemaVersion=2, manifests=[]))
        blobs["field-" + sha256(invalid)[7:]] = invalid
        replace("previous-source.json", wire(dict(prev, index=sha256(invalid))))
        self.expect_block(self.recipe, data, blobs)

    def test_subscriptions_cannot_disguise_retention(self):
        raw = self.facts["applications"]
        row = raw["receivers"]["applications"]["87"]
        self.assertEqual(investigation.disposition(row, self.until), "read-only")
        row.update(handling="passive-statistics", retention=dict(fields=["count"], principal="receiver-local",
                   max_seconds=600, existing=True, read_only_basis=h("receiver"),
                   forwarding=False))
        self.expect_block(investigation.disposition, row, self.until)
        row.update(handling="subscription-read", retention=None)
        for change in (dict(handling="unknown"), dict(cost_microusd=True), dict(actions=["review"]),
                       dict(shared_writes=True), dict(disclosure=True), dict(handling="not-applicable")):
            self.expect_block(investigation.disposition, dict(row, **change), self.until)

    def effects(self, raw):
        self.files = {}
        return investigation.effects(raw, self.subject, self.until, at=self.proof["checked_at"],
                                     inspector=self.proof["inspector"], files=self.files)

    @unittest.skipUnless(seed.contract(), "requires reviewed receiver evidence")
    def test_platform_notifications_and_passive_writes_need_both_originals(self):
        raw = self.facts["applications"]
        send = receiver_write(self.proof["checked_at"], platform=False)
        raw["receivers"]["applications"]["87"] = send
        inventory, writes = self.effects(raw)
        originals = self.files
        self.assertEqual(writes, ["applications/87", "platform/notifications"])
        for group, ref in (("applications", "87"), ("platform", "notifications")):
            for kind in ("behavior", "cost"):
                raw_file = originals[f"isolation-{group}-{ref}-{kind}.evidence"]
                self.assertEqual(sha256(raw_file), inventory["effects"][group][ref][kind])
            for change in (dict(events=["push"]), dict(events=list(reversed(send["events"]))),
                           dict(events=[]), dict(receiver="unknown"), dict(purpose="sync")):
                bad = deepcopy(raw)
                bad["receivers"][group][ref].update(change)
                self.expect_block(self.effects, bad)
            for kind, changes in (("behavior", [dict(effective_since=self.proof["checked_at"]),
                                               dict(follow_ups=["change"]), dict(payload="body"),
                                               dict(other_events=["push"]), dict(business_writes=["sync"])]),
                                  ("cost", [dict(additional_microusd=1), dict(paid_actions=["review"])])):
                for change in changes:
                    bad = deepcopy(raw)
                    bad["receivers"][group][ref][kind]["facts"].update(change)
                    self.expect_block(self.effects, bad)
                bad = deepcopy(raw)
                del bad["receivers"][group][ref][kind]
                self.expect_block(self.effects, bad)
        del raw["receivers"]["platform"]["notifications"]
        self.expect_block(self.effects, raw)

    @unittest.skipUnless(seed.contract(), "requires reviewed receiver evidence")
    def test_missing_application_is_not_read_only(self):
        raw = self.facts["applications"]
        raw["applications"].append(dict(id=101))
        self.expect_block(self.effects, raw)

    @unittest.skipUnless(seed.contract(), "requires reviewed receiver evidence")
    def test_hook_subscription_cannot_be_projected_as_an_unrelated_event(self):
        raw = self.facts["applications"]
        raw["hooks"].append(dict(id=63, updated_at="example", active=True, events=["push"]))
        row = dict(raw["receivers"]["applications"]["87"], evidence=h("actual hook"))
        raw["receivers"]["hooks"]["63"] = row
        self.assertEqual(self.effects(raw)[0]["effects"]["hooks"]["63"], "read-only")
        row.update(matched=[], handling="not-applicable")
        self.expect_block(self.effects, raw)
        raw["receivers"]["hooks"]["63"] = receiver_write(self.proof["checked_at"], platform=False)
        self.expect_block(self.effects, raw)

    def test_each_zero_cost_source_is_required(self):
        costs = self.facts["billing"]
        self.assertEqual(investigation.cost(costs, self.subject, self.until)["other_microusd"], 0)
        for name in investigation.COSTS:
            for change in (dict(additional_microusd=1), dict(basis="unknown"),
                           dict(additional_microusd=False), dict(through=self.until-1)):
                bad = deepcopy(costs)
                bad["units"][name].update(change)
                self.expect_block(investigation.cost, bad, self.subject, self.until)

    def test_ref_lease_is_not_an_account_count(self):
        raw = self.facts["idle"]
        args = (self.subject, self.until, self.proof["checked_at"])
        self.assertEqual(investigation.exclusive(raw, *args)["exclusive_actor"], 3)
        self.expect_block(investigation.exclusive, dict(raw, collaborator_count=1), *args)
        for ref in raw["branches"]:
            for patch_row in (dict(ref="refs/heads/main"), dict(through=self.until-1),
                              dict(since=self.until), dict(checks={})):
                bad = deepcopy(raw)
                bad["branches"][ref].update(patch_row)
                self.expect_block(investigation.exclusive, bad, *args)
            for kind in investigation.RACES:
                for change in (dict(conflicts=1), dict(conflicts=False), dict(scope=h("unrelated")),
                               dict(source="local-lock")):
                    bad = deepcopy(raw)
                    bad["branches"][ref]["checks"][kind].update(change)
                    self.expect_block(investigation.exclusive, bad, *args)

    def test_peer_challenges_bind_launch_action_time_and_actual_query(self):
        client = object.__new__(sources.Sources)
        client.scope = h("scope")
        peer = dict(role="monitor", launch=h("server"))
        request = dict(nonce=h("nonce"), at=self.now, action="guard", scope=client.scope)
        def test(**change):
            event = dict(request=h(request), at=self.now, until=self.now+30, result={"example": True},
                         launch=peer["launch"], scope=client.scope)
            event.update(change)
            return client.check(request, wire(event), peer)
        self.assertTrue(test()["example"])
        for change in (dict(at=self.now-1), dict(until=self.now), dict(until=self.now+61),
                       dict(request=h("stale")), dict(launch=h("other")), dict(scope=h("foreign"))):
            with self.assertRaises(Blocked):
                test(**change)
        self.expect_block(client.ask, "issue", dict(key=h("key"), sign="arbitrary-body"))

    def test_fixed_signature_verifier_rejects_synthetic_receipts(self):
        client = object.__new__(sources.Sources)
        client.root = self.home
        client.keys = {"origin": sha256(b"public-placeholder")}
        with patch.object(sources, "pin_file", return_value=(b"public-placeholder", b"unused")), \
                patch.object(sources.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as call:
            with self.assertRaisesRegex(Blocked, "unverified-intake-original"):
                client.verify("origin", "native", b"untrusted", b"invalid")
            command = call.call_args.args[0]
            self.assertEqual(command[:3], ["/usr/bin/ssh-keygen", "-Y", "verify"])
            self.assertEqual(command[command.index("-n")+1], "ae-intake-native-v1")
            self.assertEqual(call.call_args.kwargs["input"], b"untrusted")
            self.assertNotIn("SSH_AUTH_SOCK", call.call_args.kwargs["env"])
            self.assertFalse(Path(command[-1]).exists())

    def test_worker_identity_run_mismatch_and_host_isolation(self):
        ctx = entry.context(self.ports, self.permit, self.home)
        with patch.object(native.orca, "call") as cli, patch.object(native, "program"):
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER.replace("300", "400")):
                self.expect_block(native.coordinator, ctx, self.permit)
            cli.assert_not_called()
            for bad in ("dispatch", "shared", "chmod", "blind", "missing", "unbound", "cross-profile"):
                def reply(action, query):
                    proof = host(query, self.until)
                    if bad == "dispatch":
                        proof["dispatch"] = "worker"
                    if bad == "shared":
                        proof["profiles"]["authority"]["domain"] = proof["profiles"]["executor"]["domain"]
                    if bad == "chmod":
                        proof["mechanism"] = "chmod"
                    if bad == "blind":
                        proof["profiles"]["first"]["checks"]["other-report"]["outcome"] = "allowed"
                    if bad == "missing":
                        del proof["observed"]["deny-after-revoke"]
                    if bad == "unbound":
                        proof["scope"] = h("another pid")
                    if bad == "cross-profile":
                        proof["profiles"]["first"], proof["profiles"]["second"] = (
                            proof["profiles"]["second"], proof["profiles"]["first"])
                    return proof
                with patch.object(self.ports, "ask", reply):
                    self.expect_block(native.coordinator, ctx, self.permit)
            cli.assert_not_called()
            for binding in (None, dict(BOUND, id="run_another"), dict(BOUND, consumer_generation=2),
                            dict(BOUND, coordinator_handle="worker"), dict(BOUND, dispatch_id="ctx_example")):
                cli.return_value = {"run": binding}
                self.expect_block(native.bind, ctx, self.permit, None)
            self.assertTrue(all(c.args == (ctx, "run-current") and c.kwargs == dict(full=True)
                                for c in cli.call_args_list))

    def test_distinct_matching_never_claims_actual_admission(self):
        a, b, c, d, e = self.permit["models"]
        choices = dict(implementation=[a, b], first=[a], second=[c], validator=[d], judge=[e])
        selected = native.select(choices)
        self.assertEqual(selected["implementation"], b)
        self.assertNotIn("runtime", str(selected))
        self.expect_block(native.select, dict(choices, implementation=[a]))
        self.expect_block(native.select, dict(choices, validator=[]))

    def test_version_revocation_and_original_scope(self):
        location = directory(self.home)
        with patch.object(seed, "inspect_source", return_value=self.pin) as inspect, patch.object(native, "program") as git:
            self.assertEqual(policy.admission(self.ports, self.origin, location), self.permit)
            git.side_effect = Blocked("native-program-drift")
            self.expect_block(policy.admission, self.ports, self.origin, location)
            self.assertEqual(inspect.call_count, 1)
        self.expect_block(policy.verify_admission, self.permit, self.origin, location, dict(self.pin, workflow=h("changed")))
        self.expect_block(policy.verify_admission, self.permit, self.origin, h("new home"), self.pin)
        self.ports.revoked = True
        self.expect_block(policy.guard, self.ports, self.permit)
        self.assertNotIn("issue", [c[0] for c in self.ports.calls])

    def test_issuer_cannot_adopt_limits_or_time_from_its_client(self):
        rules = {k: v for k, v in self.permit.items() if k not in ("origin", "pin")}
        rules.update(history=h(self.origin), version=h(self.pin))
        key = dict(key=self.origin["key"])
        def read(query, frozen):
            return issuer.admit(query, ports=self.ports, home=self.home, origin=self.origin, rules=frozen)
        with patch.object(seed, "inspect_source", return_value=self.pin):
            self.assertEqual(read(key, rules), self.permit)
            self.expect_block(read, dict(key, through=self.until+60), rules)
            self.expect_block(read, key, dict(rules, history=h("another")))
            self.expect_block(read, key, dict(rules, version=h("later")))
            self.expect_block(read, key, dict(rules, boundary=dict(sources.BOUNDARY, count=2)))
            self.expect_block(read, key, dict(rules, through=self.now-1))
            self.ports.revoked = True
            self.expect_block(read, key, rules)

    def test_pending_write_reenters_by_original_and_does_not_repeat(self):
        effects = []
        def write():
            effects.append(1)
            raise Blocked("lost")
        with self.assertRaisesRegex(Blocked, "lost"), self.book(create=True) as b:
            number = b.reg
            b.once("slot-judge", {"role": "judge"}, write)
        with self.book(create=True) as b:
            self.assertEqual(b.reg, number)
            self.expect_block(b.once, "slot-judge", {"role": "judge"}, write)
            self.ports.recovered = {"original": "judge"}
            self.assertEqual(b.once("slot-judge", {"role": "judge"}, write), self.ports.recovered)
            self.expect_block(b.once, "slot-judge", {"role": "another"}, write)
            self.assertEqual(b.once("slot-judge", {"role": "judge"}, write), self.ports.recovered)
        self.assertEqual(effects, [1])
        self.assertEqual(sum(c[0] == "lookup" and c[1]["kind"] == "original" for c in self.ports.calls), 2)

    def test_no_takeover_or_second_registration(self):
        with self.book(create=True) as b:
            with self.assertRaises(BlockingIOError), self.book(create=True):
                self.fail("concurrent writer")
            frozen = b.log.head
            b.save("seed", dict(oid="a"*40))
        self.ports.previous = frozen
        with self.assertRaisesRegex(Blocked, "unanchored-intake-history"), self.book(create=True):
            self.fail("rewound ledger")
        self.ports.previous = None
        self.permit["repairs"] += 1
        with self.assertRaisesRegex(Blocked, "changed-registration"), self.book(create=True):
            self.fail("changed authority")

    def test_external_consumption_survives_lost_receipt_and_local_rollback(self):
        self.ports.lose = "retain"
        with self.assertRaisesRegex(Blocked, "lost-retain"), self.book(create=True):
            self.fail("lost registration reply")
        with self.book(create=True) as b:
            self.assertEqual(keeper.registry(self.ports.vault, b.key), dict(head=b.log.head))
            self.assertEqual(len(b.rows), 1)
            raw = b"offline original"
            anchor = b.retain(raw)
            b.save("example", dict(kept=anchor))
            archived = self.ports.vault / b.key[7:] / "originals" / anchor[7:]
            self.assertEqual(archived.read_bytes(), raw)
            query = dict(key=b.key, previous=None, head=b.log.head)
            with self.assertRaisesRegex(Blocked, "already-consumed"):
                keeper.retain(query, vault=self.ports.vault, home=self.home, keys=self.ports.keys, permit=self.permit)
        self.ports.path.rename(self.home / "lost")
        with self.assertRaisesRegex(Blocked, "lost-intake-registry"), self.book(create=True):
            self.fail("replacement ledger")
        self.assertEqual(archived.read_bytes(), raw)
        archived.write_bytes(b"changed archive")
        with self.assertRaisesRegex(Blocked, "missing-intake-original"):
            keeper.registry(self.ports.vault, b.key)

    def test_unknown_controller_launch_does_not_reopen(self):
        with self.book(create=True) as b:
            b.save("launch", dict(anchor=h("one")))
            self.expect_block(lambda: custody.checkpoint(b, retain=False))
        self.assertFalse((b.root / "state").exists())

    @unittest.skipUnless(seed.contract(), "requires fourth controller's worker seal")
    def test_first_receipt_time_is_not_the_later_authority_seal(self):
        from delivery.operations import seal_record
        request = dict(action="review-first")
        key = h(request)
        src = dict(session=CALLER, taskId="task_example", dispatchId="ctx_example",
                   reportPath="/example/first.report.json", receipt=h("done"), report=h("report"),
                   opened_at=self.now-30, received_at=self.now-10, mapping=h("mapping"))
        terminal = dict(request=key, worker=CALLER, data=dict(source=src),
                        started_at=src["opened_at"], at=self.now-11, outcome="done")
        events = [dict(action="accepted", data=dict(request=request))]
        for name, anchor in (("first.done.json", src["receipt"]), ("first.report.json", src["report"]),
                             ("source.json", sha256(wire(src)))):
            events.append(dict(at=self.now-10, action="retained",
                               data=dict(request=key, value=dict(name=name, anchor=anchor))))
        events.append(dict(at=self.now-9, action="terminal", data=dict(request=key, value=terminal)))
        seal = seal_record(terminal, self.now-7)
        authority = dict(at=self.now-7, action="sealed", data=seal)
        self.assertEqual(custody.check_seals(events, [authority]), [seal])
        self.assertEqual(custody.check_seals(events, []), [])
        self.assertNotIn("received_at", seal["source"])
        self.assertEqual(seal["source"]["sealed_at"], self.now-7)
        for bad in ([authority, authority], [dict(authority, at=self.now-10)],
                    [dict(authority, data=dict(seal, source=src))]):
            self.expect_block(custody.check_seals, events, bad)
        events[1]["at"] = self.now-9
        self.expect_block(custody.check_seals, events, [authority])

    def test_custodian_rebuilds_and_keeps_the_original_write_fence(self):
        with self.book(create=True) as b:
            parent = folder(folder(b.root / "native") / "jobs")
            request = dict(action="seed-integration")
            key, operation = h(request), h("operation")
            approval = dict(actor=h("actor"))
            slot = folder(parent / key[7:])
            events = [dict(action="accepted", data=dict(request=request, approval=approval,
                           accepted=dict(operation=operation))),
                      dict(action="issued", data=dict(request=key, operation=operation, value="seed"))]
            fence = wire(dict(request=key, operation=operation, approval=sha256(wire(approval)),
                              effect="seed", location=directory(slot)))
            put(slot / "issued.json", fence)
            result = custody.archive_jobs(b, events, True)
            self.assertEqual(result, {"native/jobs/" + key[7:] + "/issued.json": sha256(fence)})
            b.save("example", result)
            copy = b.path / "objects" / sha256(fence)[7:]
            self.assertEqual(copy.read_bytes(), fence)
            (slot / "issued.json").write_bytes(wire(dict(effect="other")))
            self.expect_block(custody.archive_jobs, b, events, False)
        copy.write_bytes(wire(dict(effect="changed")))
        with self.assertRaisesRegex(Blocked, "missing-intake-original"), self.book():
            self.fail("lost external copy")

    def test_exact_invocation_private_and_no_test_switch(self):
        book = SimpleNamespace(get=lambda _: {"flow.json": h("flow"), "grant.json": h("grant")})
        ctx = SimpleNamespace(ports=self.ports, repo=self.home / "app", root=self.home / "order", config={},
                              grant_expires=self.until, launch_until=self.until * 1000)
        for mode in ("start", "status", "resume"):
            output = wire(dict(ok=True, lane="public-rehearsal", issuer_authenticated=False,
                               result=entry.CLOSED, deployment_authorized=False))
            with patch.object(entry.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=output)) as call:
                entry.controller(ctx, book, mode)
                args = call.call_args.args[0]
                self.assertEqual(args[3:6], ["flow", "--controller", "--public-rehearsal"])
                self.assertEqual(args[6], str(self.ports.signers))
                self.assertTrue(call.call_args.kwargs["close_fds"])
                self.assertEqual("--resume" in args, mode == "resume")
                self.assertEqual("--status" in args, mode == "status")
                self.assertNotIn("--authority-fd", args)


if __name__ == "__main__":
    unittest.main()
