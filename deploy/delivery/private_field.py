"""Fixed P1 field port. No command-line or user-selectable implementation."""
import hashlib
import subprocess
import sys

from .assurance import CRITERIA, check_source, git
from .common import (ROOT, Blocked, commit, digest, fields, fingerprint, isolated_files, require, sha256,
                     tool_version)

PROTOCOL = "ae-private-field-v2"
_INTAKE_ERRORS = (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError,
                  OSError, subprocess.SubprocessError)
ACTIONS = frozenset({"preflight", "provision", "build", "inspect-artifact", "observe", "verify-local",
                     "assign", "measure", "resume-read", "prepare-promotion", "promote", "inspect-promotion",
                     "restore", "inspect-restore", "close", "inspect-close"})


def _load(tree, config):
    # The v1 inventory includes this bridge. Verify the sibling package against
    # the same trusted source tree *before* loading it, including injected SQL.
    base = ROOT.parent / "isolated"
    require(base.resolve(strict=True) == base and sys.path[0] == str(ROOT.parent),
            "wrong-field-import-root")
    commit(tree)
    approved = {p.name: sha256(p.read_bytes()) for p in isolated_files(ROOT, tests=True) if p.parent == base}
    files = {}
    entries = git(ROOT.parent.parent, "ls-tree", "-rz", tree, "--", "deploy/isolated")
    for row in entries.rstrip(b"\0").split(b"\0"):
        meta, name = row.split(b"\t", 1)
        path = ROOT.parent.parent / name.decode()
        mode, kind, oid = meta.decode().split()
        require(path.parent == base and path.name in approved and not path.is_symlink() and path.is_file()
                and (mode, kind) == ("100644", "blob"), "wrong-field-source")
        raw = path.read_bytes()
        actual = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
        require(actual == oid, "wrong-field-source")
        files[path.name] = sha256(raw)
    require({"__init__.py", "field.py", "fixture.sql"} <= files.keys()
            and files == approved
            and fingerprint(files) == digest(config["adapter"]), "wrong-field-source")
    for name, module in tuple(sys.modules.items()):
        if name == "isolated" or name.startswith("isolated."):
            filename = "__init__.py" if name == "isolated" else name[9:] + ".py"
            require(filename in files and getattr(module, "__file__", None) == str(base / filename),
                    "wrong-field-module")
    from isolated import field
    require(field.__file__ == str(base / "field.py") and field.ACTIONS == ACTIONS, "wrong-field-module")
    return field


def _intake_adapter(source):
    fields(source, "commit tree tool criteria")
    commit(source["commit"])
    commit(source["tree"])
    require(tool_version() == source["tool"] and source["criteria"] == sha256(CRITERIA.read_bytes()),
            "tool-mismatch")
    check_source(source)
    adapter = fingerprint({p.name: sha256(p.read_bytes()) for p in isolated_files(ROOT, tests=True)
                           if p.parent == ROOT.parent / "isolated"})
    _load(source["tree"], {"adapter": adapter})
    return adapter


def intake_inventory(source):
    """Discover the public originals only from the authenticated same-tree P1."""
    _intake_adapter(source)
    from isolated import intake, policy
    return intake.RELEASES, policy.RED


def check_intake_materials(*, source, originals, settings):
    """Validate all preexisting material before even reserving a local registration."""
    try:
        adapter = _intake_adapter(source)
        from isolated.intake import check_materials
        check_materials(source, adapter, originals, settings)
    except _INTAKE_ERRORS:
        raise Blocked("invalid-field-intake") from None


def read_intake(*, root, repo, source, references, originals):
    """Compile independently anchored public inputs in memory. No grant, job or effect."""
    try:
        adapter = _intake_adapter(source)
        from isolated.intake import compile_inputs
        return compile_inputs(root, repo, source, adapter, references, originals)
    except _INTAKE_ERRORS:
        raise Blocked("invalid-field-intake") from None


def verify_intake(*, root, repo, source, references, originals):
    """Recompile and compare the already installed inputs in the read-only policy domain."""
    try:
        adapter = _intake_adapter(source)
        from isolated.intake import compile_inputs
        return compile_inputs(root, repo, source, adapter, references, originals, readback=True)
    except _INTAKE_ERRORS:
        raise Blocked("invalid-field-intake") from None


def validate(config, site, actors):
    tree = git(ROOT.parent.parent, "rev-parse", "HEAD^{tree}").decode().strip()
    return _load(tree, config).validate(config, site, actors)


def _adapter(job):
    return _load(job.request["scope"]["source"]["tree"], job.config)


def perform(job):
    return _adapter(job).perform(job)


def original(job):
    return _adapter(job).original(job)


def wait(job, seconds):
    _adapter(job).wait(job, seconds)


def verify(job):
    return _adapter(job).verify(job)
