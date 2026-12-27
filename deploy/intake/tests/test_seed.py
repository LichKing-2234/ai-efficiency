"""Pure workflow input checks and tiny, test-owned, entirely offline Git repositories."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from delivery.common import Blocked, ROOT, fingerprint, sha256
from delivery.flow import wire
from delivery.private_order import folder
from intake import seed


class WorkflowInputsTest(unittest.TestCase):
    """Check the intake call boundary only. The shared policy needs its own real inputs."""

    def setUp(self):
        self.red = {seed.WORKFLOW: ("100644", "1" * 40), "src/app": ("100644", "2" * 40)}
        self.diff = {seed.WORKFLOW: ("100644", "3" * 40), "deploy/ae-delivery": ("100755", "4" * 40),
                     "deploy/test/delivery_support.py": ("100644", "5" * 40)}
        self.approved = {**self.diff, "src/app": ("100644", "6" * 40),
                         "deploy/source.sh": ("100644", "7" * 40)}

    def assert_inputs(self, match, target):
        public = seed.public
        match.assert_called_once_with(self.approved, self.red, target, repository=public.REPOSITORY,
                                      repository_id=public.REPOSITORY_ID, red_commit=public.RED,
                                      red_tree=public.RED_TREE)
        self.assertIs(match.call_args.args[0], self.approved)
        self.assertIs(match.call_args.args[1], self.red)

    def test_plan_passes_full_trees_without_extending_the_diff(self):
        with patch.object(seed.public_workflows, "matches", autospec=True, return_value=True) as match:
            self.assertEqual(seed.overlay(self.red, self.approved), self.diff)
        self.assert_inputs(match, {**self.red, **self.diff})

    def test_no_local_fallback_or_substituted_readback(self):
        with patch.object(seed.public_workflows, "matches", autospec=True, return_value=False) as match:
            with self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                seed.overlay(self.red, self.approved)
            self.assert_inputs(match, {**self.red, **self.diff})
            for actual in ({**self.red, **self.diff, ".github/workflows/extra.yml": ("100644", "8" * 40)}, {}):
                match.reset_mock()
                with self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                    seed._check_workflows(self.approved, self.red, actual)
                self.assert_inputs(match, actual)
                self.assertIs(match.call_args.args[2], actual)

    def test_closed_diff_is_required_before_comparison(self):
        with patch.object(seed.public_workflows, "matches", autospec=True) as match:
            for edit in ({seed.WORKFLOW: self.red[seed.WORKFLOW]}, {"deploy/ae-delivery": ("100644", "4" * 40)}):
                with self.assertRaisesRegex(Blocked, "unexpected-overlay"):
                    seed.overlay(self.red, {**self.approved, **edit})
            match.assert_not_called()


class ControlScopes(unittest.TestCase):
    """Pure workflow and overlay values. No repository, registration or delivery."""

    def setUp(self):
        self.release = ".github/workflows/release.yml"
        self.old = ("100644", "a" * 40)
        self.new = ("100644", "b" * 40)
        self.red = {seed.WORKFLOW: self.old, self.release: self.old,
                    ".github/workflows/other.yml": self.old, "deploy/test/extra.sh": self.old}
        self.control = {**self.red, seed.WORKFLOW: self.new, "deploy/ae-delivery": ("100755", "c" * 40),
                        "deploy/test/delivery_support.py": self.new, "deploy/delivery/public_order.py": self.new,
                        "deploy/isolated/intake.py": self.new}

    def test_only_the_closed_overlay_may_change(self):
        for equal in (self.old, self.new):
            approved = {**self.control, self.release: equal}
            delta = seed.overlay({**self.red, self.release: equal}, approved)
            self.assertEqual(delta, seed.controls(approved))
            self.assertNotIn(self.release, delta)
        for path, value in ((self.release, self.new), (self.release, ("100755", self.old[1])),
                            (self.release, None), (".github/workflows/extra.yml", self.new),
                            (".github/workflows/other.yml", None), ("deploy/test/extra.sh", self.new)):
            changed = {**self.control, path: value}
            if value is None:
                del changed[path]
            with self.subTest(path=path, value=value), self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                seed.overlay(self.red, changed)

    def test_other_unlisted_controls_cannot_survive_the_overlay(self):
        for name in ("deploy/delivery/unlisted.py", "deploy/isolated/unlisted.py",
                     "deploy/test/unlisted.sh", ".github/workflows/unlisted.yml"):
            with self.subTest(name=name), self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                seed.overlay({**self.red, name: self.old}, self.control)
        with self.assertRaisesRegex(Blocked, "unexpected-overlay"):
            seed.overlay(self.red, {**self.control, "deploy/ae-delivery": self.new})

    def test_drift_stops_before_source_pin_or_reuse(self):
        # Simulate complete inputs at the existing source gate, including
        # the same headline locks. Never prepare a store or read a real tree.
        approved = {**self.control, self.release: self.new}
        for diagnostic in (False, True):
            with self.subTest(diagnostic=diagnostic), \
                    patch.object(seed, "git", side_effect=[b"head\ntree\n", b""]), \
                    patch.object(seed, "tool_version", return_value=sha256(b"tool")), \
                    patch.object(seed, "CRITERIA") as criteria, \
                    patch.object(seed, "check_source"), patch.object(seed, "red_repository"), \
                    patch.object(seed, "revision", return_value=(seed.public.RED_TREE, [])), \
                    patch.object(seed, "check_closures"), patch.object(seed, "inventory") as inventory, \
                    patch.object(seed, "verify_checkout"), \
                    patch.object(seed, "files", side_effect=[approved, self.red]), \
                    patch.object(seed.public, "verify_workflow") as workflow:
                criteria.read_bytes.return_value = b"criteria"
                with self.assertRaisesRegex(Blocked, "control-outside-public-overlay"):
                    seed.inspect_source(diagnostic=diagnostic)
                inventory.assert_called_once_with(seed.CONTROL, approved)
                workflow.assert_not_called()


class SeedTest(unittest.TestCase):
    at = 1700000000

    def setUp(self, *, public_tool=False):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = folder(self.base / "source")
        self.hooks = folder(self.base / "empty")
        self.out = folder(self.base / "workspace")
        self.git("init", "-q", "--template=", "--initial-branch=main")
        self.git("config", "--local", "core.hooksPath", str(self.hooks))
        self.git("config", "--local", "user.name", "Example")
        self.git("config", "--local", "user.email", "alice@example.com")
        self.write("frontend/src/page.ts", "red")
        self.write(seed.WORKFLOW, "old")
        self.write("deploy/test/unrelated.sh", "no changes")
        self.git("add", ".")
        self.git("commit", "-qm", "test: original")
        self.red, tree = self.git("rev-parse", "HEAD", "HEAD^{tree}").splitlines()
        self.write("frontend/src/page.ts", "must stay outside")
        if public_tool:
            for path in [*seed.assurance_files(), ROOT.parent.parent / seed.WORKFLOW]:
                dest = self.root / path.relative_to(ROOT.parent.parent)
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
                dest.chmod(0o700 if path.stat().st_mode & 0o100 else 0o600)
        else:
            self.write(seed.WORKFLOW, "new")
            self.write("deploy/test/test_delivery_gate.py", "synthetic")
            self.write("deploy/test/delivery_support.py", "synthetic helper")
            self.write("deploy/delivery/a.py", "control")
            self.write("deploy/ae-delivery", "stub")
        (self.root / "deploy/ae-delivery").chmod(0o700)
        self.write("deploy/intake/never-publish.py", "excluded")
        self.git("add", ".")
        self.git("commit", "-qm", "test: approved")
        self.head = self.git("rev-parse", "HEAD")
        self.pin = dict(source=dict(commit=self.head),
                        overlay=fingerprint(seed.controls(seed.files(self.root, self.head))))
        for obj, name, value in ((seed.public, "RED", self.red), (seed.public, "RED_TREE", tree),
                                 (seed.public_workflows, "RED", self.red),
                                 (seed.public_workflows, "RED_TREE", tree),
                                 (seed, "CONTROL", self.root)):
            mock = patch.object(obj, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def write(self, name, body):
        path = self.root / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(body)

    def git(self, *args):
        return seed.run_git(self.root, self.hooks, *args).decode().strip()

    def test_exact_seed_does_not_inherit_fixed_business_or_references(self):
        oid = seed.prepare(self.out, self.pin, self.at)
        store = self.out / "store"
        self.assertEqual((store / "frontend/src/page.ts").read_text(), "red")
        self.assertFalse((store / "deploy/intake").exists())
        self.assertFalse(seed.git(store, "remote"))
        self.assertNotIn(self.head, seed.history(store, oid))
        self.assertNotIn(self.head.encode(), seed.git(store, "cat-file", "--batch-check", "--batch-all-objects"))
        self.assertEqual(seed.git(store, "rev-parse", "HEAD^").decode().strip(), self.red)
        self.assertEqual(oid, seed.prepare(self.out, self.pin, self.at))
        self.assertEqual(self.head, self.git("rev-parse", "HEAD"))
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertFalse(any(self.hooks.iterdir()))
        with self.assertRaisesRegex(Blocked, "wrong-seed"):
            seed.prepare(self.out, self.pin, self.at + 1)
        (store / "deploy/ae-delivery").chmod(0o600)
        with self.assertRaisesRegex(Blocked, "checkout-content-drift"):
            seed.prepare(self.out, self.pin, self.at)

    def test_both_the_forecast_and_the_persisted_seed_are_compared(self):
        approved = seed.files(self.root, self.head)
        red = seed.files(self.root, self.red)
        expected = {**red, **seed.controls(approved)}
        with patch.object(seed.public_workflows, "matches", wraps=seed.public_workflows.matches) as match:
            oid = seed.prepare(self.out, self.pin, self.at)
            store = self.out / "store"
            rows = seed.files(store, oid)
            self.assertEqual(rows, expected)
            self.assertEqual([call.args for call in match.call_args_list],
                             [(approved, red, expected), (approved, red, rows)])
            self.assertIsNot(match.call_args_list[0].args[2], match.call_args_list[1].args[2])
            match.reset_mock()
            self.assertEqual(oid, seed.prepare(self.out, self.pin, self.at))
            self.assertEqual([call.args for call in match.call_args_list], [(approved, red, rows)])

    def test_unapproved_overlay(self):
        red = seed.files(self.root, self.red)
        c = seed.files(self.root, self.head)
        for path in ("deploy/test/not_in_scope.py", ".github/workflows/another.yml"):
            with self.assertRaisesRegex(Blocked, "control-outside"):
                seed.overlay(red, {**c, path: ("100644", self.head)})
        with self.assertRaisesRegex(Blocked, "unexpected-overlay"):
            seed.overlay(red, {**c, seed.WORKFLOW: red[seed.WORKFLOW]})

    def test_reject_even_unreachable_business_bytes_and_unapproved_refs(self):
        oid = seed.prepare(self.out, self.pin, self.at)
        store, hooks = self.out / "store", self.out / "hooks"
        seed.run_git(store, hooks, "update-ref", "refs/heads/other", oid)
        with self.assertRaisesRegex(Blocked, "foreign-seed-ref"):
            seed.verify_seed(store, hooks, self.pin, self.at)
        seed.run_git(store, hooks, "hash-object", "-w", "--stdin", data=b"unexpected object")
        with self.assertRaisesRegex(Blocked, "foreign-seed-object"):
            seed.verify_seed(store, hooks, self.pin, self.at)

    def test_byte_check_includes_common_ancestors(self):
        objects = seed.history(self.root, self.head)
        seed.verify_objects(self.root, objects)
        with self.assertRaisesRegex(Blocked, "damaged-history"):
            seed.verify_objects(self.root, objects | {"f" * 40})

    def test_seed_imports_use_their_own_tree_without_running_test_functions(self):
        wanted = sha256(b"offline test controls")
        self.write("deploy/delivery/common.py", f"def tool_version(): return {wanted!r}\n")
        self.write("deploy/delivery/assurance.py",
                   "import sys, time\n"
                   "def check_source(row):\n"
                   "    assert len(row['commit']) == len(row['tree']) == 40\n"
                   "    for now in (10**14 - 1, 10**14):\n"
                   "        time.time_ns = lambda: now * 1_000_000\n"
                   "        sys.audit('subprocess.Popen', 'synthetic', [], None, None)\n")
        self.write("deploy/test/test_delivery_gate.py",
                   "import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parents[1]))\n"
                   "def test_never_run(): raise AssertionError('not a test runner')\n")
        self.git("add", "deploy")
        self.git("commit", "-qm", "test: isolated import")
        head = self.git("rev-parse", "HEAD")
        pin = dict(source=dict(commit=head, tool=wanted), overlay=fingerprint(seed.controls(seed.files(self.root, head))))
        oid = seed.prepare(self.out, pin, self.at)
        repo = self.out / "store"
        seed.check_imports(repo, oid, pin)
        seed.check_imports(repo, oid, pin, next_at=10**14+1)
        with self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
            seed.check_imports(repo, oid, pin, next_at=10**14)
        with self.assertRaisesRegex(Blocked, "unverified-seed-imports"):
            seed.check_imports(repo, oid, dict(source=dict(tool=sha256(b"other"))))
        with patch.dict(os.environ, PYTHONPATH=str(self.root)):
            (repo / "deploy/delivery/common.py").rename(repo / "deploy/delivery/not_common.py")
            with self.assertRaisesRegex(Blocked, "unverified-seed-imports"):
                seed.check_imports(repo, oid, pin)

    def test_no_unknown_git_config_or_extra_history(self):
        seed.prepare(self.out, self.pin, self.at)
        admin = self.out / "store/.git"
        with (admin / "config").open("a") as stream:
            stream.write('[remote "example"]\n\turl = disabled\n')
        with self.assertRaisesRegex(Blocked, "unsafe-git-config"):
            seed.prepare(self.out, self.pin, self.at)
        (self.root / ".git/shallow").write_text(self.red + "\n")
        with self.assertRaisesRegex(Blocked, "rewritten-history"):
            seed.history(self.root, self.head)

    def test_missing_reachable_object_and_hook(self):
        blob = self.git("rev-parse", self.red + ":frontend/src/page.ts")
        (self.root / ".git/objects" / blob[:2] / blob[2:]).unlink()
        self.assertEqual(seed.history(self.root, self.red, diagnostic=True), 1)
        with self.assertRaisesRegex(Blocked, "missing-source-objects"):
            seed.prepare(self.out, self.pin, self.at)
        self.assertFalse(os.path.lexists(self.out / "store"))
        (self.out / "hooks/not-empty").write_text("disabled")
        with self.assertRaisesRegex(Blocked, "unsafe-git-store"):
            seed.prepare(self.out, self.pin, self.at)

    def test_split_source_recovers_only_verified_red_objects_without_repairing_partial_clone(self):
        complete = folder(self.base / "complete")
        seed.run_git(complete, self.hooks, "init", "-q", "--template=", "--bare", "--object-format=sha1")
        seed.run_git(complete, self.hooks, "config", "--local", "core.hooksPath", str(self.hooks))
        red = seed.history(self.root, self.red)
        data = ("\n".join(sorted(red)) + "\n").encode()
        pack = seed.run_git(self.root, self.hooks, "pack-objects", "--stdout", data=data)
        seed.run_git(complete, self.hooks, "index-pack", "--stdin", "--strict", data=pack)
        self.assertFalse(seed.git(complete, "for-each-ref"))
        original = (self.root / ".git/config").read_bytes()
        oid = self.git("rev-parse", self.red + ":frontend/src/page.ts")
        missing = self.root / ".git/objects" / oid[:2] / oid[2:]
        missing.unlink()
        with self.assertRaisesRegex(Blocked, "missing-source-objects"):
            seed.check_closures(self.head)
        seed.check_closures(self.head, complete)
        out = seed.prepare(self.out, self.pin, self.at, red_source=complete)
        self.assertTrue(red < seed.history(self.out / "store", out))
        self.assertEqual((self.out / "store/frontend/src/page.ts").read_text(), "red")
        self.assertFalse(missing.exists())
        self.assertEqual((self.root / ".git/config").read_bytes(), original)
        self.assertFalse(seed.git(complete, "for-each-ref"))
        self.assertEqual(seed.history(complete, self.red), red)
        other = self.git("rev-parse", self.head + ":frontend/src/page.ts")
        (self.root / ".git/objects" / other[:2] / other[2:]).unlink()
        with self.assertRaisesRegex(Blocked, "missing-source-objects"):
            seed.check_closures(self.head, complete)
        seed.run_git(complete, self.hooks, "update-ref", "refs/replace/" + self.red, self.red)
        with self.assertRaisesRegex(Blocked, "incomplete-or-rewritten"):
            seed.check_closures(self.head, complete)
        with self.assertRaisesRegex(Blocked, "unsafe-red-object-source"):
            seed.red_repository(self.root)
        linked = folder(self.base / "linked")
        (linked / ".git").write_text("gitdir: " + str(complete))
        with patch.object(seed, "git", side_effect=AssertionError("must not follow a linked checkout")), \
                self.assertRaisesRegex(Blocked, "unsafe-red-object-source"):
            seed.red_repository(linked)

    @unittest.skipUnless(seed.contract(), "requires the reviewed same-tree inventory contract")
    def test_only_manifest_bound_field_modules_and_tests_are_exported(self):
        runtime = {"__init__.py": "pass\n", "sample.sql": "SELECT 1;\n"}
        tests = {"test_delivery_isolated_one.py": "pass\n"}
        for path, text in {**{"deploy/isolated/" + k: v for k, v in runtime.items()},
                           **{"deploy/test/" + k: v for k, v in tests.items()}}.items():
            self.write(path, text)
        self.write("deploy/delivery/isolated-v1.json", wire(dict(version=1,
                   runtime={k: sha256(v.encode()) for k, v in runtime.items()},
                   tests={k: sha256(v.encode()) for k, v in tests.items()})).decode())
        self.git("add", "deploy")
        self.git("commit", "-qm", "test: pinned isolated controls")
        oid = self.git("rev-parse", "HEAD")
        pin = dict(source=dict(commit=oid), overlay=fingerprint(seed.controls(seed.files(self.root, oid))))
        seed.prepare(self.out, pin, self.at)
        self.assertEqual((self.out / "store/deploy/isolated/sample.sql").read_text(), runtime["sample.sql"])
        self.write("deploy/isolated/sample.sql", "SELECT 2;\n")
        with self.assertRaisesRegex(Blocked, "changed-isolated-file"):
            seed.inventory(self.root, seed.files(self.root, oid))
        self.write("deploy/isolated/extra.py", "pass\n")
        with self.assertRaisesRegex(Blocked, "wrong-isolated-inventory"):
            seed.inventory(self.root, seed.files(self.root, oid))


if __name__ == "__main__":
    unittest.main()
