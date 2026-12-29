"""Owner-context, read-only Orca item acquisition. Never called by the worker/execution arm."""
import os
import re
import time
from types import SimpleNamespace

from delivery.common import canonical, decode, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import wire
from delivery.native_process import invoke
from delivery.peers import session
from delivery.private_order import natural
from . import batch_clock, handoff


def _observed_ms():
    return batch_clock.sample(time.time_ns() // 1_000_000)


def event_id(value):
    require(re.fullmatch(r"e[1-9][0-9]*", identifier(value)), "invalid-item-event")
    return value


def delegation(value):
    """Identity resolved by the originating bot, never a worker's account of a conversation."""
    fields(value, "version source tenant owner actor session item delegation question answer orca")
    require(type(value["version"]) is int and value["version"] == 1 and value["source"] == "orca-native"
            and natural(value["item"]) and value["session"] == "orca_session_id:" + session(value["session"])
            and digest(value["orca"]) and digest(value["actor"]), "missing-native-delegation")
    original = fields(value["delegation"], "id actor kind at original")
    require(original["kind"] in ("owner-input", "owner-handoff")
            and identifier(original["actor"]) == identifier(value["owner"])
            and 10**12 <= natural(original["at"]) <= _observed_ms() and digest(original["original"]),
            "not-original-owner")
    require(event_id(value["question"]) != event_id(value["answer"]), "unbound-owner-question")
    if original["kind"] == "owner-handoff":
        # The native message id is the original, globally unique event. The owner context,
        # originating or receiving Run, key, version and item are bindings, never new entitlement.
        require(re.fullmatch(r"msg_[a-z0-9_-]+", identifier(original["id"])), handoff.INVALID)
        return fingerprint(["ae-orca-owner-handoff-v1", original["id"]])
    # Changing the item, question, file location or approval cannot buy another use of this message.
    return fingerprint(["ae-origin-v1", identifier(value["tenant"]), value["owner"], identifier(original["id"])])


def pages(read, number, *, snapshot=None):
    """Require a single stable snapshot. Do not silently accept a truncated first page or moving tail."""
    records, seen = [], set()
    after = last = None
    clock = 0
    while True:
        page = read(after)
        item = page["item"]
        identity = item.get("number", item.get("id"))
        require((type(identity) is int and identity == number) or identity == str(number), "wrong-native-item")
        tail = event_id(item["lastEventId"])
        # The number can be reused across Bots. Pin the immutable identity whenever
        # the installed CLI supplies it, including its presence on every page.
        identity = {k: item[k] for k in ("uid", "id") if k in item}
        require(all(type(v) in (str, int) and v for v in identity.values()), "wrong-native-item")
        if last is None:
            last, first = tail, identity
            if snapshot is not None:
                snapshot.update(identity)
        require(identity == first and not any(data.get(flag) for data in (page, item)
                for flag in ("truncated", "eventsTruncated", "next_cursor")), "truncated-item-history")
        require(last == tail and type(page["events"]) is list and page["events"], "changed-or-empty-item-page")
        for row in page["events"]:
            eid = event_id(row["id"])
            stamp = natural(row["at"])
            require(eid not in seen and max(clock, 10**12) <= stamp <= _observed_ms()
                    and (not records or int(eid[1:]) > int(records[-1]["id"][1:])),
                    "unordered-or-reused-item-event")
            clock = stamp
            seen.add(eid)
            records.append(row)
        # Some Orca builds omit nextCursor entirely at EOF. An empty page, a
        # moving tail, an omitted intermediate cursor or a partial EOF never pass.
        after = page.get("nextCursor")
        for flag in ("hasMore", "has_more"):
            require(all(flag not in data or data[flag] is (after is not None) for data in (page, item)),
                    "truncated-item-history")
        if after is None:
            require(records[-1]["id"] == last, "truncated-item-history")
            return records
        require(after == records[-1]["id"] and after != last, "invalid-item-cursor")


def inspect(source, read):
    """Bind the entire decision trail; never infer approval from words or the selected option number."""
    return projection(source, pages(read, source["item"]))


def principal(row):
    return {k: v for k, v in row["actor"].items() if k != "device"}


def projection(source, rows):
    key = delegation(source)
    ask, reply = source["question"], source["answer"]
    timeline = {event["id"]: event for event in rows}
    require(ask in timeline and reply in timeline, "missing-native-decision")
    question, answer = timeline[ask], timeline[reply]
    require(question["kind"] == "commented" and question["data"].get("ask")
            and question["actor"]["kind"] != "owner" and source["delegation"]["at"] <= question["at"]
            and question["at"] <= answer["at"] and int(ask[1:]) < int(reply[1:]),
            "unbound-owner-question")
    pointer = answer["data"].get("answers")
    require(answer["kind"] == "commented" and answer["actor"]["kind"] == "owner"
            and str(answer["actor"].get("id", source["owner"])) == source["owner"]
            and fingerprint(answer["actor"]) == source["actor"] and pointer in (ask, [ask]),
            "not-original-owner")
    # Preserve the exact question, answers (including free text), amendments and later asks.
    # No complete item, answer text or personal identifier passes to a worker or controller.
    decisions = []
    for event in rows:
        actor = event["actor"]["kind"]
        data = event.get("data") or {}
        if decision_event(event):
            if actor == "owner":
                # Device metadata was added after some owner events. The original
                # authenticated chat, made event, item and exact answer are already
                # bound. Never discard a differing actor id or any decision bytes.
                require(fingerprint(event["actor"]) == source["actor"] or (
                    source["delegation"]["kind"] == "owner-handoff"
                    and canonical(principal(event)) == canonical(principal(answer))), "not-original-owner")
            if data.get("answers") is not None:
                require(actor == "owner", "not-original-owner")
            decisions.append(fingerprint(event))
    require(fingerprint(question) in decisions and fingerprint(answer) in decisions,
            "incomplete-native-history")
    return dict(key=key, source=fingerprint(source), item=source["item"], question=fingerprint(question),
                answer=fingerprint(answer), decisions=fingerprint(decisions),
                last=rows[-1]["at"], cursor=rows[-1]["id"], events=fingerprint(rows), count=len(rows))


def decision_event(row):
    data = row.get("data") or {}
    return (row["actor"]["kind"] == "owner" or "ask" in data or "answers" in data
            or row["kind"] in ("cancelled", "closed", "revoked", "withdrawn", "reopened",
                               "reassigned", "edited", "deleted", "amended"))


def native_rows(source, cwd, *, snapshot=None, assignment=None):
    """Only in the independently authenticated originating bot context, never via coordinator --from."""
    require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(source["session"]),
            "origin-context-required")
    ctx = SimpleNamespace(config=dict(binaries=dict(orca=source["orca"])), root=cwd)

    chat = session(source["session"]) if "handoff" in source.get("request", {}) else None
    bot_ids = set()

    def read(cursor):
        args = ["bot", "item", "show", str(source["item"]), "--environment", "local", "--json"]
        if cursor is not None:
            args += ["--after", event_id(cursor)]
        handoff.checkpoint()
        result = invoke(ctx, "orca", args)
        handoff.checkpoint()
        require(result.returncode == 0, "native-item-unavailable")
        response = decode(result.stdout)
        require(response["ok"] is True, "native-item-unavailable")
        item = response["result"]["item"]
        if chat is not None:
            owner = item.get("chat")
            require(type(owner) is dict and owner.get("id") == chat, "wrong-native-item")
            assignee = item.get("assignee") or {}
            current = {identifier(row["botId"]) for row in (owner, item, assignee) if "botId" in row}
            bot_ids.update(current)
            if assignment is not None:
                # A transfer must retain the same current assignment across every page and both reads.
                present = {k: item[k] for k in ("version", "assignee", "botId") if k in item}
                present["chat"] = owner["id"]
                require(current and type(assignee) is dict and assignee.get("kind") != "owner"
                        and (not assignment or canonical(assignment) == canonical(present)), "wrong-native-item")
                assignment.update(present)
        require(item.get("status") not in ("cancelled", "closed", "revoked", "withdrawn", "done")
                and not any(item.get(k) for k in ("closedAt", "cancelledAt", "revokedAt", "deletedAt")),
                "revoked-or-changed-delegation")
        return response["result"]

    rows = pages(read, natural(source["item"]), snapshot=snapshot)
    require(not bot_ids or bot_ids == {rows[0]["actor"].get("botId")}, "wrong-native-item")
    return rows


def capture(message, *, tenant, owner, item, question, orca, cwd):
    """Called only by the originating bot's authenticated owner-input reader.

    The original stays in that context. Neither this API nor the CLI signs, accepts pasted answer
    text, visits another chat or trusts a dispatch as the source of an owner's delegation.
    """
    fields(message, "id kind actor session at raw")
    require(message["kind"] == "owner-input" and message["actor"] == owner
            and type(message["raw"]) is bytes and message["raw"], "not-original-owner")
    delegation = {k: message[k] for k in ("id", "kind", "actor", "at")}
    delegation["original"] = sha256(message["raw"])
    source = dict(version=1, source="orca-native", tenant=tenant, owner=owner,
                  session=message["session"], item=natural(item), delegation=delegation,
                  question=event_id(question), orca=digest(orca))
    return export_native(source, cwd)


def export_native(source, cwd):
    """Run inside the trusted native exporter. Input is its own resolved owner/message/item binding.

    Never sign here. The origin must authorize the original message and own this bot first.
    Exactly one direct owner answer to the pinned question is required; later decisions are included.
    """
    fields(source, "version source tenant owner session item delegation question orca")
    ask = event_id(source["question"])
    rows = native_rows(source, cwd)
    replies = [row for row in rows if row["kind"] == "commented"
               and row["actor"]["kind"] == "owner" and row["data"].get("answers") in (ask, [ask])]
    require(len(replies) == 1, "ambiguous-native-decision")
    resolved = dict(source, answer=replies[0]["id"], actor=fingerprint(replies[0]["actor"]))
    return wire(dict(source=resolved, proof=projection(resolved, rows)))


def acquire(source, cwd, *, cursor=None):
    delegation(source)
    rows = native_rows(source, cwd)
    now = projection(source, rows)
    if cursor is None:
        return now
    prefix = [i for i, row in enumerate(rows) if row["id"] == cursor]
    require(len(prefix) == 1, "lost-native-cursor")
    return dict(original=projection(source, rows[:prefix[0] + 1]), current=now)


def current(export, query, *, cwd, message, state):
    """Independent native handler for a single export's current decision, including later edits.

    Both message and state must come from the original authority on this read, never the query.
    """
    fields(export, "source proof")
    source, proof = export["source"], export["proof"]
    verify(source, proof)
    require(query == dict(key=proof["key"], cursor=proof["cursor"]), "wrong-origin-projection")
    fields(message, "id kind actor session at raw")
    original = source["delegation"]
    require(state == "active" and message["session"] == source["session"]
            and all(message[k] == original[k] for k in ("id", "kind", "actor", "at"))
            and sha256(message["raw"]) == original["original"], "revoked-or-changed-delegation")
    result = dict(state=state, **acquire(source, cwd, cursor=proof["cursor"]))
    fresh(source, proof, result)
    return result


def fresh(source, original, result):
    fields(result, "state original current")
    require(result["state"] == "active" and canonical(result["original"]) == canonical(original),
            "revoked-or-changed-delegation")
    now = verify(source, result["current"])
    require(all(now[k] == original[k] for k in ("question", "answer", "decisions"))
            and now["last"] >= original["last"] and now["count"] >= original["count"]
            and (now == original or (now["count"] > original["count"]
                 and int(now["cursor"][1:]) > int(original["cursor"][1:]))),
            "revoked-or-changed-delegation")


def verify(source, proof):
    fields(proof, "key source item question answer decisions last cursor events count")
    binding(compact(proof))
    require(proof["key"] == delegation(source) and proof["source"] == fingerprint(source)
            and proof["item"] == source["item"] and source["delegation"]["at"] <= proof["last"],
            "wrong-origin-projection")
    return proof


def binding(proof):
    if type(proof) is dict and "directive" in proof:
        fields(proof, "key source directive goal orca decisions last cursor events count reserved")
        reserved = proof["reserved"]
        require(10**12 <= natural(proof["last"]) <= _observed_ms() and natural(proof["count"])
                and len({digest(proof[k]) for k in ("key", "source", "directive", "goal", "orca",
                                                   "decisions", "cursor", "events")}) == 8
                and type(reserved) is list and len(reserved) >= 5
                and sorted({digest(value) for value in reserved}) == reserved, "wrong-origin-projection")
        return proof
    fields(proof, "key source question answer decisions last cursor events count")
    require(digest(proof["key"]) and digest(proof["source"]) and digest(proof["cursor"])
            and 10**12 <= natural(proof["last"]) <= _observed_ms()
            and natural(proof["count"]) >= 2 and len({digest(proof[k]) for k in
            ("question", "answer", "decisions", "events")}) == 4, "wrong-origin-projection")
    return proof


def compact(proof):
    """Even the native item number and answer cursor need not leave the source context."""
    return dict({k: v for k, v in proof.items() if k not in ("item", "cursor")},
                cursor=fingerprint([natural(proof["item"]), event_id(proof["cursor"])]))


def _agent(ctx, here, verb, *args):
    require(verb in ("show", "read") and session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(here),
            "origin-context-required")
    handoff.checkpoint()
    call = invoke(ctx, "orca", ["agent", verb, here, *args, "--environment", "local", "--json"])
    handoff.checkpoint()
    require(not call.returncode, "origin-context-required")
    body = decode(call.stdout)
    require(body["ok"] is True, "origin-context-required")
    return body["result"]


def identify(ctx, here, *, chat=False):
    """Resolve exactly one live local instance of the enrolled caller. Never enumerate other agents."""
    require(here == "orca_session_id:" + session(here), "origin-context-required")
    found = _agent(ctx, here, "show")
    names = ("sessionId", "orcaSessionId", "session_id", "orca_session_id")
    identities = []
    def location(part):
        require(type(part) is dict and part, "ambiguous-origin-instance")
        env = part.get("environment", "local")
        env = env.get("id") if isinstance(env, dict) else env
        require(env == part.get("hostId", "local") == "local"
                and part.get("isOpen", True) is True and part.get("state") not in ("closed", "sleeping", "exited")
                and not any(part.get(k) for k in ("dispatchId", "dispatch_id", "taskId", "task_id",
                                                   "isWorker", "isSleeping")), "origin-context-required")
        return {k: part[k] for k in ("id", "instanceId", "worktreeId", "terminalHandle") if k in part}

    parent = None
    if type(found) is dict:
        identities.extend(found[k] for k in names if k in found)
    if chat or (type(found) is dict and "places" in found):
        require(type(found) is dict and found.get("kind") == "chat"
                and found.get("orcaSessionId") == session(here), "origin-context-required")
        parent = location(found)
        found = found.get("places")
        require(type(found) is list, "ambiguous-origin-instance")
    elif isinstance(found, dict):
        containers = [found[k] for k in ("agents", "instances", "locations", "agent") if k in found]
        require(len(containers) <= 1, "ambiguous-origin-instance")
        found = containers[0] if containers else found
    rows = [found] if isinstance(found, dict) else found
    require(type(rows) is list and len(rows) == 1, "ambiguous-origin-instance")
    row = rows[0]
    instance = location(row)
    identities.extend(row[k] for k in names if k in row)
    require(all(session(v) == session(here) for v in (identities or [row.get("id")])), "origin-context-required")
    # A moving native instance must not be substituted during a multi-page read.
    return fingerprint([identities or [row["id"]], parent, instance])


def original_message(ctx, route, rows):
    """Use an owner event on this item, or an explicitly scoped message in this same native chat."""
    request = route["request"]
    if "event" in request:
        ref = event_id(fields(request, "event")["event"])
        matches = [r for r in rows if r["id"] == ref]
        require(len(matches) == 1 and int(ref[1:]) < int(route["question"][1:]),
                "native-owner-original-unavailable")
        original = matches[0]
        require(original["kind"] in ("created", "commented") and "answers" not in (original.get("data") or {}),
                "not-original-owner")
        # Event numbers can be scoped to an item. Never let a new answer become the consumption key.
        return original, fingerprint(["item", route["item"], ref]), []
    fields(request, "message limit")
    number = natural(request["limit"])
    require(number <= 100, "native-owner-original-unavailable")
    conversation = _agent(ctx, route["session"], "read", "--limit", str(number))
    entries = conversation.get("entries", conversation.get("messages"))
    require(type(entries) is list and len(entries) <= number, "native-owner-original-unavailable")
    ref = identifier(request["message"])
    matches = [row for row in entries if row.get("id") == ref]
    require(len(matches) == 1, "native-owner-original-unavailable")
    original = matches[0]
    relevant = []
    seen = set()
    for entry in entries:
        # The official transcript must supply owner identity and item linkage. A role label,
        # pasted text, terminal transcript or dispatch without that context cannot authorize.
        if entry.get("itemId") not in (route["item"], str(route["item"])):
            require(entry is not original and (entry.get("itemId") is not None or
                    ((entry.get("actor") or {}).get("kind") != "owner" and entry.get("role") != "user")),
                    "native-owner-original-unavailable")
            continue
        stamp = natural(entry["at"])
        require(entry.get("actor", {}).get("kind") and identifier(entry["id"]) not in seen
                and stamp <= time.time_ns() // 1000000,
                "native-owner-original-unavailable")
        seen.add(entry["id"])
        if stamp >= original["at"] and entry["actor"]["kind"] == "owner":
            require(entry["actor"] == original["actor"] and not entry.get("revokedAt")
                    and not entry.get("deletedAt"), "revoked-or-changed-delegation")
            relevant.append((stamp, entry["id"], fingerprint(entry)))
    return original, fingerprint(["chat", ref]), sorted(relevant)


def resolve(route, cwd, *, trust=None, until=None, subject=None):
    """Direct acquisition in the authenticated origin. Only compact hashes cross the local port.

    This proves provenance and change detection, not the meaning of an affirmative decision.
    The independent non-human policy separately binds this exact decision to the approved scope.
    """
    from . import goal_link, sources
    if type(route) is dict and "directive" in route:
        fields(route, "session tenant item directive request orca")
        require(trust is not None and subject is not None, "origin-context-required")
        with goal_link.commands(until):
            source = sources.fact(trust, "goal", handoff.MISSING)
            watch = goal_link.Watch(trust, subject, expected=fingerprint(source), route=route, until=until)
            return watch.instruction.proof
    fields(route, "session tenant item question request orca")
    natural(route["item"])
    ask = event_id(route["question"])
    ctx = SimpleNamespace(config=dict(binaries=dict(orca=digest(route["orca"]))), root=cwd)
    request = route["request"]
    delegated = "handoff" in request
    if not delegated:
        return _decision(route, cwd, ask, ctx, identify(ctx, route["session"]), None, None)

    with goal_link.commands(until):
        instance = identify(ctx, route["session"], chat=True)
        run = handoff.bound(ctx, invoke, route)
        with handoff.Reading(trust, route["session"], run) as reading:
            envelope = handoff.inbox(ctx, invoke, request, reading=reading)
            proof = _decision(route, cwd, ask, ctx, instance, run, envelope)
            handoff.checkpoint()
            return proof


def _decision(route, cwd, ask, ctx, instance, run, envelope):
    request = route["request"]
    delegated = "handoff" in request
    snapshot = {}
    rows = native_rows(route, cwd, snapshot=snapshot)
    require(not any(row["kind"] in ("closed", "cancelled", "revoked", "withdrawn") for row in rows),
            "revoked-or-changed-delegation")
    replies = [r for r in rows if r["kind"] == "commented" and r["actor"]["kind"] == "owner"
               and (r.get("data") or {}).get("answers") in (ask, [ask])]
    require(len(replies) == 1, "ambiguous-native-decision")
    if delegated:
        require(not any(row.get("revokedAt") or row.get("deletedAt") for row in rows
                        if row["kind"] == "made" or row["id"] in (ask, replies[0]["id"])),
                "revoked-or-changed-delegation")
        handoff.linked(route, rows, envelope)
        handoff.explicit(replies[0], rows, ask)
        require(handoff.bound(ctx, invoke, route) == run, "wrong-origin-run")
        actor = replies[0]["actor"]
        original = dict(kind="owner-handoff", id=request["handoff"], at=envelope["created"] // 1_000_000,
                        original=fingerprint([request, run, envelope, rows[0], snapshot]))
    else:
        message, message_id, amendments = original_message(ctx, route, rows)
        actor = message.get("actor") or {}
        require(actor.get("kind") == "owner" and replies[0]["actor"] == actor and not any(message.get(k) for k in
                ("dispatchId", "taskId", "forwarded", "deletedAt", "revokedAt")), "not-original-owner")
        original = dict(kind="owner-input", id=message_id, at=message["at"], original=fingerprint([message, amendments]))
    owner = actor.get("id", fingerprint([route["tenant"], "owner"]))
    require(type(owner) in (str, int), "not-original-owner")
    # Use the same stable cut on every reentry. A later ordinary progress event may extend the
    # tail but cannot move the approved cut. A later decision changes it and invalidates admission.
    index = max(n for n, row in enumerate(rows) if decision_event(row))
    source = dict(version=1, source="orca-native", tenant=route["tenant"], owner=str(owner),
                  actor=fingerprint(actor), session=route["session"], item=route["item"], question=ask,
                  answer=replies[0]["id"], orca=route["orca"],
                  delegation=dict(original, actor=str(owner)))
    proof = projection(source, rows[:index + 1])
    fresh(source, proof, dict(state="active", original=proof, current=projection(source, rows)))
    if delegated and "last_delivery" in envelope:
        # The item prefix can predate a scoped amendment in the native mailbox.
        # Policy issuance must follow both clocks, without moving the item cursor.
        proof["last"] = max(proof["last"], (envelope["last_delivery"] + 999_999) // 1_000_000)
    require(identify(ctx, route["session"], chat=delegated) == instance, "origin-context-required")
    return compact(proof)
