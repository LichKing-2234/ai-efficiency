"""Explicit offline audit for a checkout with the historical red objects. CI may be shallow."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from delivery_support import DEPLOY
from delivery import assurance, common, private_field, public_order
from delivery.common import Blocked, decode, require, sha256
from test_delivery_isolated_intake import sample
from test_delivery_isolated_prepare import Public
from isolated import public_inputs


IMPORTS = r"""
import importlib, pathlib, sys, sysconfig
root = pathlib.Path.cwd().resolve()
tests = root / 'deploy/test'
sys.path.insert(0, str(tests))
for path in sorted(tests.glob('test_delivery*.py')):
    assert pathlib.Path(importlib.import_module(path.stem).__file__).resolve() == path
from delivery import assurance, common, field_port
assert common.tool_version() == sys.argv[1]
assert common.sha256(assurance.CRITERIA.read_bytes()) == sys.argv[2]
assurance.check_source(dict(commit=sys.argv[3], tree=sys.argv[4]))
inventory = common.decode((root/'deploy/delivery/isolated-v1.json').read_bytes())
bridge = field_port.field_adapter()
bridge._load(sys.argv[4], dict(adapter=common.fingerprint(inventory['runtime'])))
for name in inventory['runtime']:
    path = root / 'deploy/isolated' / name
    if name.endswith('.py'):
        module = 'isolated' if name == '__init__.py' else 'isolated.' + path.stem
        assert pathlib.Path(importlib.import_module(module).__file__).resolve() == path
    assert common.sha256(path.read_bytes()) == inventory['runtime'][name]
stdlib = pathlib.Path(sysconfig.get_path('stdlib')).resolve()
for module in tuple(sys.modules.values()):
    if getattr(module, '__file__', None):
        path = pathlib.Path(module.__file__).resolve()
        assert path.is_relative_to(root) or (path.is_relative_to(stdlib)
               and not {'site-packages', 'dist-packages'}.intersection(path.parts)), path
print("clean seed imports", len(inventory['runtime']), len(inventory['tests']))
"""


def audit(source):
    """Copy two snapshots and the red parent's tree metadata, without remotes or alternates."""
    assurance.check_source(source)
    require(common.tool_version() == source["tool"] and sha256(assurance.CRITERIA.read_bytes()) == source["criteria"],
            "wrong-local-version")
    tool, red, approved = DEPLOY.parent, public_order.RED, source["commit"]
    objects = set()
    for commit, tree in ((red, public_order.RED_TREE), (approved, source["tree"])):
        require(assurance.git(tool, "rev-parse", commit+"^{tree}").decode().strip() == tree, "wrong-tree")
        objects.update((commit.encode(), tree.encode()))
        for row in assurance.git(tool, "ls-tree", "-trz", commit).split(b"\0"):
            if row:
                meta, _ = row.split(b"\t", 1)
                _, kind, oid = meta.split()
                require(kind in (b"tree", b"blob"), "unexpected-snapshot-entry")
                objects.add(oid)
    # P0's revision() uses git show --no-patch. Git still reads the direct
    # parent and its trees when computing the commit diff. No older blobs,
    # replacement objects, grafts or synthetic shallow boundary are needed.
    header = assurance.git(tool, "cat-file", "commit", red).split(b"\n\n", 1)[0]
    for row in header.splitlines():
        if row.startswith(b"parent "):
            parent = common.commit(row[7:].decode())
            objects.add(parent.encode())
            objects.add(assurance.git(tool, "rev-parse", parent + "^{tree}").strip())
            objects.update(item.split(b"\t", 1)[0].split()[2] for item in
                           assurance.git(tool, "ls-tree", "-drz", parent).split(b"\0") if item)
    with tempfile.TemporaryDirectory(dir=Path("/tmp").resolve()) as scratch:
        home = Path(scratch)
        app, hooks, custody = home/"app", home/"hooks", home/"custody"
        for folder in (app, hooks, custody):
            folder.mkdir(mode=0o700)
        epoch = str(int(time.time())) + " +0000"
        env = dict(HOME=scratch, PATH=os.environ["PATH"], TMPDIR=scratch,
                   GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_OPTIONAL_LOCKS="0", GIT_AUTHOR_NAME="AE Rehearsal", GIT_COMMITTER_NAME="AE Rehearsal",
                   GIT_AUTHOR_EMAIL="ae-rehearsal@example.org", GIT_COMMITTER_EMAIL="ae-rehearsal@example.org",
                   GIT_AUTHOR_DATE=epoch, GIT_COMMITTER_DATE=epoch)

        def git(*args, cwd=app, data=b"", index=None):
            cfg = env if index is None else dict(env, GIT_INDEX_FILE=str(index))
            out = subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", "-c", "core.fsmonitor=false",
                                  *args], cwd=cwd, env=cfg, check=True, capture_output=True, timeout=45, input=data)
            return out.stdout.strip()

        git("init", "-q", "--template=" + str(hooks))
        git("config", "--local", "core.hooksPath", str(hooks))
        packed = subprocess.run(
            ["git", "--no-lazy-fetch", "--no-replace-objects", "pack-objects", "--stdout",
             "--threads=1", "--window=0", "--no-reuse-delta"], cwd=tool, env=env, check=True,
            capture_output=True, input=b"\n".join(sorted(objects)) + b"\n", timeout=45).stdout
        git("index-pack", "--stdin", data=packed)
        del packed
        require(not git("remote") and not (app/".git/objects/info/alternates").exists(), "borrowed-object-store")
        git("checkout", "-q", "--detach", red)
        from isolated import intake as compiler
        compiler.checkout(custody, app, red)
        print("clean detached RED", red, public_order.RED_TREE)
        git("restore", "--source=" + approved, "--staged", "--worktree", "--", *public_order.CONTROLS,
            "deploy/test/delivery_support.py", ":(glob)deploy/test/test_delivery*.py")
        tree = git("write-tree").decode()

        def successor(tree):
            return git("commit-tree", tree, "-p", red, "-m", public_order.BASE_MESSAGE).decode()

        seed = successor(tree)
        git("checkout", "-q", "--detach", seed)
        args = sample(source, seed, proxy=True)
        # With real immutable pins the toy raw child manifests must never be accepted.
        try:
            private_field.read_intake(root=custody, repo=app, **args)
        except Blocked as exc:
            require(exc.reason == "wrong-volume-origin", "unexpected-toy-rejection")
        else:
            raise AssertionError("toy manifests admitted as real")
        print("production pins rejected toy manifests")
        with patch.dict(public_inputs.IMAGE_PINS, Public().pins):
            result = private_field.read_intake(root=custody, repo=app, **args)
        flow = decode(result["files"]["flow.json"])
        require(flow["main"] == flow["intent"]["base"] == git("rev-parse", "HEAD").decode() == seed
                and not result["deployment_authorized"] and not list(custody.iterdir()), "unexpected-seed-effect")
        print("single RED parent, approved controls only, HEAD == main == intent.base", result["matrix"])
        subprocess.run([sys.executable, "-IBS", "-c", IMPORTS, source["tool"], source["criteria"], seed, tree],
                       cwd=app, env=env, check=True, timeout=30, stdin=subprocess.DEVNULL)
        test_index = home/"negative-index"
        wrong = git("hash-object", "-w", "--stdin", data=b"example\n").decode()
        sql = "deploy/isolated/fixture.sql"
        for case, path, mode in (("missing", sql, "0"), ("mixed", sql, "100644"),
                                 ("extra", "deploy/isolated/example.py", "100644"),
                                 ("link", sql, "120000"), ("outside", "deploy/example.py", "100644"),
                                 ("mixed-test", "deploy/test/test_delivery_isolated.py", "100644")):
            git("read-tree", seed, index=test_index)
            oid = "0"*40 if mode == "0" else wrong
            git("update-index", "--index-info", data=f"{mode} {oid}\t{path}\n".encode(), index=test_index)
            bad = successor(git("write-tree", index=test_index).decode())
            order = dict(flow, main=bad, intent=dict(flow["intent"], base=bad))
            ctx = SimpleNamespace(root=custody, repo=app, order=order, config=order["control"])
            try:
                public_order.validate_baseline(ctx)
            except Blocked as exc:
                require(exc.reason in ("unapproved-public-overlay", "unexpected-public-control"), "wrong-refusal")
                print(case, "refused", exc.reason)
            else:
                raise AssertionError("accepted unapproved " + case)
        compiler.checkout(custody, app, seed)
        require(not list(custody.iterdir()) and not list(hooks.iterdir()), "unexpected-seed-effect")
    print("temporary checkout discarded", not home.exists())
