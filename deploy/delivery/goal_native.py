"""The narrow Orca port for an existing goal. No dispatch, reply, ack or new Run."""
import os
import re

from . import orca
from .common import Blocked, decode, fingerprint, require, sha256
from .peers import session, worker_message, worker_time

WAKE = "worker_done,escalation,handoff,question,decision_gate"
LEVELS = (("owner", 900_000), ("origin", 1_800_000))


def valid_request(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", value)


def local_read(ctx, verb, *args):
    """Require an unambiguous read result, preserving the exact envelope for its caller."""
    require(verb in ("run-current", "check", "worker-show", "dispatch-show", "request-show"),
            "native-read-unavailable")
    reply = orca.invoke(ctx, "orca", ["orchestration", verb, "--environment", "local", *args, "--json", "--full"])
    require(reply.returncode == 0 and reply.stdout, "native-read-unavailable")
    try:
        body = decode(reply.stdout)
    except (ValueError, RecursionError, AttributeError):
        raise Blocked("native-read-unavailable") from None
    require(type(body) is dict and body.get("ok") is True and body.get("error") is None
            and type(body.get("result")) is dict and body["result"].get("error") is None,
            "native-read-unavailable")
    return body["result"], reply.stdout


def current_run(ctx, actor=None):
    if actor is not None:
        require(actor == "orca_session_id:" + session(os.environ.get("ORCA_AGENT_SESSION_ID")),
                "wrong-goal-caller")
    result, raw = local_read(ctx, "run-current", *(["--from", actor] if actor else []))
    run = result.get("run")
    require(type(run) is dict and type(run.get("id")) is str and re.fullmatch(r"run_[a-z0-9_-]+", run["id"])
            and type(run.get("consumer_generation")) is int and run["consumer_generation"] > 0, "wrong-orca-run")
    return run, raw


def raw_time(value):
    require(type(value) is str, "invalid-worker-time")
    return worker_time(value, completion="T" in value)


def milliseconds(value):
    seconds, nanos = raw_time(value)
    # Never advance a deadline by rounding down a higher precision original.
    return seconds * 1000 + (nanos + 999_999) // 1_000_000


def bounds(clock):
    first = milliseconds(clock)
    return first, first if "." in clock else first + 999


def observed_end(clock, observed):
    first, last = bounds(clock)
    require(first <= observed, "invalid-goal-exit")
    return min(last, observed)


def readings(observation, observed):
    """One native snapshot can end a lease and permanently close the Dispatch."""
    primary = dict(observation)
    if "also" not in primary:
        return [primary]
    other = primary.pop("also")
    allowed = {"exited": {"task-ended", "lost"}, "task-ended": {"lost"}}
    require(type(other) is dict and other and other.keys() <= allowed.get(primary["state"], set()),
            "invalid-goal-observation")
    results = []
    for state, clock in other.items():
        require(type(clock) is str, "invalid-goal-observation")
        end = observed_end(clock, observed)
        require(end >= primary["started"], "invalid-goal-exit")
        row = dict(primary, state=state, clock=clock, at=end)
        if state == "lost":
            row.update(reason="goal-capability-revoked")
            row.pop("mail", None)
        results.append(row)
    return [*results, primary]


def tasks(ctx):
    c = ctx.config
    data = orca.call(ctx, "task-list", "--run", c["run"], "--from", c["coordinator"])
    require(data["runId"] == c["run"] and not data.get("truncated")
            and type(data["tasks"]) is list, "goal-task-list-unavailable")
    return data["tasks"]


def exits(ctx, claims):
    """Recent read and unread originals. The task and Dispatch clocks remain authoritative."""
    run = ctx.config["run"]
    inbox = orca.call(ctx, "inbox", "--terminal", "run:" + run, "--limit", "100")
    pinned = {(c["taskId"], c["dispatchId"]) for c in claims}
    done = {}
    for row in inbox["messages"]:
        if row.get("type") != "worker_done" or row.get("run_id") != run or row.get("to_handle") != "run:" + run:
            continue
        payload = row.get("payload")
        if isinstance(payload, str):
            try:
                payload = decode(payload.encode())
            except (ValueError, Blocked):
                continue
        if not (isinstance(payload, dict) and type(payload.get("taskId")) is str
                and type(payload.get("dispatchId")) is str and (payload["taskId"], payload["dispatchId"]) in pinned):
            continue
        try:
            sender, payload = worker_message(row)
            done[(payload["taskId"], payload["dispatchId"], sender)] = fingerprint(row)
        except (Blocked, KeyError, TypeError, ValueError):
            continue  # unbound mail has no authority over any live Dispatch
    return done


def worker_identity(c, a, handle, show):
    d, w, r = show["dispatch"], show["worker"], show["terminalResource"]
    runtime = w["startOptions"]["runtime"]
    require(d["runId"] == c["run"] and d["id"] == w["dispatchId"] == a["dispatchId"]
            and d["taskId"] == a["taskId"] and show["coordinatedFrom"] is None
            and d["hostScope"] == {"kind": "local", "hostId": "local"}
            and d["processIncarnation"] == r["endpointIncarnation"] == "structured:" + session(a["session"])
            and d["assigneeHandle"] == handle == w["agentTerminalHandle"] == r["terminalHandle"]
            and r["worktreeId"] == w["worktreeId"]
            and runtime["source"] == "admitted" and isinstance(runtime["model"], str)
            and runtime["model"] not in ("", "auto", "default", "unknown"), "wrong-goal-dispatch")
    return fingerprint([d["processIncarnation"], d["assigneeHandle"], d["dispatchedAt"],
                        w["worktreeId"], runtime["model"], runtime["effort"]])


def live(show):
    d, w, r, obs = show["dispatch"], show["worker"], show["terminalResource"], show["observation"]
    require(d["status"] == "dispatched" and not d.get("completedAt") and r["ownerDispatchId"] == d["id"]
            and r["ownershipState"] == "owned" and r["releaseState"] == "not_requested"
            and obs["exactWorker"] is obs["addressable"] is True and obs["status"] == "live"
            and w["state"] == "ready" and w["stage"] == "input_accepted"
            and not d.get("terminationReason") and not d.get("capabilityRevokedAt")
            and not show.get("handedOnTo"), "goal-worker-unavailable")


def check_end(start_clock, *clocks):
    """Compare native precision before the millisecond projection, even on a fallback read."""
    start = raw_time(start_clock)
    for clock in clocks:
        if clock is not None:
            seconds, nanos = raw_time(clock)
            require((seconds, nanos if "." in clock else 999_999_999) >= start, "invalid-goal-exit")


def inspect(ctx, rows, done, assignment, *, known_handle=None, known_start=None, original=None):
    """Only an independently scoped, exact business Dispatch can occupy an interval."""
    c, a = ctx.config, assignment
    matches = [r for r in rows if r.get("id") == a["taskId"] or r.get("dispatch_id") == a["dispatchId"]]
    require(matches, "goal-task-unresolved")
    require(len(matches) == 1, "wrong-goal-task")
    task = matches[0]
    require(task["id"] == a["taskId"] and task["dispatch_id"] == a["dispatchId"]
            and task["run_id"] == c["run"] and type(task["created_by_run_generation"]) is int
            and task["created_by_run_generation"] == c["generation"]
            and sha256(task["spec"].encode()) == a["spec"]
            and (not known_handle or fingerprint(task["assignee_handle"]) == known_handle),
            "wrong-goal-task")
    task_clock = task.get("completed_at")
    ended = None
    if task_clock and task["status"] in ("completed", "failed"):
        ended = dict(state="task-ended", at=milliseconds(task_clock), clock=task_clock,
                     handle=fingerprint(task["assignee_handle"]),
                     source=fingerprint([a["spec"], task["id"], task["dispatch_id"],
                                         task["assignee_handle"], task["status"], task_clock]))
    try:
        show = original if original is not None else orca.call(ctx, "worker-show", "--dispatch", a["dispatchId"])
    except (Blocked, OSError, ValueError, KeyError, TypeError):
        # Terminal handles are not session IDs. Only reuse a previously
        # verified mapping if the Dispatch itself is no longer readable.
        if ended and known_handle and known_start:
            check_end(known_start, task_clock)
            return ended
        raise
    d = show["dispatch"]
    identity = worker_identity(c, a, task["assignee_handle"], show)
    completed = d.get("completedAt")
    revoked = d.get("capabilityRevokedAt")
    # The index and Dispatch have independent clocks. Neither completion
    # nor a revocation can predate the Dispatch that it claims to end.
    check_end(d["dispatchedAt"], completed, revoked, task_clock if ended else None)
    projection = orca.mapping(dict(show, dispatch=dict(d, completedAt=completed)))
    if revoked is not None:
        projection["dispatch"]["capabilityRevokedAt"] = revoked
    proof = dict(source=fingerprint([a["spec"], projection, task["status"], task_clock]),
                 identity=identity, started=milliseconds(d["dispatchedAt"]), handle=fingerprint(d["assigneeHandle"]))
    if original is None:
        # Local journal only. A delegated projection never authorizes a direct fallback read.
        proof["dispatch_clock"] = d["dispatchedAt"]
    done_ref = (done or {}).get((task["id"], d["id"], d["assigneeHandle"]))
    if completed or ended:
        require(not completed or d["status"] != "dispatched", "conflicting-goal-exit")
        clock = completed or task_clock
        other = {}
        if revoked:
            other["lost"] = revoked
        # A projection must distinguish an absent Task clock from one
        # which independently agrees with the Dispatch at this instant.
        if completed and ended and (original is not None or task_clock != completed):
            other["task-ended"] = task_clock
        if other:
            proof["also"] = other
        return dict(proof, state="exited" if completed else "task-ended", at=milliseconds(clock),
                    clock=clock, mail=done_ref)
    if revoked:
        return dict(proof, state="lost", at=milliseconds(revoked), clock=revoked, reason="goal-capability-revoked")
    require(done is not None and done_ref is None and not task_clock and task["status"] != "completed"
            and d["status"] != "completed", "goal-exit-clock-unavailable")
    require(task["status"] == "dispatched", "goal-worker-unavailable")
    live(show)
    return dict(proof, state="active")


def listen(ctx, delay):
    # Never consume another reader's mail. Mail content cannot add evidence.
    grant = ctx.config.get("supervision")
    target = ("--dispatch", grant["seats"]["observer"]["dispatchId"]) if grant else ("--run", ctx.config["run"])
    result = orca.call(ctx, "check", *target, "--peek", "--wait",
                       "--types", WAKE, "--timeout-ms", str(delay), timeout=delay / 1000 + 10)
    require(type(result.get("messages")) is list, "goal-listener-unavailable")
    return bool(result["messages"])


def probe(ctx):
    dispatch = ctx.config["supervision"]["seats"]["observer"]["dispatchId"]
    result = orca.call(ctx, "check", "--dispatch", dispatch, "--peek", "--types", "handoff")
    require(type(result.get("messages")) is list, "goal-listener-unavailable")


def notice(attempt):
    level, key, plan = attempt["level"], attempt["key"], attempt["plan"]
    if attempt.get("mode") == "receipt-test":
        return ("AE isolated receipt check", f"Receipt check only. No assignment or authorization. "
                f"Goal {attempt['goal']}. Level {level}. Issued {attempt['issued_at']}. Reference {key}.")
    subject = {"owner": "AE goal needs its owner", "origin": "AE goal still needs attention",
               "blocked": "AE independent work and return path"}[level]
    steps = ", ".join(plan["available"]) or "none"
    resume = ", ".join(rule["stage"] + "=" + rule["condition"] for rule in plan["blocked"].values())
    if plan["recovery"]:
        resume = plan["recovery"]
    body = (f"Review goal {attempt['goal']}. Continue only the authorized independent steps ({steps}). "
            f"Check the blocked steps and return conditions ({resume or 'none'}). "
            "Consult only the original ledger for unknowns. No new assignment, authorization or retry. "
            f"Report through the original owner. Reference {key}.")
    return subject, body


def notify(ctx, attempt, *, guard=None):
    subject, body = notice(attempt)
    mapped = "origin_route" in ctx.config
    require(mapped == (guard is not None), "missing-goal-route-proof")
    # A delegated Bot question always originates in the observer's own Run.
    # Its resolved destination Run may differ. Do not override the caller.
    argv = ["orchestration", "send", "--environment", "local", "--run", ctx.config["run"]]
    if not mapped:
        # Isolated Dispatch probes and legacy mandates never acquire default
        # queue delivery or a different destination by reopening the ledger.
        argv.extend(["--from", attempt.get("sender", ctx.config["coordinator"])])
    argv.extend(["--to", attempt["to"], "--type", "question"])
    if not mapped:
        argv.extend(["--delivery", "immediate", "--priority", "high" if attempt["level"] == "origin" else "normal"])
    argv.extend(["--subject", subject, "--body", body, "--json", "--full"])
    ctx.before_send()
    reply = orca.invoke(ctx, "orca", argv, timeout=30, issue=guard or ctx.before_send)
    return reply if mapped else send_result(reply)


def send_result(reply, *, mapped=False):
    source = sha256(reply.stdout)
    try:
        body = decode(reply.stdout)
    except (Blocked, ValueError, RecursionError):
        raise Blocked("goal-notice-unknown", source=source) from None
    require(type(body) is dict and type(body.get("result") or {}) is dict, "goal-notice-unknown", source=source)
    result = body.get("result") or {}
    mutation = result.get("mutation", {})
    require(type(mutation) is dict, "goal-notice-unknown", source=source)
    ids = [row["requestId"] for row in (body, result, mutation) if "requestId" in row]
    request = ids[0] if ids else None
    require(not ids or (valid_request(request) and all(value == request for value in ids)),
            "goal-notice-unknown", source=source)
    message = result.get("messageId")
    if "message" in result:
        # --full returns the message object. The short form can coexist
        # with it, but conflicting identifiers cannot settle a write.
        full = result["message"]
        require(type(full) is dict and isinstance(full.get("id"), str) and full["id"]
                and result.get("messageId", full["id"]) == full["id"],
                "goal-notice-unknown", request=request, source=source)
        message = full["id"]
    error = body.get("error") or result.get("error")
    if mapped:
        flags = [row["replayed"] for row in (body, result, mutation) if "replayed" in row]
        require((flags or body.get("ok") is False) and all(flag is False for flag in flags),
                "goal-notice-unknown", source=source, request=request, message=message)
    status = result.get("status")
    code = (error.get("code") if type(error) is dict else error) or status
    if type(code) is str:
        code = code.lower().replace("-", "_").replace(" ", "_")
    refused = code in ("busy", "held", "settled", "recipient_busy", "recipient_held", "recipient_settled",
                       "worker_busy", "worker_held", "worker_settled", "refused", "rejected", "permission_denied",
                       "invalid_argument")
    if (reply.returncode and body.get("ok") is False and refused and not message and not body.get("messageId")
            and not result.get("accepted") and not result.get("queued") and not result.get("delivered")
            and status not in ("accepted", "queued", "sent", "delivered")):
        raise Blocked("goal-notice-rejected", reason_code=code, request=request, source=source)
    require(not reply.returncode and body.get("ok") is True and body.get("error") is None
            and result.get("error") is None and isinstance(message, str)
            and result.get("accepted", True) is True and not result.get("refused")
            and not result.get("rejected") and status in (None, "accepted", "queued", "sent", "delivered")
            and type(result.get("queued", False)) is bool and (status != "queued" or result.get("queued", True))
            and body.get("messageId", message) == message and re.fullmatch(r"msg_[a-z0-9_-]+", message),
            "goal-notice-unknown", request=request, source=source)
    return dict(message=message, source=source, via="send", request=request,
                queued=result.get("queued") is True or status == "queued")


def request_status(ctx, request):
    require(valid_request(request), "goal-notice-unknown")
    result, raw = local_read(ctx, "request-show", "--request", request)
    state = result.get("state", result.get("status"))
    require(result.get("requestId") == request and state in ("completed", "pending", "absent")
            and result.get("status", state) == state, "goal-notice-unknown")
    # The read has no mutation of its own. Its trace/query identifiers
    # are not a substitute for the original request in the result.
    for envelope in (decode(raw), result):
        mutation = envelope.get("mutation", {})
        require(type(mutation) is dict and mutation.get("error") is None
                and all(row[name] == request for row in (envelope, mutation)
                        for name in ("requestId", "request_id") if name in row),
                "goal-notice-unknown")
    return dict(request=request, status=state, source=fingerprint(result))


def reconcile(ctx, attempt):
    """A lost result can only be matched inside the original Run. Absence proves nothing."""
    c = ctx.config
    # Workers cannot consult the Run's mail or another Dispatch's inbox.
    require("supervision" not in c, "goal-notice-unknown")
    data = orca.call(ctx, "inbox", "--run", c["run"], "--limit", "100")
    subject, body = notice(attempt)
    rows = [m for m in data["messages"] if m.get("run_id") == c["run"] and m.get("type") == "question"
            and m.get("from_handle") == c["coordinator"] and m.get("to_handle") == attempt["to"]
            and m.get("subject") == subject and m.get("body") == body]
    if len(rows) != 1 or not re.fullmatch(r"msg_[a-z0-9_-]+", rows[0]["id"]):
        raise Blocked("goal-notice-unknown")
    return dict(message=rows[0]["id"], source=fingerprint(rows[0]), via="inbox")
