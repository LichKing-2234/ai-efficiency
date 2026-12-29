"""A reassigned chat can inspect an independently pinned past check. It cannot obtain a Batch."""
import fcntl
import os

from delivery import goal, goal_facts as facts, goal_handover, goal_segment
from delivery.common import canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import raw_file, wire
from delivery.journal import locked
from delivery.peers import session
from . import batch, batch_clock, goal_link, handoff, issuer, origin, policy, seed, sources, supervised

WRONG = "unverified-goal-transfer"
STALE = goal_link.STALE


def decision(view, route, series, run):
    """Reproduce the protected decision from the current item, never an exported history."""
    snapshot, assignment = {}, {}
    rows = origin.native_rows(route, seed.CONTROL, snapshot=snapshot, assignment=assignment)
    require(snapshot and not any(r["kind"] in ("closed", "cancelled", "revoked", "withdrawn", "deleted")
            or r.get("revokedAt") or r.get("deletedAt") for r in rows), WRONG)
    c = view.watch.config
    handoff.item_link(dict(route, session=c["coordinator"], request=view.initial["request"]), rows)
    ask = origin.event_id(route["question"])
    replies = [r for r in rows if (r.get("data") or {}).get("answers") in (ask, [ask])]
    moves = [r for r in rows if r["kind"] == "reassigned"]
    # Only one move has unambiguous endpoints without an intermediate chat's evidence.
    require(len(replies) == len(moves) == 1, WRONG)
    reply, move = replies[0], moves[0]
    handoff.explicit(reply, rows, ask)
    require(all(canonical(origin.principal(r)) == canonical(origin.principal(reply))
                for r in rows if r["actor"]["kind"] == "owner"), WRONG)
    actor = move["actor"]
    require(actor["kind"] == "owner" or (actor["kind"] == "bot"
            and actor.get("botId") == rows[0]["actor"]["botId"]
            and actor.get("chatId") in (session(c["coordinator"]), session(route["session"]))), WRONG)
    require(c["received_at"] <= rows[0]["at"] and int(ask[1:]) < int(reply["id"][1:]) < int(move["id"][1:]), WRONG)
    end = max(i for i, row in enumerate(rows) if origin.decision_event(row))
    expected = issuer.mandate(["read-goal-history", view.link, route, run, series, snapshot, rows[:end + 1]])
    return expected, reply["at"], rows[end]["at"], fingerprint([assignment, rows])


def authority(view, index, reader):
    ctx, source = view.watch, view.source()
    c, series = ctx.config, index["series"]
    approved = fields(index["decision"], "route expected")
    route = fields(approved["route"], "session tenant item question request orca")
    request = handoff.selectors(route["request"])
    require(c["owner"] == c["coordinator"] != c["origin"] == source["request"]["sender"] == request["sender"]
            and reader == policy.own_session() == route["session"]
            and reader not in (c["owner"], c["origin"], c.get("verifier"), index["holder"]["session"])
            and route["orca"] == c["binaries"]["orca"] and type(series) is list and len(series) >= 2
            and series[0] == dict(id=source["request"]["handoff"], envelope=digest(source["envelope"]))
            and request["handoff"] == series[0]["id"] and request.get("updates") == [r["id"] for r in series[1:]],
            WRONG)
    for row in series:
        digest(fields(row, "id envelope")["envelope"])
    instance = origin.identify(ctx, reader, chat=True)
    run = handoff.bound(ctx, origin.invoke, route)
    with handoff.Reading(view.trust, reader, run) as reading:
        if request["run"] == c["run"]:
            require(request["generation"] >= c["generation"], WRONG)
            timeline = batch.series(ctx, source, series, reading)
            require(goal_link._received_at(c, timeline[0]["delivered"]) == c["received_at"], WRONG)
            created, delivered = (handoff.timestamp(timeline[-1][k]) for k in ("created", "delivered"))
        else:
            # The first delivery is already pinned in the original mandate. Never select the old Run.
            update = handoff.last_update(ctx, origin.invoke, request, reading)
            require(update["envelope"] == series[-1]["envelope"], WRONG)
            created, delivered = update["created"], update["delivered"]
        expected, answer, last, snapshot = decision(view, route, series, run)
        require(answer * 1_000_000 <= created <= delivered <= index["at"] * 1_000_000
                and last <= index["at"] and expected == digest(approved["expected"]), WRONG)
        require(handoff.bound(ctx, origin.invoke, route) == run
                and origin.identify(ctx, reader, chat=True) == instance, WRONG)
        return instance, run, snapshot


def ledger(view, index, log, records):
    ctx, c = view.watch, view.watch.config
    if "handover" in c:
        pin = fields(sources.fact(view.trust, "goal-checkpoint", STALE), "link holder imported head")
        imported = goal_handover.reopen(ctx, log.events, goal.verify_proof)
        require(imported and fingerprint(imported) == digest(pin["imported"]) and log.head == digest(pin["head"])
                and pin["link"] == view.link and pin["holder"] == c["handover"]["holder"], STALE)
        manifest = imported["data"]["manifest"]
        # The first batch also captured its own projections, all reverified by reopen.
        require(manifest["head"] == index["head"] and manifest["proof"] == index["coverage"]
                and all(manifest[k] == sorted(index[k]) for k in ("originals", "attempts"))
                and set(index["observations"]) <= set(manifest["observations"])
                and ("segment" in manifest) == ("segment" in index), STALE)
        if "segment" in manifest:
            cut = supervised.comparison(c, index, imported["data"]["records"], manifest["received"], manifest["at"])
            require(sha256(cut) == manifest["segment"]["boundary"], STALE)
            goal_segment.originals(ctx, imported["data"], goal.verify_proof, log.events)
        return goal_handover.timeline(c, manifest, records), set()

    require(log.head == digest(index["head"]) and canonical(records) == canonical(batch.originals(view, index)), STALE)
    for e in log.events:
        if e["action"] == "observation":
            batch.check_observation(records, e["data"], e["at"])
    attempts, inbox = batch.notice_history(ctx, log.events)
    known = [sha256(wire(a)) for a in attempts.values() if a.get("status") not in (None, "unknown")]
    require(index["attempts"] in (known, [sha256(wire(a)) for a in attempts.values()]), STALE)
    return c, {r["key"] for r, *_ in batch.missing_receipts(inbox)}


def history(view, index, reader, log):
    ctx = view.watch
    first = log.events[0]
    require(first["action"] == "entrusted" and first["data"] == ctx.anchor
            and raw_file(ctx.root / "enrolled") == fingerprint(first).encode()
            and not os.path.lexists(ctx.cancel) and log.events[-1]["at"] <= index["at"]
            and all(a["at"] <= b["at"] for a, b in zip(log.events, log.events[1:])), STALE)
    check = next((e for e in reversed(log.events) if e["action"] == "check"), None)
    require(check is not None, STALE)
    records = {k: row for group in goal.history(log, "facts") for k, row in group.items()}
    facts.cross_check(ctx.config, records)
    source = view.source()
    if "holder" in source:
        batch.check_holder(view, source, index, records)
    else:
        require("supervision" not in ctx.config and index["holder"] == dict(
            key=view.key, anchor=ctx.anchor, session=ctx.config["coordinator"]), WRONG)
    for ref, row in records.items():
        require(row["kind"] not in facts.CLOSED and reader not in (row.get("session"), row.get("coordinator")), WRONG)
        if row["kind"] == "admitted":
            require(view.receipt(row["order"]) == (ref, wire(row)), STALE)
    timeline, uncertain = ledger(view, index, log, records)
    state = check["data"]["state"]
    attempts = goal.attributed_attempts(log, timeline, records, goal.retained(ctx, log), state)
    keys = {a["key"] for a in attempts}
    require(len(keys) == len(attempts) and set(state["unresolved"]) <= keys, STALE)
    uncertain.update(state["unresolved"])
    uncertain.update(keys - goal.accounted(log))
    account = goal.accounting(log, state, attempts, sorted(uncertain))
    notices = [{k: n[k] for k in ("level", "issued_at", "gap_since", "due_at", "status")}
               for n in account["notices"].values()]
    result = dict(result="original-history", imported=False, admitted=False, can_return=False,
                  received_at=ctx.config["received_at"], checked_at=check["at"], recorded_at=log.events[-1]["at"],
                  covered_at_check=state["covered"], indeterminate_at_check=state["indeterminate"],
                  order_evidence="recorded" if any(r["kind"] == "admitted" for r in records.values()) else "unknown",
                  gap_since=state["gap_since"], gaps=state["gaps"], next_at=state["next_at"],
                  pending=[dict(level=level, due_at=at) for level, at in goal.pending(state, attempts)],
                  notices=notices, unknown_notices=len(uncertain), pending_originals=len(index["pending"]),
                  missed=account["missed"])
    require(("segment" in index) == ("segment" in state), STALE)
    if "segment" in state:
        result.update(limited_history=True, unverified=state["segment"]["unverified"])
    return result


def pinned(view, index, identity):
    """Both locks are local and nonblocking. Never create a journal or hold a lock during a native read."""
    ctx, trust = view.watch, view.trust
    fd = os.open(ctx.root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ctx.verify(sample=batch_clock.sample)
        ctx.existing()
        with locked(ctx.root / "continuity") as log:
            result = history(view, index, identity["session"], log)
            fresh = sources.Sources(trust, probe_source=True)
            require(fresh.scope == view.link and fresh.identity(os.getpid(), "origin") == identity
                    and view.source() == view.initial
                    and canonical(sources.fact(trust, "goal-batch", STALE)) == canonical(index), STALE)
            batch_clock.checkpoint()
            return log.head, result
    finally:
        os.close(fd)


@batch_clock.serial()
def historical(trust):
    ports = sources.Sources(trust, probe_source=True)
    identity = ports.identity(os.getpid(), "origin")
    reader = identity["session"]
    view = goal_link.Link(trust, identity["subject"], expected=ports.scope)
    c = view.watch.config
    if reader == c["coordinator"]:
        return None  # The original coordinator still uses the complete first-batch checks.
    require("directive" not in view.initial and ("supervision" not in c or "handover" in c), WRONG)
    index, _, through = batch.read_index(view, identity)
    require(digest(index["head"]) and type(index["pending"]) is list, STALE)
    with goal_link.commands(through):
        observed = authority(view, index, reader)
        head, result = pinned(view, index, identity)
        require(authority(view, index, reader) == observed, STALE)
        require(pinned(view, index, identity) == (head, result), STALE)
        batch_clock.checkpoint()
        return result
