"""Native capability-shaped doubles. No Orca API, agent, Git worktree or repository is created."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
from delivery.common import Blocked, fingerprint as h
from delivery.private_order import folder
from intake import continuity, custody, entry, native, policy, seed
from samples import CALLER, BOUND, Simulated, workers


class NativeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = folder(Path(temp.name).resolve() / "orders")
        self.pin = dict(source=dict(commit="c"*40))
        self.port = Simulated(self.home, self.pin, h("field"))
        self.permit = self.port.permit
        self.permit["binding"] = None
        self.port.certificate["holder"] = continuity.holder(self.permit)
        self.current = None
        self.work = {}
        self.created = []
        self.lose = self.main = None
        self.requests = []
        self.oid = "1"*40
        for mock in [patch.dict(os.environ, ORCA_AGENT_SESSION_ID=CALLER),
                     patch.object(native.orca, "call", self.call), patch.object(native, "program"),
                     patch.object(native.orca, "git", self.git), patch.object(native, "git", self.git),
                     patch.object(seed, "check_store"), patch.object(seed, "verify_checkout"),
                     patch.object(seed, "files", return_value={})]:
            mock.start()
            self.addCleanup(mock.stop)

    def git(self, path, command, *args):
        if command == "rev-parse" and args == ("--symbolic-full-name", "HEAD"):
            return ("refs/heads/ae-local/" + path.name + "\n").encode()
        if args == ("HEAD",):
            return (self.oid + "\n").encode()
        self.assertEqual(args, ("--path-format=absolute", "--git-common-dir"))
        return b"/example/common\n"

    def call(self, ctx, verb, *args, group="orchestration", full=True):
        if verb == "run-current":
            self.assertEqual(args, ())
            self.assertIs(full, True)
            return dict(run=self.current)
        if verb == "run-create":
            self.assertIsNone(self.current)
            self.current = BOUND
            self.created.append("run")
            if self.lose == "run":
                self.port.recovered = BOUND
                raise Blocked("lost-run-response")
            return dict(run=BOUND)
        if verb == "request-show":
            self.assertEqual(args, ("--request", "req_example"))
            self.requests.append(args)
            return self.response
        if group == "repo":
            if verb == "add":
                self.created.append("register")
                self.store = args[1]
                return {}
            self.assertEqual((verb, args), ("show", ("--repo", "path:" + self.store)))
            return dict(repo=dict(id="example", path=self.store))
        if group == "agent":
            self.assertEqual(verb, "models")
            return dict(models=[dict(id=r["model"], efforts=[dict(value="high")]) for r in workers().values()])
        self.assertEqual(group, "worktree")
        if verb == "show":
            return {"worktree": self.work[args[1].removeprefix("id:")]}
        self.assertEqual(verb, "create")
        self.assertNotIn("--agent", args)
        self.assertIn("--no-parent", args)
        self.assertEqual(args[args.index("--setup") + 1], "skip")
        self.assertEqual(args[args.index("--base-branch") + 1], "ae-local-seed")
        role = args[args.index("--branch") + 1].split("/")[1]
        self.created.append(role)
        path = folder(self.home.parent / role)
        key = "example::" + str(path)
        spec = workers()[role]
        row = self.work[key] = dict(id=key, path=str(path), instanceId=spec["instance"], hostId="local",
                                    isArchived=False, isMainWorktree=role == self.main, environment=dict(id="local"),
                                    address=dict(environment="local", worktree="id:" + key))
        if role == self.lose:
            self.port.recovered = dict(worktree=key, instance=row["instanceId"])
            raise Blocked("lost-workspace-response")
        return dict(worktree=row)

    def prepare(self):
        with custody.registry(self.home, self.port, self.port.origin, self.permit, create=True) as book:
            ctx = entry.context(self.port, self.permit, book.root)
            bound = native.bind(ctx, self.permit, book)
            return native.workspaces(ctx, self.permit, book, book.base / "store", self.oid, bound)

    def test_lost_workspace_reply_only_recovers_original(self):
        self.lose = "second"
        with self.assertRaisesRegex(Blocked, "lost-workspace-response"):
            self.prepare()
        result = self.prepare()
        self.assertEqual(len({spec["instance"] for spec in result.values()}), 5)
        self.assertEqual(result, self.prepare())
        self.assertEqual(self.created, ["run", "register", *policy.ROLES])

    def test_lost_detach_requires_original_detached_head_without_a_second_write(self):
        chosen = self.prepare()
        role = "implementation"
        branch = "refs/heads/ae-local/" + role
        ctx = SimpleNamespace(ports=self.port, repo=self.home.parent / role)
        symbol = branch

        def read(repo, *args):
            if args == ("rev-parse", "HEAD", branch):
                return ((self.oid + "\n") * 2).encode()
            if args == ("rev-parse", "--symbolic-full-name", "HEAD"):
                return (symbol + "\n").encode()
            return self.git(repo, *args)

        with custody.registry(self.home, self.port, self.port.origin, self.permit) as book:
            store = book.base / "store"
            admin = store / ".git/worktrees/implementation"
            args = (ctx, self.permit, book, store, self.oid, chosen)
            with patch.object(native, "checkout_gitdir", return_value=admin), \
                    patch.object(native, "git", side_effect=read), \
                    patch.object(seed, "run_git", side_effect=Blocked("lost-detach")) as write:
                with self.assertRaisesRegex(Blocked, "lost-detach"):
                    native.detach(*args)
                self.assertTrue(book.issued("detach"))
                with self.assertRaisesRegex(Blocked, "wrong-orca-placement"):
                    native.detach(*args)
                self.assertNotIn("receipt-detach", book.rows)
                symbol = "HEAD"
                native.detach(*args)
                native.detach(*args)
                self.assertEqual(book.get("receipt-detach")["seed"], self.oid)
                write.assert_called_once_with(ctx.repo, book.base / "hooks", "checkout", "-q", "--detach", self.oid)

    def test_missing_native_write_reads_the_original_request_without_retry(self):
        self.lose = "run"
        with self.assertRaisesRegex(Blocked, "lost-run-response"):
            self.prepare()
        def lookup(ports, key, kind, **parameters):
            if kind == "original":
                return dict(operation=parameters["operation"], outcome="read-original",
                            original={"request": "req_example"})
            return ports.ask("lookup", dict(key=key, kind=kind, **parameters))
        with patch.object(custody, "lookup", lookup):
            for response in (dict(status="pending"), dict(status="absent"),
                             dict(status="completed", requestId="unrelated", result={"run": BOUND})):
                self.response = response
                with self.assertRaisesRegex(Blocked, "unknown-intake-effect"):
                    self.prepare()
            self.assertEqual(self.created, ["run"])
            self.response = dict(status="completed", requestId="req_example", result={"run": BOUND})
            self.prepare()
            self.prepare()
        self.assertEqual(self.created, ["run", "register", *policy.ROLES])
        self.assertEqual(len(self.requests), 4)

    def test_no_use_or_rebinding_of_an_existing_run(self):
        self.current = dict(id="run_existing", consumer_generation=1)
        with self.assertRaisesRegex(Blocked, "existing-coordinator-binding"):
            self.prepare()
        self.assertEqual(self.created, [])

    def test_only_original_run_can_survive_lost_reply_and_later_preflight(self):
        self.lose = "run"
        with self.assertRaisesRegex(Blocked, "lost-run-response"):
            self.prepare()
        self.prepare()
        created = ["run", "register", *policy.ROLES]
        self.assertEqual(self.created, created)
        args = SimpleNamespace(action="preflight", trust=folder(self.port.root), home=self.home,
                               source=folder(self.port.export_path))
        site = SimpleNamespace(digest=self.permit["recipe"], red=dict(index=h("red")))
        with patch.object(entry, "Sources", return_value=self.port), \
                patch.object(seed, "inspect_source", return_value=self.pin), \
                patch.object(entry.product, "recipe", return_value=site), \
                patch.object(entry.github, "identity"), patch.object(entry.github, "verify_red_build"), \
                patch.object(entry.investigation, "budget"):
            self.assertEqual(entry.run(args)["result"], "preflight-only")
            self.current = dict(BOUND, consumer_generation=BOUND["consumer_generation"]+1)
            with self.assertRaisesRegex(Blocked, "existing-coordinator-binding"):
                entry.run(args)
        self.assertEqual(self.created, created)

    def test_main_worktree_stops_before_another_create(self):
        self.main = "first"
        with self.assertRaisesRegex(Blocked, "wrong-orca-placement"):
            self.prepare()
        self.assertEqual(self.created, ["run", "register", "implementation", "first"])


if __name__ == "__main__":
    unittest.main()
