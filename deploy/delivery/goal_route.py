"""Opt-in original Bot routing. Only the independent custodian publishes evidence."""
import os
import re
import time
from types import SimpleNamespace

from . import goal_native as native, orca
from .common import Blocked, decode, digest, fields, fingerprint, identifier, require, sha256
from .flow import directory, frame, raw_file, wire
from .peers import session
from .private_order import put


def capture(c, root, *, until):
    """A coordinator observes only its own local binding. No authority or write here."""
    actor = "orca_session_id:" + session(os.environ.get("ORCA_AGENT_SESSION_ID"))
    require("handover" in c and c["supervision"]["mode"] == "original"
            and actor in (c["owner"], c["origin"]) and c["owner"] == c["coordinator"] != c["origin"]
            and directory(root) == c["location"], "wrong-goal-recipient")
    ctx = SimpleNamespace(config=c, root=root)
    run, raw = native.current_run(ctx, actor)
    at = time.time_ns() // 1_000_000
    role = "owner" if actor == c["owner"] else "origin"
    row = dict(by=actor, run=run["id"], generation=run["consumer_generation"], at=at,
               until=until, source=sha256(raw))
    endpoint(c, role, row, at, until)
    return wire(row)


def endpoint(c, role, row, at, until):
    fields(row, "by run generation at until source")
    require(row["by"] == c[role] and re.fullmatch(r"run_[a-z0-9_-]+", identifier(row["run"]))
            and type(row["generation"]) is int and row["generation"] > 0
            and type(row["at"]) is type(row["until"]) is int
            and c["supervision"]["at"] <= row["at"] <= at < until <= row["until"] <= c["supervision"]["until"]
            and digest(row["source"]), "wrong-goal-endpoint")
    if role == "owner":
        require((row["run"], row["generation"]) == (c["run"], c["generation"]), "wrong-goal-endpoint")
    else:
        require(row["run"] != c["run"], "wrong-goal-endpoint")


def validate(c, route):
    fields(route, "run generation at until sender proof")
    require("handover" in c and c["supervision"]["mode"] == "original"
            and c["coordinator"] == c["owner"] != c["origin"] and digest(route["proof"])
            and re.fullmatch(r"run_[a-z0-9_-]+", identifier(route["run"])) and route["run"] != c["run"]
            and type(route["generation"]) is int and route["generation"] > 0
            and type(route["at"]) is type(route["until"]) is int
            and c["supervision"]["at"] <= route["at"] < route["until"] <= c["supervision"]["until"],
            "wrong-goal-route")
    observer = c["supervision"]["seats"]["observer"]
    for sender in fields(route["sender"], "owner origin").values():
        require(sender == observer["handle"], "wrong-goal-route")


def mapping(c, approved_bytes):
    """Validate the independently reviewed pre-anchor projection. Never issue a permission."""
    p = fields(frame(approved_bytes), "kind goal target holder observer owner origin sender at until bots permission")
    require("handover" in c and c.get("supervision", {}).get("mode") == "original"
            and p["kind"] == "local-observer-bot-question" and p["goal"] == c["goal"]
            and p["target"] == c["target"] and p["holder"] == c["handover"]["holder"]
            and p["observer"] == fingerprint(c["supervision"]["seats"]["observer"])
            and digest(p["permission"]) and type(p["at"]) is int, "wrong-goal-route")
    bots = fields(p["bots"], "owner origin")
    for role in ("owner", "origin"):
        digest(bots[role])
        endpoint(c, role, p[role], p["at"], p["at"] + 1)
    route = dict(run=p["origin"]["run"], generation=p["origin"]["generation"], sender=p["sender"],
                 at=p["at"], until=p["until"], proof=sha256(approved_bytes))
    validate(c, route)
    require(len({p["owner"]["source"], p["origin"]["source"], p["permission"], *bots.values()}) == 5,
            "wrong-goal-route")
    return route


def verify_mapping(ctx, verify):
    route = ctx.config["origin_route"]
    raw = verify(ctx, route)
    require(mapping(ctx.config, raw) == route, "wrong-goal-route")
    approved = frame(raw)
    for proof in (*approved["bots"].values(), approved["permission"]):
        verify(ctx, dict(proof=proof))


def lease(c, owner, origin, *, at, until, permission):
    """Comparison bytes for current independent custody. No caller-selected filename or Run."""
    route = c["origin_route"]
    require(type(at) is type(until) is int and route["at"] <= at < until <= route["until"],
            "wrong-goal-route-window")
    pair = dict(owner=frame(owner), origin=frame(origin))
    for role, row in pair.items():
        endpoint(c, role, row, at, until)
        require(row["at"] >= route["at"], "wrong-goal-route-window")
    upstream = pair["origin"]
    require((upstream["run"], upstream["generation"]) == (route["run"], route["generation"])
            and len({pair["owner"]["source"], upstream["source"], digest(permission)}) == 3,
            "wrong-goal-endpoint")
    return "goal-route-" + digest(c["goal"])[7:], wire(dict(
        anchor=sha256(wire(c)), at=at, until=until, permission=permission, **pair))


def external(ctx, name, *, optional=False):
    require(directory(ctx.root.parent) == ctx.config["handover"]["registry"], "wrong-goal-holder")
    try:
        return raw_file(ctx.root.parent / name)
    except OSError as error:
        if optional and isinstance(error, FileNotFoundError):
            return None
        raise Blocked("missing-goal-route-proof") from None


def revocation(ctx, row, clock):
    """Identify a declaration from this registry. Its proof is a separate original."""
    fields(row, "anchor revoked_at proof")
    require(row["anchor"] == ctx.anchor and type(row["revoked_at"]) is int
            and ctx.config["origin_route"]["at"] <= row["revoked_at"] <= clock() and digest(row["proof"]),
            "wrong-goal-route")


def withdrawals(events):
    """A pre-upgrade terminal label stopped the route on a digest alone."""
    pending, legacy = [], []
    for event in events:
        action, claim = event["action"], event["data"]
        if action == "route-revocation-pending":
            pending.append(claim)
        elif action == "route-revoked":
            require(claim not in pending, "revoked-goal-route")
            legacy.append(claim)
            pending.append(claim)
        elif action == "route-revocation-verified":
            raise Blocked("revoked-goal-route")
    return pending, legacy


def witness(ctx, clock, verify):
    """A genuine newer verification remains evidence even if its window has already ended."""
    c = ctx.config
    raw = external(ctx, "goal-route-" + c["goal"][7:])
    row = frame(raw)
    if "revoked_at" in row:
        revocation(ctx, row, clock)
        # The holder must first pin this statement under the journal lock.
        raise Blocked("unconfirmed-goal-revocation", revocation=row)
    fields(row, "anchor owner origin at until permission")
    _, expected = lease(c, wire(row["owner"]), wire(row["origin"]), at=row["at"],
                        until=row["until"], permission=row["permission"])
    require(raw == expected and row["anchor"] == ctx.anchor, "wrong-goal-route")
    verify(ctx, dict(proof=row["permission"]))
    require(row["at"] <= clock(), "expired-goal-route")
    return row


def transition(events, row):
    """Compare with the last verified lease and any subsequent unresolved conflicts."""
    prior = []
    for entry in reversed(events):
        action, data = entry["action"], entry["data"]
        if action == "route-conflict":
            prior.append(data["route"])
        elif action in ("route-seen", "handover", "issue", "receipt", "received", "handled") and "route" in data:
            # Existing journals have witnesses on successful actions only.
            prior.append(data["route"])
            break
    if prior:
        require(row["at"] >= prior[0]["at"], "stale-goal-route")
        if row in prior:
            require(len(prior) == 1, "conflicting-goal-route")
            return None
    for previous in prior:
        if row["at"] <= previous["at"] or any(
                row[k] != previous[k] and row[k]["at"] <= previous[k]["at"] for k in ("owner", "origin")):
            return "route-conflict"
    return "route-seen"


def retain(ctx, raw):
    """Store only a validated send or the one matching original, never a mailbox."""
    folder = ctx.root / "proofs"
    directory(folder)
    source = sha256(raw)
    put(folder / source[7:], raw)
    return source


def mail_digest(row):
    keys = ("id", "type", "run_id", "from_handle", "to_handle", "created_at", "subject", "body")
    require(all(type(row.get(k)) is str for k in keys) and "delivered_at" in row, "wrong-goal-message")
    return fingerprint({k: row[k] for k in keys})


def message(c, attempt, row, request, start, at):
    """Validate the native envelope, not caller-provided aliases or payload text."""
    facts = native.check_mail(row, (dict(request=request),))
    proof = mail_digest(row)
    require(native.matches_notice(c, attempt, facts)
            and facts.get("delivery_contract", "current_delivery") == "current_delivery",
            "wrong-goal-message")
    require(attempt["issued_at"] <= start, "wrong-goal-message-time")
    native.check_mail_time(row["created_at"], start, at, row["delivered_at"])
    return proof


def original_message(raw, accepted):
    """Require the primary fields even when a supplementary copy happens to agree."""
    data = decode(raw)["result"]
    row = data.get("message")
    require(type(row) is dict and row.get("id") == accepted["message"]
            and row.get("delivery_contract") == "current_delivery"
            and native.valid_request(accepted["request"])
            and data.get("mutation", {}).get("requestId") == accepted["request"], "goal-notice-unknown")
    return row


def result(c, attempt, reply, submitted, at, *, known=None, copies=()):
    """A full send response proves at most acceptance, never the recipient's own observation."""
    accepted = native.send_result(reply, mapped=True, binding=(c, attempt), known=known, copies=copies)
    try:
        row = original_message(reply.stdout, accepted)
        require(submitted is not None, "goal-notice-unknown")
        proof = message(c, attempt, row, accepted["request"], submitted, at)
        require(at < attempt["route"]["until"], "expired-goal-route")
        accepted.pop("echoes", None)  # Validated mapped receipts retain the full original.
        accepted.pop("identified", None)
        return dict(accepted, mail=proof, clock=row["created_at"], delivered_at=row["delivered_at"],
                    submitted=submitted, observed=at)
    except (Blocked, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        # A missing primary field invalidates the proof, not the independent
        # facts visible on this attempt. Keep the same comparison as on timeout.
        _, _, _, details = native.send_evidence(reply.stdout, (c, attempt), known, copies=copies)
        raise Blocked("goal-notice-unknown", **details) from None


def return_source(ctx, attempt, record, submitted, clock, verify, known):
    """Authenticate a candidate source before comparing it with other custody lookups."""
    fields(record, "anchor attempt at returncode proof")
    require(record["anchor"] == ctx.anchor and record["attempt"] == fingerprint(attempt)
            and type(record["at"]) is int and submitted <= record["at"] <= clock()
            and type(record["returncode"]) is int and record["returncode"] == 0
            and digest(record["proof"]), "wrong-goal-send-proof")
    raw = verify(ctx, record)
    for old in known:
        if "custody" in old:
            continue
        # Only a timeout can yield a prefix. All completed calls pin the
        # full byte digest, including prior versions without a length.
        size = old.get("prefix_bytes", len(raw))
        require(type(size) is int and 0 < size <= len(raw)
                and (old.get("empty") or old.get("source") in (None, sha256(raw[:size])))
                and old.get("returncode", 0) == record["returncode"], "conflicting-goal-receipt")
    return raw


def same_observation(known, at=None):
    """The original command and all its custody copies have one acquisition clock."""
    clocks = [r["observed"] for r in known if "observed" in r]
    if at is not None:
        clocks.append(at)
    return all(type(t) is int and t == clocks[0] for t in clocks)


def compare_return(ctx, attempt, record, submitted, raw, verify, known):
    """Each comparable attachment belongs to this one send, including its observation time."""
    # A changed clock on matching bytes is evidence, not a failure to find the source.
    require(same_observation(known, record["at"]), "conflicting-goal-receipt", delivery_conflict=True)
    copies, custody = [], sha256(wire(record))
    for old in known:
        if "custody" not in old:
            continue
        require(type(old["returncode"]) is int and old["returncode"] == record["returncode"],
                "wrong-goal-send-proof")
        # Re-open the exact source even for older, lossy summaries. The
        # record was a canonical frame, so all five fields can be verified.
        previous = dict(record, at=old["observed"], proof=old["source"])
        require(sha256(wire(previous)) == old["custody"], "wrong-goal-send-proof")
        if old["custody"] == custody:
            continue
        _, commands, messages, _ = native.send_layers(verify(ctx, previous))
        require(any(native.matches_notice(ctx.config, attempt, row, complete=True) for row in messages),
                "wrong-goal-send-proof")
        copies.append((commands, messages))
    reply = SimpleNamespace(returncode=record["returncode"], stdout=raw)
    return result(ctx.config, attempt, reply, submitted, record["at"], known=known, copies=copies)


def original(ctx, attempt, record, submitted, clock, verify, *, known=()):
    """Recheck the exact original send process result, never a replay or request status."""
    raw = return_source(ctx, attempt, record, submitted, clock, verify, known)
    return compare_return(ctx, attempt, record, submitted, raw, verify, known)


def _checked_send(ctx, row, source, verify):
    # A receipt from an older journal already records the successful exit.
    # Recheck its retained bytes before a new act, without changing history.
    saved = verify(ctx, dict(proof=source))
    accepted = native.send_bytes(saved, mapped=True)
    sent = original_message(saved, accepted)
    proof = mail_digest(sent)
    require(accepted["message"] == row["message"] and accepted["request"] == row["request"]
            and sent["created_at"] == row["clock"] and sent["delivered_at"] in (None, row["delivered_at"])
            and row.get("mail", proof) == proof and source == row.get("sent", row["source"]),
            "wrong-goal-send-proof")
    return proof, accepted["queued"]


def verify_sent(ctx, row, source, verify):
    return _checked_send(ctx, row, source, verify)[0]


def rechecked_receipt(ctx, row, verify):
    """Project an old receipt without rewriting it or losing a known queue observation."""
    _, queued = _checked_send(ctx, row, row["source"], verify)
    native.check_mail_time(row["clock"], row["submitted"], row["observed"], row["delivered_at"])
    return dict(row, queued=queued or row.get("queued", False))


def verify_received(ctx, row, verify):
    proof = verify_sent(ctx, row, row["sent"], verify)
    received = decode(verify(ctx, dict(proof=row["source"])))
    facts = native.check_mail(received, (row,), received=True)
    require(mail_digest(received) == proof and received["delivered_at"] is not None
            and received["delivered_at"] == row["delivered_at"]
            and facts.get("delivery_contract", "current_delivery") == "current_delivery",
            "conflicting-goal-receipt")


def read_mail(ctx, role, attempt, receipt, clock):
    """Only the exact recipient reads its own original. Do not retain unrelated rows."""
    c = ctx.config
    require(attempt["to"] == ("run:" + c["run"] if role == "owner" else c["origin"]), "wrong-goal-recipient")
    _, original = native.local_read(ctx, "check", "--all", "--types", "question")
    observed = clock()
    row, raw = native.unique_mail(orca.raw_messages(original), receipt["message"])
    proof = message(c, attempt, row, receipt["request"], receipt["submitted"], observed)
    require(proof == receipt["mail"] and row["created_at"] == receipt["clock"]
            and row["delivered_at"] is not None
            and receipt["delivered_at"] in (None, row["delivered_at"]), "wrong-goal-delivery")
    return dict(key=attempt["key"], message=row["id"], level=attempt["level"], goal=c["goal"],
                recipient=c[role], run=row["run_id"], request=receipt["request"], clock=row["created_at"],
                delivered_at=row["delivered_at"], source=retain(ctx, raw), sent=receipt["source"])
