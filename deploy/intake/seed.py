"""Materialize just RED's history plus the public controls, offline, in a new object store."""
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Timer

from delivery import common, public_order as public, public_workflows
from delivery.assurance import CRITERIA, assurance_files, check_source, git
from delivery.billing import WORKFLOW
from delivery.common import ROOT, Blocked, commit, fingerprint, require, sha256, tool_version
from delivery.flow import directory
from delivery.private_order import REVIEWERS, folder, sync
from delivery.provenance import graph
from delivery.workflow import revision

CONTROL = ROOT.parent.parent
ENTRY = ROOT.parent / "ae-intake"
LOCAL_REF = "refs/heads/ae-local-seed"
TEST = re.compile(r"deploy/test/(?:delivery_support|test_delivery[a-z0-9_]*)\.py")


def files(repo, oid):
    rows = {}
    names = set()
    for item in git(repo, "ls-tree", "-rz", commit(oid), "--").split(b"\0"):
        if not item:
            continue
        meta, raw = item.split(b"\t", 1)
        mode, kind, blob = meta.decode().split()
        name = raw.decode()
        require(mode in ("100644", "100755") and kind == "blob" and name.isprintable()
                and name.casefold() not in names and all(p not in ("", ".", "..", ".git")
                for p in name.casefold().split("/")), "unsafe-source-entry")
        names.add(name.casefold())
        rows[name] = (mode, commit(blob))
    return rows


def controls(rows):
    return {path: value for path, value in rows.items()
            if path in (WORKFLOW, "deploy/ae-delivery") or path.startswith(("deploy/delivery/", "deploy/isolated/"))
            or TEST.fullmatch(path)}


def contract():
    return (getattr(public, "PUBLIC_PR_EVENTS", None) == ["pull_request.opened", "pull_request.closed-merged"]
            and "deploy/isolated" in public.CONTROLS and callable(getattr(common, "isolated_files", None)))


def inventory(root, approved):
    """Only the current controller can extend the list with same-tree field dependencies."""
    if not contract():
        require(not any(path.startswith(("deploy/isolated/", "deploy/test/test_delivery_isolated"))
                        or path == "deploy/delivery/isolated-v1.json" for path in approved),
                "unsupported-public-contract")
        return
    listed = {p.relative_to(root).as_posix() for p in assurance_files(root / "deploy/delivery")}
    require(controls(approved).keys() == listed | {WORKFLOW}, "unapproved-public-overlay")


def _closed_diff(red, approved):
    diff = controls(approved)
    require({WORKFLOW, "deploy/ae-delivery", "deploy/test/delivery_support.py"} <= diff.keys()
            and diff["deploy/ae-delivery"][0] == "100755"
            and all(red.get(k) != v for k, v in diff.items()), "unexpected-overlay")
    return diff


def _check_workflows(approved, red, target):
    require(public_workflows.matches(
        approved, red, target, repository=public.REPOSITORY, repository_id=public.REPOSITORY_ID,
        red_commit=public.RED, red_tree=public.RED_TREE,
    ) is True, "control-outside-public-overlay")


def overlay(red, approved):
    """Before materialization the only target is RED plus the closed control diff."""
    diff = _closed_diff(red, approved)
    _check_workflows(approved, red, {**red, **diff})
    return diff


def object_store(repo):
    common = Path(os.fsdecode(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()))
    forbidden = ("shallow", "info/grafts", "objects/info/alternates", "objects/info/http-alternates")
    require(common.resolve(strict=True) == common and not (common / "objects").is_symlink()
            and not any(os.path.lexists(common / item) for item in forbidden)
            and not git(repo, "for-each-ref", "--format=%(refname)", "refs/replace"),
            "incomplete-or-rewritten-history")
    return common


def reachable(repo, *heads):
    """Return the reachable IDs and missing frontier without enabling alternates or lazy reads."""
    object_store(repo)
    raw = git(repo, "-c", "core.commitGraph=false", "rev-list", "--objects", "--missing=print",
              "--no-object-names", *map(commit, heads), "--")
    result = set(raw.decode().splitlines())
    missing = {commit(oid[1:]) for oid in result if oid.startswith("?")}
    present = {commit(oid) for oid in result if not oid.startswith("?")}
    require(set(heads) <= present and present.isdisjoint(missing), "incomplete-history")
    return present, missing


def history(repo, *heads, diagnostic=False):
    """Read the requested closures only. Never copy local refs, alternates or unrelated history."""
    present, missing = reachable(repo, *heads)
    if diagnostic:
        return len(missing)
    require(not missing, "missing-source-objects", missing=len(missing))
    return present


def red_repository(source):
    """A designated complete, independent offline repository, never a replacement for C."""
    if source is None:
        return CONTROL
    require(source.is_absolute() and source.is_dir() and source.resolve(strict=True) == source
            and not source.is_relative_to(CONTROL) and not CONTROL.is_relative_to(source),
            "unsafe-red-object-source")
    # Reject a linked checkout or a redirect before asking Git to resolve its common directory.
    admin = source / ".git" if os.path.lexists(source / ".git") else source
    require(admin.is_dir() and not admin.is_symlink() and (admin / "objects").is_dir()
            and not os.path.lexists(admin / "commondir")
            and all(not (admin / item).is_symlink() for item in
                    ("HEAD", "config", "objects", "objects/info", "objects/pack")),
            "unsafe-red-object-source")
    require(not any(p.is_symlink() for p in (admin / "objects").iterdir())
            and not any(p.is_symlink() for p in (admin / "objects/pack").glob("*")),
            "unsafe-red-object-source")
    admin = object_store(source)
    require(admin in (source, source / ".git") and not admin.samefile(object_store(CONTROL))
            and git(source, "rev-parse", "--show-object-format").strip() == b"sha1"
            and revision(source, public.RED)[0] == public.RED_TREE, "unsafe-red-object-source")
    return source


def check_closures(head, red_source=None):
    """Only holes in C's history actually covered by the verified RED closure may be satisfied."""
    red = red_repository(red_source)
    if red == CONTROL:
        verify_objects(CONTROL, history(CONTROL, head, public.RED))
        return
    old = history(red, public.RED)
    present, missing = reachable(CONTROL, head)
    require(missing <= old, "missing-source-objects", missing=len(missing - old))
    verify_objects(red, old)
    verify_objects(CONTROL, present)


def verify_objects(repo, objects):
    """Stream just the pinned closures. Do not fsck unrelated refs or archive C's business tree."""
    env = dict(PATH=os.environ["PATH"], HOME=os.devnull, GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    cmd = ["git", "--no-lazy-fetch", "--no-replace-objects", "-c", "core.commitGraph=false",
           "-c", "core.hooksPath=" + os.devnull, "cat-file", "--batch", "--buffer"]
    ordered = [oid.encode() for oid in sorted(objects)]
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile(dir=temp) as ids:
        ids.write(b"\n".join(ordered) + b"\n")
        ids.seek(0)
        with subprocess.Popen(cmd, cwd=repo, env=env, stdin=ids, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            timeout = Timer(180, proc.kill)
            timeout.start()
            try:
                for oid in ordered:
                    row = proc.stdout.readline(128).split()
                    require(len(row) == 3 and row[0] == oid and row[1] in (b"commit", b"tree", b"blob")
                            and row[2].isdigit(), "damaged-history")
                    check = hashlib.sha1(row[1] + b" " + row[2] + b"\0", usedforsecurity=False)
                    remaining = int(row[2])
                    while remaining:
                        data = proc.stdout.read(min(remaining, 65536))
                        require(data, "damaged-history")
                        check.update(data)
                        remaining -= len(data)
                    require(check.hexdigest().encode() == oid and proc.stdout.read(1) == b"\n",
                            "damaged-history")
                require(proc.wait() == 0, "damaged-history")
            finally:
                timeout.cancel()
                if proc.poll() is None:
                    proc.kill()


def verify_checkout(root, rows):
    # Independent of the index, ignored/skip-worktree bits, text conversion and fsmonitor.
    expected = set(rows)
    for base, dirs, names in os.walk(root, onerror=lambda _: _unreadable()):
        if Path(base) == root and ".git" in dirs:
            dirs.remove(".git")
        for leaf in dirs:
            require(not (Path(base) / leaf).is_symlink(), "unsafe-source-entry")
        for name in names:
            path = Path(base) / name
            if path == root / ".git":
                continue
            key = path.relative_to(root).as_posix()
            info = path.lstat()
            require(key in expected and stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "untracked-or-linked-source")
            raw = path.read_bytes()
            oid = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
            require(rows[key] == ("100755" if info.st_mode & 0o100 else "100644", oid),
                    "checkout-content-drift")
            expected.remove(key)
    require(not expected and not git(root, "status", "--porcelain", "--untracked-files=all"),
            "dirty-or-missing-source")


def _unreadable():
    raise Blocked("unreadable-checkout")


# Import only. No unittest discovery, application action or invocation of a test function.
_IMPORTS = """
import os, sys, time
until = int(os.environ.pop("AE_INTAKE_IMPORT_UNTIL", "0"))
def check():
    if until and time.time_ns() // 1_000_000 >= until:
        raise SystemExit(75)

def before_spawn(event, args):
    global installed
    if event == "subprocess.Popen":
        check()
    elif event == "ae_intake.import_guard":
        installed = True

check()
if until:
    installed = False
    sys.addaudithook(before_spawn)
    sys.audit("ae_intake.import_guard")
    assert installed
import importlib, pathlib, sysconfig
root = pathlib.Path.cwd()
tests = root / "deploy/test"
sys.path.insert(0, str(tests))
modules = sorted(tests.glob("test_delivery*.py"))
assert modules
for path in modules:
    check()
    assert pathlib.Path(importlib.import_module(path.stem).__file__).resolve() == path
from delivery.assurance import check_source
from delivery.common import tool_version
assert tool_version() == sys.argv[1]
check()
check_source(dict(commit=sys.argv[2], tree=sys.argv[3]))
stdlib = pathlib.Path(sysconfig.get_path("stdlib")).resolve()
for module in tuple(sys.modules.values()):
    if getattr(module, "__file__", None):
        path = pathlib.Path(module.__file__).resolve()
        assert path.is_relative_to(root) or path.is_relative_to(stdlib)
"""


def check_imports(repo, oid, pin, *, next_at=None):
    """Run the public contract's source-only import check in the already verified clean seed."""
    from . import goal_link
    goal_link.check_deadline(next_at)
    tree = revision(repo, oid)[0]
    env = dict(PATH=os.environ["PATH"], HOME=os.devnull, LC_ALL="C", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
    if next_at is not None:
        env["AE_INTAKE_IMPORT_UNTIL"] = str(next_at)
    command = [sys.executable, "-IBS", "-c", _IMPORTS, pin["source"]["tool"], oid, tree]
    goal_link.check_deadline(next_at)
    result = subprocess.run(command, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    if next_at is not None and result.returncode == 75:
        raise Blocked(goal_link.STALE)
    require(not result.returncode, "unverified-seed-imports")


def inspect_source(*, diagnostic=False, red_source=None):
    head, tree = git(CONTROL, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines()
    source = dict(commit=head, tree=tree, tool=tool_version(), criteria=sha256(CRITERIA.read_bytes()))
    check_source(source)
    red = red_repository(red_source)
    require(revision(red, public.RED)[0] == public.RED_TREE, "wrong-public-start")
    if not diagnostic or red_source is not None:
        check_closures(head, red_source)
    if not diagnostic:
        names = git(CONTROL, "config", "--local", "--no-includes", "--name-only", "--list")
        require(not any(k.startswith((b"include.", b"includeif.", b"filter.", b"core.worktree"))
                        for k in names.lower().splitlines()), "unsafe-control-config")
    approved = files(CONTROL, head)
    inventory(CONTROL, approved)
    if not diagnostic:
        verify_checkout(CONTROL, approved)
    diff = overlay(files(red, public.RED), approved)
    workflow = git(CONTROL, "cat-file", "blob", diff[WORKFLOW][1])
    public.verify_workflow(workflow, source, sha256(workflow))
    # Pin the outer program on C. Only its digest inventory is part of the public controls.
    intake = common.verify_intake()
    result = dict(source=source, intake=intake, overlay=fingerprint(diff), workflow=sha256(workflow))
    if diagnostic:
        result.update(version=fingerprint(result), missing_source=history(CONTROL, head, diagnostic=True),
                      missing_red=history(red, public.RED, diagnostic=True), controls=len(diff),
                      independent_red=red_source is not None, current_contract=contract())
    return result


def run_git(repo, hooks, *args, data=None, stdin=None, stdout=subprocess.PIPE, identity=None, next_at=None):
    from .goal_link import check_deadline
    env = dict(PATH=os.environ["PATH"], LC_ALL="C", HOME=os.devnull, GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
    env.update(identity or {})
    command = ["git", "--no-lazy-fetch", "--no-replace-objects", "-c", "core.commitGraph=false",
               "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + str(hooks), *args]
    check_deadline(next_at)
    out = subprocess.run(command, cwd=repo, input=data, stdout=stdout, stderr=subprocess.PIPE,
                         stdin=stdin if data is None and stdin else (None if data is not None else subprocess.DEVNULL),
                         env=env, timeout=180)
    require(out.returncode == 0, "local-git-failed")
    return out.stdout


def restrictions(hooks):
    return {"core.hookspath": str(hooks), "core.fsmonitor": "false", "core.autocrlf": "false",
            "core.attributesfile": os.devnull, "protocol.allow": "never", "gc.auto": "0",
            "maintenance.auto": "false", "core.commitgraph": "false"}


def check_store(repo, hooks):
    directory(repo)
    directory(hooks)
    admin = repo / ".git"
    require(not any(hooks.iterdir()) and admin.is_dir() and not admin.is_symlink()
            and not any((admin / "objects/pack").glob("*.promisor"))
            and not any(os.path.lexists(admin / p) for p in
                        ("config.worktree", "info/attributes", "info/exclude", "objects/info/alternates",
                         "objects/info/http-alternates", "shallow", "info/grafts"))
            and not any(path.is_symlink() for path in admin.rglob("*")), "unsafe-git-store")
    raw = git(repo, "config", "--local", "--no-includes", "-z", "--list")
    config = {}
    for row in raw.rstrip(b"\0").split(b"\0"):
        name, value = row.decode().split("\n", 1)
        require(name not in config, "unsafe-git-config")
        config[name] = value
    for name, expected in restrictions(hooks).items():
        require(config.pop(name, None) == expected, "unsafe-git-config")
    require(config.pop("core.repositoryformatversion") == "0"
            and config.pop("core.bare") == "false" and config.pop("core.filemode") == "true"
            and config.keys() <= {"core.logallrefupdates", "core.ignorecase", "core.precomposeunicode"}
            and all(value in ("true", "false") for value in config.values()), "unsafe-git-config")


def build(repo, hooks, pin, at, *, red_source=None, next_at=None):
    """Create once. No clone, local hardlinks, fetch, branch push or checkout from C."""
    red = red_repository(red_source)
    require(revision(red, public.RED)[0] == public.RED_TREE, "wrong-public-start")
    approved = files(CONTROL, pin["source"]["commit"])
    inventory(CONTROL, approved)
    diff = overlay(files(red, public.RED), approved)
    require(fingerprint(diff) == pin["overlay"], "overlay-drift")
    baseline = history(red, public.RED)
    extra = {oid for _, oid in diff.values()} - baseline

    def local(*args, **opts):
        return run_git(repo, hooks, *args, next_at=next_at, **opts)

    local("init", "-q", "--template=", "--initial-branch=ae-local-seed", "--object-format=sha1")
    for name, value in restrictions(hooks).items():
        local("config", "--local", name, value)
    check_store(repo, hooks)
    for source, objects in ((red, baseline), (CONTROL, extra)):
        if not objects:
            continue
        with tempfile.TemporaryFile(dir=repo) as pack:
            run_git(source, hooks, "pack-objects", "--stdout", "--no-reuse-object", "--no-reuse-delta",
                    "--threads=1", data=("\n".join(sorted(objects)) + "\n").encode(), stdout=pack, next_at=next_at)
            pack.seek(0)
            local("index-pack", "--stdin", "--strict", "--threads=1", stdin=pack)
    local("read-tree", public.RED)
    index = b"".join(f"{mode} {blob}\t{name}\0".encode() for name, (mode, blob) in sorted(diff.items()))
    local("update-index", "-z", "--index-info", data=index)
    tree = commit(local("write-tree").decode().strip())
    name, email = public.IDENTITY[:-1].split(" <")
    author = dict(NAME=name, EMAIL=email, DATE=f"{at} +0000")
    identity = {"GIT_" + role + "_" + key: value for role in ("AUTHOR", "COMMITTER")
                for key, value in author.items()}
    seed = commit(local("commit-tree", tree, "-p", public.RED, "-m", public.BASE_MESSAGE,
                        identity=identity).decode().strip())
    local("update-ref", LOCAL_REF, seed, "0" * 40)
    local("checkout-index", "--all")
    local("checkout", "-q", "--detach", seed)
    return seed


def verify_seed(repo, hooks, pin, at):
    check_store(repo, hooks)
    seed = commit(git(repo, "rev-parse", LOCAL_REF).decode().strip())
    require(git(repo, "rev-parse", "HEAD").strip() == seed.encode()
            and (repo / ".git/HEAD").read_bytes() == seed.encode() + b"\n"
            and git(repo, "show", "-s", "--format=%at", seed).strip() == str(at).encode(),
            "wrong-seed")
    public.check_commit(repo, seed, public.RED, public.BASE_MESSAGE)
    require(revision(repo, public.RED)[0] == public.RED_TREE, "unapproved-public-overlay")
    red = files(repo, public.RED)
    approved = files(CONTROL, pin["source"]["commit"])
    expected = _closed_diff(red, approved)
    rows = files(repo, seed)
    _check_workflows(approved, red, rows)
    inventory(repo, rows)
    if "deploy/delivery/intake-v1.json" in expected:
        common.verify_intake(repo / "deploy/delivery", application=True)
    require(fingerprint(expected) == pin["overlay"] and rows == {**red, **expected}
            and public.changed(repo, public.RED, seed) == sorted(expected), "unapproved-public-overlay")
    closure = history(repo, seed)
    # An unrelated pack or loose object would let a worker inspect business fixes absent from RED.
    # Check the whole *new* object store, never all refs/objects of the source checkout.
    present = git(repo, "cat-file", "--batch-all-objects", "--unordered", "--batch-check=%(objectname)")
    require(set(present.decode().splitlines()) == closure, "foreign-seed-object")
    allowed = {LOCAL_REF, *("refs/heads/ae-local/" + role for role in (*REVIEWERS, "judge"))}
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname) %(symref)").decode().splitlines()
    require(all(row.split(" ", 1)[0] in allowed and row.partition(" ")[2] == seed + " " for row in refs),
            "foreign-seed-ref")
    run_git(repo, hooks, "fsck", "--strict", "--full", "--no-reflogs", "--no-dangling", seed)
    require(graph(repo, public.RED, seed)["right"] == 1, "wrong-public-parent")
    verify_checkout(repo, rows)
    return seed


def prepare(base, pin, at, *, red_source=None, next_at=None):
    """A stopped initial copy is isolated from the durable repository and never reused as evidence."""
    from .goal_link import check_deadline, commands
    directory(base)
    check_deadline(next_at)
    hooks, store = folder(base / "hooks"), base / "store"
    require(not any(hooks.iterdir()), "unsafe-git-store")
    if not os.path.lexists(store):
        with tempfile.TemporaryDirectory(dir=base) as fresh:
            stage = Path(fresh) / "store"
            stage.mkdir(0o700)
            with commands(next_at):
                build(stage, hooks, pin, at, red_source=red_source, next_at=next_at)
            require(not os.path.lexists(store), "store-already-exists")
            check_deadline(next_at)
            stage.rename(store)
            sync(base)
    # Finish readback of the already published store, including a lost
    # receipt on reentry. The import check is a separate, bounded action.
    return verify_seed(store, hooks, pin, at)
