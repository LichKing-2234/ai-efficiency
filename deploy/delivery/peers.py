"""Bind local Orca originals to an independently issued review index. No model calls."""
import hashlib
import os
import re
import stat
import time
from pathlib import Path

from .common import ROOT, canonical, decode, digest, fields, identifier, require
from .journal import private

ROLES = ("implementation", "first", "second")
CHECKS = ("AC1", "AC2", "AC3", "AC4")


def sha256(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def original(directory, name, anchor):
    # Only fixed local names. Never follow a reportPath from a message.
    with os.fdopen(os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        private(f.fileno(), stat.S_ISREG)
        raw = f.read()
    require(sha256(raw) == digest(anchor), "unanchored-original")
    return decode(raw)


def session(value):
    uid = identifier(value).removeprefix("orca_session_id:")
    require(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", uid),
            "invalid-review-session")
    return uid


def instant(value):
    require(type(value) is int and 0 < value <= int(time.time()), "invalid-review-time")
    return value


def evidence(record, *, review=False):
    fields(record, "check observed result" if review else "check observed")
    require(identifier(record["check"]) != identifier(record["observed"]), "missing-review-evidence")
    return canonical([record["check"], record["observed"]])


def admitted(message, source):
    require(message["type"] == "worker_done" and session(message["from"]) == session(source["session"]),
            "wrong-review-sender")
    payload = message["payload"]
    require(payload["outcome"] == "succeeded"
            and all(payload[k] == source[k] for k in ("taskId", "dispatchId", "reportPath")),
            "wrong-review-receipt")
    runtime = payload["workerSettings"]["runtime"]
    require(runtime["source"] == "admitted", "unadmitted-runtime")
    identifier(runtime["effort"])
    model = identifier(runtime["model"])
    require(re.fullmatch(r"[a-z0-9][a-z0-9._-]*", model)
            and model not in ("default", "auto", "unknown"), "unresolved-model")
    return model


def check_reviews(directory, anchor, subject, challenge, *, checks=CHECKS, acceptance=None,
                  started=0, completed=0):
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and not directory.resolve().is_relative_to(ROOT.parent.parent), "unsafe-review-directory")
    index = original(directory, "index.json", anchor)
    fields(index, "version subject round sources shared_at decision")
    require(type(index["version"]) is int and index["version"] == 1
            and canonical(index["subject"]) == canonical(subject) and index["round"] == challenge,
            "wrong-review-round")
    sources = fields(index["sources"], " ".join(ROLES))
    shared = instant(index["shared_at"])
    models, findings, bodies = {}, {}, set()
    for role in ROLES:
        source = fields(sources[role], "session taskId dispatchId reportPath opened_at sealed_at "
                                      "receipt report")
        require(re.fullmatch(r"task_[a-z0-9_-]+", identifier(source["taskId"]))
                and re.fullmatch(r"ctx_[a-z0-9_-]+", identifier(source["dispatchId"]))
                and Path(identifier(source["reportPath"])).is_absolute(), "invalid-review-source")
        receipt = original(directory, role + ".done.json", source["receipt"])
        models[role] = admitted(receipt, source)
        report = original(directory, role + ".report.json", source["report"])
        require(canonical(report["subject"]) == canonical(subject)
                and session(report["session"]) == session(source["session"])
                and all(report[k] == source[k] for k in ("taskId", "dispatchId")),
                "wrong-review-report")
        require(instant(source["opened_at"]) <= instant(report["at"])
                <= instant(source["sealed_at"]) < shared, "review-out-of-order")
        if role == "implementation":
            require(report["at"] >= started, "review-before-start")
            continue
        fields(report, "session taskId dispatchId subject at phase round checks findings")
        require(source["opened_at"] > sources["implementation"]["sealed_at"]
                and report["phase"] == "independent" and report["round"] == challenge,
                "non-independent-review")
        require(type(report["findings"]) is list, "invalid-findings")
        flagged = set()
        for finding in report["findings"]:
            fields(finding, "id ac detail evidence")
            key = (role, identifier(finding["id"]))
            require(key not in findings and finding["ac"] in checks, "invalid-finding")
            identifier(finding["detail"])
            flagged.add(finding["ac"])
            findings[key] = evidence(finding["evidence"])
        require(type(report["checks"]) is dict and report["checks"].keys() == set(checks),
                "incomplete-review-coverage")
        for ac, item in report["checks"].items():
            evidence(item, review=True)
            require(item["result"] == ("finding" if ac in flagged else "clear"),
                    "inconsistent-review-result")
        bodies.add(canonical([report["checks"], report["findings"]]))

    for field in ("taskId", "dispatchId", "reportPath", "report", "receipt"):
        require(len({s[field] for s in sources.values()}) == len(ROLES), "reused-review-source")
    require(len({session(s["session"]) for s in sources.values()}) == len(ROLES)
            and len(bodies) == 2, "non-independent-review")
    # Two distinct admitted models also imply at least one differs from implementation.
    require(models["first"] != models["second"], "same-review-model")
    decision = original(directory, "decision.json", index["decision"])
    fields(decision, "subject round reports at verdict evidence resolutions" +
           (" acceptance" if acceptance is not None else ""))
    if acceptance is not None:
        require(decision["acceptance"] == acceptance and instant(decision["at"]) >= completed,
                "wrong-acceptance-receipt")
    require(canonical(decision["subject"]) == canonical(subject) and decision["round"] == challenge
            and decision["reports"] == {k: s["report"] for k, s in sources.items()}
            and instant(decision["at"]) >= shared and decision["verdict"] == "accept"
            and type(decision["resolutions"]) is list, "wrong-adjudication")
    evidence(decision["evidence"])
    for result in decision["resolutions"]:
        fields(result, "role finding decision reason rechecked_at evidence")
        key = (result["role"], result["finding"])
        # An accepted defect needs a new candidate and two new initial reviews.
        require(key in findings and result["decision"] == "dismissed"
                and shared <= instant(result["rechecked_at"]) <= decision["at"], "unverified-finding")
        identifier(result["reason"])
        require(evidence(result["evidence"]) != findings.pop(key), "reused-finding-evidence")
    require(not findings, "open-finding")
    return {"status": "originals-consistent", "anchor": anchor, "round": challenge,
            "models": models, "criteria_count": len(checks), "resolved": len(decision["resolutions"])}
