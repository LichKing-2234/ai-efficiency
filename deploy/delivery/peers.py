"""Bind local Orca originals to an independently issued review index. No model calls."""
import os
import posixpath
import re
import stat
import time
import unicodedata
from datetime import datetime, timezone

from . import site_window
from .common import (REVIEW_ROLES as ROLES, ROOT, Blocked, canonical, decode, digest, fields,
                     fingerprint, identifier, require, sha256)
from .experiments import ResponseIndex
from .journal import private

CHECKS = ("AC1", "AC2", "AC3", "AC4")
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"


def original(directory, name, anchor):
    # Only fixed local names. Never follow a reportPath from a message.
    site_window.check()
    with os.fdopen(os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        site_window.check()
        private(f.fileno(), stat.S_ISREG)
        with site_window.part():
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


def review_text(value, responses=None):
    # Parse the complete record before folding prose whitespace. Spaces
    # inside a JSON string are data. Original file bytes are always anchored.
    raw = identifier(value).strip()
    if raw.startswith(("{", "[")):
        try:
            record = decode(raw.encode())
            if record:
                return responses.record(canonical(record)) if responses else fingerprint(record)
        except (Blocked, ValueError):
            pass  # Free text can start with a bracket.
    text = unicodedata.normalize("NFC", " ".join(raw.split()))
    match = re.fullmatch(r"(?:sha-?256(?: ?[:=] ?| ))?([a-f0-9]{64})",
                         unicodedata.normalize("NFKC", text), re.ASCII | re.IGNORECASE)
    return "sha256:" + match[1].lower() if match else text


class ReviewEvidence:
    """Collect explicit evidence first. A later record can explain two earlier digests."""
    def __init__(self, tool, *, responses=None):
        self.responses = responses if responses is not None else ResponseIndex(tool)
        self.pairs = []
        self.originals, self.bodies, self.issues = {}, {}, {}
        self.rechecks = []
        self.verdict = None

    def read(self, record, *, review=False):
        fields(record, "check observed result" if review else "check observed")
        pair = (review_text(record["check"], self.responses),
                review_text(record["observed"], self.responses))
        self.pairs.append(pair)
        return pair

    def verify(self, *, partial=False):
        # Check available observations at intake and repeat over the complete
        # round, including the local trials. No file or review is read again.
        identities = self.responses.identities
        procedures, observations = set(), set()
        for check, observed in self.pairs:
            require(len(identities((check, observed))) == 2, "missing-review-evidence")
            procedures.add(check)
            observations.add(observed)
        for issues in self.issues.values():
            proofs = {frozenset(identities(pair)) for pair in issues}
            require(len(proofs) == len(issues), "duplicate-finding-evidence")
        if not partial:
            for role, other in (("first", "second"), ("second", "first")):
                require(identities(self.bodies[role]) - identities(self.originals[other]),
                        "non-independent-review")
        require(identities(procedures).isdisjoint(identities(observations)), "reused-finding-evidence")
        if partial:
            return
        known = self.originals["first"] | self.originals["second"] | {self.verdict}
        fresh = identities(self.rechecks)
        require(len(fresh) == len(self.rechecks) and fresh.isdisjoint(identities(known)),
                "reused-finding-evidence")
        return observations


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


def structured_sender(directory, role, source, handle, runtime, at, *, intake=False):
    # The terminal handle and session live in different namespaces. Only the
    # independently pinned worker-show projection connects them.
    require(re.fullmatch("structworker_" + UUID, handle), "wrong-review-sender")
    require("mapping" in source and directory is not None and role in (*ROLES, "validator", "judge")
            and at is not None,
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
    bound = source["received_at" if intake else "sealed_at"]
    require(start <= end and source["opened_at"] <= start[0] <= at <= end[0] <= bound,
            "worker-out-of-order")


def worker_message(message):
    """Read Orca's full native row without rewriting or re-encoding the original."""
    if "from" in message:
        require(message.get("from_handle", message["from"]) == message["from"], "wrong-review-sender")
        return identifier(message["from"]), message["payload"]
    # Only the structured form has an independent worker-show binding.
    run = identifier(message.get("run_id"))
    handle = identifier(message.get("from_handle"))
    require(re.fullmatch("run_[a-z0-9_-]+", run) and message.get("to_handle") == "run:" + run
            and re.fullmatch("structworker_" + UUID, handle)
            and re.fullmatch("msg_[a-z0-9_-]+", identifier(message.get("id"))), "wrong-review-sender")
    payload = message["payload"]
    return handle, decode(payload.encode()) if type(payload) is str else payload


def admitted(message, source, *, directory=None, role=None, at=None, intake=False):
    require(message["type"] == "worker_done", "wrong-review-sender")
    handle, payload = worker_message(message)
    require(payload["outcome"] == "succeeded"
            and all(payload[k] == source[k] for k in ("taskId", "dispatchId", "reportPath")),
            "wrong-review-receipt")
    settings = payload.get("workerSettings")
    require(type(settings) is dict and type(settings.get("runtime")) is dict, "unadmitted-runtime")
    runtime = settings["runtime"]
    require(runtime.get("source") == "admitted", "unadmitted-runtime")
    identifier(runtime["effort"])
    model = identifier(runtime["model"])
    require(re.fullmatch(r"[a-z0-9][a-z0-9._-]*", model)
            and model not in ("default", "auto", "unknown"), "unresolved-model")
    if handle.startswith("structworker_"):
        structured_sender(directory, role, source, handle, runtime, at, intake=intake)
    else:
        require("mapping" not in source and session(handle) == session(source["session"]),
                "wrong-review-sender")
    return model


def review_content(report, checks, pairs, role):
    """Keep stand-alone checks separate from other text the reviewer could reuse."""
    require(type(report["findings"]) is list, "invalid-findings")
    require(type(report["checks"]) is dict and report["checks"].keys() == set(checks),
            "incomplete-review-coverage")
    ids, flagged, issues, originals, body = set(), set(), [], set(), set()
    for finding in report["findings"]:
        fields(finding, "id ac detail evidence")
        key = identifier(finding["id"])
        require(key not in ids and finding["ac"] in checks, "invalid-finding")
        ids.add(key)
        flagged.add(finding["ac"])
        proof = pairs.read(finding["evidence"])
        issues.append(proof)
        originals.update(proof)
        originals.add(review_text(finding["detail"], pairs.responses))
    for ac, item in report["checks"].items():
        # IDs, counts and rearrangements of the same text are not new checks.
        body.update(pairs.read(item, review=True))
        require(item["result"] == ("finding" if ac in flagged else "clear"),
                "inconsistent-review-result")
    pairs.bodies[role], pairs.originals[role], pairs.issues[role] = body, originals | body, issues
    return ids


def check_dispatch(source):
    require(re.fullmatch(r"task_[a-z0-9_-]+", identifier(source["taskId"]))
            and re.fullmatch(r"ctx_[a-z0-9_-]+", identifier(source["dispatchId"])), "invalid-review-source")


def check_source_record(source, *, intake=False):
    if intake:
        fields(source, "session taskId dispatchId reportPath opened_at received_at receipt report mapping")
    else:
        fields(source, "session taskId dispatchId reportPath opened_at sealed_at receipt report", "mapping")
    # Purely lexical. Never stat or resolve a path supplied by a worker.
    path = identifier(source["reportPath"])
    check_dispatch(source)
    require(path.startswith("/") and not path.startswith("//") and path != "/"
            and path == posixpath.normpath(path), "invalid-review-source")
    return source


def check_report(report, source, subject, *, intake=False):
    require(canonical(report["subject"]) == canonical(subject)
            and session(report["session"]) == session(source["session"])
            and all(report[k] == source[k] for k in ("taskId", "dispatchId")),
            "wrong-review-report")
    require(instant(source["opened_at"]) <= instant(report["at"])
            <= instant(source["received_at" if intake else "sealed_at"]), "review-out-of-order")


def check_initial(report, source, implementation, challenge, *, renewed, acceptance, completed):
    fields(report, "session taskId dispatchId subject at phase round checks findings",
           "acceptance" if renewed else "")
    if renewed:
        require(acceptance is not None and report.get("acceptance") == acceptance
                and source["opened_at"] > completed, "stale-acceptance-review")
    require(source["opened_at"] > implementation["sealed_at"]
            and report["phase"] == "independent" and report["round"] == challenge,
            "non-independent-review")


def distinct_sources(sources, senders):
    for field in ("taskId", "dispatchId", "reportPath", "report", "receipt"):
        require(len({s[field] for s in sources.values()}) == len(sources), "reused-review-source")
    require(len({session(s["session"]) for s in sources.values()}) == len(sources)
            and len(senders) == len(sources), "non-independent-review")


def check_reviews(directory, anchor, subject, challenge, *, checks=CHECKS, acceptance=None,
                  started=0, completed=0, renewed=False, review_observations=None, evidence=None,
                  private_order=False):
    info = directory.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and not directory.resolve().is_relative_to(ROOT.parent.parent), "unsafe-review-directory")
    index = original(directory, "index.json", anchor)
    fields(index, "version subject round sources shared_at decision" + (" validator" if private_order else ""))
    require(type(index["version"]) is int and index["version"] == 1
            and canonical(index["subject"]) == canonical(subject) and index["round"] == challenge,
            "wrong-review-round")
    sources = fields(index["sources"], " ".join(ROLES))
    shared = instant(index["shared_at"])
    models, senders, findings = {}, set(), set()
    pairs = evidence if evidence is not None else ReviewEvidence(subject["tool"])
    for role in ROLES:
        source = check_source_record(sources[role])
        require(not private_order or "mapping" in source, "missing-worker-mapping")
        receipt = original(directory, role + ".done.json", source["receipt"])
        report = original(directory, role + ".report.json", source["report"])
        check_report(report, source, subject)
        require(source["sealed_at"] < shared, "review-out-of-order")
        models[role] = admitted(receipt, source, directory=directory, role=role, at=report["at"])
        senders.add(worker_message(receipt)[0])
        if role == "implementation":
            require(report["at"] >= started, "review-before-start")
            continue
        check_initial(report, source, sources["implementation"], challenge, renewed=renewed,
                      acceptance=acceptance, completed=completed)
        ids = review_content(report, checks, pairs, role)
        findings.update((role, key) for key in ids)

    distinct_sources(sources, senders)
    # The ordinary v1 index has three sources. A private order independently
    # reopens the fourth worker's native message, process mapping and report.
    require(models["first"] != models["second"], "same-review-model")
    if private_order:
        validator = check_source_record(index["validator"])
        require("mapping" in validator and acceptance is not None, "missing-worker-mapping")
        receipt = original(directory, "validator.done.json", validator["receipt"])
        report = original(directory, "validator.report.json", validator["report"])
        fields(report, "session taskId dispatchId subject at request round acceptance measurements verdict checks")
        check_report(report, validator, subject)
        require(validator["opened_at"] >= max(shared, completed) and report["round"] == challenge
                and canonical(report["acceptance"]) == canonical(acceptance)
                and digest(report["request"]) and digest(report["measurements"]) and report["verdict"] == "accept"
                and type(report["checks"]) is dict and report["checks"].keys() == set(checks),
                "wrong-acceptance-receipt")
        for key, item in report["checks"].items():
            fields(item, "positive negative check observed side_effects")
            require(all(item[sign] == checks[key][sign] for sign in ("positive", "negative"))
                    and len({review_text(item[k]) for k in ("check", "observed", "side_effects")}) == 3,
                    "wrong-acceptance-receipt")
        models["validator"] = admitted(receipt, validator, directory=directory, role="validator", at=report["at"])
        senders.add(worker_message(receipt)[0])
        distinct_sources(dict(sources, validator=validator), senders)
        require(len(set(models.values())) == 4, "same-review-model")
    decision = original(directory, "decision.json", index["decision"])
    fields(decision, "subject round reports at verdict evidence resolutions" +
           (" acceptance" if acceptance is not None else ""))
    if acceptance is not None:
        require(decision["acceptance"] == acceptance and instant(decision["at"]) >= completed,
                "wrong-acceptance-receipt")
    if private_order:
        require(validator["sealed_at"] <= decision["at"], "review-out-of-order")
    require(canonical(decision["subject"]) == canonical(subject) and decision["round"] == challenge
            and decision["reports"] == {k: s["report"] for k, s in sources.items()}
            and instant(decision["at"]) >= shared and decision["verdict"] == "accept"
            and type(decision["resolutions"]) is list, "wrong-adjudication")
    _, pairs.verdict = pairs.read(decision["evidence"])
    for result in decision["resolutions"]:
        fields(result, "role finding decision reason rechecked_at evidence")
        key = (result["role"], result["finding"])
        # An accepted defect needs a new candidate and two new initial reviews.
        require(key in findings and result["decision"] == "dismissed"
                and shared <= instant(result["rechecked_at"]) <= decision["at"], "unverified-finding")
        identifier(result["reason"])
        _, observed = pairs.read(result["evidence"])
        pairs.rechecks.append(observed)
        findings.remove(key)
    observations = pairs.verify()
    require(not findings, "open-finding")
    if review_observations is not None:
        review_observations.update(observations)
    return {"status": "originals-consistent", "anchor": anchor, "round": challenge,
            "models": models, "criteria_count": len(checks), "resolved": len(decision["resolutions"])}
