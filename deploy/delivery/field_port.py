"""A fixed, versioned interface to an independently reviewed private field adapter."""
import inspect
from pathlib import Path
from typing import NamedTuple

from . import site_window
from .common import ROOT, Blocked, digest, fields, fingerprint, require, sha256


# The controller never chooses a module, a binary or a command from the order.
PROTOCOL = "ae-private-field-v2"
POST_ACTIONS = frozenset({"prepare-promotion", "promote", "inspect-promotion",
                          "restore", "inspect-restore", "close", "inspect-close"})
FIELD_ACTIONS = POST_ACTIONS | {"preflight", "provision", "build", "inspect-artifact", "observe",
                               "verify-local", "assign", "measure", "resume-read"}


class FieldJob(NamedTuple):
    root: Path
    repo: Path
    request: dict
    approval: dict
    accepted: dict
    config: dict


def field_adapter():
    # Only code installed in the pinned tool inventory may service these jobs.
    path = ROOT / "private_field.py"
    require(path.is_file() and not path.is_symlink(), "private-field-unavailable")
    from . import private_field
    require(Path(private_field.__file__).resolve() == path, "wrong-field-version")
    check_interface(private_field)
    return private_field


def check_interface(module):
    require(getattr(module, "PROTOCOL", None) == PROTOCOL
            and getattr(module, "ACTIONS", None) == FIELD_ACTIONS, "wrong-field-version")
    for name, count in (("validate", 3), ("perform", 1), ("original", 1), ("wait", 2), ("verify", 1)):
        handler = getattr(module, name, None)
        require(callable(handler) and not inspect.iscoroutinefunction(handler), "wrong-field-version")
        try:
            inspect.signature(handler).bind(*([None] * count))
        except (TypeError, ValueError):
            raise Blocked("wrong-field-version") from None


def field_result(job, result):
    """A pending lookup is distinct from an attributed failure or unknown write."""
    require(job.request["action"] in FIELD_ACTIONS, "unsupported-field-action")
    if result is None:
        return None
    from .flow import directory, raw_file, wire
    fields(result, "request approval operation actor outcome started_at at evidence data")
    require(result["request"] == fingerprint(job.request)
            and result["approval"] == sha256(wire(job.approval))
            and all(result[k] == job.accepted[k] for k in ("request", "approval", "operation", "actor")),
            "wrong-field-original")
    require(result["outcome"] in ("done", "failed", "unknown") and type(result["data"]) is dict
            and type(result["started_at"]) is type(result["at"]) is int
            and job.accepted["at"] <= result["started_at"] <= result["at"]
            and result["started_at"] < job.approval["expires_at"], "wrong-field-receipt")
    root = job.root / "field"
    with site_window.part():
        directory(root)
    source = root / result["request"][7:]
    with site_window.part():
        directory(source)
    with site_window.part():
        raw = raw_file(source / "original")
    require(raw and sha256(raw) == digest(result["evidence"]), "wrong-field-original")
    if job.request.get("scope", {}).get("lane") == "public-rehearsal":
        from .public_baseline import verify_field
        verify_field(job, result, source)
    return {k: result[k] for k in ("outcome", "started_at", "at", "evidence", "data")}
