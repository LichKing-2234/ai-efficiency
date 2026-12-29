"""Read an enrolled Run handoff or a direct transfer to the calling coordinator's chat.

The original is the full inbox row. The independent non-consuming check has an object payload
and no clocks. Keep it separate and compare only the common fields. No mail is ever executed.
"""
import re
import time
from contextlib import ExitStack, contextmanager

from delivery import goal, goal_native, orca
from delivery.common import MAX_AGE, Blocked, canonical, decode, digest, fields, fingerprint, identifier, require, sha256
from delivery.peers import session, worker_time
from delivery.private_order import natural
from . import batch_clock

LIMIT = 500
MAILBOX_LIMIT = 1000
EXTENDED_LIMIT = 2000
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


def checkpoint():
    # The association, enclosing command window and first batch can all
    # expire between two calls, or between return and use of a result.
    from . import goal_link
    batch_clock.checkpoint()
    goal_link.check_deadline(goal_link.command_limit())


def intact(part):
    """Only inspect command flags or the selected row, never its user payload."""
    for name, value in part.items():
        key = name.replace("_", "").lower()
        if key.endswith("truncated") or key in ("hasmore", "hasnext", "hasnextpage", "more", "partial",
                                               "incomplete", "capped", "overflow"):
            require(value is False, TRUNCATED)
        elif key in ("complete", "iscomplete"):
            require(value is True, TRUNCATED)
        elif key in ("nextcursor", "nextpage", "next", "continuationtoken", "pageinfo", "pagination"):
            require(value is None, TRUNCATED)


def check_window(response, args):
    # The recent check is not an inventory. It need not carry inbox
    # timestamps, an inbox limit, or the entire history of the Run.
    data = response["result"]
    rows = data.get("messages")
    run = args[2].removeprefix("run:")
    limit = int(args[args.index("--limit") + 1]) if args[0] == "inbox" else None
    require(type(rows) is list and (limit is None or ("count" in data and len(rows) <= limit)), TRUNCATED)
    for part in orca.command_parts(response):
        require(goal_native.no_failure(part), MISSING)
        intact(part)
        if args[1] == "--terminal" and args[2].startswith("orca_session_id:"):
            require(part.get("terminal", args[2]) == args[2]
                    and all(part.get(k) is None for k in ("run_id", "runId")), TRUNCATED)
        else:
            require(all(part.get(k, run) == run for k in ("run_id", "runId")), TRUNCATED)
        if "status" in part:
            require(text(part["status"]) and orca.status_code(part["status"]) not in
                    ("partial", "incomplete", "truncated", "unknown", "timeout", "timed_out",
                     "cancelled", "canceled", "unavailable"), TRUNCATED)
        for key in ("count", "total", "totalCount", "total_count"):
            if key in part:
                require(type(part[key]) is int and part[key] == len(rows), TRUNCATED)
        if limit is not None:
            for key in ("limit", "effectiveLimit", "effective_limit"):
                if key in part:
                    require(type(part[key]) is int and part[key] == limit, TRUNCATED)
            require(part.get("full", True) is True and part.get("filtered", False) is False
                    and part.get("filters", []) in ([], {}), TRUNCATED)
            if args[1] == "--terminal":
                require(part.get("terminal", args[2]) == args[2], TRUNCATED)


def read(ctx, invoke, *args):
    checkpoint()
    result = invoke(ctx, "orca", ["orchestration", *args, "--environment", "local", "--json"])
    checkpoint()
    require(type(result.returncode) is int and result.returncode == 0 and result.stdout, MISSING)
    try:
        response = decode(result.stdout)
    except (ValueError, RecursionError, AttributeError):
        raise Blocked(MISSING) from None
    checkpoint()
    data = orca.read_result(response, MISSING)
    if args[0] in ("inbox", "check"):
        check_window(response, args)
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


def selected(data, targets):
    """Read each ID once. No unrelated content leaves the current response."""
    wanted, found, ids = set(targets), {}, []
    for row in data["messages"]:
        require(type(row) is dict and text(row.get("id")), TRUNCATED)
        key = row["id"]
        ids.append(key)
        if key not in wanted:
            continue
        require(key not in found, "ambiguous-native-decision")
        require(row.get("type") == "handoff" and not any(row.get(k) for k in
                ("dispatch_id", "task_id", "dispatchId", "taskId", "revokedAt", "forwarded", "deletedAt")), INVALID)
        intact(row)
        found[key] = row
    return ids, found


def original(row, request, *, initial):
    run = request["run"]
    require(row.get("run_id") == run and row.get("to_handle") == "run:" + run, INVALID)
    return _content(row, request, initial=initial)


def _content(row, request, *, initial):
    event, payload = message(row, request)
    display = payload["botRequest"]["for"]
    require(display == "your owner" or (not initial and display == "someone Orca cannot name"), INVALID)
    return event, payload


def message(row, request):
    """Check the native content and clocks. A display label alone never proves authority."""
    sender = row.get("from_handle")
    require(text(sender) and sender == request["sender"] and type(row.get("payload")) is str
            and type(row.get("subject")) is str and type(row.get("body")) is str, INVALID)
    try:
        payload = decode(row["payload"].encode())
    except (ValueError, RecursionError):
        raise Blocked(INVALID) from None
    require(type(payload) is dict and not any(k in payload for k in
            ("dispatchId", "taskId", "reportPath", "outcome", "forwarded")), INVALID)
    owner = payload.get("botRequest")
    require(type(owner) is dict and {"answer", "answerAppears", "for", "from", "kind"} <= owner.keys()
            and owner["from"]
            and owner["kind"] == "handoff: the job is yours now", INVALID)
    created, delivered = timestamp(row.get("created_at")), timestamp(row.get("delivered_at"))
    require(10**18 <= created <= delivered <= batch_clock.sample(time.time_ns(), unit=1), INVALID)
    # The full row is one observation. A clock cannot override a contrary
    # queue flag. The separate handoff check carries no delivery proof.
    signals, invalid, mixed = goal_native.delivery_signals((row,), row)
    require(not invalid and not mixed and signals.get("delivered") is True
            and row.get("deliveredAt", row["delivered_at"]) == row["delivered_at"], INVALID)
    address = {k: row[k] for k in ("id", "type", "run_id", "to_handle", "from_handle", "created_at", "delivered_at")}
    event = dict(created=created, delivered=delivered,
                 envelope=fingerprint([address, sha256(row["payload"].encode()), row["subject"], row["body"]]))
    return event, payload


def compare(row, check, payload):
    require(check is not None and check.get("from") == row["from_handle"]
            and type(check.get("payload")) is dict and canonical(check["payload"]) == canonical(payload)
            and all(check.get(k) == row[k] for k in ("subject", "body")), "conflicting-native-handoff")


def envelope(row, check, request, *, initial):
    event, payload = original(row, request, initial=initial)
    compare(row, check, payload)
    return event


class Reading(ExitStack):
    """Keep a narrower original-source cutoff through the caller's identity and item checks."""
    def __init__(self, trust, here, binding):
        super().__init__()
        self.trust, self.here, self.binding = trust, here, binding
        self.expanded = False

    @contextmanager
    def inventory(self, ctx, request, started):
        # Neither a count of returned rows nor a recent check establishes
        # the retained total. Only the origin's independently protected
        # native inventory can supply the missing comparison.
        from . import goal_link, sources
        require(self.trust is not None, TRUNCATED)
        checkpoint()
        raw = sources.original(self.trust, "handoff-window", TRUNCATED)
        checkpoint()
        record = fields(decode(raw), "version scope at through limit filters removed changes count ids original")
        scope = fingerprint(["ae-origin-inbox-v1", digest(ctx.config["binaries"]["orca"]), self.here,
                             digest(self.binding), "run:" + request["run"], request["sender"], request["handoff"]])
        at, through = record["at"], record["through"]
        require(all(type(record[k]) is int for k in
                    ("version", "at", "through", "limit", "removed", "changes", "count"))
                and record["version"] == 1 and record["scope"] == scope
                and record["limit"] == EXTENDED_LIMIT and record["filters"] == []
                and record["removed"] == record["changes"] == 0
                and MAILBOX_LIMIT < record["count"] < EXTENDED_LIMIT
                and digest(record["ids"]) and digest(record["original"])
                and at <= started <= goal.now_ms() < through <= at + MAX_AGE * 1000, TRUNCATED)
        with goal_link.commands(through):
            self.expanded = True
            yield record
            # A stale or withdrawn inventory cannot justify the final
            # projection. Never try to find a replacement after a failure.
            checkpoint()
            current = sources.original(self.trust, "handoff-window", TRUNCATED)
            checkpoint()
            require(current == raw and started <= goal.now_ms(), TRUNCATED)
            checkpoint()


def inbox(ctx, invoke, request, *, timeline=None, reading=None):
    """Each new window is a fresh observation, never a page to splice onto another."""
    selectors(request)
    return _inbox(ctx, invoke, request, [request["handoff"], *request.get("updates", [])], timeline, reading)


def last_update(ctx, invoke, request, reading):
    """Read only the transfer to the current coordinator. Never select the original or sender Run."""
    require(selectors(request).get("updates"), MISSING)
    return _inbox(ctx, invoke, request, [request["updates"][-1]], None, reading)


def _direct_update(ctx, invoke, request, here):
    """A chat can receive the handoff before it has a Run. The sender's Run stays in the pinned envelope."""
    from . import policy
    require(here == policy.own_session(), INVALID)
    key = request["updates"][-1]
    address = ("--terminal", here)
    ids, rows = selected(read(ctx, invoke, "inbox", *address, "--limit", str(MAILBOX_LIMIT), "--full"), [key])
    require(len(ids) < MAILBOX_LIMIT, TRUNCATED)
    require(key in rows, MISSING)
    row = rows[key]
    require(row.get("to_handle") == here and "thread_id" in row and row["thread_id"] in (None, "")
            and re.fullmatch(r"run_[a-z0-9_-]+", identifier(row.get("run_id"))), INVALID)
    event, payload = _content(row, request, initial=False)
    _, recent = selected(read(ctx, invoke, "check", *address, "--all", "--types", "handoff"), [key])
    compare(row, recent.get(key), payload)
    require(all(recent[key].get(k, here) == here for k in ("to", "to_handle"))
            and recent[key].get("run_id", row["run_id"]) == row["run_id"]
            and recent[key].get("thread_id") in (None, ""), INVALID)
    checkpoint()
    return event


def _inbox(ctx, invoke, request, targets, timeline, reading):
    run = request["run"]
    started = goal.now_ms()
    seen = {}
    def window(limit, *address):
        data = read(ctx, invoke, "inbox", *address, "--limit", str(limit), "--full")
        ids, rows = selected(data, targets)
        checkpoint()
        # Check all visible originals before a wider read. Compare a
        # reappearance even if a window in between did not contain it.
        observations = {}
        for key in targets:
            if key in rows:
                full = canonical(rows[key])
                require(key not in seen or seen[key][0] == full, TRUNCATED)
                event, payload = original(rows[key], request, initial=key == request["handoff"])
                observations[key] = event, payload
                seen[key] = full, event
        events = [seen[key][1] for key in targets if key in seen]
        require(all(left["delivered"] <= right["created"] for left, right in zip(events, events[1:])), INVALID)
        checkpoint()
        return ids, rows, observations

    ids, rows, observations = window(LIMIT, "--run", run)
    run_full = len(ids) == LIMIT
    if run_full:
        terminal = ("--terminal", "run:" + run)
        ids, rows, observations = window(MAILBOX_LIMIT, *terminal)
        if len(ids) == MAILBOX_LIMIT:
            previous = set(ids)
            require(reading is not None and len(previous) == MAILBOX_LIMIT, TRUNCATED)
            proof = reading.enter_context(reading.inventory(ctx, request, started))
            ids, rows, observations = window(EXTENDED_LIMIT, *terminal)
            require(len(ids) == len(set(ids)) == proof["count"] and previous <= set(ids)
                    and fingerprint(ids) == proof["ids"], TRUNCATED)
    # Only last_update selects a sole update. Never move an initial request or a
    # conflicting, partial or previously seen Run record to a different mailbox.
    if not seen and request["handoff"] not in targets:
        return _direct_update(ctx, invoke, request, reading.here)
    require(len(rows) == len(targets), TRUNCATED if run_full else MISSING)
    _, recent = selected(read(ctx, invoke, "check", "--run", run, "--all", "--types", "handoff"), targets)
    for key in targets:
        compare(rows[key], recent.get(key), observations[key][1])
    first, *updates = [observations[key][0] for key in targets]
    if updates:
        first["updates"] = fingerprint(updates)
        first["last_delivery"] = updates[-1]["delivered"]
    checkpoint()
    if timeline is not None:
        # Retain the exact clock strings. Never infer order from mailbox position.
        timeline.extend(dict(envelope=observations[k][0]["envelope"], created=rows[k]["created_at"],
                             delivered=rows[k]["delivered_at"]) for k in targets)
    return first


def text(value):
    return type(value) is str and bool(value.strip())


def linked(route, rows, envelope):
    item_link(route, rows)
    require(envelope["delivered"] <= rows[0]["at"] * 1_000_000, UNLINKED)


def made_event(route, rows):
    made = [r for r in rows if r["kind"] == "made"]
    require(len(made) == 1 and made[0] is rows[0], UNLINKED)
    start = made[0]
    actor, data = start["actor"], start["data"]
    require(actor.get("kind") == "bot" and identifier(actor.get("botId"))
            and actor.get("chatId") == session(route["session"]), UNLINKED)
    # The native description contains an entire message token, not a link in data.links.
    # Reject substring matches, multiple IDs, duplicate tokens and conflicting structured pointers.
    description = data.get("description")
    expected = route["request"]["handoff"]
    require(text(description) and re.findall(r"(?<![A-Za-z0-9_-])msg_[A-Za-z0-9_-]+", description) == [expected]
            and all(data[k] == expected for k in ("messageId", "message_id", "handoffId", "sourceMessageId",
                                                 "fromMessageId") if k in data), UNLINKED)
    return start


def item_link(route, rows):
    """The made event and question identify the original chat even after reassignment."""
    start = made_event(route, rows)
    actor = start["actor"]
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
