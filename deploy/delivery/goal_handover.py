"""A pinned first batch for an existing mandate. Import never sends a notice."""
import re

from . import goal_facts as facts, goal_native as native
from .common import Blocked, digest, fields, fingerprint, require, sha256
from .flow import directory, frame, raw_file, wire
from .goal_coverage import recency
from .private_order import put


def inventory(originals, observations, attempts):
    def keys(items):
        refs = sorted(sha256(item) for item in items)
        require(len(refs) == len(set(refs)), "duplicate-goal-source")
        return refs

    require(originals and all(type(group) is tuple for group in (originals, observations, attempts)),
            "incomplete-goal-batch")
    for expected, raw in originals:
        require(sha256(raw) == digest(expected) and frame(raw)["kind"] != "observed", "wrong-goal-original")
    return dict(originals=keys(raw for _, raw in originals),
                observations=keys(observations), attempts=keys(attempts))


def contents(c, root, batch, at, until, proof):
    """Both modes use exactly the same original addresses and batch inventory."""
    require(c["handover"]["registry"] == directory(root.parent) and c["location"] == directory(root),
            "wrong-goal-holder")
    return dict(goal=batch.goal, anchor=batch.anchor, head=batch.head, holder=batch.holder,
                received=batch.received, at=at, until=until, proof=proof,
                **inventory(batch.originals, batch.observations, batch.attempts))


def manifest(c, root, batch, *, at, until, proof):
    """Called in original custody after full source verification. This creates no authority."""
    raw = wire(dict(version=1, **contents(c, root, batch, at, until, proof)))
    header(c, raw)
    return raw


def header(c, raw, *, limited=False):
    m = fields(frame(raw), "version goal anchor head holder received at until proof "
               "originals observations attempts" + (" segment" if limited else ""))
    require("handover" in c and type(m["version"]) is int and m["version"] == (2 if limited else 1)
            and m["goal"] == c["goal"] and m["anchor"] == sha256(wire(c))
            and m["holder"] == c["handover"]["holder"]
            and type(m["at"]) is type(m["until"]) is int
            and c["supervision"]["at"] <= m["at"] < m["until"] <= c["supervision"]["until"]
            and native.milliseconds(m["received"]) == c["received_at"], "wrong-goal-handover")
    for key in ("anchor", "head", "holder", "proof"):
        digest(m[key])
    if limited:
        s = fields(m["segment"], "start boundary")
        require("origin_route" in c and type(s["start"]) is int and c["received_at"] < s["start"] <= m["at"]
                and digest(s["boundary"]), "wrong-goal-segment")
    return m


def timeline(c, m, records):
    # The original string stays pinned. Only the first gap needs a conservative start.
    witnessed = min([m["at"], *(r["at"] for r in records.values())])
    timeline = dict(c, received_at=native.observed_end(m["received"], witnessed))
    if "segment" in m:
        timeline["audit_from"] = m["segment"]["start"]
    return timeline


def commitment(c, raw):
    """Return the independent custodian's comparison bytes, without enrolling a holder."""
    m = header(c, raw, limited="segment" in frame(raw))
    return "goal-holder-" + digest(m["goal"])[7:], wire(dict(
        anchor=m["anchor"], holder=m["holder"], head=m["head"], expected=sha256(raw)))


def holder(ctx, raw):
    name, binding = commitment(ctx.config, raw)
    require(directory(ctx.root.parent) == ctx.config["handover"]["registry"], "wrong-goal-holder")
    try:
        require(raw_file(ctx.root.parent / name) == binding, "wrong-goal-holder")
    except OSError:
        raise Blocked("missing-goal-holder") from None


def batch(ctx, expected, raw, originals, observations, attempts, *, limited=False):
    require(digest(expected) == sha256(raw), "wrong-goal-handover")
    m = header(ctx.config, raw, limited=limited)
    holder(ctx, raw)
    index = inventory(originals, observations, attempts)
    require(all(m[k] == index[k] for k in index), "incomplete-goal-batch")
    return m


def reopen(ctx, events, verify):
    # Route verification must survive a crash even before the first import.
    start = 1
    if "origin_route" in ctx.config:
        while start < len(events) and events[start]["action"] in (
                "route-seen", "route-conflict", "route-revocation-pending",
                "route-revoked", "route-revocation-verified", "route-stale"):
            start += 1
    if start == len(events):
        return None
    require(events[start]["action"] == "handover", "wrong-goal-history")
    data = events[start]["data"]
    m = data["manifest"]
    holder(ctx, wire(m))
    verify(ctx, m)
    originals, observations = [], []
    for ref, row in data["records"].items():
        raw = wire(row)
        require(ref == sha256(raw), "wrong-goal-original")
        source = verify(ctx, row)
        if row["kind"] == "observed":
            require(raw == observation(source), "wrong-goal-projection")
            observations.append(source)
        else:
            originals.append((ref, raw))
    for row in data["attempts"]:
        verify(ctx, row)
    index = inventory(tuple(originals), tuple(observations), tuple(map(wire, data["attempts"])))
    require(all(m[k] == index[k] for k in index), "incomplete-goal-batch")
    for event in events[start + 1:]:
        require(event["action"] != "handover", "wrong-goal-history")
        if event["action"] == "facts":
            for ref, row in event["data"].items():
                require(sha256(wire(row)) == ref, "wrong-goal-original")
                verify(ctx, row)
    return events[start]


def observation(raw):
    p = frame(raw)
    return wire(dict(goal=p["goal"], kind="observed", ref=p["ref"], by=p["coordinator"],
                     at=p["at"], proof=sha256(raw)))


def disputes(events, records):
    cases = {fingerprint(e): e for e in events if e["action"] == "dispatch-conflict"}
    reviews = [row for row in records.values() if row["kind"] == "dispatch-reviewed"]
    decisions = {row["ref"]: row for row in reviews}
    require(len(decisions) == len(reviews) and decisions.keys() <= cases.keys(), "wrong-goal-review")
    return cases, decisions


def dispatch_review(c, raw, *, ref, at, proof):
    """Custody binds its original to the exact recorded disagreement, not a permission to send."""
    m = header(c, raw, limited="segment" in frame(raw))
    require(type(at) is int and m["at"] <= at < c["supervision"]["until"], "wrong-goal-review")
    return wire(dict(kind="dispatch-review", manifest=sha256(raw), ref=digest(ref), at=at, proof=digest(proof)))


def adjudicate(events, records, sources, added):
    """A custody decision may confirm an exit, never remove or move an original."""
    conflicts, witnesses = facts.progress_conflicts(records, sources)
    cases, decisions = disputes(events, records)
    pending, confirmed, known = {}, set(), set()
    for key, event in cases.items():
        review = decisions.get(key)
        for ref, pair in event["data"]["conflicts"].items():
            claim, end = pair["claim"], pair["end"]
            require(sha256(wire(claim)) == ref, "wrong-goal-original")
            dispatch = facts.dispatch_key(claim)
            obs = witnesses.get((dispatch, end["state"]))
            if obs:
                require(obs["identity"] == end["identity"], "changed-goal-dispatch")
                require(obs["clock"] == end["clock"], "conflicting-goal-clock")
            present = obs and obs["at"] <= end["at"]
            known.add(fingerprint(pair))
            if review:
                require(present and review["at"] >= event["at"], "unconfirmed-goal-exit")
                # Earlier accepted registrations remain in the ledger, clipped by
                # the actual exit. Never promote a new contradictory registration.
                if ref not in added:
                    confirmed.add(ref)
            else:
                pending.setdefault(key, {})[dispatch] = None if present else end["at"]
    new = {ref: pair for ref, pair in conflicts.items() if ref not in confirmed and fingerprint(pair) not in known}
    # Replaying the rejected input does not create another challenge. Empty
    # reads and unrelated duties can proceed with the unresolved fence intact.
    affected = {facts.dispatch_key(pair["claim"]) for ref, pair in conflicts.items() if ref not in confirmed}
    rejected = any(facts.dispatch_key(records[r["ref"]] if r["kind"] == "observed" else r) in affected
                   for r in added.values())
    return new, rejected, pending


def entries(root, originals, observations):
    yield from originals
    directory(root / "proofs")
    for raw in observations:
        entry = observation(raw)
        put(root / "proofs" / sha256(raw)[7:], raw)
        yield sha256(entry), entry


def coverage(records, sources, at, cutoff):
    """Every live claim needs its own fresh, affirmative observation."""
    require(all(row["at"] <= at for row in records.values()), "post-batch-goal-event")
    # A sibling can already have established a Dispatch-wide cutoff.
    # Its evidence never replaces this registration's own observation.
    closing, _ = facts.closure(records)
    history = [dict(o, ref=ref) for ref, values in sources.items() for o in values
               if closing is None or facts.reading_at(o) <= closing]
    ends, _, _ = facts.windows(records, history)
    for ref, row in records.items():
        if row["kind"] in ("released", "wait", "decision", "holder-wait"):
            require(row.get("ref", row.get("blocker")) in records, "incomplete-goal-batch")
        if row["kind"] not in facts.WORK:
            continue
        readings = sources.get(ref, [])
        require(readings, "incomplete-goal-batch")
        if ends[ref] > cutoff and all(o["state"] == "active" for o in readings):
            require(max(readings, key=recency)["fresh_until"] > cutoff, "stale-goal-batch")


def prior(c, raw, at):
    """Audit only. No command or destination is taken from a historical attempt."""
    row = fields(frame(raw), "goal level key gap_since issued_at status proof", "message request")
    level, gap, issued = row["level"], row["gap_since"], row["issued_at"]
    status = row["status"]
    require(level in dict(native.LEVELS) and row["goal"] == c["goal"]
            and type(gap) is type(issued) is int and c["received_at"] <= gap
            and gap + dict(native.LEVELS)[level] <= issued <= at
            and row["key"] == fingerprint([c["goal"], level, gap])
            and status in ("accepted", "queued", "rejected", "unknown")
            and ("message" in row) == (status in ("accepted", "queued"))
            and ("message" not in row or (isinstance(row["message"], str)
                                          and re.fullmatch(r"msg_[a-z0-9_-]+", row["message"])))
            and ("request" not in row or native.valid_request(row["request"])), "wrong-goal-attempt")
    return row


def readback(c, first, records, messages):
    originals = {sha256(wire(r)): r for r in first["attempts"] if r["status"] == "unknown"}
    seen = set()
    for row in records.values():
        if row["kind"] != "notice-result":
            continue
        ref = row["ref"]
        old = originals.get(ref)
        require(old and ref not in seen and row["at"] >= old["issued_at"]
                and row["status"] != "unknown" and row["proof"] != old["proof"]
                and row.get("request") == old.get("request") and row.get("message") not in messages,
                "conflicting-goal-attempt")
        seen.add(ref)
        if "message" in row:
            messages.add(row["message"])
        # Reuse the original key, level and clocks. Only the outcome can change.
        result = dict(old, status=row["status"], proof=row["proof"])
        if "message" in row:
            result["message"] = row["message"]
        prior(c, wire(result), row["at"])


def outcome(row, through):
    status = row["status"]
    data = dict(key=row["key"], source=row["proof"], request=row.get("request"))
    if status in ("accepted", "queued"):
        data.update(message=row["message"], queued=status == "queued", via="historical")
        status = "receipt"
    return dict(action=status, data=data, at=through)


def same_gap(c, records, readings, issued, gap, start, *, known=None):
    if start is None:
        return False
    if start <= gap:
        return True  # An earlier end can advance the deadline without changing an actual issue.

    # An index seen before issue can be refined within its millisecond by
    # the same Dispatch. A companion in a later snapshot is not prior proof.
    # Local issues have an exact journal boundary, even for same-ms
    # observations. Imports only have the custodian's original snapshots.
    if known is None:
        known = [r for r in readings if "observed" in r and r["observed"] <= issued]
    indexed = {dispatch for dispatch, r in facts.dispatch_ends(records, known).items()
               if r["state"] == "task-ended" and r["at"] == gap}
    if not indexed or facts.replay(c, records, known, issued)["gap_since"] != gap:
        return False

    # Remove only those refinements. Even a late report of another worker,
    # a recovery or a loss must still participate in identifying the segment.
    original = [r for r in readings if not (
        r["state"] == "exited" and r not in known and r["at"] == start
        and facts.exit_key(r)[0] == gap and facts.dispatch_key(records[r["ref"]]) in indexed)]
    return len(original) < len(readings) and facts.replay(c, records, original, issued)["gap_since"] == gap


def verify_attempts(c, records, readings, rows):
    used, messages, requests = set(), set(), set()
    proofs = {r["proof"] for r in records.values()}
    closed = min((r["at"] for r in records.values() if r["kind"] in facts.CLOSED), default=None)
    for row in sorted(rows, key=lambda r: r["issued_at"]):
        level, gap, issued = row["level"], row["gap_since"], row["issued_at"]
        if issued < c.get("audit_from", 0):
            # Keep the original key and outcome for reconciliation. The
            # earlier timeline cannot certify a gap or discharge a later one.
            start = gap
        else:
            start = facts.replay(c, records, readings, issued)["gap_since"]
            require(gap >= c.get("audit_from", 0) and same_gap(c, records, readings, issued, gap, start),
                    "conflicting-goal-attempt")
        require((closed is None or issued < closed)
                and (start, level) not in used and row.get("message") not in messages
                and row.get("request") not in requests and row["proof"] not in proofs,
                "conflicting-goal-attempt")
        used.add((start, level))
        proofs.add(row["proof"])
        if "message" in row:
            messages.add(row["message"])
        if "request" in row:
            requests.add(row["request"])


def audit_rows(data):
    """Reconstruct accounting views without writing new issue or receipt events."""
    for row in data["attempts"]:
        attempt = {k: row[k] for k in ("level", "key", "goal", "issued_at", "gap_since")}
        yield dict(action="issue", data=dict(attempt, historical=True), at=row["issued_at"])
        yield outcome(row, data["manifest"]["at"])
