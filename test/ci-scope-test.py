"""Exercise the CI decision against real commits, including shallow checkouts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().with_name("ci-scope.py")


class Scope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.event = root / "event.json"
        hooks = root / "hooks"
        hooks.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath",
                        GIT_CONFIG_VALUE_0=str(hooks))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "CI Test")
        self.git("config", "user.email", "ci@example.org")
        self.base = self.change("app.go", "README.md", "docs/old.md")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env, text=True).strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        return self.git("rev-parse", "HEAD")

    def change(self, *paths):
        for name in paths:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("new content\n")
        return self.commit()

    def check(self, expected, *, pr=None, **changes):
        event = dict(ref="refs/heads/main", before=self.base, after=self.git("rev-parse", "HEAD"),
                     created=False, deleted=False, forced=False)
        if pr:
            event = dict(pull_request=dict(base=dict(ref="main", sha=self.base), head=dict(sha=pr)))
        event.update(changes)
        self.event.write_text(json.dumps(event))
        env = dict(self.env, GITHUB_EVENT_PATH=str(self.event), GITHUB_SHA=self.git("rev-parse", "HEAD"),
                   GITHUB_EVENT_NAME="pull_request" if pr else "push")
        result = subprocess.run([sys.executable, "-IBS", SCRIPT], cwd=self.repo, env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"docs_only={str(expected).lower()}", result.stderr)

    def test_documentation_only_pr_and_push(self):
        self.git("switch", "-qc", "docs")
        head = self.change("AGENTS.md", "CLAUDE.md", "deploy/ae-delivery.md",
                           "docs/contracts/release-units.md", "docs/说明 with spaces.md",
                           "ae-cli/README.md", "deploy/observability/README.md")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge", head)
        self.check(True, pr=head)
        self.check(False, pr=self.base)
        self.check(False, pr=head, pull_request=dict(base=dict(ref="ae-rehearsal/demo/integration",
                                                              sha=self.base), head=dict(sha=head)))
        self.check(True)

    def test_earlier_code_in_a_pr_or_push_is_not_hidden_by_docs_at_tip(self):
        self.git("switch", "-qc", "feature")
        self.change("backend/main.go")
        head = self.change("docs/last.md")
        self.check(False)
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "merge", head)
        self.check(False, pr=head)

    def test_shallow_multi_commit_push_compares_the_original_before(self):
        self.change("docs/one.md")
        self.change("docs/two.md")
        self.check(True)
        origin = self.repo
        self.git("clone", "-q", "--depth=2", origin.as_uri(), str(origin.parent / "clone"))
        self.repo = origin.parent / "clone"
        self.check(True)
        self.check(False, before="a" * 40)

    def test_rename_checks_both_names_and_file_modes(self):
        self.git("mv", "docs/old.md", "docs/new.md")
        self.commit()
        self.check(True)
        self.git("mv", "app.go", "docs/looks-like.md")
        self.commit()
        self.check(False)
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "docs/link.md").symlink_to("new.md")
        self.commit()
        self.check(False)
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "docs/new.md").chmod(0o755)
        self.commit()
        self.check(False)

    def test_uncertain_or_nonstandard_events_run_everything(self):
        self.check(False)
        self.change("docs/one.md")
        for change in (dict(before="0" * 40), dict(before="HEAD"), dict(created=True),
                       dict(deleted=True), dict(forced=True), dict(after=self.base),
                       dict(ref="refs/heads/ae-rehearsal/demo/integration"),
                       dict(ref="refs/heads/ae-private/demo/integration")):
            with self.subTest(change=change):
                self.check(False, **change)

    def test_mixed_paths_require_full_ci(self):
        for other in ("deploy/config.yaml", ".github/workflows/ci.yml", "frontend/src/fixture.md",
                      "docs/preview.html", "docs/file.md\nscript.py", "test/ci-scope.py"):
            with self.subTest(path=other):
                self.base = self.git("rev-parse", "HEAD")
                self.change(other, f"docs/{other}.md")
                self.check(False)

    def test_code_after_hundreds_of_documents(self):
        self.change(*(f"docs/page-{n}.md" for n in range(320)), "web/app.js")
        self.check(False)


if __name__ == "__main__":
    unittest.main()
