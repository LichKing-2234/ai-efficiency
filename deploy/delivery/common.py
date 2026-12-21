"""Strict, non-echoing input and order validation shared by all gates."""
import hashlib
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_AGE = 300


class Blocked(Exception):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def require(condition, reason, **details):
    if not condition:
        raise Blocked(reason, **details)


def fields(value, required, optional=""):
    need = set(required.split())
    require(type(value) is dict and need <= value.keys() <= need | set(optional.split()),
            "invalid-fields", required=required.split())
    return value


def identifier(value):
    require(type(value) is str and 0 < len(value) <= 512 and value.strip()
            and value.isprintable(), "invalid-id")
    return value


def digest(value):
    require(type(value) is str and re.fullmatch(r"sha256:[a-f0-9]{64}", value)
            and value != "sha256:" + "0" * 64, "invalid-digest")
    return value


def observation(value):
    """An HTTP status or the digest of a suite-defined state vector."""
    if type(value) is str:
        return digest(value)
    require(type(value) is int and 100 <= value <= 599, "invalid-observation")
    return value


def commit(value):
    require(type(value) is str and re.fullmatch(r"[a-f0-9]{40}", value)
            and value != "0" * 40, "invalid-commit")
    return value


def label(value):
    require(type(value) is str and len(value) <= 63 and
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", value), "invalid-label")
    return value


def unique_object(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "duplicate-json-key")
    return obj


def invalid_number(_):
    raise Blocked("invalid-json-number")


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_float=invalid_number, parse_constant=invalid_number)


def read(path):
    return decode(Path(path).read_bytes())


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def fingerprint(value):
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def tool_version():
    # Pin the code that executes, independent of either Git checkout's HEAD.
    files = [ROOT.parent / "ae-delivery", *sorted(ROOT.glob("*.py"))]
    return fingerprint({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def validate_order(order, starting=False):
    if starting:
        fields(order, "version tool target base")
        commit(order["base"])
    else:
        fields(order, "version tool target candidate image suite environment fixture cases probe reserve",
               "start")
        if "start" in order:
            digest(order["start"])
    require(type(order["version"]) is int and order["version"] == 1, "order-version")
    require(order["tool"] == tool_version(), "tool-mismatch")
    target = fields(order["target"], "context namespace workload container repository platform")
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:@/-]*", identifier(target["context"])),
            "invalid-context")
    for key in ("namespace", "workload", "container"):
        label(target[key])
    require(target["platform"] in ("linux/amd64", "linux/arm64"), "invalid-platform")
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)+",
                         identifier(target["repository"])), "invalid-repository")
    if starting:
        return order
    commit(order["candidate"])
    for key in ("image", "suite", "environment", "fixture"):
        digest(order[key])
    require(type(order["cases"]) is list and order["cases"], "empty-suite")
    cases = set()
    for case in order["cases"]:
        fields(case, "id steps")
        require(identifier(case["id"]) not in cases, "duplicate-case")
        cases.add(case["id"])
        require(type(case["steps"]) is list and case["steps"], "empty-case")
        steps = set()
        for step in case["steps"]:
            fields(step, "id mode expect")
            require(identifier(step["id"]) not in steps, "duplicate-step")
            steps.add(step["id"])
            require(step["mode"] in ("read", "write"), "invalid-mode")
            observation(step["expect"])
    return order


def reserved(order):
    names = ("tool", "image", "suite", "fixture", "environment", "start")
    return {fingerprint(order)} | {order[k] for k in names if k in order}


def envelope(data, order, extras, challenge="initial", since=0):
    fields(data, "target observed_at evidence challenge " + extras)
    require(data["target"] == order["target"], "wrong-target")
    require(data["challenge"] == challenge, "wrong-challenge")
    now = int(time.time())
    observed = data["observed_at"]
    require(type(observed) is int and max(since, now - MAX_AGE) <= observed <= now,
            "stale-or-future-evidence")
    require(digest(data["evidence"]) not in reserved(order) | {challenge}, "reused-evidence")
