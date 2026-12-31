"""Synthetic providers only. No live services, secrets, sockets outside the order or remote Git."""
import copy
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, quote

from delivery_support import order as application_order, sha, step
import test_delivery_flow as existing
from delivery import billing, controller, field_port, github, native_process, operations, orca, private_order, promotion
from delivery.common import Blocked, decode, fingerprint, sha256, tool_version, validate_order
from delivery.field_port import FIELD_ACTIONS, field_result
from delivery.flow import wire
from delivery.journal import locked
from delivery.local_acceptance import LocalProgress, capacity
from delivery.private_order import ACTIONS, JOBS, WORKFLOW, PrivateOrder, folder, put


def uid(n):
    return "00000000-0000-4000-8000-%012d" % n


def iso(at):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def config():
    workflow = (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes()
    budget = dict(workflow=sha256(workflow), by_job=billing.workflow_limits(workflow),
                  max_microusd=420000, additional_microusd=0)
    workers = {role: dict(worktree="sample::/example/" + role, instance=uid(i), agent="codex",
                          model="model-" + role, effort="high")
               for i, role in enumerate(("implementation", "first", "second", "validator", "judge"), 1)}
    return dict(version=1, repository_id=100, github_actor=101, owner_id=102, budget=budget,
                branch="ae-private/sample-request/candidate",
                integration="ae-private/sample-request/integration", protection="server",
                default=dict(ref="trunk", commit="f" * 40),
                paths=["docs/sample"], repairs=1, run="run_sample", generation=2,
                coordinator="orca_session_id:" + uid(100), workers=workers,
                binaries={k: sha("program " + k) for k in ("gh", "git", "orca")},
                requirement=sha("requirement"), field=sha("field"),
                capacity=dict(cpu_millis=200, memory_bytes=1024, disk_bytes=4096),
                field_actors={k: sha("field role " + k) for k in FIELD_ACTIONS},
                local=dict(runtime="colima", name="ae-private-example1", volume="ae-private-example1-data",
                           network="ae-private-example1-net", data="synthetic"))


def grant(order, anchor):
    c = order["control"]
    return dict(version=1, mode="private-rehearsal", method="policy", issuer=order["authority"],
                post_merge="same-digest-verify-restore-close",
                decision="authorize", order=anchor, scm=order["scm"], repository_id=c["repository_id"],
                owner_id=c["owner_id"], github_actor=c["github_actor"], budget=c["budget"],
                branch=c["branch"], default=c["default"], integration=c["integration"], isolation=sha("isolation"),
                protection=c["protection"], main=order["main"], target=order["intent"]["target"],
                source=order["source"], local=c["local"], issued_at=int(time.time()) - 60,
                expires_at=int(time.time()) + 3600, actions=sorted(ACTIONS),
                rounds=[sha("round-0"), sha("round-1")])


def isolation(policy):
    scope = {k: policy[k] for k in private_order.ISOLATION_SCOPE}
    return dict(scope, version=1, inspector=sha("inspector"), checked_at=policy["issued_at"] - 1,
                expires_at=policy["expires_at"], originals={k: sha(k) for k in private_order.INVESTIGATIONS})


def investigations(index):
    scope = {k: index[k] for k in private_order.ISOLATION_SCOPE}
    samples = dict(idle=dict(default=index["default"], active_writers=[], active_runs=[],
                             exclusive_actor=101, through=index["expires_at"]),
                   applications=dict(complete=True, events="all",
                                     effective_apps=[], repository_hooks=[], organization_hooks=[], other_workflows=[]),
                   billing=dict(owner_id=102, period_start=index["checked_at"] - 86400, period_end=index["expires_at"],
                                runner="ubuntu-latest", included=600000, used=100000, reserved=50000,
                                by_job=dict(index["budget"]["by_job"]), paid_overage=False, extra_cost=0,
                                price_microusd=1000))
    return {k: dict(version=1, kind=k, source="github.com", scope=fingerprint(scope), inspector=index["inspector"],
                    at=index["checked_at"], reference="sample-" + k, original=sha("private " + k), data=v)
            for k, v in samples.items()}


def billing_sources(record, index):
    files = {"approved-ci.yml": (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes()}
    data = record["data"]
    shared = {key: data[key] for key in ("owner_id", "period_start", "period_end")}
    sources = {}
    def save(kind, **fields):
        reference = "sample-entry-" + kind
        raw = wire(dict(shared, reference=reference, facts=fields))
        files["billing-" + kind + ".evidence"] = raw
        row = wire(dict(shared, capture=sha256(raw), values=fields, reference=reference, at=record["at"],
                        source="reservation-ledger" if kind == "reservations" else "github.com", kind=kind))
        files["billing-" + kind + ".json"] = row
        sources[kind] = sha256(row)
    save("allowance", included_microusd=data["included"])
    save("rate", runner=data["runner"], price_microusd=data["price_microusd"])
    save("limits", effective_since=data["period_start"], paid_limit_microusd=0,
         stop_usage=True, storage_overage=False, registry_overage=False)
    save("reservations", order=index["order"], scope=record["scope"], through=index["expires_at"],
         amount_microusd=index["budget"]["max_microusd"], other_microusd=data["reserved"])
    date = iso(index["checked_at"])[:10]
    files["billing-usage.csv"] = ("date,product,sku,gross_amount\n" + date + ",Actions,Linux,0.1\n").encode()
    sources["usage"] = sha256(files["billing-usage.csv"])
    source = {k: record[k] for k in ("scope", "reference", "inspector", "at")}
    files["billing-original.json"] = wire(dict(source, owner_id=index["owner_id"], through=index["expires_at"],
                                               usage_rows=1, sources=sources))
    record["original"] = sha256(files["billing-original.json"])
    return files


def request(ctx, action="pr-ci"):
    scope = {k: ctx.order[k] for k in ("id", "version", "scm", "source", "main", "authority", "node", "release")}
    scope.update(attempt=0, anchor=ctx.anchor, grant=ctx.grant, control=fingerprint(ctx.config),
                 start=sha("start"), base=ctx.order["intent"]["base"], repo=ctx.checkout,
                 lane="private", target=ctx.policy["target"], candidate="c" * 40, tree="d" * 40)
    return dict(scope=scope, previous=sha("previous"), nonce=sha(action), manual=False, v1=sha("v1"),
                until=None, action=action, arguments={})


def permit(ctx, req):
    now = int(time.time())
    return dict(request=fingerprint(req), actor=ctx.actor(req["action"]), issuer=ctx.policy["issuer"],
                decision="authorize", method="policy", issued_at=now, expires_at=now + 180,
                evidence=sha("permission"))


def simple_order():
    return dict(version=1, id="sample", scm="example/project", main="a" * 40,
                authority=sha("issuer"), source=dict(commit="a" * 40, tree="b" * 40,
                                                       tool=sha("tool"), criteria=sha("criteria")),
                release="v1.0.0-preview.2", node="sample", intent=dict(target=dict(context="test"),
                                                                    base="a" * 40), control=config())


class Controls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.ctx = ctx = object.__new__(PrivateOrder)
        ctx.location, ctx.home, ctx.root = sha("root"), folder(root / "native"), root
        folder(ctx.home / "jobs")
        ctx.order = simple_order()
        ctx.config = ctx.order["control"]
        ctx.field = dict(sample="isolated")
        ctx.site = {k: ctx.config[k] for k in ("local", "field", "capacity")}
        ctx.anchor, ctx.grant, ctx.checkout = sha("anchor"), sha("grant"), sha("checkout")
        ctx.policy = grant(ctx.order, ctx.anchor)
        ctx.isolation = isolation(ctx.policy)
        ctx.guard = lambda: None
        ctx.runner = lambda: None
        self.req = request(ctx)
        self.auth = permit(ctx, self.req)

    def test_all_four_approved_models_must_be_distinct(self):
        for left, right in combinations(("implementation", "first", "second", "validator"), 2):
            c = config()
            c["workers"][left]["model"] = c["workers"][right]["model"]
            with self.subTest(left=left, right=right), self.assertRaisesRegex(Blocked, "non-independent-worker"):
                private_order.validate_control(c, self.ctx.order["scm"])

    def test_controller_only_uses_callers_bound_run_never_a_workers_dispatch(self):
        ctx = self.ctx
        caller = ctx.config["coordinator"]
        bound = dict(id=ctx.config["run"], consumer_generation=ctx.config["generation"])
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=caller), patch.object(orca, "call") as api:
            for run in (None, dict(bound, id="run_other"), dict(bound, consumer_generation=1),
                        dict(bound, coordinator_handle="orca_session_id:" + uid(333)),
                        dict(bound, isWorker=True), dict(bound, dispatch_id="ctx_other")):
                api.return_value = dict(run=run)
                with self.assertRaisesRegex(Blocked, "wrong-orca-run"):
                    orca.binding(ctx)
            api.return_value = dict(run=dict(bound, coordinator_handle=None))
            orca.binding(ctx)
            self.assertTrue(all(c.args == (ctx, "run-current", "--from", caller) for c in api.call_args_list))
            api.reset_mock()
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID="orca_session_id:" + uid(333)), \
                    self.assertRaisesRegex(Blocked, "wrong-orca-coordinator"):
                orca.binding(ctx)
            api.assert_not_called()

    def test_interrupted_initialization_can_only_continue_before_acceptance(self):
        ctx = self.ctx
        ctx.order["lane"] = "private"
        ctx.order["intent"]["previous_release"] = dict(evidence=sha("previous release"))
        (ctx.home / "jobs").rmdir()
        ctx.home.rmdir()
        args = SimpleNamespace(grant=ctx.grant, anchor=ctx.anchor, resume=False, status=False, head=None,
                               max_steps=1, timeout=120, record=None, seal=None, authority_fd=None, adapter_fd=None)
        def crash(path):
            if path == ctx.home / "jobs":
                raise InterruptedError
            return folder(path)
        with ExitStack() as stack:
            stack.enter_context(patch.object(controller, "PrivateOrder", return_value=ctx))
            field = stack.enter_context(patch.object(controller, "field_adapter"))
            field.return_value.validate.return_value = True
            stack.enter_context(patch.object(orca.Orca, "preflight"))
            stack.enter_context(patch.object(github.Github, "preflight"))
            stack.enter_context(patch.object(controller, "drive", side_effect=lambda c, a, log: log.head))
            with patch.object(controller, "folder", crash), self.assertRaises(InterruptedError):
                controller.control(args)
            self.assertTrue(ctx.home.is_dir())
            self.assertFalse((ctx.home / "jobs").exists())
            args.resume = True
            with patch.object(ctx, "grant", sha("other")), self.assertRaisesRegex(Blocked, "missing-native-history"):
                controller.control(args)
            self.assertFalse((ctx.home / "jobs").exists())
            def interrupt_open(path, raw, **kwargs):
                if path == ctx.root / "state/flow/head":
                    raise InterruptedError
                put(path, raw, **kwargs)
            with patch.object(controller, "put", interrupt_open), self.assertRaises(InterruptedError):
                controller.control(args)
            events = (ctx.root / "state/flow/events").read_bytes()
            args.status = True
            with self.assertRaisesRegex(Blocked, "missing-flow-state"):
                controller.control(args)
            self.assertFalse((ctx.root / "ready.json").exists())
            args.status = False
            head = controller.control(args)
            self.assertEqual(events, (ctx.root / "state/flow/events").read_bytes())
            self.assertEqual(head, controller.control(args))
            (ctx.home / "jobs").rmdir()
            with self.assertRaises((Blocked, FileNotFoundError)):
                controller.control(args)
            self.assertFalse((ctx.home / "jobs").exists())

    def test_model_catalog_is_checked_even_when_field_adapter_is_not_installed(self):
        ctx = self.ctx
        (ctx.home / "jobs").rmdir()
        ctx.home.rmdir()
        ctx.check_app = lambda head: None
        args = SimpleNamespace(grant=ctx.grant, anchor=ctx.anchor, resume=False, status=False, head=None,
                               max_steps=1, timeout=120, record=None, seal=None, authority_fd=None, adapter_fd=None)
        catalog = [dict(id=spec["model"], efforts=[dict(value=spec["effort"])])
                   for spec in ctx.config["workers"].values()]
        def models(c, verb, *args, **kwargs):
            self.assertEqual((kwargs["group"], verb), ("agent", "models"))
            self.assertEqual(args[:3], ("--agent", "codex", "--worktree"))
            return dict(models=catalog)
        with patch.object(controller, "PrivateOrder", return_value=ctx), patch.object(orca, "binding"), \
                patch.object(orca, "placement", side_effect=lambda c, r: (r, "id:" + r)), \
                patch.object(orca, "call", side_effect=models), patch.object(github.Github, "preflight") as gh, \
                patch.object(controller, "field_adapter", side_effect=Blocked("private-field-unavailable")) as field:
            for i in range(4):
                model = catalog.pop(i)
                with self.subTest(model=model), self.assertRaisesRegex(Blocked, "unavailable-native-model"):
                    controller.control(args)
                catalog.insert(i, model)
            with patch.dict(catalog[0], efforts=[]), self.assertRaisesRegex(Blocked, "unavailable-native-model"):
                controller.control(args)
            field.assert_not_called()
            with self.assertRaisesRegex(Blocked, "private-field-unavailable"):
                controller.control(args)
            field.assert_called_once()
            gh.assert_not_called()
            self.assertFalse(ctx.home.exists())

    def test_field_protocol_requires_the_post_merge_and_recovery_ports(self):
        interface = dict(PROTOCOL=field_port.PROTOCOL, ACTIONS=FIELD_ACTIONS, perform=lambda job: None,
                         validate=lambda config, site, actors: True, wait=lambda job, seconds: None,
                         verify=lambda job: None, original=lambda job: None)
        field_port.check_interface(SimpleNamespace(**interface))
        for change in (dict(PROTOCOL="ae-private-field-v1"), dict(ACTIONS=FIELD_ACTIONS - {"restore"}),
                       dict(verify=None), dict(original=None), dict(wait=lambda job: None),
                       dict(validate=lambda config: True)):
            with self.subTest(change=change), self.assertRaisesRegex(Blocked, "wrong-field-version"):
                field_port.check_interface(SimpleNamespace(**dict(interface, **change)))

    def test_post_merge_scope_binds_the_real_landing_and_every_prior_receipt(self):
        ctx = self.ctx
        req = request(ctx, "promote")
        scope = req["scope"]
        scope.update(site=ctx.site, number=42, integrated="b"*40)
        keys = ("build", "build_id", "image", "index", "environment", "fixture", "artifact", "application",
                "round", "suite", "provision", "pr", "pr_ci", "main_receipt", "main_ci", "merge")
        scope.update({k: sha("scope " + k) for k in keys})
        req.update(until=int(time.time()) + 200, arguments=dict(prepared=sha("ready"), subject=promotion.subject(scope)))
        self.assertEqual(ctx.check(req), fingerprint(req))
        for key in (*keys, "integrated", "target", "site", "number", "tree", "candidate"):
            with self.subTest(key=key), self.assertRaises(Blocked):
                ctx.check(dict(req, scope=dict(scope, **{key: sha("substituted")})))
        with patch.dict(ctx.policy, post_merge="publish"), self.assertRaises(Blocked):
            ctx.check(req)

    def test_promotion_rechecks_the_inspected_digest_and_preceding_action(self):
        ctx = self.ctx
        scope = request(ctx)["scope"]
        site = self.ctx.site
        scope.update(site=site, target=dict(platform="linux/arm64", repository="example.org/app"))
        keys = ("environment", "fixture", "provision", "suite", "round", "build", "build_id", "artifact",
                "index", "image", "application", "number", "pr", "pr_ci", "merge", "integrated",
                "main_receipt", "main_ci")
        scope.update({k: sha(k) for k in keys})
        artifact = dict(repository=scope["target"]["repository"], images={"linux/arm64": scope["image"]},
                        commit=scope["candidate"], tree=scope["tree"], build=scope["build_id"], index=scope["index"])
        order = dict(image=scope["image"])
        scope["order"] = fingerprint(order)
        inspection = dict(actor=sha("inspector"), data=dict(artifact=copy.deepcopy(artifact), order=order))
        observed = dict(local=site["local"], target=scope["target"], environment=scope["environment"],
                        fixture=scope["fixture"])
        jobs = {
            scope["build"]: SimpleNamespace(action="build", terminal=dict(actor=sha("builder"), data=artifact)),
            scope["artifact"]: SimpleNamespace(action="inspect-artifact", terminal=inspection,
                                                args=dict(build=scope["build"])),
            scope["provision"]: SimpleNamespace(action="provision", terminal=dict(data=observed)),
            sha("ready"): SimpleNamespace(action="prepare-promotion", scope=scope.copy()),
        }
        def prior(anchor, allowed):
            self.assertIn(jobs[anchor].action, allowed)
            return jobs[anchor]
        operation = SimpleNamespace(action="promote", scope=scope, prior=prior, args=dict(prepared=sha("ready")))
        promotion.check_handoff(operation)
        for target, key in ((scope, "image"), (scope, "index"), (scope, "build_id"), (scope, "candidate"),
                            (scope, "integrated"), (artifact, "tree"), (observed, "environment"),
                            (inspection["data"]["order"], "image")):
            with self.subTest(key=key), patch.dict(target, {key: sha("elsewhere")}), self.assertRaises(Blocked):
                promotion.check_handoff(operation)
        with patch.dict(inspection, actor=sha("builder")), self.assertRaises(Blocked):
            promotion.check_handoff(operation)

    def test_local_and_server_receipts_are_not_interchangeable(self):
        site = self.ctx.site
        app = application_order(tool_version(), "c"*40)
        app["target"]["context"] = site["local"]["name"]
        local = {k: v for k, v in app.items() if k not in ("probe", "reserve", "admission")}
        local.update(start=sha("start"), colima=site, previous_release=dict(target=app["target"],
                     image=sha("old"), commit="f"*40, evidence=sha("old release")))
        self.assertEqual(validate_order(local, colima=True), local)
        with self.assertRaises(Blocked):
            validate_order(local)
        with self.assertRaises(Blocked):
            validate_order(app, colima=True)
        for changes in (dict(context="other"), dict(context="production")):
            with self.assertRaises(Blocked):
                validate_order(dict(local, target=dict(app["target"], **changes)), colima=True)
        for bad in (0, True, -1, site["capacity"]["disk_bytes"] - 1):
            with self.assertRaises(Blocked):
                capacity(site["capacity"], dict(site["capacity"], disk_bytes=bad))
        progress = object.__new__(LocalProgress)
        for action in ("merge", "admission", "verified"):
            with self.assertRaisesRegex(Blocked, "unsupported-local-action"):
                progress.apply(dict(action=action))
        progress.plan = dict(sample="plan")
        progress.admission, progress.conflict, progress.order = None, None, local
        with self.assertRaises(Blocked):
            progress.apply(dict(action="colima-ready", data=dict(source="approved-server-dry-run")))

    def test_six_minutes_late_worker_is_never_retimestamped(self):
        ctx, now = self.ctx, int(time.time())
        completed = now - 360
        op = SimpleNamespace(ctx=ctx, action="implement", scope=self.req["scope"], args={},
                             issued={"dispatch": completed - 1200}, terminal=None, items={}, retain=lambda *a: None)
        op.result = operations.Operation.result.__get__(op)
        instance = orca.Orca(op)
        task = dict(status="completed", completed_at=iso(completed))
        show = dict(dispatch=dict(status="completed", completedAt=iso(completed)))
        with patch.object(orca, "binding"), patch.object(orca, "placement", return_value=(None, "address")), \
                patch.object(instance, "task_input"), patch.object(instance, "dispatch"), \
                patch.object(instance, "task", return_value=task), \
                patch.object(instance, "identify", return_value=(show, uid(1), completed - 1200)), \
                patch.object(instance, "originals", return_value=({}, {}, sha("proof"))), \
                patch.object(instance, "project", return_value={}):
            with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                instance.observe(verify=False)
            task["completed_at"] = show["dispatch"]["completedAt"] = iso(now - 20)
            self.assertEqual(instance.observe(verify=False)["at"], now - 20)

    def test_source_completion_is_fixed_across_discovery_and_verification(self):
        for action in ("pr-ci", "main-ci", "seed-integration", "push-branch", "open-pr", "integrate"):
            op = SimpleNamespace(action=action, issued={"effect": 100}, terminal=None)
            def result(at):
                return operations.Operation.result(op, {}, sha("proof"), completed_at=at)
            with self.subTest(action=action), patch.object(operations.time, "time", return_value=500):
                self.assertEqual(result(200)["at"], 200)
                for changed in (199, 501):
                    with self.assertRaisesRegex(Blocked, "stale-flow-receipt"):
                        result(changed)
                op.terminal = result(200)
                with self.assertRaisesRegex(Blocked, "native-original-conflict"):
                    result(499)
                self.assertEqual(result(200), op.terminal)

    def test_exact_private_grant_and_local_scope(self):
        c, ctx = self.ctx.config, self.ctx
        private_order.validate_control(c, ctx.order["scm"])
        private_order.verify_grant(ctx.policy, ctx.order, ctx.anchor)
        for key, bad in (("mode", "production"), ("method", "human"), ("decision", "reject"),
                         ("repository_id", 999), ("branch", "main"), ("issuer", sha("someone")),
                         ("integration", "trunk"), ("protection", "ignore"), ("default", {}),
                         ("post_merge", "production"),
                         ("source", {}), ("main", "b" * 40), ("order", sha("other")),
                         ("local", {}), ("target", {}), ("actions", ["publish"]), ("actions", ["exec"]),
                         ("actions", sorted(ACTIONS - {"main-ci"})),
                         ("expires_at", int(time.time()) + 86400)):
            with self.subTest(key=key), self.assertRaises(Blocked):
                private_order.verify_grant(dict(ctx.policy, **{key: bad}), ctx.order, ctx.anchor)
        for change in (dict(run="--other"), dict(repairs=3), dict(paths=[".github/workflows/ci.yml"]),
                       dict(paths=["docs/../deploy/ae-delivery"]), dict(branch="main"), dict(command="id"),
                       dict(integration=c["branch"]), dict(integration="trunk"), dict(protection="bypass"),
                       dict(default=dict(ref=c["integration"], commit="f" * 40)),
                       dict(integration="ae-private/other-order/integration"),
                       dict(local=dict(c["local"], runtime="remote")),
                       dict(local=dict(c["local"], volume="old-volume")),
                       dict(local=dict(c["local"], data="copy"))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                private_order.validate_control(dict(c, **change), ctx.order["scm"])
        for key in ("instance", "model", "worktree"):
            damaged = copy.deepcopy(c)
            damaged["workers"]["first"][key] = damaged["workers"]["second"][key]
            with self.assertRaises(Blocked):
                private_order.validate_control(damaged, ctx.order["scm"])
        for role in ("first", "second"):
            damaged = copy.deepcopy(c)
            damaged["workers"]["validator"]["model"] = damaged["workers"][role]["model"]
            with self.assertRaises(Blocked):
                private_order.validate_control(damaged, ctx.order["scm"])

    def test_isolation_has_independent_scope_and_no_charge(self):
        grant = self.ctx.policy
        row = isolation(grant)
        private_order.verify_isolation(row, grant)
        for changes in (dict(inspector=grant["issuer"]), dict(checked_at=grant["issued_at"] + 1),
                        dict(expires_at=grant["expires_at"] - 1), dict(originals={}), dict(owner_id=999),
                        dict(default={}), dict(source={}), dict(order=sha("other")),
                        dict(scm="other/project"),
                        dict(integration="ae-private/other-order/integration"), dict(branch="trunk")):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                private_order.verify_isolation(dict(row, **changes), grant)

    def test_admission_refuses_unverifiable_apps_and_missing_free_quota(self):
        index = self.ctx.isolation
        samples = investigations(index)
        for k, receipt in samples.items():
            private_order.verify_investigation(receipt, k, index)
            for bad in (dict(scope=sha("other")), dict(inspector=sha("other")), dict(source="fixture"),
                        dict(at=index["checked_at"] + 1), dict(reference=""), dict(original="missing")):
                with self.subTest(k=k, bad=bad), self.assertRaises(Blocked):
                    private_order.verify_investigation(dict(receipt, **bad), k, index)
        for k, changes in (
                ("idle", dict(active_writers=[101])), ("idle", dict(active_runs=[1])),
                ("idle", dict(exclusive_actor=102)), ("idle", dict(through=index["expires_at"]-1)),
                ("applications", dict(complete=False)), ("applications", dict(effective_apps=[1])),
                ("applications", dict(organization_hooks=["pending"])), ("applications", dict(events=["push"])),
                ("applications", dict(other_workflows=["external"])), ("billing", dict(included=0)),
                ("billing", dict(used=None)), ("billing", dict(extra_cost=1)), ("billing", dict(owner_id=99)),
                ("billing", dict(reserved=100001)), ("billing", dict(paid_overage=True)), ("billing", dict(by_job={})),
                ("billing", dict(price_microusd=0)), ("billing", dict(price_microusd=1100)),
                ("billing", dict(by_job=dict.fromkeys(JOBS, 1))),
                ("billing", dict(period_end=index["expires_at"]-1))):
            with self.subTest(k=k, changes=changes), self.assertRaises(Blocked):
                receipt = samples[k]
                private_order.verify_investigation(dict(receipt, data=dict(receipt["data"], **changes)), k, index)

    def test_actual_usage_export_and_charge_limits_are_bound_before_writing(self):
        ctx = self.ctx
        index = ctx.isolation
        record = investigations(index)["billing"]
        files = billing_sources(record, index)
        for name, body in files.items():
            put(ctx.root / name, body)
        def verify():
            ctx.inputs = {}
            billing.verify_sources(record, index, ctx.billing_source)
        verify()
        self.assertEqual(len(ctx.inputs), len(files))
        for key, value in (("used", 0), ("included", 600001), ("reserved", 1), ("price_microusd", 1)):
            with self.subTest(key=key), patch.dict(record["data"], {key: value}), self.assertRaises(Blocked):
                verify()
        with patch.dict(index["budget"], max_microusd=399999), self.assertRaises(Blocked):
            verify()
        with patch.dict(index["budget"], additional_microusd=1), self.assertRaises(Blocked):
            verify()
        with patch.dict(index["budget"], by_job=dict.fromkeys(JOBS, 1)), \
                patch.dict(record["data"], by_job=dict.fromkeys(JOBS, 1)), self.assertRaises(Blocked):
            verify()
        for name in files:
            path = ctx.root / name
            path.write_bytes(b"changed")
            with self.subTest(name=name), self.assertRaisesRegex(Blocked, "unanchored-original"):
                verify()
            path.write_bytes(files[name])
        for name in ("billing-limits.evidence", "billing-usage.csv"):
            (ctx.root / name).unlink()
            with self.assertRaises(FileNotFoundError):
                verify()
            put(ctx.root / name, files[name])

    def test_fence_survives_crash_duplicate_and_out_of_order(self):
        ctx, req, approval = self.ctx, self.req, self.auth
        with operations.ledger(ctx, "executor", create=True) as log:
            queue = operations.Queue(ctx, log)
            ack = queue.enqueue(req, approval)
            self.assertEqual(ack, queue.enqueue(req, approval))
            with self.assertRaises(Blocked):
                queue.enqueue(req, dict(approval, evidence=sha("new")))
            other = request(ctx, "open-pr")
            with self.assertRaises(Blocked):
                queue.enqueue(other, permit(ctx, other))
            with self.assertRaises(BlockingIOError), operations.ledger(ctx, "executor"):
                pass
            with patch.object(operations, "check_source"):
                with self.assertRaises(Blocked):
                    queue.last.issue("push")
                self.assertTrue(queue.last.issue("observe"))
                issued = queue.last.issued["observe"]
                prefix = SimpleNamespace(events=log.events[:-1])
                rolled_back = operations.Queue(ctx, prefix)
                with self.assertRaisesRegex(Blocked, "unconfirmed-effect"):
                    rolled_back.last.issue("observe")
            queue.last.event("github-actions", "one", {"run": 1})
            queue.last.event("github-actions", "one", {"run": 1})
            with self.assertRaisesRegex(Blocked, "native-event-conflict"):
                queue.last.event("github-actions", "one", {"run": 2})
        with operations.ledger(ctx, "executor") as log:
            restored = operations.Queue(ctx, log)
            self.assertFalse(restored.last.issue("observe"))
            self.assertEqual(restored.lookup(ack["request"], ack["approval"]), ack)
            self.assertEqual(restored.lookup(sha("unknown"), ack["approval"]), {"waiting": sha("unknown")})
            with self.assertRaises(Blocked):
                restored.lookup(ack["request"], sha("other"))
            # The request can be acknowledged a second before observation starts.
            self.assertEqual(restored.last.issued["observe"], issued)
            outcome = dict(request=ack["request"], approval=ack["approval"], actor=ack["actor"],
                           data={}, started_at=issued, at=issued, outcome="unknown", evidence=sha("missing"))
            with self.assertRaisesRegex(Blocked, "wrong-native-receipt"):
                restored.last.write("terminal", dict(outcome, started_at=issued - 1))
            restored.last.write("terminal", outcome)
            with self.assertRaises(Blocked):
                restored.last.write("terminal", dict(outcome, outcome="done"))
        with operations.ledger(ctx, "executor") as log:
            restored = operations.Queue(ctx, log)
            self.assertEqual(restored.lookup(ack["request"], ack["approval"]), outcome)
            with self.assertRaises(Blocked):
                restored.enqueue(other, permit(ctx, other))

    def test_wrong_order_approval_and_expired_effect(self):
        ctx = self.ctx
        for key, value in (("anchor", sha("other")), ("lane", "test"), ("target", {}), ("source", {}),
                           ("control", sha("fake")), ("grant", sha("other")), ("attempt", 2)):
            with self.subTest(key=key), self.assertRaises(Blocked):
                ctx.check(dict(self.req, scope=dict(self.req["scope"], **{key: value})))
        for name in ("request", "actor", "issuer", "method", "decision"):
            with self.assertRaises(Blocked):
                operations.validate_permit(ctx, self.req, dict(self.auth, **{name: sha("x")}), int(time.time()))
        with self.assertRaises(Blocked):
            operations.validate_permit(ctx, self.req, self.auth, self.auth["expires_at"])

    def test_real_authority_ledger_seal_is_strict_and_binds_the_terminal(self):
        ctx = self.ctx
        now = self.auth["issued_at"]
        req = request(ctx, "review-first")
        with patch.object(time, "time", return_value=now), patch.object(operations, "check_source"), \
                operations.ledger(ctx, "authority", create=True) as auth, \
                operations.ledger(ctx, "executor", create=True) as log:
            queue = operations.Queue(ctx, log, authority=auth)
            ack = queue.enqueue(self.req, self.auth)
            queue.last.issue("observe")
            receipt = dict(request=ack["request"], approval=ack["approval"], actor=ack["actor"],
                           data={}, started_at=now, at=now, outcome="done", evidence=sha("CI"))
            queue.last.write("terminal", receipt)
            with patch.object(time, "time", return_value=now+1), patch.object(controller, "flow_tail", return_value=
                    dict(action="request", previous=req["previous"], data=req)):
                auth.append("sealed", dict(request=ack["request"], anchor=sha256(wire(receipt))))
                approval = controller.authorize(ctx, auth, req)
                queue.enqueue(req, approval)
                self.assertEqual(queue.last.seal_floor(), now+1)
                with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
                    queue.last.issue("dispatch")
                self.assertFalse((queue.last.path / "issued.json").exists())
            with patch.object(time, "time", return_value=now+2):
                self.assertTrue(queue.last.issue("dispatch"))
                self.assertFalse(queue.last.issue("dispatch"))
                # A re-read cannot substitute another receipt under the same order.
                with patch.dict(auth.events[-2]["data"], anchor=sha("other")):
                    with self.assertRaisesRegex(Blocked, "missing-independent-seal"):
                        queue.last.seal_floor()
        with operations.ledger(ctx, "executor") as log:
            restored = operations.Queue(ctx, log)
            self.assertEqual(restored.last.seal_floor(), now+1)
            self.assertFalse(restored.last.issue("dispatch"))
            service = orca.Orca(restored.last)
            settings = ctx.config["workers"]["first"]
            sender, inc = "structworker_" + uid(88), "structured:" + uid(79)
            task = dict(id="task_new", dispatch_id="ctx_new", assignee_handle=sender, created_at=iso(now+2))
            deadline = approval["expires_at"]
            clock = iso(deadline)[:-1].replace("T", " ")
            show = dict(coordinatedFrom=None,
                        dispatch=dict(id="ctx_new", taskId="task_new", runId=ctx.config["run"],
                                      assigneeHandle=sender, processIncarnation=inc, dispatchedAt=clock,
                                      hostScope=dict(kind="local", hostId="local")),
                        worker=dict(startOptions=dict(agent=settings["agent"], runtime=dict(
                            source="admitted", model=settings["model"], effort=settings["effort"])),
                            dispatchId="ctx_new", agentTerminalHandle=sender, worktreeId=settings["worktree"]),
                        terminalResource=dict(terminalHandle=sender, endpointIncarnation=inc,
                                              worktreeId=settings["worktree"]))
            with patch.object(orca, "call", return_value=show) as call, \
                    patch.object(time, "time", return_value=deadline+1):
                with self.assertRaisesRegex(Blocked, "expired-or-unapproved-effect"):
                    service.identify(task, settings)
                service.dispatch(b"same operation", settings, "id:sample")
                self.assertEqual(call.call_count, 1)
                self.assertEqual(call.call_args.args[1], "worker-show")
                self.assertEqual(decode(restored.last.read("dispatch.json"))["dispatched_at"], clock)
                show["dispatch"]["dispatchedAt"] = iso(deadline-1)[:-1].replace("T", " ")
                with self.assertRaisesRegex(Blocked, "native-original-conflict"):
                    service.identify(task, settings)

    def test_native_start_cannot_outlive_approval_or_share_a_seal_second(self):
        ctx, now = self.ctx, int(time.time())
        for action in ("implement", "repair", "review-first", "review-second", "adjudicate",
                       "independent-check", "independent-site-check"):
            role = private_order.WORKERS[action]
            settings = ctx.config["workers"][role]
            runtime = dict(source="admitted", model=settings["model"], effort=settings["effort"])
            sender, inc = "structworker_" + uid(88), "structured:" + uid(79)
            task = dict(id="task_new", dispatch_id="ctx_new", assignee_handle=sender,
                        created_at=iso(now)[:-1].replace("T", " "))
            show = dict(coordinatedFrom=None,
                        dispatch=dict(id="ctx_new", taskId="task_new", runId=ctx.config["run"],
                                      assigneeHandle=sender, processIncarnation=inc,
                                      hostScope=dict(kind="local", hostId="local")),
                        worker=dict(startOptions=dict(agent=settings["agent"], runtime=runtime),
                                    dispatchId="ctx_new", agentTerminalHandle=sender, worktreeId=settings["worktree"]),
                        terminalResource=dict(terminalHandle=sender, endpointIncarnation=inc,
                                              worktreeId=settings["worktree"]))
            req = request(ctx, action)
            if action == "independent-site-check":
                scope = req["scope"]
                scope.update(site=ctx.site, integrated="f"*40, number=42)
                for k in ("provision", "environment", "fixture", "suite", "round", "build", "build_id",
                          "artifact", "index", "image", "application", "pr", "pr_ci", "merge", "main_receipt", "main_ci"):
                    scope[k] = sha("bound " + k)
                req["arguments"]["acceptance"] = promotion.subject(scope)
            approval = dict(permit(ctx, req), issued_at=now - 5, expires_at=now + 1)
            op = SimpleNamespace(ctx=ctx, action=action, scope=req["scope"], args={}, request=req,
                                 issued={"dispatch": now}, approval=approval, queue=SimpleNamespace(jobs={}),
                                 proof=lambda *args: None, seal_floor=lambda: floor)
            with patch.object(orca, "call", return_value=show), patch.object(time, "time", return_value=now+2):
                service = orca.Orca(op)
                for delta, floor in ((0, now-1), (0, now), (1, now-1), (2, now-1)):
                    show["dispatch"]["dispatchedAt"] = iso(now+delta)[:-1].replace("T", " ")
                    with self.subTest(action=action, delta=delta, floor=floor):
                        if not delta and floor < now:
                            self.assertEqual(service.identify(task, settings)[2], now)
                        else:
                            with self.assertRaises(Blocked):
                                service.identify(task, settings)
                floor = now-1
                show["dispatch"]["dispatchedAt"] = iso(now)[:-1].replace("T", " ")
                task["created_at"] = iso(now)[:-1] + ".123Z"
                self.assertEqual(service.identify(task, settings)[2], now)
                show["dispatch"]["dispatchedAt"] += ".122"
                with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
                    service.identify(task, settings)
                task["created_at"] = iso(now-1)
                with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
                    service.identify(task, settings)

    def test_worker_receipt_uses_original_dispatch_not_fence_time(self):
        ctx, now = self.ctx, int(time.time())
        op = SimpleNamespace(ctx=ctx, action="implement", scope=self.req["scope"], args={},
                             issued={"dispatch": now-19}, terminal=None, items={}, retain=lambda *a: None)
        op.result = operations.Operation.result.__get__(op)
        service = orca.Orca(op)
        show = dict(dispatch=dict(status="completed", completedAt=iso(now-5)))
        with patch.object(orca, "binding"), patch.object(orca, "placement", return_value=(None, "address")), \
                patch.object(service, "task_input"), patch.object(service, "dispatch"), \
                patch.object(service, "task", return_value=dict(status="completed")), \
                patch.object(service, "identify", return_value=(show, uid(1), now-15)), \
                patch.object(service, "originals", return_value=({}, {}, sha("proof"))), \
                patch.object(service, "project", return_value={}):
            op.terminal = service.observe(verify=False)
            self.assertEqual(op.terminal["started_at"], now-15)
            self.assertEqual(service.observe(verify=True), op.terminal)
            with patch.object(service, "identify", return_value=(show, uid(1), now-14)), self.assertRaises(Blocked):
                service.observe(verify=True)

    def test_dispatch_waits_for_independent_seal_and_never_relaunches(self):
        ctx, now = self.ctx, int(time.time())
        clock, calls = [now], []
        earlier = SimpleNamespace(terminal=dict(data=dict(implementation=dict(sealed_at=now-1))))
        def issue(effect):
            op.issued[effect] = int(clock[0])
            return True
        def launch(*args, **kwargs):
            calls.append(clock[0])
            raise OSError("lost response")
        op = SimpleNamespace(ctx=ctx, action="review-first", scope=self.req["scope"], args={},
                             key=sha("key"), issued={}, previous=lambda name: earlier,
                             seal_floor=lambda: now, issue=issue)
        service = orca.Orca(op)
        with patch.object(time, "time", side_effect=lambda: clock[0]), \
                patch.object(time, "sleep", side_effect=lambda n: clock.__setitem__(0, clock[0]+n)), \
                patch.object(orca, "call", side_effect=launch):
            args = b"spec", ctx.config["workers"]["first"], "id:sample"
            with self.assertRaises(OSError):
                service.dispatch(*args)
            service.dispatch(*args)
        self.assertEqual(calls, [now+1])

    def test_long_accepted_operation_waits_and_recovers_without_reissue(self):
        ctx, start = self.ctx, int(time.time())
        ctx.repo = ctx.root
        clock = [start]
        executed, waits, lookups = [], [], []
        req = request(ctx, "build")
        approval = dict(permit(ctx, req), issued_at=start, expires_at=start + 180)
        key = fingerprint(req)
        def perform(job):
            executed.append(job.accepted)
            return None
        def wait(job, seconds):
            self.assertEqual(job.accepted, ack)
            self.assertTrue(0 < seconds <= 300)
            waits.append((job.accepted["request"], seconds))
            clock[0] += min(seconds, start+960-clock[0])
            if len(waits) == 2:
                raise InterruptedError("process stopped before event")
        def original(job):
            self.assertEqual(job.accepted, ack)
            lookups.append(clock[0])
            if clock[0] < start+930:
                return None
            put(folder(folder(ctx.root / "field") / key[7:]) / "original", b"provider source")
            return dict(ack, outcome="done", data=dict(built=True), evidence=sha("provider source"),
                        started_at=start, at=start+930)
        provider = SimpleNamespace(perform=perform, wait=wait, original=original, verify=original)
        with patch.object(time, "time", side_effect=lambda: clock[0]), \
                patch.object(operations, "check_source"), patch.object(operations, "field_adapter", return_value=provider):
            with operations.ledger(ctx, "executor", create=True) as log:
                ack = operations.Queue(ctx, log).enqueue(req, approval)
            with self.assertRaises(InterruptedError):
                controller.settle(ctx, key)
            with operations.ledger(ctx, "executor") as log:
                queue = operations.Queue(ctx, log)
                self.assertEqual(queue.lookup(key, ack["approval"]), ack)
                self.assertEqual(queue.enqueue(req, approval), ack)
                self.assertEqual(queue.last.issued, {"field": start})
            controller.settle(ctx, key)
            controller.settle(ctx, key)
            with operations.ledger(ctx, "executor") as log:
                queue = operations.Queue(ctx, log, read_only=True)
                terminal = queue.lookup(key, ack["approval"])
                self.assertEqual(queue.last.obtain(verify=True), terminal)
                self.assertEqual([e["action"] for e in log.events].count("terminal"), 1)
            self.assertEqual((terminal["started_at"], terminal["at"], clock[0]), (start, start+930, start+960))
            self.assertEqual(waits, [(key, 300)] * 4)
            self.assertEqual(lookups, [start+n for n in (300, 600, 900, 960, 960)])
            self.assertEqual(executed, [ack])

    def test_terminal_after_900_seconds_keeps_actual_start(self):
        at = int(time.time()) - 2000
        request_data = request(self.ctx, "build")
        approved = dict(permit(self.ctx, request_data), issued_at=at, expires_at=at + 180)
        identifiers = dict(request=fingerprint(request_data), approval=sha256(wire(approved)),
                           actor=approved["actor"], operation=sha("field operation"))
        job = SimpleNamespace(request=request_data, accepted=dict(identifiers, at=at),
                              approval=approved, root=self.ctx.root)
        path = folder(folder(job.root / "field") / identifiers["request"][7:]) / "original"
        put(path, b"field")
        body = dict(outcome="done", started_at=at, at=at + 2000, evidence=sha("field"), data={})
        original = dict(body, **identifiers)
        self.assertEqual(field_result(job, original), body)
        self.assertIsNone(field_result(job, None))
        for changes in (dict(started_at=at + 300), dict(outcome="accepted"), dict(command="id"),
                        dict(evidence=sha("other")), *({k: sha("other")} for k in identifiers)):
            with self.assertRaises(Blocked):
                field_result(job, dict(original, **changes))
        path.write_bytes(b"tampered")
        with self.assertRaisesRegex(Blocked, "wrong-field-original"):
            field_result(job, original)

    def test_controller_cannot_mix_external_channels_files_or_fixtures(self):
        args = dict(grant=sha("independent"), head=None, status=False, resume=False,
                    authority_fd=None, adapter_fd=None, record=None, seal=None,
                    max_steps=64, timeout=180)
        for option in (dict(authority_fd=4), dict(adapter_fd=5), dict(record="file"), dict(grant=None),
                       dict(seal=sha("test")), dict(timeout=901)):
            with self.subTest(option=option), self.assertRaisesRegex(Blocked, "usage"):
                controller.control(SimpleNamespace(**dict(args, **option)))
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(dict(self.req, manual=True))
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(dict(self.req, action="publish"))
        self.ctx.policy["actions"].remove("pr-ci")
        with self.assertRaisesRegex(Blocked, "unapproved-native-request"):
            self.ctx.check(self.req)

    def test_gate_issues_no_permission_or_write_from_untrusted_notification(self):
        with operations.ledger(self.ctx, "executor", create=True) as log:
            queue = operations.Queue(self.ctx, log)
            queue.enqueue(self.req, self.auth)
            job = queue.last
            job.event("github-actions", "unrelated", dict(order=sha("foreign"), outcome="success"))
            self.assertFalse(job.issued)
            self.assertIsNone(job.terminal)
            with self.assertRaises(Blocked):
                job.retain("../escape", b"bytes")
            job.retain("event", b"original")
            with self.assertRaises(Blocked):
                job.retain("event", b"substitute")
            (job.path / "event").write_bytes(b"changed")
        with operations.ledger(self.ctx, "executor") as log, self.assertRaisesRegex(Blocked, "native-original-conflict"):
            operations.Queue(self.ctx, log, read_only=True)

    def test_untouched_message_bytes_and_ambiguous_mail(self):
        msg = b'{ "type": "worker_done", "body": "quoted } ] ,", "id": "msg_sample" }'
        raw = b'{"ok":true,"result":{"messages":[\n' + msg + b',\n' + msg + b']}}'
        self.assertEqual([m for _, m in orca.raw_messages(raw)], [msg, msg])
        nested = (b' \n{"messages":[],"meta":[{"result":{"messages":[{}]}}],'
                  b'"res\\u0075lt":{"body":"\\"messages\\":[", "m\\u0065ssages":[\t' + msg +
                  b' \n]},"ok":true,"extra":{"messages":[]}} \r\n')
        self.assertEqual([m for _, m in orca.raw_messages(nested)], [msg])
        for invalid in (b'{"ok":true,"messages":[],"result":{}}', b'{"ok":true,"result":{"messages":[null]}}',
                        b'{"ok":true,"result":{"messages":[],"mess\\u0061ges":[]}}'):
            with self.subTest(raw=invalid), self.assertRaises(Blocked):
                list(orca.raw_messages(invalid))
        with self.assertRaises(Blocked):
            list(orca.raw_messages(raw.replace(b'"id":', b'"id":0,"id":')))
        row = dict(from_handle="structworker_" + uid(1), run_id="run_one", to_handle="run:run_two",
                   payload={}, id="msg_sample")
        with self.assertRaises(Blocked):
            orca.worker_message(row)

    def test_validator_needs_its_own_admitted_runtime_and_process(self):
        ctx, now = self.ctx, int(time.time())
        settings = ctx.config["workers"]["validator"]
        native = dict(source="admitted", model=settings["model"], effort=settings["effort"])
        runtime = dict(native)
        options = dict(agent=settings["agent"], runtime=runtime)
        sender, inc = "structworker_" + uid(87), "structured:" + uid(78)
        task = dict(id="task_new", dispatch_id="ctx_new", assignee_handle=sender, created_at=iso(now))
        show = dict(coordinatedFrom=None,
                    dispatch=dict(id="ctx_new", taskId="task_new", runId=ctx.config["run"],
                                  assigneeHandle=sender, processIncarnation=inc,
                                  hostScope=dict(kind="local", hostId="local"), dispatchedAt=iso(now)[:-1].replace("T", " ")),
                    worker=dict(startOptions=options, dispatchId="ctx_new", agentTerminalHandle=sender,
                                worktreeId=settings["worktree"]),
                    terminalResource=dict(terminalHandle=sender, endpointIncarnation=inc, worktreeId=settings["worktree"]))
        previous = dict(taskId="task_old", dispatchId="ctx_old", session=uid(56))
        old_runtime = dict(native, model="model-first")
        old = SimpleNamespace(action="review-first", scope=dict(round=sha("round"), attempt=1), items={"source.json"},
                              read=lambda key: wire(previous if key == "source.json" else dict(runtime=old_runtime)))
        req = request(ctx, "independent-check")
        op = SimpleNamespace(ctx=ctx, action="independent-check", scope=old.scope, args={}, issued=dict(dispatch=now),
                             request=req, approval=dict(permit(ctx, req), issued_at=now-1), seal_floor=lambda: now-1,
                             queue=SimpleNamespace(jobs={"first": old}), proof=lambda *args: None)
        provider = orca.Orca(op)
        with patch.object(orca, "call", return_value=show):
            self.assertEqual(provider.identify(task, settings)[1], uid(78))
            for bad in (None, {}, dict(native, source="configured"), dict(native, model="model-first"),
                        dict(native, effort="other")):
                options["runtime"] = bad
                with self.assertRaises(Blocked):
                    provider.identify(task, settings)
            options["runtime"] = runtime
            old_runtime.update(native)
            with self.assertRaisesRegex(Blocked, "same-review-model"):
                provider.identify(task, settings)
            old.action = "repair"
            old.scope = dict(attempt=1, round=sha("previous-round"))
            with self.assertRaisesRegex(Blocked, "same-review-model"):
                provider.identify(task, settings)
            previous["session"] = uid(78)
            with self.assertRaisesRegex(Blocked, "non-independent-worker"):
                provider.identify(task, settings)

    def test_transport_is_direct_or_an_exact_credential_free_loopback(self):
        route = "http://127.0.0.1:12345"
        with patch.dict(os.environ, {"AE_DELIVERY_HTTPS_PROXY": route}):
            self.assertEqual(native_process.transport_environment(self.ctx), {})
            self.ctx.config["proxy"] = sha256(route.encode())
            self.assertEqual(native_process.transport_environment(self.ctx)["HTTPS_PROXY"], route)
            for other in ("", "http://127.0.0.1:12346", "http://example.org", "http://127.0.0.1:65536"):
                os.environ["AE_DELIVERY_HTTPS_PROXY"] = other
                with self.assertRaises(Blocked):
                    native_process.transport_environment(self.ctx)

    def test_transport_preflight_never_writes_and_requires_the_default_alone(self):
        ctx = self.ctx
        ctx.repo = ctx.root
        line = ("f"*40 + "\trefs/heads/trunk\n").encode()
        for reply in (line, b"", line + line, line.replace(b"trunk", b"other")):
            with patch.object(github, "git", return_value=os.fsencode(ctx.root)), \
                 patch.object(github, "program", return_value="/bin/example"), \
                 patch.object(github, "invoke", return_value=SimpleNamespace(returncode=0, stdout=reply)) as mock:
                if reply == line:
                    github.transfer(ctx, "f"*40, inspect=True)
                else:
                    with self.assertRaisesRegex(Blocked, "native-transport-unavailable"):
                        github.transfer(ctx, "f"*40, inspect=True)
                self.assertEqual(mock.call_count, 2)
                args = mock.call_args.args[2]
                self.assertIn("ls-remote", args)
                self.assertNotIn("push", args)
                self.assertEqual(args[-3:], ["refs/heads/trunk", "refs/heads/" + ctx.config["branch"],
                                            "refs/heads/" + ctx.config["integration"]])


class CI(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(config=config(), order=simple_order())
        self.now = int(time.time())
        self.event = dict(event="pull_request", number=12, repository="example/project", base="a" * 40,
                          head="c" * 40, tree="d" * 40, base_ref=self.ctx.config["integration"],
                          head_ref=self.ctx.config["branch"])
        self.row = dict(id=44, head_branch=self.ctx.config["branch"], head_sha=self.event["head"],
                        repository=dict(id=100), head_repository=dict(id=100), event="pull_request",
                        actor=dict(id=101), triggering_actor=dict(id=101), run_attempt=1, path=WORKFLOW,
                        workflow_id=77, status="completed", conclusion="success",
                        created_at=iso(self.now - 1800), run_started_at=iso(self.now - 1799),
                        updated_at=iso(self.now), pull_requests=[])
        self.jobs = [dict(id=i, name=job, head_sha=self.row["head_sha"], run_id=44,
                          labels=["ubuntu-latest"], runner_group_name="GitHub Actions",
                          head_branch=self.row["head_branch"], run_attempt=1, status="completed",
                          conclusion="success", started_at=iso(self.now - 1700), completed_at=iso(self.now - 1),
                          steps=[dict(status="completed", conclusion="success",
                                      name="AE checkout " + "e"*40 + " pull_request 12 " + "a"*40 + " " + "c"*40)])
                     for i, job in enumerate(sorted(JOBS), 1)]

    def test_deleted_candidate_history_blocks_before_any_candidate_write(self):
        ctx, now = self.ctx, self.now
        seed = dict(id=44, type="branch_creation", ref="refs/heads/" + ctx.config["integration"],
                    before="0"*40, after="a"*40, actor=101, at=iso(now))
        seeded = SimpleNamespace(issued=dict(seed=now), read=lambda name: wire(seed),
                                 terminal=dict(data=dict(branch=ctx.config["integration"], base=seed["after"])))
        op = SimpleNamespace(ctx=ctx, action="push-branch", issued={},
                             scope=dict(scm=ctx.order["scm"], candidate="c"*40, tree="d"*40, main="a"*40,
                                        seed=sha("seed")), prior=lambda *args: seeded, previous=lambda *args: seeded)
        service = github.Github(op)
        op.args = dict(service.change, branch=service.branch)
        def issue(effect):
            op.issued[effect] = now
            return True
        op.issue = issue
        def reply(path):
            if path.startswith("/activity?"):
                ref = parse_qs(path.split("?")[1])["ref"][0]
                if ref == seed["ref"]:
                    return [dict(seed, activity_type=seed["type"], timestamp=seed["at"], actor=dict(id=101))]
                return [dict(ref=ref, activity_type="branch_deletion", timestamp=iso(now), id=46),
                        dict(ref=ref, activity_type="branch_creation", timestamp=iso(now), id=45)]
            if path.startswith("/git/matching-refs/heads/") and not path.endswith("/candidate"):
                return [dict(ref=seed["ref"], object=dict(type="commit", sha=seed["after"],
                       url="https://api.github.com/repos/example/project/git/commits/" + seed["after"]))]
            return []
        with patch.object(github, "protection"), patch.object(github, "identity"), \
                patch.object(github, "transfer") as transfer, patch.object(service, "get", side_effect=reply):
            with self.assertRaises(Blocked):
                service.push()
            self.assertEqual(transfer.call_count, 0)
            self.assertEqual(op.issued, {})

    def test_authoritative_ci_requires_event_checkout_and_four_distinct_jobs(self):
        validate = lambda row: github.validate_run(self.ctx, self.event, row, 77, self.now - 1900)
        self.assertEqual(validate(self.row), 44)
        for changes in (dict(head_branch="main"), dict(head_repository=dict(id=123)), dict(run_attempt=2),
                        dict(head_sha="f"*40), dict(event="push"), dict(workflow_id=78),
                        dict(actor=dict(id=100)), dict(triggering_actor=dict(id=100)),
                        dict(path="other.yml"), dict(created_at=iso(self.now - 1901)),
                        dict(pull_requests=[dict(number=44)])):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                validate(dict(self.row, **changes))
        op = SimpleNamespace(ctx=self.ctx, proof=lambda name, obj: fingerprint(obj))
        with patch.object(github, "check_revision") as check:
            answer = github.ci_data(op, self.row, self.jobs, self.event)
            self.assertEqual(set(answer["jobs"]), JOBS)
            check.assert_called_once_with(self.ctx, "e" * 40, "d" * 40, ["a" * 40, "c" * 40])
            for changes in (dict(id=2), dict(conclusion="skipped"), dict(status="in_progress"),
                            dict(run_attempt=2), dict(run_id=99), dict(head_sha="e" * 40),
                            dict(steps=[]), dict(name="other"), dict(labels=["self-hosted"]),
                            dict(runner_group_name="other")):
                with self.assertRaises(Blocked):
                    github.ci_data(op, self.row, [dict(self.jobs[0], **changes), *self.jobs[1:]], self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, self.row, self.jobs[:-1], self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, dict(self.row, conclusion="failure"), self.jobs, self.event)
            with self.assertRaises(Blocked):
                github.ci_data(op, self.row, self.jobs, dict(self.event, number=11))

    def test_private_ci_caps_and_checkout_receipts_match_the_approved_workflow(self):
        text = (Path(__file__).resolve().parents[2] / WORKFLOW).read_text()
        self.assertIn("      - 'ae-private/*/integration'\n", text)
        for name, minutes in billing.workflow_limits(text.encode()).items():
            job = text.split("\n  " + name + ":\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("github.event.repository.private && startsWith(github.base_ref || github.ref_name, "
                          "'ae-private/') && " + str(minutes) + " || 360", job)
            self.assertIn("!github.event.created && !github.event.deleted && !github.event.forced", job)
            self.assertIn("AE checkout ${{ github.sha }} ${{ github.event_name }}", job)
            self.assertIn('test "$(git rev-parse --verify HEAD)" = "$GITHUB_SHA"', job)

    def test_public_repo_and_weak_protection_do_not_admit_a_write(self):
        with patch.object(github, "repo_api", return_value=dict(id=100, full_name="example/project", private=False)):
            with self.assertRaisesRegex(Blocked, "wrong-private-repository"):
                github.identity(self.ctx)
        rules = dict(enforce_admins=dict(enabled=True),
                     required_status_checks=dict(strict=True, checks=[dict(context=k, app_id=15368) for k in JOBS]))
        branch = dict(name=self.ctx.config["integration"], protected=True, commit=dict(sha="a" * 40))
        with patch.object(github, "repo_api", side_effect=[branch, rules]):
            github.protection(self.ctx, "a" * 40)
        rules["required_status_checks"]["strict"] = False
        with patch.object(github, "repo_api", side_effect=[branch, rules]), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        with patch.object(github, "repo_api", return_value=branch), self.assertRaises(Blocked):
            github.protection(self.ctx, "f" * 40)
        with patch.object(github, "repo_api", return_value=dict(branch, protected=False)), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        self.ctx.config["protection"] = "private-policy"
        with patch.object(github, "repo_api", return_value=branch), self.assertRaises(Blocked):
            github.protection(self.ctx, "a" * 40)
        with patch.object(github, "repo_api", return_value=dict(branch, protected=False)):
            github.protection(self.ctx, "a" * 40)

    def test_matching_ref_alone_cannot_resolve_a_lost_push(self):
        gh = object.__new__(github.Github)
        gh.config = self.ctx.config
        ref, zero, head = "refs/heads/" + self.ctx.config["branch"], "0" * 40, "c" * 40
        row = dict(ref=ref, before=zero, after=head, actor=dict(id=101), activity_type="branch_creation",
                   timestamp=iso(self.now), id=32)
        for rows in ([], [row, row], [dict(row, actor=dict(id=404))], [dict(row, ref="refs/heads/main")],
                     [dict(row, before="f" * 40)], [dict(row, timestamp=iso(self.now-1))]):
            with patch.object(gh, "get", return_value=rows), self.assertRaises(Blocked):
                gh.activity("branch_creation", ref, zero, head, self.now)
        with patch.object(gh, "get", return_value=[row]):
            self.assertEqual(gh.activity("branch_creation", ref, zero, head, self.now)["id"], 32)
        with patch.object(gh, "get", return_value=[row, dict(row, activity_type="push")]):
            with self.assertRaisesRegex(Blocked, "wrong-github-activity"):
                gh.activity("branch_creation", ref, zero, head, self.now)

    def test_default_old_pr_and_old_branch_cannot_be_write_targets(self):
        repo = dict(id=100, owner=dict(id=102), full_name="example/project", private=True, visibility="private",
                    archived=False, disabled=False, default_branch="trunk", allow_squash_merge=True,
                    delete_branch_on_merge=False)
        default = dict(name="trunk", commit=dict(sha="f" * 40))
        for changes in (dict(id=80), dict(owner=dict(id=103)), dict(private=False),
                        dict(default_branch=self.ctx.config["integration"]), dict(delete_branch_on_merge=True)):
            with patch.object(github, "repo_api", return_value=dict(repo, **changes)), self.assertRaises(Blocked):
                github.identity(self.ctx)
        with patch.object(github, "repo_api", side_effect=[repo, dict(default, commit=dict(sha="b"*40))]):
            with self.assertRaisesRegex(Blocked, "github-default-drift"):
                github.identity(self.ctx)
        # Empty refs alone do not establish that this prefix is new.
        for i in range(7):
            with patch.object(github, "repo_api", side_effect=[[]]*i + [[dict(number=88)]]), self.assertRaises(Blocked):
                github.vacant(self.ctx)
        with patch.object(github, "repo_api", return_value=[]):
            github.vacant(self.ctx)

    def test_push_guard_accepts_one_creation_and_nothing_else(self):
        branch, head = self.ctx.config["integration"], "c" * 40
        with tempfile.TemporaryDirectory() as tmp:
            hooks = Path(tmp)
            with self.assertRaises(Blocked):
                github.creation_guard(hooks, head, "trunk")
            github.creation_guard(hooks, head, branch)
            row = "HEAD " + head + " refs/heads/" + branch + " " + "0"*40 + "\n"
            env = dict(HOME=tmp, PATH="/usr/bin:/bin", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
            for raw in (row, "", row + row, row.replace(branch, "trunk"),
                        row.replace(head, "a"*40), row.replace("0"*40, "a"*40)):
                result = subprocess.run([hooks / "pre-push"], input=raw.encode(), cwd=tmp,
                                        env=env, capture_output=True, timeout=5)
                self.assertEqual(result.returncode == 0, raw == row)

    def test_push_must_be_the_actual_integration_event(self):
        ref = self.ctx.config["integration"]
        trigger = dict(event="push", ref="refs/heads/" + ref, before=self.event["base"],
                       repository="example/project", after="e"*40, tree=self.event["tree"])
        row = dict(self.row, event="push", head_sha=trigger["after"], head_branch=ref)
        self.assertEqual(github.validate_run(self.ctx, trigger, row, 77, self.now-1800), row["id"])
        for change in (dict(ref="refs/heads/main"), dict(ref="refs/heads/trunk"),
                       dict(before="b"*40), dict(after=self.event["head"])):
            with self.assertRaises(Blocked):
                github.validate_run(self.ctx, dict(trigger, **change), row, 77, self.now-1800)
        with self.assertRaises(Blocked):
            github.validate_run(self.ctx, trigger, self.row, 77, self.now-1800)


class SyntheticProviders:
    """Only imported by a disposable test checkout. All native entry points are intercepted."""
    def __init__(self, root, repo):
        self.root, self.repo = root, repo
        self.manifest = decode((root / "flow.json").read_bytes())
        self.c = self.manifest["control"]
        self.mail, self.tasks, self.shows, self.field = [], [], {}, {}
        self.actions, self.writes, self.dropped = [], [], False
        self.main = self.manifest["main"]
        self.branch = self.pr = self.merge = self.seeded = None
        self.events = []
        self.started = {}
        self.implementations = 0
        self.field_wake = []
        self.elapsed = 0

    def validate(self, configuration, site, actors):
        return (configuration == {"sample": "fixture"} and site["local"] == self.c["local"]
                and actors == self.c["field_actors"])

    def git(self, *args):
        return subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", *args], cwd=self.repo,
                              capture_output=True, text=True, check=True).stdout.strip()

    def perform(self, job):
        key = job.accepted["request"]
        assert key not in self.field
        action, scope, args = (job.request[k] for k in ("action", "scope", "arguments"))
        self.actions.append(action)
        at = int(time.time())
        target = self.manifest["intent"]["target"]
        if action == "preflight":
            data = dict(local=args["local"], target=target, available=self.c["capacity"], isolated=True, vacant=True,
                        observed_at=at)
        elif action == "provision":
            previous = self.manifest["intent"]["previous_release"]
            managed = {k: previous[k] for k in ("commit", "image")}
            self.before = dict(managed=managed, replicas=1, running=[dict(managed, id="local")],
                               target=target, evidence=sha("prior-live"), observed_at=at, challenge="initial")
            data = dict(local=args["local"], target=target, before=self.before, observed_at=at,
                        environment=sha("environment"), fixture=sha("fixture"))
        elif action == "build":
            self.artifact = data = dict(repository=target["repository"], commit=scope["candidate"],
                                        tree=scope["tree"], build=sha("build"), index=sha("index"),
                                        images={target["platform"]: sha("image")})
        elif action == "inspect-artifact":
            suite = decode((self.root / ("reviews-" + scope["round"][7:]) / "suite.json").read_bytes())
            self.order = o = dict(version=1, tool=scope["source"]["tool"], target=target,
                                  candidate=scope["candidate"], colima=scope["site"], start=scope["start"],
                                  suite=scope["suite"], image=sha("image"), cases=suite["cases"],
                                  environment=scope["environment"], fixture=scope["fixture"],
                                  previous_release=self.manifest["intent"]["previous_release"])
            data = dict(artifact=self.artifact, order=o)
        elif action == "observe":
            data = dict(live=dict(self.before, observed_at=at, evidence=sha("observation"),
                                  challenge=args["challenge"], build=dict(commit=scope["candidate"],
                                                                          image=scope["image"])),
                        export=dict(source="colima-capacity", local=self.c["local"], target=target,
                                    available=self.c["capacity"], environment=scope["environment"],
                                    evidence=sha("host-observation"), observed_at=at, challenge=args["challenge"]))
        elif action == "verify-local":
            orca.after(args["after"])
            data = dict(source="colima-inspect", order=scope["order"], local=self.c["local"],
                        plan=args["plan"], environment=scope["environment"], image=scope["image"],
                        platform=target["platform"], isolated=True, fixture=scope["fixture"],
                        running=True, observed_at=int(time.time()), evidence=sha("local-inspect"))
        elif action in private_order.POST_ACTIONS:
            assert self.events == [10, 11] and scope["integrated"] == self.main
            assert scope["image"] == self.artifact["images"][target["platform"]]
            subject = args["subject"]
            assert subject["index"] == self.artifact["index"] and subject["build_id"] == self.artifact["build"]
            prior = self.before["managed"]
            current = dict(commit=self.head, image=scope["image"])
            data = dict(subject=subject, observed_at=at)
            if action == "prepare-promotion":
                data.update(active=prior, candidate=current, available=self.c["capacity"], isolated=True)
            elif action == "promote":
                data.update(active=current)
            elif action == "inspect-promotion":
                data.update(active=current, ready=True, isolated=True,
                            checks=dict(visibility=dict(positive=sha("new-positive"), negative=sha("new-negative"),
                                                        side_effects=sha("new-side-effects"))))
            elif action == "restore":
                data.update(active=prior)
            elif action == "inspect-restore":
                data.update(active=prior, ready=True, isolated=True)
            elif action == "close":
                data.update(closed=True)
            else:
                assert action == "inspect-close"
                data.update(environment_absent=True, volume_absent=True, network_absent=True, others_unchanged=True)
        elif action == "assign":
            assert args["mode"] == "read"
            data = dict(instance=dict(id="sample-instance", order=scope["order"], image=scope["image"],
                                      suite=scope["suite"], fixture=self.order["fixture"],
                                      environment=self.order["environment"], evidence=sha("instance")))
        else:
            assert action == "measure" and "expect" not in args
            data = {k: args[k] for k in ("case", "step", "token", "instance")}
            actual = decode(self.git("show", scope["candidate"] + ":" + self.c["paths"][0]).encode())[args["step"]]
            data.update(outcome="observed", actual=actual, evidence=sha("measurement-" + args["step"]))
        source = folder(folder(job.root / "field") / key[7:]) / "original"
        put(source, ("result-" + key).encode())
        self.field[key] = dict(job.accepted, outcome="done", data=data, evidence=sha("result-" + key),
                               started_at=at, at=int(time.time()))
        if action == "promote":
            # Retain the start. The actual terminal receipt only appears after
            # four event waits, an interrupt and a restart of the same order.
            self.promoting = key
            self.field[key]["at"] = self.field[key]["data"]["observed_at"] = at + 930
            return None
        return self.field[key]

    def wait(self, job, seconds):
        assert job.request["action"] == "promote" and seconds == 300
        self.field_wake.append(job.accepted["request"])
        self.elapsed += min(960 - self.elapsed, seconds)
        if self.elapsed == 600:
            raise InterruptedError("lost event connection")

    def original(self, job):
        assert self.field_wake == [job.accepted["request"]] * len(self.field_wake)
        if self.elapsed < 930:
            return None
        return self.field[job.accepted["request"]]

    def verify(self, job):
        return self.field[job.accepted["request"]]

    def report(self, spec, role, index):
        if role == "implementation":
            self.implementations += 1
            assert self.git("rev-parse", "HEAD") == spec["parent"]
            assert bool(spec["findings"]) == (self.implementations == 2)
            (self.repo / "docs").mkdir(exist_ok=True)
            (self.repo / "docs/sample").write_bytes(wire(dict(owner=200, guest=403 if spec["findings"] else 200)))
            self.git("add", "docs/sample")
            self.git("commit", "-qm", "test(docs): change sample")
            self.head, self.tree = self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}")
            suite = dict(spec["oracle"], version=1, start=spec["start"], commit=self.head, tree=self.tree)
            return dict(subject=dict(commit=self.head, tree=self.tree, version=1, scope="application",
                                     tool=spec["tool"], criteria=sha256(wire(suite))),
                        request=spec["request"], verification="checked fixture")
        if role in ("first", "second"):
            assert "originals" not in spec and "findings" not in spec
            assert not list((self.root / ("reviews-" + spec["round"][7:])).glob("first.*"))
            findings = []
            if role == "first" and self.implementations == 1:
                findings = [dict(id="F1", ac="visibility", detail="guest status",
                                 evidence=dict(check="guest visibility", observed="guest was accepted"))]
            checks = dict(visibility=dict(check="review " + role, observed="read " + str(index),
                                          result="finding" if findings else "clear"))
            return dict(subject=spec["subject"], phase="independent", round=spec["round"],
                        checks=checks, findings=findings)
        if role == "validator":
            if spec["stage"] == "pre-merge":
                assert [r["data"]["actual"] for r in spec["receipts"]] == [200, 403]
            else:
                assert spec["stage"] == "promoted-site" and len(spec["receipts"]) == 1
                assert spec["promotion"]["data"]["active"] == spec["receipts"][0]["data"]["active"]
            return dict(request=spec["request"], subject=spec["subject"], round=spec["round"],
                        verdict="accept", acceptance=spec["acceptance"], measurements=spec["measurements"],
                        checks=dict(visibility=dict(positive=["owner"], negative=["guest"],
                                                    check="read statuses " + spec["stage"], observed="200 then 403",
                                                    side_effects="unchanged")))
        assert role == "judge" and spec["validation"]["verdict"] == "accept"
        return dict(request=spec["request"], subject=spec["subject"], decision=dict(
            subject=spec["subject"], round=spec["round"], reports=spec["reports"], at=int(time.time()),
            acceptance=spec["acceptance"], verdict="accept", evidence=dict(check="both reports",
                                                                           observed="two clear checks"),
            resolutions=[]))

    def call(self, ctx, verb, *args, data=None, **kwargs):
        if verb == "task-list":
            return dict(runId=self.c["run"], tasks=self.tasks)
        if verb == "worker-show":
            return self.shows[args[-1]]
        if verb == "check":
            self.shows[self.tasks[-1]["dispatch_id"]]["dispatch"]["status"] = "completed"
            self.tasks[-1]["status"] = "completed"
            return dict(messages=[self.mail[-1]])
        assert verb == "worker-start"
        task_spec = decode(data.splitlines()[-1])
        role = Path(task_spec["reportPath"]).name.split(".")[0]
        self.actions.append(role)
        record = self.c["workers"][role]
        assert args[args.index("--model") + 1] == record["model"]
        i = len(self.tasks) + 1
        at, run = int(time.time()), self.c["run"]
        dispatch, task = "ctx_sample" + str(i), "task_sample" + str(i)
        worker, inc = "structworker_" + uid(200 + i), "structured:" + uid(i)
        runtime = dict(source="admitted", model=record["model"], effort=record["effort"])
        report = self.report(task_spec, role, i)
        report.update(session=uid(i), taskId=task, dispatchId=dispatch,
                      at=report.get("decision", {}).get("at", int(time.time())))
        put(Path(task_spec["reportPath"]), wire(report))
        when = iso(int(time.time()))
        start = iso(at).replace("T", " ")[:-1]
        self.tasks.append(dict(id=task, run_id=run, dispatch_id=dispatch, status="dispatched",
                               assignee_handle=worker, created_by_run_generation=2,
                               task_title=args[args.index("--task-title")+1], spec=data.decode(),
                               created_at=start, completed_at=when))
        self.shows[dispatch] = dict(coordinatedFrom=None,
                                    dispatch=dict(id=dispatch, taskId=task, runId=run, status="dispatched",
                                     hostScope=dict(kind="local", hostId="local"),
                                     assigneeHandle=worker, processIncarnation=inc, dispatchedAt=start,
                                     completedAt=when),
                                    worker=dict(agentTerminalHandle=worker, dispatchId=dispatch,
                                                worktreeId=record["worktree"],
                                                startOptions=dict(agent=record["agent"], runtime=runtime)),
                                    terminalResource=dict(terminalHandle=worker, endpointIncarnation=inc,
                                                          worktreeId=record["worktree"]))
        self.mail.append(dict(type="worker_done", id="msg_" + str(i), from_handle=worker, run_id=run,
                              to_handle="run:" + run, created_at=when, payload=dict(taskId=task,
                              dispatchId=dispatch, outcome="succeeded", workerSettings=dict(runtime=runtime),
                              reportPath=task_spec["reportPath"])))
        if not self.dropped:
            self.dropped = True
            raise OSError("simulated lost launch response")
        return 0, {"ok": True}

    def inbox(self, ctx, program, argv):
        assert program == "orca" and argv[1] == "inbox"
        return SimpleNamespace(stdout=wire(dict(ok=True, result=dict(messages=self.mail))), returncode=0)

    def transfer(self, ctx, oid, *, branch=None):
        if branch == self.c["integration"]:
            assert oid == self.main and not self.seeded and not self.branch
            self.seeded = iso(int(time.time()))
            self.writes.append("seed")
            raise Blocked("native-read-unavailable")
        assert branch == self.c["branch"] and oid == self.head and not self.branch and self.seeded
        self.writes.append("push")
        self.branch = branch
        self.created = iso(int(time.time()))
        raise Blocked("native-read-unavailable")

    def run(self, number):
        pr = number == 10
        event = "pull_request" if pr else "push"
        when = self.started[number]
        row = dict(id=number, workflow_id=77, event=event, head_sha=self.head if pr else self.main,
                   head_branch=self.branch if pr else self.c["integration"], actor=dict(id=101),
                   triggering_actor=dict(id=101), repository=dict(id=100), head_repository=dict(id=100),
                   run_attempt=1, check_suite_id=number * 2, status="queued", path=WORKFLOW, pull_requests=[],
                   created_at=when, run_started_at=when)
        if number in self.events:
            row.update(status="completed", conclusion="success", updated_at=when)
        return row

    def wake(self, ctx, program, argv, timeout):
        assert program == "gh" and argv[:2] == ["run", "watch"]
        assert argv[3:] == ["--repo", self.manifest["scm"], "--interval", "45", "--compact", "--exit-status=false"]
        n = int(argv[2])
        self.events.append(n)
        # Cover both non-interactive displays. Neither supplies a CI receipt.
        if n == 10:
            output = "Run CI (10) has already completed with 'success'\n"
        else:
            output = (f"✓ {self.c['integration']} CI · {n}\nTriggered via push less than a minute ago\n\nJOBS\n"
                      + "".join(f"✓ {name} in 5s (ID {i})\n" for i, name in enumerate(sorted(JOBS), n*10))
                      + "\nANNOTATIONS\n! ordinary warning\nbackend: .github#1\n\n")
        return SimpleNamespace(returncode=0, stdout=output.encode(), stderr=b"")

    def api(self, ctx, endpoint, *, method="GET", data=None):
        base = "repos/" + self.manifest["scm"]
        if endpoint == "user":
            return dict(id=101)
        assert endpoint.startswith(base)
        path = endpoint[len(base):]
        if not path:
            return dict(id=100, owner=dict(id=102), full_name="example/project", private=True, visibility="private",
                        archived=False, disabled=False, default_branch="trunk", allow_squash_merge=True,
                        delete_branch_on_merge=False)
        if path == "/branches/trunk":
            assert method == "GET"
            return dict(name="trunk", protected=False, commit=dict(sha="f" * 40))
        target = "/branches/" + quote(self.c["integration"], safe="")
        if path == target:
            return dict(name=self.c["integration"], protected=True, commit=dict(sha=self.main))
        if path == target + "/protection":
            return dict(enforce_admins=dict(enabled=True),
                        required_status_checks=dict(strict=True, checks=[dict(context=k, app_id=15368) for k in JOBS]))
        if path.startswith("/git/matching-refs/heads/"):
            if not path.endswith("/candidate") and self.seeded:
                return [dict(ref="refs/heads/" + self.c["integration"], object=dict(type="commit", sha=self.main,
                             url="https://api.github.com/" + base + "/git/commits/" + self.main))]
            return ([dict(ref="refs/heads/" + self.branch, object=dict(type="commit", sha=self.head,
                     url="https://api.github.com/" + base + "/git/commits/" + self.head))]
                    if self.branch else [])
        if path.startswith("/activity?"):
            ref = parse_qs(path.split("?")[1])["ref"][0]
            if ref == "refs/heads/" + self.c["branch"]:
                if not self.branch:
                    return []
                return [dict(ref="refs/heads/" + self.branch, activity_type="branch_creation", id=50,
                             timestamp=self.created, actor=dict(id=101), before="0"*40, after=self.head)]
            assert ref == "refs/heads/" + self.c["integration"]
            if not self.seeded:
                return []
            created = dict(ref=ref, activity_type="branch_creation", id=49, timestamp=self.seeded,
                           actor=dict(id=101), before="0"*40, after=self.manifest["main"])
            if self.main == self.manifest["main"]:
                return [created]
            return [dict(ref=ref, activity_type="pr_merge", id=51, timestamp=self.started[11],
                         actor=dict(id=101), before=self.manifest["main"], after=self.main), created]
        if path.startswith("/git/commits/"):
            oid = path.rsplit("/", 1)[1]
            tree, parents = github.revision(self.repo, oid)
            return dict(sha=oid, tree=dict(sha=tree), parents=[dict(sha=p) for p in parents],
                        message=self.git("show", "-s", "--format=%B", oid))
        if path.startswith("/pulls?"):
            query = parse_qs(path.split("?")[1])
            matches = (query.get("head") == [self.manifest["scm"].split("/")[0] + ":" + self.c["branch"]]
                       or query.get("base") == [self.c["integration"]])
            return [self.pr] if self.pr and matches else []
        if path == "/pulls":
            assert method == "POST" and self.branch == data["head"] and data["base"] == self.c["integration"]
            assert all(value in data["body"] for value in (self.head, self.tree, self.manifest["source"]["tool"],
                                                           self.manifest["source"]["criteria"]))
            self.writes.append("pr")
            self.merge = self.git("commit-tree", self.tree, "-p", self.main, "-p", self.head, "-m", "PR")
            self.started[10] = iso(int(time.time()))
            self.pr = dict(id=909, number=5, state="open", draft=False, merged=False, body=data["body"],
                           user=dict(id=101), head=dict(sha=self.head, repo=dict(id=self.c["repository_id"]), ref=self.branch),
                           base=dict(sha=self.main, ref=self.c["integration"], repo=dict(id=self.c["repository_id"])),
                           auto_merge=None, title=data["title"], merge_commit_sha=self.merge,
                           created_at=self.started[10],
                           mergeable=True, mergeable_state="clean")
            raise Blocked("native-read-unavailable")
        if path == "/pulls/5":
            return self.pr
        if path == "/pulls/5/merge":
            assert method == "PUT" and data["sha"] == self.head and self.events == [10]
            self.writes.append("merge")
            self.main = self.git("commit-tree", self.tree, "-p", self.main, "-m", data["commit_title"],
                                 "-m", data["commit_message"])
            self.started[11] = iso(int(time.time()))
            self.pr.update(state="closed", merged=True, merge_commit_sha=self.main,
                           merged_by=dict(id=101), merged_at=self.started[11])
            raise Blocked("native-read-unavailable")
        if path.startswith("/actions/runs?"):
            return dict(total_count=1, workflow_runs=[self.run(10 if "pull_request" in path else 11)])
        assert path.startswith("/actions/runs/")
        n = int(path.split("/")[3])
        row = self.run(n)
        if "/jobs?" not in path:
            return row
        prefix = self.merge + " pull_request 5 " if n == 10 else self.main + " push 0 "
        label = "AE checkout " + prefix + self.manifest["main"] + " " + row["head_sha"]
        return dict(total_count=4, jobs=[dict(name=k, id=i, run_id=n, run_attempt=1, status="completed",
                    labels=["ubuntu-latest"], runner_group_name="GitHub Actions",
                    conclusion="success", head_branch=row["head_branch"], head_sha=row["head_sha"],
                    started_at=row["created_at"], completed_at=row["updated_at"],
                    steps=[dict(name=label, status="completed", conclusion="success")])
                    for i, k in enumerate(sorted(JOBS), n*10)])


def exercise(root, repo, anchor, approval, *, providers=SyntheticProviders, signers=None):
    """In-process doubles exist only in this test's unnetworked subprocess."""
    os.umask(0o077)
    assert os.environ["GIT_ALLOW_PROTOCOL"] == ""
    root, repo = Path(root), Path(repo)
    s = providers(root, repo)
    exposed = signers is not None
    adapter, authority = controller.adapter, controller.authority
    parent_pid = os.getpid()

    def lose_ack(ctx, message):
        answer = adapter(ctx, message)
        if message["op"] == "perform" and message["request"]["action"] == "preflight":
            os._exit(0)  # after durable acceptance, before the first response byte
        return answer

    def lose_seal(ctx, message):
        answer = authority(ctx, message)
        if message["op"] == "seal" and not (root / "lost-seal").exists():
            put(root / "lost-seal", wire(answer))
            os._exit(0)
        return answer

    # Both natural triggers start queued. After a clean watch the PR detail
    # arrives first. Lose the push detail so its next list completes first.
    queued, woken, listed = {}, {}, {}

    def completion(ctx, row):
        paths = [p for p in (ctx.home / "jobs").glob("*/run.json")
                 if decode(p.read_bytes())["id"] == row["id"]]
        path, = paths
        run = decode(path.read_bytes())
        assert all(run[k] == row[k] for k in ("id", "event", "head_sha", "workflow_id", "run_attempt"))
        original = path.with_name("completed.json")
        if not original.exists():
            return None
        fields = ("status", "conclusion", "created_at", "run_started_at", "updated_at")
        expected = dict(run, **{k: row[k] for k in fields})
        assert original.read_bytes() == wire(expected)
        return expected

    def github_transfer(ctx, oid, *, issue=None, **kw):
        if kw.get("branch") is not None:
            issue()
        return s.transfer(ctx, oid, **kw)

    merge_delay = 0

    def github_read(ctx, endpoint, **kw):
        nonlocal merge_delay
        if kw.get("method", "GET") != "GET" and endpoint != "graphql":
            kw.pop("issue")()
            if kw["method"] == "PUT":
                # Both complete chains lose the response after one timely
                # PUT. Its original reaches GitHub completion past the permit.
                assert merge_delay == 0
                merge_delay = 300
        rows = s.api(ctx, endpoint, **kw)
        if os.getpid() == parent_pid and "/actions/runs?" in endpoint and rows["workflow_runs"]:
            row, = rows["workflow_runs"]
            n = row["id"]
            if row["status"] == "queued":
                assert n not in queued
                queued[n] = row
            elif n not in listed:
                assert row == woken[n] and row["status"] == "completed"
                # A returned detail must already be pinned before the next
                # list. A lost response cannot have created a completion.
                assert (completion(ctx, row) is not None) == (n == 10)
                listed[n] = row
        if (os.getpid() == parent_pid and endpoint.endswith(("/actions/runs/10", "/actions/runs/11"))
                and rows["status"] == "completed"):
            n = rows["id"]
            if n not in listed:
                assert n in queued and n in s.events and n not in woken and completion(ctx, rows) is None
                woken[n] = rows
                if n == 11:
                    raise Blocked("native-read-unavailable")
                return rows
            # In both lanes lose the first detail after the completed
            # list. Check the exact original before allowing that GET.
            delayed = root / ("lagging-detail-" + str(n))
            if not delayed.exists():
                assert listed[n] == rows and completion(ctx, rows)["updated_at"] == rows["updated_at"]
                put(delayed, wire(rows))
                raise Blocked("native-read-unavailable")
        # The pre-merge check re-reads an already completed run before it
        # can issue the merge. An empty replica cannot authorize a write.
        seen, waiting = root / "checked-pr-jobs", root / "lagging-pr-run"
        if os.getpid() == parent_pid and "/actions/runs/10/jobs?" in endpoint and not seen.exists():
            put(seen, wire(rows))
        if (os.getpid() == parent_pid and "/actions/runs?" in endpoint and "event=pull_request" in endpoint
                and seen.exists() and not waiting.exists()):
            assert s.writes == ["seed", "push", "pr"]
            put(waiting, wire(rows))
            return dict(total_count=0, workflow_runs=[])
        # The executor already saw both rows. The independent verification
        # can reach an older replica. It must wait outside flow and not write.
        lag = root / "lagging-activity"
        if (os.getpid() != parent_pid and "/activity?" in endpoint and len(rows) == 2
                and rows[0]["activity_type"] == "pr_merge" and not lag.exists()):
            put(lag, wire(rows[0]))
            return rows[1:]
        return rows
    args = SimpleNamespace(order=root / "flow.json", state=root / "state", repo=repo, anchor=anchor,
                           grant=approval, resume=False, status=False, timeout=180, max_steps=64,
                           head=None, authority_fd=None, adapter_fd=None, record=None, seal=None,
                           public_rehearsal=signers)
    with ExitStack() as stack:
        wall_clock = time.time
        stack.enter_context(patch.object(time, "time", lambda: wall_clock() + s.elapsed + merge_delay))
        for module, name, value in (
                (controller, "adapter", lose_ack), (controller, "authority", lose_seal),
                (orca.Orca, "preflight", staticmethod(lambda ctx: None)),
                (orca, "binding", lambda ctx: None), (orca, "placement", lambda ctx, role: (repo, "id:sample")),
                (orca, "call", s.call), (orca, "invoke", s.inbox), (github, "api", github_read),
                (github, "transfer", github_transfer), (github, "invoke", s.wake),
                (controller, "field_adapter", lambda: s), (operations, "field_adapter", lambda: s)):
            stack.enter_context(patch.object(module, name, value))
        if not exposed:
            stack.enter_context(patch.object(github.Github, "preflight", staticmethod(github.vacant)))
        try:
            controller.control(args)
            raise AssertionError("executor interruption did not stop")
        except Blocked as error:
            print("stop", error.reason, error.details.get("stage"), flush=True)
            assert error.reason == "invalid-input-or-unavailable" and error.details["stage"] == "implement"
        args.resume = True
        args.status = True
        status = controller.control(args)
        assert status["pending"] == "original" and "request" not in status
        args.status = False
        try:
            controller.control(args)
            raise AssertionError("promotion interruption did not stop")
        except Blocked as error:
            assert error.reason == "invalid-input-or-unavailable" and error.details["stage"] == "promote", error
            assert s.elapsed == 600
            assert ("request_hash" not in error.details if exposed else error.details["request_hash"] == s.promoting)
        try:
            result = controller.control(args)
        except Blocked as error:
            print("unexpected stop", error.reason, error.details.get("stage"), flush=True)
            raise
        assert result["integrated"] == s.main and result["protection"] == s.c["protection"]
        if exposed:
            assert result["result"] == "public-rehearsal-restored-and-closed"
            assert not {"head", "order", "image", "receipts", "grant", "controller", "request_hash"} & result.keys()
        else:
            assert result["result"] == "private-restored-and-closed"
            assert result["integration_ref"] == fingerprint(s.c["integration"])
        assert result["candidate"] == s.head and s.head != s.main
        assert s.events == [10, 11] and s.writes == ["seed", "push", "pr", "merge"]
        assert list(queued) == list(woken) == list(listed) == s.events
        assert [decode((root / ("lagging-detail-" + str(n))).read_bytes())["event"]
                for n in s.events] == ["pull_request", "push"]
        assert decode((root / "lagging-activity").read_bytes())["after"] == s.main
        assert decode((root / "lagging-pr-run").read_bytes())["workflow_runs"][0]["id"] == 10
        assert s.field_wake == [s.promoting] * 4 and s.elapsed == 960
        assert s.actions == ["preflight", "provision", "implementation", "first", "second",
                             "implementation", "first", "second", "build", "inspect-artifact",
                             "observe", "verify-local", "assign", "measure", "assign", "measure", "validator", "judge",
                             "prepare-promotion", "promote", "inspect-promotion", "validator", "restore",
                             "inspect-restore", "close", "inspect-close"]
        replay = controller.control(args)
        if exposed:
            assert replay["integrated"] == result["integrated"]
        else:
            assert replay["head"] == result["head"] and replay["controller"] == result["controller"]
        assert len(s.tasks) == 9 and s.writes == ["seed", "push", "pr", "merge"]
        with locked(args.state / "flow") as log:
            expected = ["preflight", "provision", "implement", "freeze", "review-first", "review-second",
                        "share-reviews", "repair", "freeze", "review-first", "review-second", "share-reviews",
                        "build", "inspect-artifact", "observe", "verify-local", "assign", "measure", "assign", "measure",
                        "independent-check", "adjudicate", "seed-integration", "push-branch", "open-pr", "pr-ci",
                        "integrate", "read-main", "main-ci", "prepare-promotion", "promote", "inspect-promotion",
                        "independent-site-check", "restore", "inspect-restore", "close", "inspect-close"]
            requests = [e["data"] for e in log.events if e["action"] == "request"]
            assert [r["action"] for r in requests] == expected
            for name in ("sent", "accepted", "received"):
                keys = [e["data"]["request"] for e in log.events if e["action"] == name]
                assert keys == [fingerprint(r) for r in requests]
            received, = [e for e in log.events if e["action"] == "received" and e["data"]["request"] == s.promoting]
            assert received["data"]["at"] == received["data"]["started_at"] + 930
            assert 30 <= received["at"] - received["data"]["at"] <= 300
            assert all(e["data"]["method"] == "policy" for e in log.events if e["action"] == "sent")
            merge = fingerprint(requests[expected.index("integrate")])
            expiry, = [e["data"]["expires_at"] for e in log.events
                       if e["action"] == "sent" and e["data"]["request"] == merge]
        with locked(root / "native" / "authority") as authority_log, locked(root / "native" / "executor") as exe:
            seals = [e for e in authority_log.events if e["action"] == "sealed"]
            terminals = [e["data"]["value"] for e in exe.events if e["action"] == "terminal"]
            assert len(seals) == len(terminals) == len(requests)
            started, = [e["at"] for e in exe.events if e["action"] == "issued" and e["data"]["request"] == merge]
            landed, = [r for r in terminals if r["request"] == merge]
            assert started == landed["started_at"] < expiry <= landed["at"] == github.timestamp(s.pr["merged_at"])
            for i, (receipt, seal) in enumerate(zip(terminals, seals)):
                assert seal["data"] == operations.seal_record(receipt, seal["at"])
                if "worker" in receipt:
                    raw = receipt["data"]["source"]
                    source = seal["data"]["source"]
                    assert receipt["at"] <= raw["received_at"] <= source["sealed_at"] == seal["at"]
                    assert "received_at" not in source and "sealed_at" not in raw
                    role = private_order.WORKERS[requests[i]["action"]]
                    if role in ("first", "second", "validator") and requests[i]["action"] != "independent-site-check":
                        path = root / ("reviews-" + requests[i]["scope"]["round"][7:])
                        if role != "validator":
                            assert decode((path / "shared.json").read_bytes())["sources"][role] == source
                        if (path / "index.json").exists():
                            index = decode((path / "index.json").read_bytes())
                            assert (index["validator"] if role == "validator" else index["sources"][role]) == source
                if "worker" in receipt or requests[i]["action"] == "share-reviews":
                    assert seals[i-1]["at"] < receipt["started_at"]
        with locked(args.state / "v1") as log:
            assert [e["action"] for e in log.events] == ["start", "consume", "plan", "colima-ready",
                                                        "claim", "finish", "claim", "finish"]
        print("synthetic-chain-complete", flush=True)


def refused_control(root, repo, anchor, grant, mode):
    """One preflight, never provision. Exercise the real two peers and flow journal."""
    assert os.environ["GIT_ALLOW_PROTOCOL"] == ""
    os.umask(0o077)
    root, repo = Path(root), Path(repo)
    def record(action):
        with (root / "calls").open("ab") as calls:
            calls.write(action.encode() + b"\n")

    class Provider(SyntheticProviders):
        def perform(self, job):
            record(job.request["action"])
            assert job.request["action"] == "preflight"
            return super().perform(job)

        def verify(self, job):
            record("verify")
            if mode == "start":
                raise Blocked("github-auth")
            # On restart even a byte-identical successful response cannot be used.
            return decode((root / "native/jobs" / job.accepted["request"][7:] / "field-receipt.json").read_bytes())

    original = controller.authority
    def drop_refusal(ctx, request):
        try:
            return original(ctx, request)
        except Blocked as error:
            if error.reason == "github-auth" and request["op"] == "seal":
                os._exit(73)  # the driver will see a closed channel
            raise

    provider = Provider(root, repo)
    args = SimpleNamespace(order=root / "flow.json", state=root / "state", repo=repo, anchor=anchor,
                           grant=grant, resume=mode == "resume", status=mode == "status", timeout=30,
                           max_steps=2, head=None, authority_fd=None, adapter_fd=None, record=None, seal=None)
    with patch.object(controller, "authority", drop_refusal), patch.object(orca, "binding", lambda ctx: None), \
            patch.object(orca.Orca, "preflight", staticmethod(lambda ctx: None)), \
            patch.object(github.Github, "preflight", staticmethod(lambda ctx: None)), \
            patch.object(controller, "field_adapter", lambda: provider), \
            patch.object(operations, "field_adapter", lambda: provider):
        if args.status:
            status = controller.control(args)
            assert status["stage"] == "preflight" and status["pending"] == "original"
        else:
            try:
                controller.control(args)
            except Blocked as error:
                assert error.reason == "github-auth", error.reason
            else:
                raise AssertionError("admitted an explicitly refused preflight")


class ControllerChain(unittest.TestCase):
    def test_private_chain_repair_launch_loss_merge_loss_and_terminal_replay(self):
        self.chain()

    def prepare_order(self, public_setup=None):
        sample = existing.LocalChain()
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        root, c = sample.root, config()
        c["binaries"]["git"] = sha256((sample.app.bin / "git").read_bytes())
        requirement = dict(description="Verify visibility of a synthetic fixture",
                           oracle=dict(executor=sha("example-executor"),
                           requirements=dict(visibility=dict(expect="guest denied", positive=["owner"],
                                                             negative=["guest"])),
                           cases=[dict(id=k, steps=[step(k, n)]) for k, n in (("owner", 200), ("guest", 403))]))
        c["requirement"] = existing.put(root / "requirement.json", requirement)
        c["field"] = existing.put(root / "field.json", dict(sample="fixture"))
        sample.manifest["intent"]["target"]["context"] = c["local"]["name"]
        sample.old["target"] = sample.manifest["intent"]["target"]
        previous = sample.manifest["intent"]["previous_release"]
        previous["target"] = sample.old["target"]
        previous["evidence"] = existing.put(root / "previous.json", sample.old)
        order = dict(sample.manifest, lane="private", control=c, before=None)
        if public_setup:
            return public_setup(self, sample, order)
        anchor = existing.put(root / "flow.json", order)
        policy = grant(order, anchor)
        index = isolation(policy)
        for k, record in investigations(index).items():
            if k == "billing":
                for name, body in billing_sources(record, index).items():
                    put(root / name, body)
            index["originals"][k] = existing.put(root / ("isolation-" + k + ".json"), record)
        policy["isolation"] = existing.put(root / "isolation.json", index)
        approved = existing.put(root / "grant.json", policy)
        return sample, anchor, approved

    def test_refusal_survives_lost_reply_status_and_resume_in_fresh_interpreters(self):
        sample, anchor, approved = self.prepare_order()
        root = sample.root
        script = ("import sys; sys.path.insert(0,sys.argv[1]);"
                  "from test_delivery_controller import refused_control;refused_control(*sys.argv[2:])")
        first = None
        for mode in ("start", "status", "resume"):
            command = [sys.executable, "-IBS", "-c", script, sample.tools.repo / "deploy/test",
                       root, sample.app.repo, anchor, approved, mode]
            run = subprocess.run(command, cwd=root, env=sample.app.env, stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=45)
            self.assertEqual(run.returncode, 0, (mode, run.stdout, run.stderr))
            self.assertEqual((root / "calls").read_text().splitlines(), ["preflight", "verify"])
            with locked(root / "native/authority") as auth, locked(root / "native/driver") as log:
                self.assertEqual([e["action"] for e in auth.events], ["open", "approved", "refused"])
                self.assertEqual([e["action"] for e in log.events], ["open", "advance", "waiting", "advance", "stop"])
                self.assertEqual(log.events[-1]["data"]["reason"], "github-auth")
            with locked(root / "state/flow") as flow:
                self.assertNotIn("received", [e["action"] for e in flow.events])
                self.assertEqual(sum(e["action"] == "accepted" for e in flow.events), 1)
            snapshot = {p: sha256(p.read_bytes()) for p in root.rglob("*") if p.is_file()}
            if first is None:
                first = snapshot
            self.assertEqual(snapshot, first)

    def chain(self, public_setup=None):
        prepared = ControllerChain.prepare_order(self, public_setup)
        if public_setup:
            return prepared
        sample, anchor, approved = prepared
        root = sample.root
        script = ("import sys; sys.path.insert(0,sys.argv[1]);"
                  "from test_delivery_controller import exercise;exercise(*sys.argv[2:])")
        command = [sys.executable, "-IBS", "-c", script, sample.tools.repo / "deploy/test",
                   root, sample.app.repo, anchor, approved]
        run = subprocess.run(command, cwd=root, env=sample.app.env, stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=360)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertIn(b"synthetic-chain-complete", run.stdout)
