"""Read a single enrolled handoff from the calling coordinator's original Run.

The original is the full inbox row. The independent non-consuming check has an object payload
and no clocks. Keep it separate and compare only the common fields. No mail is ever executed.
"""
import re
import time

from delivery import goal_native, orca
from delivery.common import Blocked, canonical, decode, fields, fingerprint, identifier, require, sha256
from delivery.peers import session, worker_time
from delivery.private_order import natural
from . import batch_clock

LIMIT = 500
MAILBOX_LIMIT = 1000
MISSING = "native-owner-original-unavailable"
INVALID = "unverified-owner-handoff"
TRUNCATED = "truncated-native-handoff"
UNLINKED = "unlinked-native-item"
QUESTION = "unbound-owner-question"


def selectors(value):
    fields(value, "handoff run generation sender", "link updates")
    require(re.fullmatch(r"msg_[a-z0-9_-]+", identifier(value["handoff"]))
            and re.fullmatch(r"run_[a-z0-9_-]+", identifier(value["run"]))
            and natural(value["generation"]) and value["sender"] == "orca_session_id:" + session(value["sender"]),
            INVALID)
    # A caller cannot choose arbitrary metadata or point at the bot's own freeform comment.
    require(value.get("link", "description") == "description", UNLINKED)
    updates = value.get("updates", [])
    require(type(updates) is list and len(updates) < MAILBOX_LIMIT
            and all(re.fullmatch(r"msg_[a-z0-9_-]+", identifier(x)) for x in updates)
            and len(set([value["handoff"], *updates])) == len(updates) + 1, INVALID)
    return value


def timestamp(value):
    require(identifier(value).endswith("Z"), INVALID)
    stamp, ns = worker_time(value, completion=True)
    return stamp * 10**9 + ns


def read(ctx, invoke, *args):
    result = invoke(ctx, "orca", ["orchestration", *args, "--environment", "local", "--json"])
    batch_clock.checkpoint()
    require(type(result.returncode) is int and result.returncode == 0 and result.stdout, MISSING)
    try:
        response = decode(result.stdout)
    except (ValueError, RecursionError, AttributeError):
        raise Blocked(MISSING) from None
    data = orca.read_result(response, MISSING)
    if args[0] in ("inbox", "check"):
        # Match goal_native.local_read without treating message payloads as command flags.
        require(all(goal_native.no_failure(part) for part in orca.command_parts(response)), MISSING)
    return data


def current(ctx, invoke, here, run, generation, reason):
    """No --from or run-use. Only show a Run after the native caller's current binding matches."""
    def project(row):
        require(type(row) is dict and row.get("id") == run and type(row.get("consumer_generation")) is int
                and row["consumer_generation"] == generation and "coordinator_handle" in row
                and row["coordinator_handle"] in (None, here) and type(row.get("legacy")) is int
                and not any(row.get(k) for k in ("dispatch_id", "dispatchId", "task_id", "taskId", "isWorker")),
                reason)
        # An active chat's coordinator_handle can be null. It is never the source of authority.
        # updated_at may advance while the originating chat is active.
        return fingerprint([run, generation, row["coordinator_handle"], row["legacy"],
                            identifier(row["created_at"])])

    expected = project(read(ctx, invoke, "run-current", "--full").get("run"))
    require(project(read(ctx, invoke, "run-show", "--id", run, "--full").get("run")) == expected, reason)
    return expected


def bound(ctx, invoke, route):
    request = selectors(route["request"])
    return current(ctx, invoke, route["session"], request["run"], request["generation"], "wrong-origin-run")


def find(result, request, *, limit=None):
    rows = result.get("messages")
    require(type(rows) is list and (limit is None or len(rows) <= limit)
            and (limit is None or "count" in result), TRUNCATED)
    for name in ("count", "total"):
        if name in result:
            require(type(result[name]) is int and result[name] == len(rows), TRUNCATED)
    require(not any(result.get(k) for k in ("nextCursor", "next_cursor", "truncated", "hasMore", "has_more")),
            TRUNCATED)
    # Orca has no by-ID mailbox command. Inspect only IDs on other rows and retain nothing from them.
    require(all(type(row) is dict and text(row.get("id")) for row in rows), TRUNCATED)
    matches = [row for row in rows if row["id"] == request["handoff"]]
    require(len(matches) <= 1, "ambiguous-native-decision")
    if not matches:
        return None
    row = matches[0]
    require(row.get("type") == "handoff" and not any(row.get(k) for k in
            ("dispatch_id", "task_id", "dispatchId", "taskId", "revokedAt", "forwarded", "deletedAt")), INVALID)
    require(not any(row.get(k) for k in ("truncated", "bodyTruncated", "payloadTruncated")), TRUNCATED)
    return row


def envelope(row, check, request, *, initial):
    run = request["run"]
    sender = row.get("from_handle")
    require(row.get("run_id") == run and text(sender) and sender == request["sender"]
            and row.get("to_handle") == "run:" + run and type(row.get("payload")) is str
            and type(row.get("subject")) is str and type(row.get("body")) is str, INVALID)
    try:
        payload = decode(row["payload"].encode())
    except (ValueError, RecursionError):
        raise Blocked(INVALID) from None
    require(type(payload) is dict and not any(k in payload for k in
            ("dispatchId", "taskId", "reportPath", "outcome", "forwarded")), INVALID)
    owner = payload.get("botRequest")
    require(type(owner) is dict and {"answer", "answerAppears", "for", "from", "kind"} <= owner.keys()
            and owner["from"] and (owner["for"] == "your owner" or
                                    (not initial and owner["for"] == "someone Orca cannot name"))
            and owner["kind"] == "handoff: the job is yours now", INVALID)
    created, delivered = timestamp(row.get("created_at")), timestamp(row.get("delivered_at"))
    require(10**18 <= created <= delivered <= batch_clock.sample(time.time_ns(), unit=1), INVALID)
    # The full row is one observation. A clock cannot override a contrary
    # queue flag. The separate handoff check carries no delivery proof.
    signals, invalid, mixed = goal_native.delivery_signals((row,), row)
    require(not invalid and not mixed and signals.get("delivered") is True
            and row.get("deliveredAt", row["delivered_at"]) == row["delivered_at"], INVALID)
    require(check is not None and check.get("from") == row["from_handle"]
            and type(check.get("payload")) is dict and canonical(check["payload"]) == canonical(payload)
            and all(check.get(k) == row[k] for k in ("subject", "body")), "conflicting-native-handoff")
    envelope = {k: row[k] for k in ("id", "type", "run_id", "to_handle", "from_handle", "created_at", "delivered_at")}
    return dict(created=created, delivered=delivered,
                envelope=fingerprint([envelope, sha256(row["payload"].encode()), row["subject"], row["body"]]))


def inbox(ctx, invoke, request, *, timeline=None):
    """Only explicitly scoped follow-ups can change the mandate. They never grant another use."""
    run = selectors(request)["run"]
    full = read(ctx, invoke, "inbox", "--run", run, "--limit", str(LIMIT), "--full")
    targets = [dict(handoff=x) for x in [request["handoff"], *request.get("updates", [])]]
    rows = [find(full, target, limit=LIMIT) for target in targets]
    if full["count"] == LIMIT:
        # No cursor is promised. A saturated second window cannot prove uniqueness.
        box = read(ctx, invoke, "inbox", "--terminal", "run:" + run, "--limit", str(MAILBOX_LIMIT), "--full")
        for n, target in enumerate(targets):
            narrow = find(box, target, limit=MAILBOX_LIMIT)
            require(box["count"] < MAILBOX_LIMIT and narrow is not None
                    and (rows[n] is None or canonical(narrow) == canonical(rows[n])), TRUNCATED)
            rows[n] = narrow
    require(all(rows), MISSING)
    checked = read(ctx, invoke, "check", "--run", run, "--all", "--types", "handoff")
    original, *updates = [envelope(row, find(checked, target), request, initial=n == 0)
                          for n, (row, target) in enumerate(zip(rows, targets))]
    if updates:
        require(all(left["delivered"] <= right["created"] for left, right in
                    zip([original, *updates], updates)), INVALID)
        original["updates"] = fingerprint(updates)
        original["last_delivery"] = updates[-1]["delivered"]
    if timeline is not None:
        # Retain the exact clock strings. Converting seconds to an integer millisecond
        # timestamp must not discard the native clock's uncertainty.
        timeline.extend(dict(envelope=event["envelope"], created=row["created_at"], delivered=row["delivered_at"])
                        for row, event in zip(rows, (original, *updates)))
    return original


def text(value):
    return type(value) is str and bool(value.strip())


def linked(route, rows, envelope):
    made = [r for r in rows if r["kind"] == "made"]
    require(len(made) == 1 and made[0] is rows[0], UNLINKED)
    start = made[0]
    actor, data = start["actor"], start["data"]
    require(actor.get("kind") == "bot" and identifier(actor.get("botId"))
            and actor.get("chatId") == session(route["session"])
            and envelope["delivered"] <= start["at"] * 1_000_000, UNLINKED)
    # The native description contains an entire message token, not a link in data.links.
    # Reject substring matches, multiple IDs, duplicate tokens and conflicting structured pointers.
    description = data.get("description")
    expected = route["request"]["handoff"]
    require(text(description) and re.findall(r"(?<![A-Za-z0-9_-])msg_[A-Za-z0-9_-]+", description) == [expected]
            and all(data[k] == expected for k in ("messageId", "message_id", "handoffId", "sourceMessageId",
                                                 "fromMessageId") if k in data), UNLINKED)
    ask = next((r for r in rows if r["id"] == route["question"]), None)
    require(ask and ask["kind"] == "commented" and ask["actor"]["kind"] == "bot"
            and all(ask["actor"].get(k) == actor[k] for k in ("botId", "chatId"))
            and ask["at"] >= start["at"] and text(ask["data"].get("text")), QUESTION)
    context = ask["data"].get("ask")
    require(type(context) is dict and text(context.get("context"))
            and type(context.get("questions")) is list and context["questions"], QUESTION)
    for question in context["questions"]:
        require(type(question) is dict and text(question.get("prompt"))
                and type(question.get("recommended")) is int and type(question.get("options")) is list
                and question["options"], QUESTION)
        labels = [option.get("label") for option in question["options"] if type(option) is dict]
        require(len(labels) == len(question["options"]) and all(map(text, labels))
                and len(set(labels)) == len(labels), QUESTION)


def explicit(reply, rows, question):
    # Bind the whole original question, exact response and native request ID via projection.
    # No keyword matching, automatic acceptance of a recommended index or normalization of free text.
    data = reply["data"]
    require(reply["kind"] == "commented" and reply["actor"]["kind"] == "owner"
            and data.get("answers") == question and text(data.get("text"))
            and text(data.get("requestId")) and data["requestId"] not in (question, reply["id"])
            and sum((row.get("data") or {}).get("requestId") == data["requestId"]
                    for row in rows if row["actor"]["kind"] == "owner") == 1, "missing-native-decision")
