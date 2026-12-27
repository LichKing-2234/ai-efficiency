"""Offline composition through the real public order reader. Stop at a simulated controller process."""
import os
import sys
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_seed
from delivery import assurance, controller, github, private_field, private_order, public_order, workflow
from delivery.common import Blocked, fingerprint as h, sha256, tool_version
from delivery.flow import frame, raw_file, wire
from delivery.journal import locked
from delivery.private_order import folder
from intake import entry, native, product, seed, sources
from samples import CALLER, BOUND, Simulated, catalog, workers
from site_fixture import SyntheticSite


@unittest.skipUnless(seed.contract(), "requires the reviewed public notification contract")
class PathTests(unittest.TestCase):
    def setUp(self, *, stub_driver=True):
        fixture = test_seed.SeedTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(public_tool=True)
        self.test_repo = fixture
        self.home = folder(fixture.base / "home")
        self.trust, self.original = folder(fixture.base / "trust"), folder(fixture.base / "source-record")
        self.pin = dict(source=dict(commit=fixture.head, tree=fixture.git("rev-parse", "HEAD^{tree}"),
                                    tool=tool_version(), criteria=sha256(assurance.CRITERIA.read_bytes())),
                        intake=h("intake"), overlay=fixture.pin["overlay"],
                        workflow=sha256((fixture.root / seed.WORKFLOW).read_bytes()))
        deploy = Path(__file__).resolve().parents[2]
        self.activate(patch.object(sys, "path", [str(deploy), *sys.path]))
        from isolated import policy as field_policy, public_inputs
        self.activate(patch.object(field_policy, "RED",
                                   dict(field_policy.RED, commit=fixture.red, tree=public_order.RED_TREE)))
        # Pin P1 to the tiny control tree. Its files, modes, compiler and inventory are the actual ones.
        # Redirect the source reader, including its default inventory root, to this fixture.
        # Both intake and independent precheck/bind verify the actual commit, tree, files and modes.
        control = fixture.root / "deploy/delivery"
        self.activate(patch.object(assurance, "ROOT", control))
        self.activate(patch.object(assurance, "FIXTURES", control.parent / "test/delivery_support.py"))
        self.activate(patch.object(assurance, "assurance_files", partial(assurance.assurance_files, root=control)))
        self.activate(patch.object(private_field, "git",
                                   side_effect=lambda _, *args: assurance.git(fixture.root, *args)))
        self.activate(patch.object(workflow, "ROOT", fixture.root / "deploy/delivery"))
        with patch.object(sys, "path", [str(deploy / "test"), *sys.path]):
            from test_delivery_isolated_prepare import Public
        self.activate(patch.dict(public_inputs.IMAGE_PINS, Public().pins))
        self.recipe, self.blobs = catalog(self.pin["source"], retain=True)
        self.activate(patch.object(sources, "fact", side_effect=self.fact))
        self.activate(patch.object(sources, "original", side_effect=self.original_bytes))
        self.port = Simulated(self.home, self.pin, product.recipe(self.trust, self.pin["source"]).digest)
        self.custodian = SyntheticSite(self)
        if stub_driver:
            self.custodian.hold(self.port, self.port.origin)
            self.port.custodian = self.custodian
        self.activate(patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER))
        if stub_driver:
            self.activate(patch.object(entry, "Sources", return_value=self.port))
        self.activate(patch.object(seed, "inspect_source", return_value=self.pin))
        # A separate tiny repository checks the importer. Do not import the full P0 suite here.
        self.activate(patch.object(seed, "check_imports", side_effect=self.seed_imports))
        self.activate(patch.object(workflow, "check_source", side_effect=lambda v: self.assertEqual(v, self.pin["source"])))
        self.activate(patch.object(public_order, "ROOT", fixture.root / "deploy/delivery"))
        self.activate(patch.object(public_order, "verify_signature", side_effect=self.synthetic_signature))
        self.activate(patch.object(private_order, "program", return_value="disabled"))
        self.activate(patch.object(native, "program", return_value="disabled"))
        self.activate(patch.object(native.orca, "call", side_effect=self.native_call))
        self.activate(patch.object(native, "workspaces", side_effect=self.synthetic_workspaces))
        self.activate(patch.object(native.orca, "placement", side_effect=self.placement))
        self.activate(patch.object(github, "api", side_effect=self.github_read))
        self.activate(patch.object(github, "verify_red_build", side_effect=self.red))
        self.activate(patch.object(github.Github, "preflight", side_effect=self.red))
        self.activate(patch.object(github, "invoke", side_effect=AssertionError("external request forbidden")))
        self.activate(patch.object(native.orca, "invoke", side_effect=AssertionError("Orca request forbidden")))
        if stub_driver:
            self.activate(patch.object(entry, "controller", side_effect=self.controller))
        self.modes = []
        self.simulated_failure = None

    def activate(self, overlay):
        overlay.start()
        self.addCleanup(overlay.stop)

    def fact(self, root, name, reason):
        self.assertIn(root, (self.trust, self.original))
        if name == "site-held":
            return frame(wire(self.custodian.record))
        self.assertEqual(name, "field")
        return self.recipe

    def original_bytes(self, root, name, reason):
        self.assertIn(root, (self.trust, self.original))
        return self.blobs[name]

    def synthetic_signature(self, ctx):
        self.assertEqual(raw_file(ctx.root / "grant.sig"), b"test-only-no-signature")

    def seed_imports(self, repo, oid, pin, *, next_at=None):
        self.assertEqual(seed.git(repo, "rev-parse", "HEAD").strip(), oid.encode())
        self.assertEqual(pin, self.pin)

    def native_call(self, ctx, verb, *args, **kwargs):
        if verb == "run-current":
            if "full" in kwargs:  # intake.native.coordinator reads the current chat.
                self.assertIs(kwargs["full"], True)
                self.assertEqual(args, ())
            else:  # Controller preflight rechecks the already verified caller.
                self.assertEqual(ctx.config["coordinator"], CALLER)
                self.assertEqual(args, ("--from", CALLER))
            return {"run": BOUND}
        self.assertEqual(verb, "models")
        return {"models": [dict(id=w["model"], efforts=[dict(value="high")]) for w in workers().values()]}

    def synthetic_workspaces(self, ctx, permit, book, store, oid, bound):
        self.assertEqual(bound, BOUND)
        ctx.repo = self.test_repo.base / "app"
        self.port.placements = workers()
        spec = self.port.placements["implementation"]
        spec["worktree"] = "example::" + str(ctx.repo)

        def create():
            seed.run_git(store, store.parent / "hooks", "worktree", "add", "-q", "-b",
                         "ae-local/implementation", str(ctx.repo), oid)
            return {k: spec[k] for k in ("worktree", "instance")}

        book.once("slot-implementation", dict(base=oid), create)
        return self.port.placements

    def placement(self, ctx, role):
        return ctx.repo if role == "implementation" else self.home / role, role

    def red(self, ctx):
        self.assertIn("field-" + ctx.baseline["index"][7:], self.blobs)

    def github_read(self, ctx, endpoint, *, method="GET", data=None):
        if endpoint == "graphql":
            self.assertEqual(method, "POST")
            self.assertTrue(data["query"].startswith("query "))
            return dict(data=dict(repository=dict(databaseId=1205014340,
                        branchProtectionRules=dict(nodes=[dict(pattern="main")], totalCount=1))))
        self.assertEqual(method, "GET")
        if endpoint == "user":
            return {"id": 3}
        root = "repos/" + public_order.REPOSITORY
        self.assertTrue(endpoint.startswith(root))
        key = endpoint[len(root):]
        if key == "":
            return dict(id=1205014340, owner=dict(id=2), full_name=public_order.REPOSITORY, private=False,
                        visibility="public", archived=False, disabled=False, delete_branch_on_merge=False,
                        default_branch="main", allow_auto_merge=False, allow_squash_merge=True)
        if key == "/branches/main":
            return dict(name="main", protected=True, commit=dict(sha=self.pin["source"]["commit"]))
        if key == "/branches/main/protection":
            return dict(enforce_admins=dict(enabled=True), allow_force_pushes=dict(enabled=False),
                        allow_deletions=dict(enabled=False), required_status_checks=dict(
                        checks=[dict(context=n, app_id=15368) for n in github.JOBS]))
        if key.startswith("/git/commits/"):
            oid = key.rsplit("/", 1)[1]
            return dict(sha=oid, tree=dict(sha=self.test_repo.git("rev-parse", oid+"^{tree}")))
        if key.startswith("/actions/workflows"):
            row = dict(path=seed.WORKFLOW, id=15, state="active")
            return dict(total_count=1, workflows=[row]) if "?" in key else row
        if key.startswith("/actions/runs?"):
            return dict(total_count=0, workflow_runs=[])
        self.assertTrue(key.startswith(("/hooks?", "/rules/branches/", "/activity?", "/git/matching-refs/", "/pulls?")))
        return []

    def run_action(self, verb):
        args = entry.parse([verb, "--home", str(self.home), "--trust", str(self.trust)])
        return entry.run(args)["result"]

    def controller(self, ctx, book, mode):
        self.modes.append(mode)
        if mode == "status":
            return dict(result=entry.CLOSED)
        if mode == "start":
            args = SimpleNamespace(order=ctx.root / "flow.json", state=ctx.root / "state",
                                   repo=ctx.repo, anchor=book.get("inputs")["flow.json"],
                                   public_rehearsal=ctx.ports.signers, grant=book.get("inputs")["grant.json"],
                                   status=False, resume=False, head=None)
            original = private_order.PrivateOrder(args)
            # This only writes the original bootstrap journal in the synthetic sandbox.
            # All native providers are replaced; no dispatch, start, flow advance, network or field operation.
            controller.bootstrap(original, args)
        # Deliberately tiny terminal markers for the intake's readback only, not a deliverable result.
        closing = self.simulated_failure != "crash" and self.simulated_failure != "false-success"
        seals, terminal, tips = [], {"last": None}, {}
        if closing:
            request = dict(action="inspect-close")
            row = dict(request=h(request), outcome="done")
            with locked(ctx.root / "native/executor") as log:
                log.append("accepted", dict(request=request))
                log.append("terminal", dict(request=h(request), value=row))
            seal = dict(request=h(request), anchor=sha256(wire(row)))
            with locked(ctx.root / "native/authority") as log:
                log.append("sealed", seal)
            with locked(ctx.root / "state/v1", create=True) as log:
                log.append("start", {})
            seals.append(seal)
            terminal.update(v1="start", last=dict(seal, action="inspect-close", outcome="done"))
        for key in ("native/authority", "native/executor", "state/flow", "state/stops", "state/v1", "native/driver"):
            if key == "state/v1" and not closing:
                continue
            with locked(ctx.root / key) as log:
                if key == "native/driver":
                    if closing:
                        log.append("stop", dict(tips={k.split("/")[1]: v["head"] for k, v in tips.items()}, reason=None))
                    terminal["driver"] = log.events[-1]
                tips[key] = dict(first=h(log.events[0]), head=log.head)
        opening = {k: sha256(raw_file(ctx.root / k)) for k in ("initializing.json", "opened", "ready.json")}
        snapshot = dict(order=book.get("inputs"), originals=opening, journals=tips, seals=seals, terminal=terminal)
        self.port.snapshot = h(snapshot)
        self.port.interruption = dict(launch=h(book.get("launch")), snapshot=h(snapshot), state="interrupted")
        if self.simulated_failure == "crash":
            self.simulated_failure = None
            raise InterruptedError("simulated process interruption")
        return dict(result=entry.CLOSED)

    def test_workflow_mismatch_stops_new_and_reopened_actions_before_registration(self):
        with patch.object(seed, "inspect_source", side_effect=Blocked("control-outside-public-overlay")) as inspect, \
                patch.object(entry.custody, "registry", side_effect=AssertionError("opened registry")):
            for action in ("preflight", "prepare", "accept", "resume", "status"):
                with self.subTest(action=action), self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                    self.run_action(action)
                inspect.assert_called_once_with(red_source=None)
                inspect.reset_mock()
        self.assertFalse(self.modes or self.port.actions or list(self.home.iterdir()))

    def test_preflight_prepare_accept_reentry(self):
        self.assertEqual(self.run_action("preflight"), "preflight-only")
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(self.run_action("prepare"), "prepared")
        self.assertEqual(self.run_action("resume"), "prepared")
        self.assertEqual(self.run_action("status"), "prepared")
        self.assertEqual(self.modes, [])
        self.assertEqual(self.port.actions, [])
        order = frame(raw_file(self.port.order / "flow.json"))
        self.assertIsNone(order["before"])
        self.assertEqual(order["main"], order["intent"]["base"])
        self.assertNotIn("candidate", order)
        self.assertNotIn("integrated", order)
        self.assertNotIn("image", order)
        self.assertNotIn("expect", str(frame(raw_file(self.port.order / "field.json"))["inputs"]))
        self.assertEqual(self.run_action("accept"), entry.CLOSED)
        self.assertEqual(self.run_action("accept"), entry.CLOSED)
        self.assertEqual(self.run_action("status"), entry.CLOSED)
        self.assertEqual(self.port.actions, ["grant"])
        self.assertEqual(self.modes, ["start", "status", "status"])
        self.assertTrue((self.port.path / "objects" / sha256(wire(order))[7:]).is_file())
        self.port.revoked = True
        with self.assertRaisesRegex(Blocked, "revoked"):
            self.run_action("resume")
        self.assertEqual(self.modes, ["start", "status", "status"])

    def test_exit_message_alone_cannot_prove_completion(self):
        self.simulated_failure = "false-success"
        with self.assertRaisesRegex(Blocked, "controller-closure-unconfirmed"):
            self.run_action("accept")
        with self.assertRaisesRegex(Blocked, "controller-closure-unconfirmed"):
            self.run_action("status")
        self.assertEqual(self.modes, ["start", "status"])

    def test_incompatible_site_cannot_consume_or_start(self):
        with patch.dict(self.recipe["settings"], paths=["../main"]), \
                self.assertRaisesRegex(Blocked, "unapproved-public-path"):
            self.run_action("accept")
        refs = self.recipe["references"]
        name = "field-" + refs["oracle.json"][7:]
        altered = wire(dict(frame(self.blobs[name]), description=" "))
        with patch.dict(self.blobs, {name: altered}), self.assertRaisesRegex(Blocked, "unanchored-intake-original"):
            self.run_action("accept")
        with patch.dict(refs, {"oracle.json": sha256(altered)}), \
                patch.dict(self.blobs, {"field-" + sha256(altered)[7:]: altered}), \
                self.assertRaisesRegex(Blocked, "invalid-private-requirement"):
            self.run_action("accept")
        self.recipe["settings"]["node"] = "another-node"
        with self.assertRaisesRegex(Blocked, "field-recipe-drift"):
            self.run_action("accept")
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(self.modes, [])

    def test_read_only_recompile_requires_exact_installation_and_recovery(self):
        with patch.object(private_field, "read_intake", wraps=private_field.read_intake) as reader:
            self.assertEqual(self.run_action("prepare"), "prepared")
        reader.assert_called_once()
        args = reader.call_args.kwargs
        root = args["root"]
        installed = {k: raw_file(root / k) for k in product.FILES}
        access = os.access

        def read_only(path, mode):
            return not (path == root and mode & os.W_OK) and access(path, mode)

        with patch.object(os, "access", side_effect=read_only):
            with self.assertRaisesRegex(Blocked, "wrong-isolated-custody"):
                private_field.read_intake(**args)
            frozen = private_field.verify_intake(**args)
            self.assertEqual(frozen["files"], installed)
            self.assertFalse(frozen["deployment_authorized"])
            recovery = frame(installed["previous.json"])["configuration"]
            self.assertEqual(sha256(frozen["recovery"]), recovery)
            self.assertEqual(raw_file(self.port.path / "objects" / recovery[7:]), frozen["recovery"])
            for name, raw in installed.items():
                with self.subTest(name=name):
                    path = root / name
                    changed = raw + b" "
                    path.write_bytes(changed)
                    try:
                        with self.assertRaisesRegex(Blocked, "changed-intake-input"):
                            private_field.verify_intake(**args)
                        self.assertEqual(raw_file(path), changed)
                    finally:
                        path.write_bytes(raw)
            self.assertEqual(private_field.verify_intake(**args), frozen)
        self.assertEqual(self.port.actions, [])
        self.assertEqual(self.modes, [])

    def test_lost_store_and_changed_prepared_inputs_cannot_be_regenerated(self):
        self.assertEqual(self.run_action("prepare"), "prepared")
        store = self.home / ("checkout-" + self.port.origin["key"][7:]) / "store"
        store.rename(store.parent / "missing")
        with self.assertRaisesRegex(Blocked, "lost-or-replaced-seed"):
            self.run_action("accept")
        self.assertFalse(store.exists())
        (self.port.order / "field.json").write_bytes(wire(dict(version=2)))
        with self.assertRaisesRegex(Blocked, "changed-intake-input"):
            self.run_action("status")
        self.assertEqual(self.port.actions, [])
        self.assertEqual(self.modes, [])

    def test_lost_policy_response_and_interrupted_original(self):
        self.port.lose = "issue"
        with self.assertRaisesRegex(Blocked, "lost-issue"):
            self.run_action("accept")
        self.assertEqual(self.modes, [])
        with self.assertRaisesRegex(Blocked, "unconfirmed-policy-reservation"):
            self.port.ask("issue", dict(key=self.port.origin["key"]))
        with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
            self.port.ask("lookup", dict(key=self.port.origin["key"], kind="original", operation=h("another")))
        self.simulated_failure = "crash"
        with patch.object(product, "recipe", side_effect=AssertionError("cannot refreeze after issue")), \
                patch.object(product, "assemble", side_effect=AssertionError("cannot recompile after issue")), \
                self.assertRaises(InterruptedError):
            self.run_action("resume")
        self.assertEqual(self.port.actions, ["grant"])
        self.assertEqual(self.modes, ["start"])
        self.port.interruption["state"] = "unknown"
        with self.assertRaisesRegex(Blocked, "unconfirmed-interruption"):
            self.run_action("resume")
        self.port.interruption["state"] = "interrupted"
        self.assertEqual(self.run_action("resume"), entry.CLOSED)
        with self.assertRaisesRegex(Blocked, "controller-already-settled"):
            self.run_action("resume")
        self.assertEqual(self.modes, ["start", "resume"])
        self.assertEqual(self.port.actions, ["grant"])
        self.port.snapshot = h("changed-controller-head")
        with self.assertRaisesRegex(Blocked, "unanchored-controller-history"):
            self.run_action("status")


if __name__ == "__main__":
    unittest.main()
