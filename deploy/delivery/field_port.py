"""A fixed, versioned interface to an independently reviewed private field adapter."""
from pathlib import Path
from typing import NamedTuple

from .common import ROOT, digest, fields, require


# The controller never chooses a module, a binary or a command from the order.
FIELD_ACTIONS = frozenset({"preflight", "provision", "build", "inspect-artifact", "observe", "dry-run",
                           "assign", "measure", "resume-read"})


class FieldJob(NamedTuple):
    root: Path
    repo: Path
    request: dict
    approval: dict
    accepted: dict
    config: dict


def field_adapter():
    # Only code installed in the pinned tool inventory may service these jobs.
    require((ROOT / "private_field.py").is_file(), "private-field-unavailable")
    from . import private_field
    require(getattr(private_field, "PROTOCOL", None) == "ae-private-field-v1"
            and all(callable(getattr(private_field, name, None))
                    for name in ("perform", "original", "wait", "verify")), "wrong-field-version")
    return private_field


def field_result(job, result):
    """A pending lookup is distinct from an attributed failure or unknown write."""
    require(job.request["action"] in FIELD_ACTIONS, "unsupported-field-action")
    if result is None:
        return None
    fields(result, "outcome started_at at evidence data")
    require(result["outcome"] in ("done", "failed", "unknown") and type(result["data"]) is dict
            and type(result["started_at"]) is type(result["at"]) is int
            and job.accepted["at"] <= result["started_at"] <= result["at"]
            and result["started_at"] < job.approval["expires_at"], "wrong-field-receipt")
    digest(result["evidence"])
    return result
