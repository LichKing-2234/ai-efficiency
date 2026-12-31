"""Offline public-lane checks. No actual GitHub ref, worker, site or account is used."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, quote

from delivery_support import sha
from delivery import github, operations, private_order, public_baseline as baseline, public_order as public
from delivery import public_workflows
from delivery.common import Blocked, decode, fingerprint, sha256, tool_version
from delivery.flow import wire
from delivery.private_order import JOBS, WORKFLOW, put
import test_delivery_controller as fixtures


def artifact(arch="arm64"):
    image = wire(dict(schemaVersion=2, config=dict(digest=sha("sample-config")), layers=[]))
    index = wire(dict(schemaVersion=2, manifests=[dict(platform=dict(os="linux", architecture=arch),
                                                       size=len(image), digest=sha256(image))]))
    return index, image


def build_log(index):
    return b"".join(b"2026-01-01T00:00:00.1234567Z " + line + b"\n"
                    for line in [b"##[group]Digest", index.encode(), b"##[endgroup]"])


def configuration(c):
    c.update(version=2, repository_id=public.REPOSITORY_ID,
             branch="ae-rehearsal/isolated-sample-01/candidate",
             integration="ae-rehearsal/isolated-sample-01/integration",
             default=dict(ref="main", commit="f"*40), protection="public-exclusive",
             paths=["frontend/src/sample.ts"],
             red=dict(index=sha256(artifact()[0]), case="guest", step="guest", defect=200),
             budget=dict(workflow=c["budget"]["workflow"], workflow_id=77,
                         runner="ubuntu-latest", additional_microusd=0))
    return c


def inventory():
    rows = [dict(id=77, path=WORKFLOW, state="active"),
            dict(id=79, path="dynamic/example", state="active")]
    hooks = [dict(id=51, updated_at=fixtures.iso(1700000000), active=True, events=["pull_request", "push"])]
    return rows, hooks


def external_apps(index, scope, files=None):
    rows, hooks = inventory()
    def effect(group, ref, platform):
        projection = dict(mode="platform-notification" if platform else "passive-retention",
                          receiver="github.com" if platform else sha("existing-public-stats"),
                          purpose="notify-subscribers" if platform else "public-pr-statistics",
                          events=["pull_request.opened", "pull_request.closed-merged"])
        expected = dict(projection, scope=scope, inspector=index["inspector"], group=group, id=ref,
                        at=index["checked_at"], through=index["expires_at"])
        for kind in ("behavior", "cost"):
            if kind == "behavior":
                source = "github.com" if platform else "receiver-policy"
                facts = dict(effective_since=index["checked_at"]-3600, configuration=sha(group+"-configuration"),
                             payload="public-pr-metadata", writes=["notification" if platform else "public-event-record"],
                             business_writes=[], follow_ups=[], other_events=[])
            else:
                source = "billing"
                facts = dict(account=sha(group+"-account"), tariff=sha(group+"-tariff"),
                             additional_microusd=0, paid_actions=[])
            raw = wire(dict(expected, source=source, reference="sample-"+group+"-"+kind, facts=facts))
            if files is not None:
                files[f"isolation-{group}-{ref}-{kind}.evidence"] = raw
            projection[kind] = sha256(raw)
        return projection
    return dict(scope=scope, inspector=index["inspector"], at=index["checked_at"], through=index["expires_at"],
                workflows=rows, hooks=hooks, effects=dict(workflows={"79": "not-applicable"},
                hooks={"51": effect("hooks", "51", False)}, applications={}, organization_hooks={},
                platform=dict(notifications=effect("platform", "notifications", True))))


def projections(index, scope=None):
    rows, hooks = inventory()
    return dict(idle=dict(refs=[index["branch"], index["integration"]], competing_writers=[],
                          competing_runs=[], retargeters=[], exclusive_actor=101, through=index["expires_at"]),
                applications=dict(reviewed_events=list(public.EVENTS),
                                  shared_writes=["hooks/51", "platform/notifications"], paid_reviews=False,
                                  workflows=fingerprint(rows),
                                  hooks=fingerprint(hooks), external_apps=sha256(wire(external_apps(index, scope)))),
                billing=dict(repository_id=public.REPOSITORY_ID, visibility="public", runner="ubuntu-latest",
                             storage_microusd=0, compute_microusd=0, other_microusd=0))


def signer(home):
    """A disposable, test-only signer. Do not read config, keychains or agents."""
    env = {"HOME": str(home), "LC_ALL": "C"}
    key = home / "test-only"
    subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "sample", "-f", key],
                   cwd=home, env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL)
    trusted = home / "signers"
    put(trusted, b"ae-rehearsal " + b" ".join(key.with_suffix(".pub").read_bytes().split()[:2]) + b"\n")
    def sign(data):
        return subprocess.run(["/usr/bin/ssh-keygen", "-Y", "sign", "-f", key, "-n", "ae-public-rehearsal-v1"],
                              input=data, cwd=home, env=env, check=True, capture_output=True).stdout
    return trusted, sign


def public_identity():
    creator = dict(NAME="AE Rehearsal", EMAIL="ae-rehearsal@example.org", DATE=str(int(time.time())) + " +0000")
    return {"GIT_" + role + "_" + key: value for role in ("AUTHOR", "COMMITTER") for key, value in creator.items()}


class Providers(fixtures.SyntheticProviders):
    def wake(self, ctx, program, argv, timeout=None):
        if argv[0] == "api":
            assert program == "gh" and argv[-1] == ("repos/" + public.REPOSITORY +
                                                    "/actions/jobs/" + str(baseline.JOB) + "/logs")
            return SimpleNamespace(returncode=0, stdout=build_log(self.c["red"]["index"]))
        return super().wake(ctx, program, argv, timeout)

    def perform(self, job):
        result = super().perform(job)
        action, scope, args = (job.request[k] for k in ("action", "scope", "arguments"))
        if action not in baseline.ACTIONS:
            return result
        approved = args["baseline"]
        assert "defect" not in approved and "expect" not in approved
        source = job.root / "field" / job.accepted["request"][7:]
        data = result["data"]
        if action == "preflight":
            index, image = artifact()
            put(source / "previous-index.oci", index)
            put(source / "previous-manifest.oci", image)
            data.update(baseline=approved)
        if action in baseline.PHASES:
            site = data if action == "provision" else scope
            active = data["active"] if action != "provision" else data["before"]["managed"]
            current = decode(self.git("show", active["commit"] + ":" + self.c["paths"][0]).encode())
            actual = current[approved["step"]]
            raw = observations(job.accepted, site, approved, data["observed_at"], actual)
            if action == "inspect-promotion":
                raw["runtime"].update(active, index=scope["index"])
                del raw["runtime"]["configuration"]
            data["comparison"] = dict(actual=actual)
            for key, record in raw.items():
                put(source / (key + ".json"), wire(record))
                data["comparison"][key] = sha256(wire(record))
            # Demonstrate an interrupted red observation reattaching to
            # this operation. Neither provision nor the probe may repeat.
            if action == "provision":
                raise Blocked("native-read-unavailable")
        return result

    def original(self, job):
        if job.request["action"] == "provision":
            return self.field[job.accepted["request"]]
        return super().original(job)

    def report(self, spec, role, index):
        if role != "implementation":
            report = super().report(spec, role, index)
            if role == "validator":
                assert spec["baseline"]["data"]["comparison"]["actual"] == 200
                if spec["stage"] == "promoted-site":
                    assert spec["receipts"][0]["data"]["comparison"]["actual"] == 403
            if role in ("first", "second", "judge"):
                assert spec["publication"]["commit"] == self.head and spec["publication"]["tree"] == self.tree
            if role == "judge":
                report.update(publication=spec["publication"])
            return report
        self.implementations += 1
        assert self.git("rev-parse", "HEAD") == (spec["previous"] or spec["parent"])
        assert spec["parent"] == self.main and spec["identity"] == public.IDENTITY
        assert bool(spec["findings"]) == (self.implementations == 2)
        path = self.repo / self.c["paths"][0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(wire(dict(owner=200, guest=403 if spec["findings"] else 200, attempted=True)))
        self.git("add", self.c["paths"][0])
        self.tree = self.git("write-tree")
        with patch.dict(os.environ, public_identity()):
            self.head = self.git("commit-tree", self.tree, "-p", self.main, "-m", spec["message"])
        self.git("checkout", "-q", "--detach", self.head)
        suite = dict(spec["oracle"], version=1, start=spec["start"], commit=self.head, tree=self.tree)
        return dict(subject=dict(commit=self.head, tree=self.tree, version=1, scope="application",
                                 tool=spec["tool"], criteria=sha256(wire(suite))),
                    request=spec["request"], verification="checked fixture")

    def transfer(self, ctx, oid, *, branch=None, inspect=False):
        if inspect:
            assert branch is None and oid == self.c["default"]["commit"]
            return
        return super().transfer(ctx, oid, branch=branch)

    def run(self, number):
        row = super().run(number)
        row.update(repository=dict(id=self.c["repository_id"]), head_repository=dict(id=self.c["repository_id"]))
        if number == 10:
            row.update(pull_requests=[dict(number=5, head=dict(ref=self.branch, sha=self.head),
                                            base=dict(ref=self.c["integration"], sha=self.manifest["main"]))])
        return row

    def api(self, ctx, endpoint, *, method="GET", data=None):
        if endpoint == "graphql":
            assert method == "POST" and data["query"].startswith("query ")
            return dict(data=dict(repository=dict(databaseId=self.c["repository_id"], branchProtectionRules=dict(
                totalCount=1, nodes=[dict(pattern="main")]))))
        if endpoint == "user":
            return super().api(ctx, endpoint)
        prefix = "repos/" + public.REPOSITORY
        assert endpoint.startswith(prefix)
        path = endpoint[len(prefix):]
        origin = dict(head_sha=public.RED, head_branch=baseline.TAG,
                      run_attempt=1, status="completed", conclusion="success")
        if path == "/actions/runs/" + str(baseline.RUN):
            return dict(origin, id=baseline.RUN, event="push", path=".github/workflows/release.yml",
                        repository=dict(id=public.REPOSITORY_ID), head_repository=dict(id=public.REPOSITORY_ID))
        if path == "/actions/jobs/" + str(baseline.JOB):
            return dict(origin, id=baseline.JOB, run_id=baseline.RUN, name="release / GHCR image",
                        steps=[dict(name="Build and push GHCR image", status="completed", conclusion="success")])
        if not path:
            return dict(id=self.c["repository_id"], owner=dict(id=102), private=False, visibility="public",
                        full_name=public.REPOSITORY, archived=False, disabled=False, default_branch="main",
                        allow_auto_merge=False, allow_squash_merge=True, delete_branch_on_merge=False)
        if path == "/branches/main":
            return dict(name="main", protected=True, commit=dict(sha=self.c["default"]["commit"]))
        if path == "/git/commits/" + self.c["default"]["commit"]:
            return dict(sha=self.c["default"]["commit"], tree=dict(sha=self.manifest["source"]["tree"]))
        if path == "/branches/main/protection":
            return dict(enforce_admins=dict(enabled=True), allow_force_pushes=dict(enabled=False),
                        allow_deletions=dict(enabled=False), required_status_checks=dict(
                            strict=False, checks=[dict(context=k, app_id=15368) for k in JOBS]))
        if path.startswith("/rules/branches/"):
            return []
        if path == "/actions/workflows?per_page=100":
            return dict(total_count=len(inventory()[0]), workflows=inventory()[0])
        if path == "/hooks?per_page=100":
            return inventory()[1]
        if path.startswith("/actions/runs?") and parse_qs(path.split("?")[1])["per_page"] == ["1"]:
            ref = parse_qs(path.split("?")[1])["branch"][0]
            assert ref in (self.c["branch"], self.c["integration"])
            return dict(total_count=0, workflow_runs=[])
        if path == "/branches/" + quote(self.c["integration"], safe=""):
            return dict(name=self.c["integration"], protected=False, commit=dict(sha=self.main))
        if path == "/branches/" + quote(self.c["branch"], safe=""):
            return dict(name=self.c["branch"], protected=False, commit=dict(sha=self.head))
        if method != "GET":
            assert path in ("/pulls", "/pulls/5/merge")
            for secret in (ctx.anchor, ctx.grant, self.manifest["id"], str(ctx.root), "AE integration",
                           self.artifact["images"][ctx.order["intent"]["target"]["platform"]]):
                assert secret not in str(data)
            if path == "/pulls/5/merge":
                assert data == dict(sha=self.head, merge_method="squash", commit_title=public.TITLE,
                                    commit_message="Rehearsal PR 5\nCandidate " + self.head)
        result = super().api(ctx, endpoint, method=method, data=data)
        if "/jobs?" in path:
            for job in result["jobs"]:
                job["steps"].extend(dict(name=name, status="completed", conclusion="success")
                                    for name in public.CHECKS[job["name"]])
        return result


def observations(accepted, site, approved, at, actual):
    shared = dict(request=accepted["request"], operation=accepted["operation"], at=at,
                  environment=site["environment"], fixture=site["fixture"], instance=sha("isolated instance"))
    return dict(runtime=dict(shared, source="colima-inspect",
                             **{k: approved[k] for k in ("platform", "commit", "index", "image", "configuration")}),
                probe=dict(shared, source="read-only-probe", actual=actual,
                           **{k: approved[k] for k in ("case", "step", "executor")}),
                saves=dict(shared, source="business-save-audit", since=at, attempts=0, committed=0,
                           before=sha("unchanged state"), after=sha("unchanged state")))


@contextmanager
def synthetic_red(red, tree):
    # One synthetic anchor throughout the legacy equality path.
    with ExitStack() as stack:
        for module in (github, public, public_workflows):
            stack.enter_context(patch.object(module, "RED", red))
            stack.enter_context(patch.object(module, "RED_TREE", tree))
        yield


def exercise(root, repo, anchor, approval, signers):
    # The synthetic red commit has no relation to a live repository. Only
    # this isolated test changes the pinned IDs and external providers.
    repo = Path(repo)
    red = decode((Path(root) / "flow.json").read_bytes())["intent"]["previous_release"]["commit"]
    tree = github.revision(repo, red)[0]
    with synthetic_red(red, tree):
        fixtures.exercise(root, repo, anchor, approval, providers=Providers, signers=signers)


def prepare(sample, order):
    app, tools, root = sample.app, sample.tools, sample.root
    c = configuration(order["control"])
    source = order["source"]
    # The same job definition and current control code, without any newer
    # business files, are the only additions to the synthetic red revision.
    raw = (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes()
    raw = re.sub(rb"AE_TOOL: 'sha256:[a-f0-9]{64}'", ("AE_TOOL: '" + source["tool"] + "'").encode(), raw)
    c["budget"]["workflow"] = sha256(raw)
    path = tools.repo / WORKFLOW
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    tools.git("add", WORKFLOW)
    source.update(commit=tools.commit("test controls"), tree=tools.git("rev-parse", "HEAD^{tree}"))
    c["default"]["commit"] = source["commit"]
    red = order["intent"]["previous_release"]["commit"]
    app.git("checkout", "-q", "--detach", red)
    original = app.repo / c["paths"][0]
    original.parent.mkdir(parents=True)
    original.write_bytes(wire(dict(owner=200, guest=200)))
    app.git("add", c["paths"][0])
    red = app.commit("test red behavior")
    sample.old.update(tag=baseline.TAG, commit=red, image=sha256(artifact()[1]))
    order["intent"]["previous_release"].update(commit=red, image=sample.old["image"],
                                               evidence=fixtures.existing.put(root / "previous.json", sample.old))
    for name in (".github", "deploy"):
        shutil.copytree(tools.repo / name, app.repo / name)
    app.git("add", ".github", "deploy")
    with patch.dict(app.env, public_identity()):
        seed = app.commit(public.BASE_MESSAGE)
    trust, sign = signer(app.root)
    order["intent"]["base"] = seed
    order.update(scm=public.REPOSITORY, lane=public.LANE, main=seed,
                 id="test-only-private-order", authority=sha256(trust.read_bytes()))
    anchor = fixtures.existing.put(root / "flow.json", order)
    policy = dict(fixtures.grant(order, anchor), version=2, mode=public.LANE)
    index = dict(fixtures.isolation(policy), version=2)
    scope = fingerprint({k: index[k] for k in private_order.ISOLATION_SCOPE})
    receiver_files = {}
    put(root / "isolation-external-apps.evidence", wire(external_apps(index, scope, receiver_files)))
    for name, raw in receiver_files.items():
        put(root / name, raw)
    for kind, data in projections(index, scope).items():
        raw = wire(dict(kind=kind, scope=scope, facts=data, at=index["checked_at"],
                        reference="sample-public-" + kind, inspector=index["inspector"]))
        put(root / ("isolation-" + kind + ".evidence"), raw)
        record = dict(version=2, source="github.com", kind=kind, scope=scope, inspector=index["inspector"],
                      reference="sample-public-" + kind, original=sha256(raw), data=data, at=index["checked_at"])
        index["originals"][kind] = fixtures.existing.put(root / ("isolation-" + kind + ".json"), record)
    policy["isolation"] = fixtures.existing.put(root / "isolation.json", index)
    approval = fixtures.existing.put(root / "grant.json", policy)
    put(root / "grant.sig", sign((root / "grant.json").read_bytes()))
    return anchor, approval, trust


class PublicDelivery(unittest.TestCase):
    def test_public_chain_from_red_through_separate_pr_and_push_to_close(self):
        def run(test, sample, order):
            anchor, grant, trust = prepare(sample, order)
            script = ("import sys; sys.path.insert(0,sys.argv[1]);"
                      "from test_delivery_public import exercise;exercise(*sys.argv[2:])")
            command = [sys.executable, "-IBS", "-c", script, sample.tools.repo / "deploy/test",
                       sample.root, sample.app.repo, anchor, grant, trust]
            process = subprocess.run(command, cwd=sample.root, env=sample.app.env, stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=360)
            test.assertEqual(process.returncode, 0, (process.stdout, process.stderr))
            test.assertIn(b"synthetic-chain-complete", process.stdout)
        fixtures.ControllerChain.chain(self, run)


class SeedImports(unittest.TestCase):
    def seed(self, sample, order, *, isolated):
        tools, app = sample.tools, sample.app
        deploy = tools.repo / "deploy"
        if isolated:
            runtime, tests = deploy / "isolated", deploy / "test"
            manifest = deploy / "delivery/isolated-v1.json"
            files = decode(manifest.read_bytes()) if manifest.exists() else dict(version=1, runtime={}, tests={})
            runtime.mkdir(exist_ok=True)
            modules = {
                "sample_probe.py": b"from pathlib import Path\nSQL = Path(__file__).with_suffix('.sql').read_text()\n",
                "sample_probe.sql": b"SELECT 23;\n",
            }
            if "__init__.py" not in files["runtime"]:
                modules["__init__.py"] = b""
            checks = {"test_delivery_isolated_sample.py": b"import delivery_support\n"
                      b"from isolated.sample_probe import SQL\nassert SQL.strip() == 'SELECT 23;'\n"}
            for group, root, rows in (("runtime", runtime, modules), ("tests", tests, checks)):
                for name, raw in rows.items():
                    (root / name).write_bytes(raw)
                    files[group][name] = sha256(raw)
            manifest.write_bytes(wire(files))
            tools.git("add", "deploy")
            order["source"]["tool"] = tool_version(deploy / "delivery")
        prepare(sample, order)
        red = sample.old["commit"]
        ctx = SimpleNamespace(root=sample.root, repo=app.repo, order=order, config=order["control"])
        with patch.object(public, "ROOT", deploy / "delivery"), synthetic_red(red, app.git("rev-parse", red+"^{tree}")):
            public.validate_baseline(ctx)
            self.assertEqual(app.git("status", "--porcelain", "--untracked-files=all"), "")
            self.assertEqual(app.git("diff", "--name-only", red, "HEAD", "--", "frontend", "backend"), "")
            script = """
import importlib, pathlib, sys, sysconfig
root = pathlib.Path(sys.argv[1]).resolve()
tests = root / "deploy/test"
sys.path.insert(0, str(tests))
for path in sorted(tests.glob("test_delivery*.py")):
    assert pathlib.Path(importlib.import_module(path.stem).__file__).resolve() == path
stdlib = pathlib.Path(sysconfig.get_path("stdlib")).resolve()
for module in tuple(sys.modules.values()):
    if getattr(module, "__file__", None):
        path = pathlib.Path(module.__file__).resolve()
        assert path.is_relative_to(root) or path.is_relative_to(stdlib), path
from delivery.assurance import check_source
from delivery.common import tool_version
assert tool_version() == sys.argv[2]
check_source(dict(commit=sys.argv[3], tree=sys.argv[4]))
if (root / "deploy/isolated").is_dir():
    import tempfile
    from delivery.experiments import Copy
    with tempfile.TemporaryDirectory() as folder:
        copy = Copy(pathlib.Path(folder).resolve())
        assert copy.tool == tool_version()
        for path in (root / "deploy/isolated").iterdir():
            assert (copy.root.parent / "isolated" / path.name).read_bytes() == path.read_bytes()
"""
            result = subprocess.run([sys.executable, "-IBS", "-c", script, app.repo, order["source"]["tool"],
                                     order["main"], app.git("rev-parse", "HEAD^{tree}")],
                                    env=app.env, cwd=sample.root, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            if not isolated:
                return
            sql = "deploy/isolated/sample_probe.sql"
            for change in ("missing", "mixed", "link", "extra", "other"):
                with self.subTest(change=change):
                    app.git("read-tree", order["main"])
                    if change == "missing":
                        app.git("update-index", "--force-remove", sql)
                    else:
                        name = dict(extra="deploy/isolated/extra.py", other="deploy/unapproved.sql").get(change, sql)
                        mode = "120000" if change == "link" else "100644"
                        blob = app.git("rev-parse", "HEAD:deploy/isolated/sample_probe.py")
                        app.git("update-index", "--add", "--cacheinfo", mode, blob, name)
                    with patch.dict(app.env, public_identity()):
                        altered = app.git("commit-tree", app.git("write-tree"), "-p", red, "-m", public.BASE_MESSAGE)
                    with patch.dict(order, main=altered), patch.dict(order["intent"], base=altered), \
                            self.assertRaises(Blocked):
                        public.validate_baseline(ctx)

    def test_all_delivery_modules_import_in_a_clean_seed(self):
        fixtures.ControllerChain.chain(self, lambda _, s, o: self.seed(s, o, isolated=False))

    def test_reviewed_python_and_sql_travel_together_or_are_rejected(self):
        fixtures.ControllerChain.chain(self, lambda _, s, o: self.seed(s, o, isolated=True))

    def test_extra_unpinned_or_linked_runtime_fails_before_use(self):
        with tempfile.TemporaryDirectory() as home:
            deploy = Path(home).resolve()
            root, runtime = deploy / "delivery", deploy / "isolated"
            root.mkdir()
            (deploy / "ae-delivery").write_bytes(b"# sample")
            before = tool_version(root)
            runtime.mkdir()
            path = runtime / "probe.sql"
            path.write_bytes(b"SELECT 1;")
            with self.assertRaises(Blocked):
                tool_version(root)
            index = dict(version=1, runtime={"probe.sql": sha256(path.read_bytes()), "__init__.py": sha256(b"")},
                         tests={"test_delivery_isolated.py": sha("probe")})
            (runtime / "__init__.py").write_bytes(b"")
            manifest = root / "isolated-v1.json"
            manifest.write_bytes(wire(index))
            pinned = tool_version(root)
            self.assertNotEqual(before, pinned)
            path.write_bytes(b"SELECT 2;")
            with self.assertRaises(Blocked):
                tool_version(root)
            index["runtime"]["probe.sql"] = sha256(path.read_bytes())
            manifest.write_bytes(wire(index))
            self.assertNotEqual(tool_version(root), pinned)
            for name in ("secret", "extra.py", ".hidden", "cache.sql"):
                with self.subTest(name=name), self.assertRaises(Blocked):
                    (runtime / name).write_bytes(b"unexpected")
                    tool_version(root)
                (runtime / name).unlink()
            path.rename(deploy / "other")
            path.symlink_to(deploy / "other")
            with self.assertRaises(Blocked):
                tool_version(root)
            path.unlink()
            os.link(deploy / "other", path)
            with self.assertRaises(Blocked):
                tool_version(root)
            path.unlink()
            (deploy / "other").rename(path)
            for name in ("../probe.sql", "probe.sh", "nested/probe.sql", ".probe.sql", "probe.so"):
                with self.subTest(name=name), self.assertRaises(Blocked):
                    manifest.write_bytes(wire(dict(index, runtime={name: sha256(path.read_bytes())})))
                    tool_version(root)


class WorkflowScopes(unittest.TestCase):
    """The entries are anonymous except for the reviewed public Git objects."""

    def setUp(self):
        self.origin = dict(repository=public.REPOSITORY, repository_id=public.REPOSITORY_ID,
                           red_commit=public.RED, red_tree=public.RED_TREE)
        self.platform = ".github/workflows/release.yml"
        self.root_test = "test/release-workflow-contract-test.sh"
        self.red = {
            WORKFLOW: ("100644", "3d6babd90b0f43570f7505007eb7ebe3c4ba7c66"),
            self.platform: ("100644", "38b9911b990989cc223b7b98b85e09b40d06dd3f"),
            ".github/workflows/ae-cli-release.yml": ("100644", "5d0c6253d10d10b1d6a5eae26a3c703d0e888cdb"),
            ".github/workflows/ae-cli-bridge-release.yml": ("100644", "5eda61da00c08f1a8c050631b93f3aaa80b465b7"),
            self.root_test: ("100644", "c3fa140b34661d34ee5bb02bb098c96f16d3166d"),
            "ae-cli/install.ps1": ("100644", "34229edd3ba100925f01e6094f254abed91f998f"),
            "ae-cli/test/install-ps1-test.ps1": ("100644", "d1b832340850ed892a99f6d29c681e38b2c2fc02"),
            "deploy/test/extra.sh": ("100755", "1" * 40),
        }
        self.target = {
            **self.red, WORKFLOW: ("100644", "2" * 40),
            "deploy/ae-delivery": ("100755", "3" * 40),
            "deploy/delivery/example.py": ("100644", "4" * 40),
            "deploy/test/delivery_support.py": ("100644", "5" * 40),
        }
        self.tool = {
            **self.target, self.platform: ("100644", "d41966b598e4248a8b9c8f6dab3227e9d54e6d4d"),
            self.root_test: ("100644", "2330b725e2c5bca238ed1766b0a7f86e12c36909"),
            "test/platform-release-source-test.sh": ("100644", "e6460158f175282ab29f04ee22ddb6bc19674ca2"),
            "deploy/platform-release-source.sh": ("100644", "6c141ee5c1b0f0ed560f305d9cf5d528a75149e6"),
        }

    def matches(self, **changes):
        return public_workflows.matches(self.tool, self.red, self.target, **dict(self.origin, **changes))

    def test_exact_or_directional_with_the_original_root_only(self):
        self.assertTrue(self.matches())
        with patch.dict(self.tool, self.target, clear=True):
            self.assertTrue(self.matches())
        with patch.dict(self.target, {self.platform: self.tool[self.platform]}):
            self.assertFalse(self.matches())
        before, after = self.red[self.platform], self.tool[self.platform]
        with patch.dict(self.tool, {self.platform: before}), patch.dict(self.red, {self.platform: after}), \
                patch.dict(self.target, {self.platform: after}):
            self.assertFalse(self.matches())
        for change in (dict(repository="example/other"), dict(repository_id=77),
                       dict(red_commit="a" * 40), dict(red_tree="b" * 40)):
            with self.subTest(change=change):
                self.assertFalse(self.matches(**change))

    def test_require_entire_workflow_directory_and_support_on_each_side(self):
        for source, entries in (("tool", self.tool), ("red", self.red), ("target", self.target)):
            for path in list(entries):
                if path.startswith(("deploy/test/", "deploy/delivery/")) or path == "deploy/ae-delivery":
                    continue
                mode, oid = entries[path]
                with self.subTest(source=source, path=path), patch.dict(entries):
                    del entries[path]
                    self.assertFalse(self.matches())
                    entries[path + ".renamed"] = (mode, oid)
                    self.assertFalse(self.matches())
                    del entries[path + ".renamed"]
                    entries[path] = (mode, "e" * 40)
                    self.assertFalse(self.matches())
                    entries[path] = ("100755", oid)
                    self.assertFalse(self.matches())
            with patch.dict(entries, {".github/workflows/nested/extra.yml": ("100644", "6" * 40)}):
                self.assertFalse(self.matches())
        for path in (".github/workflows/extra.yml", ".github/workflows/ae-cli-release.yml",
                     ".github/workflows/ae-cli-bridge-release.yml"):
            extra = {path: ("100644", "7" * 40)}
            with patch.dict(self.tool, extra), patch.dict(self.red, extra), patch.dict(self.target, extra):
                self.assertFalse(self.matches())

    def test_non_overlay_tests_and_optional_isolated_tree_still_compare_in_full(self):
        for path in ("deploy/test/extra.sh", "deploy/delivery/example.py", "deploy/ae-delivery",
                     "deploy/isolated/extra.sql", "deploy/test/nested/test.sh"):
            with self.subTest(path=path), patch.dict(self.target, {path: ("100644", "8" * 40)}):
                self.assertFalse(self.matches())
        with patch.dict(self.tool, {"deploy/isolated/extra.sql": ("100644", "8" * 40)}):
            self.assertFalse(self.matches())
            with patch.dict(self.target, {"deploy/isolated/extra.sql": ("100644", "8" * 40)}):
                self.assertTrue(self.matches())
        for scope in ("deploy/test/", "deploy/delivery/", "deploy/ae-delivery"):
            with patch.dict(self.target), patch.dict(self.tool):
                for rows in (self.target, self.tool):
                    for name in list(rows):
                        if name.startswith(scope):
                            del rows[name]
                self.assertFalse(self.matches())

    def test_listing_preserves_modes_and_refuses_ambiguous_or_non_blob_entries(self):
        line = b"100755 blob " + b"a" * 40 + b"\tdeploy/test/extra.sh\0"
        self.assertEqual(public_workflows.listing(line), {"deploy/test/extra.sh": ("100755", "a" * 40)})
        for raw in (line[:-1], line + line, line.replace(b"blob", b"tree"),
                    line.replace(b"deploy/", b"../"), line.replace(b"deploy/", b"/"),
                    line.replace(b"100755", b"120000"), line.replace(b"a" * 40, b"a" * 39)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                public_workflows.listing(raw)

    def test_public_preflight_checks_real_comparator_and_private_keeps_strict_equality(self):
        # Local observations only. The real baseline and preflight perform the comparisons.
        raw = (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes()
        oid = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
        self.tool[WORKFLOW] = self.target[WORKFLOW] = ("100644", oid)
        source = {key: re.search(name + r": '(sha256:[a-f0-9]{64})'", raw.decode())[1]
                  for name, key in (("AE_TOOL", "tool"), ("AE_CRITERIA", "criteria"))}
        config = configuration(fixtures.config())
        config["budget"]["workflow"] = sha256(raw)
        source.update(commit=config["default"]["commit"], tree="c" * 40)
        seed = "a" * 40
        ctx = SimpleNamespace(repo=Path("sample-app"), config=config, order=dict(
            lane=public.LANE, scm=public.REPOSITORY, source=source, main=seed,
            intent=dict(base=seed, previous_release=dict(commit=public.RED))))
        tool = public.ROOT.parent.parent
        objects = {(tool, source["commit"]): self.tool, (ctx.repo, public.RED): self.red,
                   (ctx.repo, seed): self.target}
        trees = {public.RED: public.RED_TREE, source["commit"]: source["tree"]}
        controls = ["deploy/ae-delivery", "deploy/delivery/example.py", "deploy/test/delivery_support.py"]

        def read(repo, command, *args):
            if command == "show":
                self.assertEqual((repo, args), (ctx.repo, (seed + ":" + WORKFLOW,)))
                return raw
            self.assertEqual((command, args[0], args[2]), ("ls-tree", "-rz", "--"))
            entries = objects[repo, args[1]]
            return b"".join(f"{mode} blob {oid}\t{path}\0".encode()
                            for path, (mode, oid) in sorted(entries.items())
                            if any(path == p or path.startswith(p + "/") for p in args[3:]))

        def lookup(_, path):
            oid = path.removeprefix("/git/commits/")
            return dict(sha=oid, tree=dict(sha=trees[oid]))

        with ExitStack() as stack:
            for method in ("identity", "public_inventory", "verify_red_build", "vacant", "transfer"):
                stack.enter_context(patch.object(github, method))
            stack.enter_context(patch.object(github, "repo_api", side_effect=lookup))
            stack.enter_context(patch.object(github, "git", side_effect=read))
            stack.enter_context(patch.object(public, "git", side_effect=read))
            stack.enter_context(patch.object(public, "revision", side_effect=lambda _, k: (trees[k], [])))
            stack.enter_context(patch.object(public, "check_disclosure"))
            stack.enter_context(patch.object(public, "check_commit"))
            stack.enter_context(patch.object(public, "tool_version", return_value=source["tool"]))
            stack.enter_context(patch.object(public, "assurance_files", return_value=[tool / p for p in controls]))
            stack.enter_context(patch.object(public, "changed", return_value=sorted([*controls, WORKFLOW])))
            github.Github.preflight(ctx)
            # A successful preflight cannot be reused as clearance for a later
            # write. Only the dependency changes under the same claimed pins.
            self.check_write_fences(ctx)
            for obj, key, drift in ((ctx.order, "scm", "example/other"),
                                    (config, "repository_id", 123), (config["default"], "ref", "other"),
                                    (config["default"], "commit", "d" * 40), (source, "tree", "b" * 40),
                                    (trees, public.RED, "d" * 40), (config["budget"], "workflow", sha("other"))):
                with self.subTest(key=key), patch.dict(obj, {key: drift}), self.assertRaises(Blocked):
                    github.Github.preflight(ctx)
            for path in ("deploy/test/extra.sh", self.root_test):
                with patch.dict(self.target, {path: ("100644", "f" * 40)}), \
                        self.assertRaisesRegex(Blocked, "wrong-ci-workflow"):
                    github.Github.preflight(ctx)
            with patch.dict(ctx.order, lane="private"):
                with self.assertRaisesRegex(Blocked, "wrong-ci-workflow"):
                    github.Github.preflight(ctx)
                with patch.dict(self.tool, self.target, clear=True):
                    github.Github.preflight(ctx)


    def check_write_fences(self, ctx):
        op = object.__new__(operations.Operation)
        op.ctx, op.failure, op.issued = ctx, None, {}
        op.queue = SimpleNamespace(read_only=False)
        op.scope = dict(candidate="9" * 40)
        with ExitStack() as stack:
            for name in ("check_app", "guard", "runner"):
                stack.enter_context(patch.object(ctx, name, create=True))
            stack.enter_context(patch.object(operations, "check_source"))
            signature = stack.enter_context(patch.object(public, "verify_signature"))
            fence = stack.enter_context(patch.object(operations, "put", side_effect=AssertionError))
            stack.enter_context(patch.dict(self.tool, {"deploy/platform-release-source.sh": ("100644", "0"*39+"1")}))
            for action in ("seed-integration", "push-branch", "open-pr", "integrate"):
                with self.subTest(action=action):
                    op.action = action
                    signature.reset_mock()
                    with self.assertRaisesRegex(Blocked, "wrong-ci-workflow"):
                        op.issue(operations.EFFECTS[action])
                    signature.assert_called_once_with(ctx)
                    fence.assert_not_called()
                    self.assertFalse(op.issued)


class PublicControls(unittest.TestCase):
    def setUp(self):
        self.c = configuration(fixtures.config())
        self.order = dict(fixtures.simple_order(), lane=public.LANE, control=self.c, scm=public.REPOSITORY)
        self.policy = dict(fixtures.grant(self.order, sha("flow")), version=2, mode=public.LANE)
        self.index = dict(fixtures.isolation(self.policy), version=2)
        self.ctx = SimpleNamespace(config=self.c, order=self.order, investigations={
            k: dict(data=v) for k, v in projections(self.index).items()})

    def test_explicit_mode_repository_refs_and_only_approved_source_paths(self):
        private_order.validate_control(self.c, public.REPOSITORY, public=True)
        private_order.verify_grant(self.policy, self.order, sha("flow"))
        with self.assertRaises(Blocked):
            private_order.validate_control(self.c, public.REPOSITORY)
        with self.assertRaises(Blocked):
            private_order.validate_control(self.c, "example/project", public=True)
        for changes in (dict(version=1), dict(repository_id=99), dict(protection="private-policy"),
                        dict(red=dict(self.c["red"], defect=False)), dict(red=dict(self.c["red"], index="latest")),
                        dict(branch="main"), dict(integration=self.c["branch"]),
                        dict(integration="ae-rehearsal/another-order-01/integration"),
                        dict(branch="ae-private/another-order-01/candidate"),
                        dict(default=dict(ref="other", commit="a"*40)), dict(paths=["docs/public.md"]),
                        dict(paths=["frontend/src/../secrets.ts"]), dict(paths=["frontend/package.json"]),
                        dict(paths=["frontend/src/a.ts", WORKFLOW]), dict(paths=["backend/internal/run.sh"]),
                        dict(budget=fixtures.config()["budget"]), dict(budget=dict(self.c["budget"], runner="large")),
                        dict(budget=dict(self.c["budget"], additional_microusd=1))):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                private_order.validate_control(dict(self.c, **changes), public.REPOSITORY, public=True)
        for change in (dict(method="human"), dict(mode="private-rehearsal"), dict(order=sha("earlier")),
                       dict(integration="main"), dict(owner_id=99), dict(main="c"*40),
                       dict(actions=self.policy["actions"] + ["release"])):
            with self.subTest(change=change), self.assertRaises(Blocked):
                private_order.verify_grant(dict(self.policy, **change), self.order, sha("flow"))

    def test_approval_uses_external_signer_and_exact_bytes_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = private_order.folder(base / "order")
            signer_path, sign = signer(base)
            body = wire(self.policy)
            put(root / "grant.json", body)
            signature = sign(body)
            put(root / "grant.sig", signature)
            issuer = sha256(signer_path.read_bytes())
            ctx = SimpleNamespace(root=root, repo=base / "checkout", grant=sha256(body), signers=signer_path,
                                  order=dict(authority=issuer), policy=dict(issuer=issuer),
                                  inputs={"grant.sig": sha256(signature)})
            public.verify_signature(ctx)
            # Changing the holder's input anchor as well cannot bless new bytes.
            (root / "grant.json").write_bytes(body + b"\n")
            ctx.grant = sha256(body + b"\n")
            with self.assertRaisesRegex(Blocked, "unverified-public-grant"):
                public.verify_signature(ctx)
            put(root / "untrusted", signer_path.read_bytes())
            ctx.signers = root / "untrusted"
            with self.assertRaisesRegex(Blocked, "unsafe-public-signer"):
                public.verify_signature(ctx)
            ctx.signers = signer_path
            ctx.policy["issuer"] = sha("other")
            with self.assertRaisesRegex(Blocked, "wrong-public-signer"):
                public.verify_signature(ctx)

    def test_branch_specific_exclusivity_free_hosted_jobs_and_independent_effects(self):
        rows = projections(self.index)
        for kind, data in rows.items():
            public.verify_investigation(kind, data, self.index)
        for kind, changes in (("idle", dict(refs=["main"])), ("idle", dict(competing_runs=[1])),
                              ("idle", dict(retargeters=[101])), ("idle", dict(competing_writers=[123])),
                              ("idle", dict(through=self.index["expires_at"]-1)),
                              ("applications", dict(paid_reviews=True)), ("applications", dict(shared_writes=True)),
                              ("applications", dict(shared_writes=False)), ("applications", dict(shared_writes=[])),
                              ("applications", dict(reviewed_events=["push"])),
                              ("billing", dict(visibility="private")), ("billing", dict(runner="self-hosted")),
                              ("billing", dict(storage_microusd=1)), ("billing", dict(compute_microusd=True)),
                              ("billing", dict(other_microusd=5))):
            with self.subTest(kind=kind, changes=changes), self.assertRaises(Blocked):
                public.verify_investigation(kind, dict(rows[kind], **changes), self.index)

    def test_external_effects_need_the_exact_scoped_capture_and_disposition_for_every_receiver(self):
        index = self.index
        scope = fingerprint({k: index[k] for k in private_order.ISOLATION_SCOPE})
        originals = {}
        def verify(inventory, wrong_scope=False, extra=None):
            files, records = dict(originals), {}
            files.update(extra or {})
            files["isolation-external-apps.evidence"] = wire(inventory)
            for kind, data in projections(index, scope).items():
                if kind == "applications":
                    data.update(external_apps=sha256(wire(inventory)))
                attrs = dict(kind=kind, inspector=index["inspector"], at=index["checked_at"],
                             reference="sample-public-" + kind, scope=scope)
                raw = wire(dict(attrs, facts=data, scope=sha("other") if wrong_scope else scope))
                files["isolation-" + kind + ".evidence"] = raw
                records[kind] = dict(attrs, data=data, original=sha256(raw))
            def read(name, anchor):
                if sha256(files[name]) != anchor:
                    raise Blocked("unanchored-original")
                return files[name]
            public.verify_sources(records, index, read)
        inventory = external_apps(index, scope, originals)
        verify(inventory)
        with self.assertRaises(Blocked):
            verify(inventory, wrong_scope=True)
        for change in (dict(inspector=index["order"]), dict(scope=sha("another")),
                       dict(hooks=[]), dict(workflows=[]), dict(through=index["expires_at"]-1)):
            with self.subTest(change=change), self.assertRaises(Blocked):
                verify(dict(inventory, **change))
        for change in (dict(hooks={}), dict(hooks={"51": "unknown"}), dict(workflows={}),
                       dict(hooks={"51": "read-only"}), dict(hooks={"51": "not-applicable"}),
                       dict(workflows={"79": "paid-review"}), dict(applications={"45": "shared-write"}),
                       dict(platform={}), dict(platform={"notifications": "read-only"})):
            with self.subTest(change=change), self.assertRaises(Blocked):
                verify(dict(inventory, effects=dict(inventory["effects"], **change)))
        for group, ref in (("hooks", "51"), ("platform", "notifications")):
            effect = inventory["effects"][group][ref]
            def modified(**change):
                return dict(inventory, effects=dict(inventory["effects"], **{group: {ref: dict(effect, **change)}}))
            for change in (dict(events=["push"]), dict(events=["pull_request.edited"]), dict(events=[]),
                           dict(events=["pull_request.opened"]*2), dict(receiver="someone"),
                           dict(mode="active-sync"), dict(purpose="open-task")):
                with self.subTest(group=group, change=change), self.assertRaises(Blocked):
                    verify(modified(**change))
            for kind, changes in (("behavior", [dict(follow_ups=["sync"]), dict(other_events=["create"]),
                                                dict(business_writes=["insert"]), dict(writes=["start-task"]),
                                                dict(payload="private-order"), dict(effective_since=index["expires_at"])]),
                                  ("cost", [dict(additional_microusd=1), dict(additional_microusd=False),
                                            dict(paid_actions=["review"])])):
                name = f"isolation-{group}-{ref}-{kind}.evidence"
                record = decode(originals[name])
                with self.assertRaises(Blocked):
                    verify(inventory, extra={name: b"{}"})
                for change in [dict(facts=dict(record["facts"], **item)) for item in changes] + [
                        dict(inspector=sha("other")), dict(scope=sha("other")), dict(through=index["checked_at"]),
                        dict(source="self"), dict(receiver=sha("substitute")), dict(events=["pull_request.edited"])]:
                    altered = wire(dict(record, **change))
                    with self.subTest(group=group, kind=kind, change=change), self.assertRaises(Blocked):
                        verify(modified(**{kind: sha256(altered)}), extra={name: altered})

    def test_github_preflight_refuses_rules_new_hooks_or_a_different_workflow(self):
        ctx, rows, hooks = self.ctx, *inventory()
        def verify(*, rules=None, hook_rows=hooks, workflows=rows, pattern="main", extra=()):
            repo = dict(databaseId=public.REPOSITORY_ID, branchProtectionRules=dict(
                totalCount=1+len(extra), nodes=[dict(pattern=pattern), *extra]))
            def metadata(c, endpoint, **kwargs):
                if endpoint == "graphql":
                    return dict(data=dict(repository=repo))
                if endpoint.endswith("/actions/workflows?per_page=100"):
                    return dict(total_count=len(workflows), workflows=workflows)
                if endpoint.endswith("/hooks?per_page=100"):
                    return hook_rows
                self.assertIn("/rules/branches/", endpoint)
                return [] if rules is None else rules
            with patch.object(github, "api", side_effect=metadata):
                github.public_inventory(ctx)
        verify()
        verify(extra=[dict(pattern="unrelated/*")])
        strict = dict(pattern=self.c["integration"], isAdminEnforced=True, requiresStatusChecks=True,
                      requiresStrictStatusChecks=True, allowsForcePushes=False, allowsDeletions=False,
                      requiredStatusChecks=[dict(context=k, app=dict(databaseId=15368)) for k in JOBS])
        with self.assertRaises(Blocked):
            verify(extra=[strict])
        with patch.dict(self.c, protection="server"):
            verify(extra=[strict])
            for extra in ([], [dict(strict, requiresStrictStatusChecks=False)],
                          [dict(strict, requiredStatusChecks=strict["requiredStatusChecks"][:-1])],
                          [strict, dict(pattern="ae-rehearsal/*/integration")]):
                with self.subTest(extra=extra), self.assertRaises(Blocked):
                    verify(extra=extra)
        for changes in (dict(rules=[dict(type="creation")]), dict(hook_rows=[]), dict(hook_rows=hooks*2),
                        dict(workflows=rows[:-1]), dict(workflows=[dict(rows[0], id=90), *rows[1:]]),
                        dict(pattern="ae-rehearsal/*/integration")):
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                verify(**changes)
        for mode, protected in (("server", False), ("public-exclusive", True), ("private-policy", False)):
            with patch.dict(self.c, protection=mode), patch.object(github, "repo_api", return_value=dict(
                    name=self.c["integration"], protected=protected, commit=dict(sha="a"*40))), self.assertRaises(Blocked):
                github.protection(ctx, "a"*40)

    def test_approved_workflow_rejects_a_skipped_push_paid_runner_cache_or_write(self):
        raw = (Path(__file__).resolve().parents[2] / WORKFLOW).read_bytes()
        source = {key: re.search(name + r": '(sha256:[a-f0-9]{64})'", raw.decode())[1]
                  for name, key in (("AE_TOOL", "tool"), ("AE_CRITERIA", "criteria"))}
        public.verify_workflow(raw, source, sha256(raw))
        for original, new in ((b"ae-rehearsal/*/integration", b"ae-private/*/integration"),
                              (b"!github.event.created", b"github.event.created"),
                              (b"ubuntu-latest", b"self-hosted"), (b"contents: read", b"contents: write"),
                              (b"cache: ", b"cache: true #"), (b"persist-credentials:", b"extra:"),
                              (b"RUNNER_ENVIRONMENT", b"unknown"), (b"test_public_chain_", b"test_disabled_"),
                              (b"github.base_ref == 'main'", b"github.base_ref != 'main'"),
                              (b"steps.scope.outputs.docs_only != 'true'", b"false"),
                              (b"actions/checkout@v6", b"example/other@v6"),
                              (source["tool"].encode(), sha("other").encode())):
            changed = raw.replace(original, new, 1)
            self.assertNotEqual(raw, changed)
            with self.subTest(before=original), self.assertRaises(Blocked):
                public.verify_workflow(changed, source, sha256(changed))

    def test_both_natural_runs_are_distinct_from_seed_and_bound_to_this_pr(self):
        now = int(time.time())
        head, after = "c"*40, "e"*40
        trigger = dict(event="pull_request", repository=public.REPOSITORY, base=self.order["main"], head=head,
                       number=12, head_ref=self.c["branch"], base_ref=self.c["integration"], tree="b"*40)
        run = dict(id=10, workflow_id=77, path=WORKFLOW, head_sha=head, event="pull_request", run_attempt=1,
                   head_branch=self.c["branch"], repository=dict(id=public.REPOSITORY_ID),
                   head_repository=dict(id=public.REPOSITORY_ID), actor=dict(id=101), triggering_actor=dict(id=101),
                   created_at=fixtures.iso(now), pull_requests=[dict(number=12, head=dict(ref=self.c["branch"], sha=head),
                                                                base=dict(ref=self.c["integration"], sha=trigger["base"]))])
        check = lambda row: github.validate_run(self.ctx, trigger, row, row["workflow_id"], now-1)
        self.assertEqual(check(run), 10)
        for change in (dict(pull_requests=[]), dict(workflow_id=78), dict(head_sha=self.order["main"]),
                       dict(pull_requests=[dict(run["pull_requests"][0], number=13)]), dict(run_attempt=2)):
            with self.assertRaises(Blocked):
                check(dict(run, **change))
        trigger = dict(event="push", repository=public.REPOSITORY, ref="refs/heads/" + self.c["integration"],
                       before=self.order["main"], after=after, tree="b"*40)
        push = dict(run, id=11, event="push", head_branch=self.c["integration"], head_sha=after, pull_requests=[])
        self.assertEqual(check(push), 11)
        with patch.dict(trigger, after=self.order["main"]), self.assertRaises(Blocked):
            check(dict(push, head_sha=self.order["main"]))
        with self.assertRaises(Blocked):
            check(dict(push, head_branch="main"))

    def test_successful_job_must_contain_every_real_check_once(self):
        raw = (Path(__file__).resolve().parents[2] / WORKFLOW).read_text()
        self.assertEqual(JOBS, set(public.CHECKS))
        for name, expected in public.CHECKS.items():
            job = re.split(r"(?m)^  [a-z-]+:$", raw.split("\n  " + name + ":\n", 1)[1], maxsplit=1)[0]
            checks = [step for step in re.findall(r"(?m)^      - name: (.+)$", job)
                      if not step.startswith("AE checkout ")]
            self.assertEqual(checks, list(expected))
            steps = [dict(name=step, status="completed", conclusion="success") for step in checks]
            green = dict(name=name, status="completed", conclusion="success", steps=steps)
            public.verify_checks(green)
            for index, step in enumerate(steps):
                with self.subTest(job=name, step=step["name"]):
                    with patch.dict(step, conclusion="skipped"), self.assertRaises(Blocked):
                        public.verify_checks(green)
                    with self.assertRaises(Blocked):
                        public.verify_checks(dict(green, steps=steps[:index] + steps[index+1:]))
                    with self.assertRaises(Blocked):
                        public.verify_checks(dict(green, steps=steps + [step]))

    def test_final_read_stops_if_run_base_or_candidate_moves(self):
        ctx = self.ctx
        at = int(time.time())
        oid, tested, baseline = "b"*40, "e"*40, self.order["main"]
        trigger = dict(event="pull_request", repository=public.REPOSITORY, base=baseline, head=oid,
                       number=12, head_ref=self.c["branch"], base_ref=self.c["integration"], tree="c"*40)
        run = dict(id=10, workflow_id=77, path=WORKFLOW, head_sha=oid, event="pull_request", run_attempt=1,
                   head_branch=self.c["branch"], repository=dict(id=public.REPOSITORY_ID),
                   head_repository=dict(id=public.REPOSITORY_ID), actor=dict(id=101), triggering_actor=dict(id=101),
                   check_suite_id=22, status="completed", conclusion="success", created_at=fixtures.iso(at),
                   run_started_at=fixtures.iso(at), updated_at=fixtures.iso(at),
                   pull_requests=[dict(number=12, head=dict(ref=self.c["branch"], sha=oid),
                                       base=dict(ref=self.c["integration"], sha=baseline))])
        scope = dict(scm=public.REPOSITORY, main=baseline, tree="c"*40, candidate=oid)
        ci = SimpleNamespace(ctx=ctx, scope=scope, action="pr-ci", items={"completed.json"},
                             terminal=dict(data=dict(trigger=trigger, run="10", tested=tested, completed_at=at)),
                             proof=lambda name, record: sha256(wire(record)))
        ci.terminal["evidence"] = github.Github(ci).retain_run(run)
        op = SimpleNamespace(ctx=ctx, scope=scope,
                             args=dict(number=12, ci=sha("run")), prior=lambda *a: ci,
                             previous=lambda *a: SimpleNamespace(terminal=dict(at=at)))
        service = github.Github(op)
        pr = dict(mergeable=True, mergeable_state="clean", merge_commit_sha=tested)
        with patch.object(github, "repo_api", return_value=run), patch.object(service, "pull", return_value=pr), \
                patch.object(service, "refs", return_value=True):
            service.public_merge_guard()
            for changes in (dict(check_suite_id=23), dict(run_attempt=2), dict(conclusion="failure"),
                            dict(status="queued"), dict(head_sha="e"*40), dict(id=11)):
                with patch.dict(run, **changes), self.assertRaises(Blocked):
                    service.public_merge_guard()
            with patch.dict(pr, merge_commit_sha="d"*40), self.assertRaises(Blocked):
                service.public_merge_guard()
            with patch.object(service, "refs", side_effect=[True, False]), self.assertRaises(Blocked):
                service.public_merge_guard()
        wrong = dict(protected=False, name=self.c["branch"], commit=dict(sha="d"*40))
        with patch.object(service, "get", return_value=wrong), self.assertRaisesRegex(Blocked, "github-head-drift"):
            service.public_candidate(12)

    def test_red_overlay_cannot_import_a_business_fix_or_private_commit(self):
        def run(test, sample, order):
            prepare(sample, order)
            app = sample.app
            ctx = SimpleNamespace(root=sample.root, repo=app.repo, order=order, config=order["control"])
            red = sample.old["commit"]
            with patch.object(public, "ROOT", sample.tools.repo / "deploy/delivery"), \
                    synthetic_red(red, app.git("rev-parse", red+"^{tree}")):
                public.validate_baseline(ctx)
                with patch.dict(order, id="isolated-sample-01"), self.assertRaisesRegex(
                        Blocked, "private-publication-content"):
                    public.validate_baseline(ctx)
                path = app.repo / ctx.config["paths"][0]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"// unexpected fix\n")
                app.git("add", ctx.config["paths"][0])
                with patch.dict(app.env, public_identity()):
                    altered = app.git("commit-tree", app.git("write-tree"), "-p", red, "-m", public.BASE_MESSAGE)
                with patch.dict(order, main=altered), patch.dict(order["intent"], base=altered), \
                        self.assertRaisesRegex(Blocked, "unapproved-public-overlay"):
                    public.validate_baseline(ctx)
                with patch.dict(order["intent"]["previous_release"], commit="c"*40), self.assertRaises(Blocked):
                    public.validate_baseline(ctx)
            def candidate(data, *, parent=order["main"], message=public.CHANGE_MESSAGE):
                path.write_bytes(data)
                app.git("add", ctx.config["paths"][0])
                with patch.dict(app.env, public_identity()):
                    tree = app.git("write-tree")
                    head = app.git("commit-tree", tree, "-p", parent, "-m", message)
                return public.publication(ctx, head, tree)
            approved = candidate(b"export const result = 12\n")
            self.assertEqual(approved["paths"], ctx.config["paths"])
            with self.assertRaisesRegex(Blocked, "wrong-public-parent"):
                candidate(b"export const result = 13\n", parent=approved["commit"])
            with self.assertRaisesRegex(Blocked, "private-commit-metadata"):
                candidate(b"export const result = 13\n", message="unapproved metadata")
            for line in (b"sha256:sample", b"ctx_0123456789", b"process.env", b"// Fixes #123",
                         b"// https://example.org", b"\x00binary", order["id"].encode(), order["node"].encode(),
                         ctx.config["run"].encode(), ctx.config["local"]["volume"].encode(),
                         ctx.config["workers"]["validator"]["instance"].encode()):
                with self.subTest(line=line), self.assertRaises(Blocked):
                    candidate(line)
        fixtures.ControllerChain.chain(self, run)


class Baseline(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(config=configuration(fixtures.config()))
        self.old = dict(target=dict(platform="linux/arm64"), commit=public.RED, image=sha256(artifact()[1]))
        self.ctx.order = dict(intent=dict(previous_release=self.old))
        self.previous = dict(self.old, tag=baseline.TAG, configuration=sha("config"))
        self.step = dict(id="guest", mode="read", expect=403)
        self.ctx.requirement = dict(oracle=dict(executor=sha("executor"), cases=[dict(id="guest", steps=[self.step])]))
        self.approved, self.ctx.green = baseline.subject(self.ctx, self.previous)

    def test_exact_build_tag_approved_case_and_no_mutation_replay(self):
        self.assertEqual(self.ctx.green, 403)
        self.assertFalse({"expect", "defect"} & self.approved.keys())
        for change in (dict(tag="v1.2.3"), dict(commit="c"*40), dict(image=sha("another child"))):
            with self.subTest(change=change), self.assertRaises(Blocked):
                baseline.subject(self.ctx, dict(self.previous, **change))
        for change in (dict(id="another"), dict(expect=200), dict(mode="write")):
            with patch.dict(self.step, **change), self.assertRaises(Blocked):
                baseline.subject(self.ctx, self.previous)
        text = build_log(self.approved["index"])
        self.assertEqual(baseline.build_index(text), self.approved["index"])
        for invalid in (text + text, b"", text.replace(b"Digest", b"other"), self.approved["index"].encode()):
            with self.assertRaises(Blocked):
                baseline.build_index(invalid)

    def test_preflight_checks_real_bytes_and_the_platform_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index, image = artifact()
            put(root / "previous-index.oci", index)
            put(root / "previous-manifest.oci", image)
            baseline.verify_manifest(root, self.approved)
            for change in (dict(index=sha("other")), dict(image=sha("rebuilt")), dict(platform="linux/amd64")):
                with self.subTest(change=change), self.assertRaises(Blocked):
                    baseline.verify_manifest(root, dict(self.approved, **change))
            raw = decode(index)
            raw["manifests"] *= 2
            (root / "previous-index.oci").write_bytes(wire(raw))
            with self.assertRaisesRegex(Blocked, "wrong-red-platform"):
                baseline.verify_manifest(root, dict(self.approved, index=sha256(wire(raw))))

    def test_each_proof_needs_same_runtime_order_and_no_business_saves(self):
        site = dict(environment=sha("site"), fixture=sha("fixture"))
        accepted = dict(request=sha("req"), operation=sha("operation"))
        scope = dict(site, candidate="f"*40, index=sha("candidate index"), image=sha("candidate"))
        request = dict(scope=scope, arguments=dict(baseline=self.approved))
        job = SimpleNamespace(request=request, accepted=accepted)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for phase in baseline.PHASES:
                request["action"] = phase
                green = phase == "inspect-promotion"
                actual = 403 if green else 200
                rows = observations(accepted, site, self.approved, 105, actual)
                if green:
                    rows["runtime"].update(commit=scope["candidate"], index=scope["index"], image=scope["image"])
                    del rows["runtime"]["configuration"]
                def verify():
                    comparison = dict(actual=actual)
                    for name, item in rows.items():
                        comparison[name] = fixtures.existing.put(root / (name + ".json"), item)
                    data = dict(site, observed_at=106, comparison=comparison)
                    result = dict(started_at=100, at=107, data=data, outcome="done")
                    baseline.verify_field(job, result, root)
                verify()
                for key, change in (("runtime", dict(image=sha("another"))), ("runtime", dict(commit="a"*40)),
                                    ("probe", dict(instance=sha("different"))), ("probe", dict(actual=400)),
                                    ("probe", dict(executor=sha("unapproved"))), ("probe", dict(at=98)),
                                    ("probe", dict(step="other")), ("saves", dict(through=150)),
                                    ("saves", dict(since=106)), ("saves", dict(request=sha("old request"))),
                                    ("saves", dict(committed=1)), ("saves", dict(attempts=1)),
                                    ("saves", dict(attempts=False)), ("saves", dict(after=sha("changed")))):
                    with self.subTest(phase=phase, change=change), patch.dict(rows[key], **change), \
                            self.assertRaises(Blocked):
                        verify()
                if not green:
                    with patch.dict(rows["runtime"], configuration=sha("replacement")), self.assertRaises(Blocked):
                        verify()

    def test_red_green_red_cannot_reuse_or_swap_evidence(self):
        used = set()
        def reserve(key):
            if key in used:
                raise Blocked("reused-evidence")
            used.add(key)
        run = SimpleNamespace(native=self.ctx, bind=lambda *a, **kw: None, original=reserve, application_facts=set())
        for index, actual in enumerate([200, 403, 200]):
            green = index == 1
            data = dict(comparison=dict(actual=actual, runtime=sha((index, "runtime")),
                                        probe=sha((index, "probe")), saves=sha((index, "saves"))))
            with self.assertRaisesRegex(Blocked, "wrong-rehearsal-observation"):
                baseline.compare(run, data, green=not green)
            baseline.compare(run, data, green=green)
            with self.assertRaisesRegex(Blocked, "reused-evidence"):
                baseline.compare(run, data, green=green)
        self.assertEqual(len(used), 9)
