"""Bind local Orca originals to an independently issued review index. No model calls."""
import hashlib
import os
import posixpath
import re
import stat
import time
import unicodedata
from datetime import datetime, timezone

from .common import ROOT, Blocked, canonical, decode, digest, fields, fingerprint, identifier, require
from .journal import private

ROLES = ("implementation", "first", "second")
CHECKS = ("AC1", "AC2", "AC3", "AC4")
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"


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
    require(re.fullmatch(UUID, uid), "invalid-review-session")
    return uid


def instant(value):
    require(type(value) is int and 0 < value <= int(time.time()), "invalid-review-time")
    return value


def review_text(value):
    # Parse the complete record before folding prose whitespace. Spaces
    # inside a JSON string are data. Original file bytes are always anchored.
    raw = identifier(value).strip()
    if raw.startswith(("{", "[")):
        try:
            record = decode(raw.encode())
            if record:
                return fingerprint(record)
        except (Blocked, ValueError):
            pass  # Free text can start with a bracket.
    text = unicodedata.normalize("NFC", " ".join(raw.split()))
    match = re.fullmatch(r"(?:sha-?256(?: ?[:=] ?| ))?([a-f0-9]{64})",
                         unicodedata.normalize("NFKC", text), re.ASCII | re.IGNORECASE)
    return "sha256:" + match[1].lower() if match else text


class ReviewEvidence:
    """Keep the two roles distinct across the entire sealed round."""
    def __init__(self):
        self.procedures = set()
        self.observations = set()

    def read(self, record, *, review=False):
        fields(record, "check observed result" if review else "check observed")
        check, observed = review_text(record["check"]), review_text(record["observed"])
        require(check != observed, "missing-review-evidence")
        self.procedures.add(check)
        self.observations.add(observed)
        return check, observed


def worker_time(value, *, completion):
    # Orca stores the dispatch in UTC with a space, and completion as ISO UTC.
    separator = "T" if completion else " "
    zone = r"(?:Z|\+00:00)" if completion else ""
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}" + separator + r"\d{2}:\d{2}:\d{2})"
                         r"(?:\.(\d{1,9}))?" + zone, identifier(value), re.ASCII)
    require(match, "invalid-worker-time")
    try:
        at = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
    except ValueError:
        raise Blocked("invalid-worker-time") from None
    return int(at.timestamp()), int((match[2] or "").ljust(9, "0"))


def structured_sender(directory, role, source, handle, runtime, at):
    # The terminal handle and session live in different namespaces. Only the
    # independently pinned worker-show projection connects them.
    require(re.fullmatch("structworker_" + UUID, handle), "wrong-review-sender")
    require("mapping" in source and directory is not None and role in ROLES and at is not None,
            "missing-worker-mapping")
    try:
        mapping = original(directory, role + ".mapping.json", source["mapping"])
    except FileNotFoundError:
        raise Blocked("missing-worker-mapping") from None
    fields(mapping, "dispatch worker terminalResource")
    dispatch = fields(mapping["dispatch"], "id taskId assigneeHandle processIncarnation status "
                      "dispatchedAt completedAt")
    incarnation = "structured:" + session(source["session"])
    require(dispatch["id"] == source["dispatchId"] and dispatch["taskId"] == source["taskId"]
            and dispatch["status"] == "completed" and dispatch["assigneeHandle"] == handle
            and dispatch["processIncarnation"] == incarnation, "wrong-worker-dispatch")
    require(mapping["terminalResource"] == {"terminalHandle": handle,
                                            "endpointIncarnation": incarnation},
            "wrong-worker-terminal")
    actual = {k: runtime[k] for k in ("source", "model", "effort")}
    require(mapping["worker"] == {"agentTerminalHandle": handle, "dispatchId": source["dispatchId"],
                                  "startOptions": {"runtime": actual}}, "wrong-worker-runtime")
    start = worker_time(dispatch["dispatchedAt"], completion=False)
    end = worker_time(dispatch["completedAt"], completion=True)
    require(start <= end and source["opened_at"] <= start[0] <= at <= end[0] <= source["sealed_at"],
            "worker-out-of-order")


def admitted(message, source, *, directory=None, role=None, at=None):
    require(message["type"] == "worker_done", "wrong-review-sender")
    handle = identifier(message["from"])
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
    if handle.startswith("structworker_"):
        structured_sender(directory, role, source, handle, runtime, at)
    else:
        require("mapping" not in source and session(handle) == session(source["session"]),
                "wrong-review-sender")
    return model


def review_content(report, checks, pairs):
    """Return the checks that must stand alone and all text the other reviewer could reuse."""
    require(type(report["findings"]) is list, "invalid-findings")
    require(type(report["checks"]) is dict and report["checks"].keys() == set(checks),
            "incomplete-review-coverage")
    ids, flagged, issues, originals, body = set(), set(), set(), set(), set()
    for finding in report["findings"]:
        fields(finding, "id ac detail evidence")
        key = identifier(finding["id"])
        require(key not in ids and finding["ac"] in checks, "invalid-finding")
        ids.add(key)
        flagged.add(finding["ac"])
        proof = frozenset(pairs.read(finding["evidence"]))
        require(proof not in issues, "duplicate-finding-evidence")
        issues.add(proof)
        originals.update(proof)
        originals.add(review_text(finding["detail"]))
    for ac, item in report["checks"].items():
        # IDs, counts and rearrangements of the same text are not new checks.
        body.update(pairs.read(item, review=True))
        require(item["result"] == ("finding" if ac in flagged else "clear"),
                "inconsistent-review-result")
    return ids, body, originals | body


def check_reviews(directory, anchor, subject, challenge, *, checks=CHECKS, acceptance=None,
                  started=0, completed=0, renewed=False, review_observations=None):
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
    models, senders, bodies = {}, set(), {}
    findings, originals = set(), {}
    pairs = ReviewEvidence()
    for role in ROLES:
        source = fields(sources[role], "session taskId dispatchId reportPath opened_at sealed_at "
                                      "receipt report", "mapping")
        # Purely lexical. Never stat or resolve a path supplied by a worker.
        path = identifier(source["reportPath"])
        require(re.fullmatch(r"task_[a-z0-9_-]+", identifier(source["taskId"]))
                and re.fullmatch(r"ctx_[a-z0-9_-]+", identifier(source["dispatchId"]))
                and path.startswith("/") and not path.startswith("//") and path != "/"
                and path == posixpath.normpath(path), "invalid-review-source")
        receipt = original(directory, role + ".done.json", source["receipt"])
        report = original(directory, role + ".report.json", source["report"])
        require(canonical(report["subject"]) == canonical(subject)
                and session(report["session"]) == session(source["session"])
                and all(report[k] == source[k] for k in ("taskId", "dispatchId")),
                "wrong-review-report")
        require(instant(source["opened_at"]) <= instant(report["at"])
                <= instant(source["sealed_at"]) < shared, "review-out-of-order")
        models[role] = admitted(receipt, source, directory=directory, role=role, at=report["at"])
        senders.add(receipt["from"])
        if role == "implementation":
            require(report["at"] >= started, "review-before-start")
            continue
        fields(report, "session taskId dispatchId subject at phase round checks findings",
               "acceptance" if renewed else "")
        if renewed:
            require(acceptance is not None and report.get("acceptance") == acceptance
                    and source["opened_at"] > completed, "stale-acceptance-review")
        require(source["opened_at"] > sources["implementation"]["sealed_at"]
                and report["phase"] == "independent" and report["round"] == challenge,
                "non-independent-review")
        ids, bodies[role], originals[role] = review_content(report, checks, pairs)
        findings.update((role, key) for key in ids)

    for field in ("taskId", "dispatchId", "reportPath", "report", "receipt"):
        require(len({s[field] for s in sources.values()}) == len(ROLES), "reused-review-source")
    # Moving an inspection into the other report's finding or detail adds no evidence.
    require(len({session(s["session"]) for s in sources.values()}) == len(ROLES)
            and len(senders) == len(ROLES)
            and bodies["first"] - originals["second"] and bodies["second"] - originals["first"],
            "non-independent-review")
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
    _, verdict = pairs.read(decision["evidence"])
    known = originals["first"] | originals["second"] | {verdict}
    for result in decision["resolutions"]:
        fields(result, "role finding decision reason rechecked_at evidence")
        key = (result["role"], result["finding"])
        # An accepted defect needs a new candidate and two new initial reviews.
        require(key in findings and result["decision"] == "dismissed"
                and shared <= instant(result["rechecked_at"]) <= decision["at"], "unverified-finding")
        identifier(result["reason"])
        _, observed = pairs.read(result["evidence"])
        # A recheck may repeat a procedure, but it must contribute a fresh
        # observation, irrespective of issue, reviewer or resolution order.
        require(observed not in known, "reused-finding-evidence")
        known.add(observed)
        findings.remove(key)
    require(pairs.procedures.isdisjoint(pairs.observations), "reused-finding-evidence")
    require(not findings, "open-finding")
    if review_observations is not None:
        review_observations.update(pairs.observations)
    return {"status": "originals-consistent", "anchor": anchor, "round": challenge,
            "models": models, "criteria_count": len(checks), "resolved": len(decision["resolutions"])}
