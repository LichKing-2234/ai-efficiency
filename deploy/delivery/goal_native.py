"""The narrow Orca port for an existing goal. No dispatch, reply, ack or new Run."""
import re

from . import orca
from .common import Blocked, decode, fingerprint, require, sha256
from .peers import session, worker_message, worker_time

WAKE = "worker_done,escalation,handoff,question,decision_gate"
LEVELS = (("owner", 900_000), ("origin", 1_800_000))


def milliseconds(value):
    seconds, nanos = worker_time(value, completion="T" in value)
    # Never advance a deadline by rounding down a higher precision original.
    return seconds * 1000 + (nanos + 999_999) // 1_000_000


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


def inspect(ctx, rows, done, assignment, *, known_handle=None):
    """Only an independently scoped, exact business Dispatch can occupy an interval."""
    c, a = ctx.config, assignment
    matches = [r for r in rows if r.get("id") == a["taskId"] or r.get("dispatch_id") == a["dispatchId"]]
    require(matches, "goal-task-unresolved")
    require(len(matches) == 1, "wrong-goal-task")
    task = matches[0]
    require(task["id"] == a["taskId"] and task["dispatch_id"] == a["dispatchId"]
            and task["run_id"] == c["run"] and task["created_by_run_generation"] == c["generation"]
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
        show = orca.call(ctx, "worker-show", "--dispatch", a["dispatchId"])
    except (Blocked, OSError, ValueError, KeyError, TypeError):
        # Terminal handles are not session IDs. Only reuse a previously
        # verified mapping if the Dispatch itself is no longer readable.
        if ended and known_handle:
            return ended
        raise
    d, w, r = show["dispatch"], show["worker"], show["terminalResource"]
    runtime = w["startOptions"]["runtime"]
    require(d["runId"] == c["run"] and d["id"] == w["dispatchId"] == a["dispatchId"]
            and d["taskId"] == a["taskId"] and show["coordinatedFrom"] is None
            and d["hostScope"] == {"kind": "local", "hostId": "local"}
            and d["processIncarnation"] == r["endpointIncarnation"] == "structured:" + session(a["session"])
            and d["assigneeHandle"] == task["assignee_handle"] == w["agentTerminalHandle"] == r["terminalHandle"]
            and r["worktreeId"] == w["worktreeId"]
            and runtime["source"] == "admitted" and isinstance(runtime["model"], str)
            and runtime["model"] not in ("", "auto", "default", "unknown"), "wrong-goal-dispatch")
    # Only retain projections, not specs, messages, paths or worker output.
    identity = fingerprint([d["processIncarnation"], d["assigneeHandle"], d["dispatchedAt"],
                            w["worktreeId"], runtime["model"], runtime["effort"]])
    projection = dict(show, dispatch=dict(d, completedAt=d.get("completedAt")))
    proof = dict(source=fingerprint([a["spec"], orca.mapping(projection), task["status"], task_clock]),
                 identity=identity, started=milliseconds(d["dispatchedAt"]), handle=fingerprint(d["assigneeHandle"]))
    done_ref = (done or {}).get((task["id"], d["id"], d["assigneeHandle"]))
    if d.get("completedAt"):
        # The task index and mail have separate clocks. Neither can move
        # the first known Dispatch exit, even on a late foreground restart.
        require(d["status"] != "dispatched", "conflicting-goal-exit")
        return dict(proof, state="exited", at=milliseconds(d["completedAt"]), clock=d["completedAt"], mail=done_ref)
    if ended:
        return {**proof, **ended, "mail": done_ref}
    if d.get("capabilityRevokedAt"):
        clock = d["capabilityRevokedAt"]
        return dict(proof, state="lost", at=milliseconds(clock), clock=clock, reason="goal-capability-revoked")
    require(done is not None and done_ref is None and not task_clock and task["status"] != "completed"
            and d["status"] != "completed", "goal-exit-clock-unavailable")
    obs = show["observation"]
    require(d["status"] == task["status"] == "dispatched" and r["ownerDispatchId"] == d["id"]
            and r["ownershipState"] == "owned" and r["releaseState"] == "not_requested"
            and obs["exactWorker"] is obs["addressable"] is True and obs["status"] == "live"
            and w["state"] == "ready" and w["stage"] == "input_accepted"
            and not d.get("terminationReason") and not d.get("capabilityRevokedAt")
            and not show.get("handedOnTo"), "goal-worker-unavailable")
    return dict(proof, state="active")


def listen(ctx, delay):
    # Never consume another reader's mail. Mail content cannot add evidence.
    result = orca.call(ctx, "check", "--run", ctx.config["run"], "--peek", "--wait",
                       "--types", WAKE, "--timeout-ms", str(delay), timeout=delay / 1000 + 10)
    require(type(result.get("messages")) is list, "goal-listener-unavailable")
    return bool(result["messages"])


def notice(attempt):
    level, key, plan = attempt["level"], attempt["key"], attempt["plan"]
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


def notify(ctx, attempt):
    subject, body = notice(attempt)
    # A question can wake an existing addressee. Never queue a follow-up for a
    # settled worker. An accepted send is not a delivery or an acknowledgement.
    argv = ["orchestration", "send", "--environment", "local", "--run", ctx.config["run"],
            "--from", ctx.config["coordinator"], "--to", attempt["to"], "--type", "question",
            "--delivery", "immediate", "--priority", "high" if attempt["level"] == "origin" else "normal",
            "--subject", subject, "--body", body, "--json", "--full"]
    reply = orca.invoke(ctx, "orca", argv, timeout=30)
    body = decode(reply.stdout)
    result = body.get("result") or {}
    request = body.get("requestId") or result.get("requestId")
    if not isinstance(request, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", request):
        request = None
    message = result.get("messageId")
    require(not reply.returncode and body.get("ok") is True and isinstance(message, str)
            and re.fullmatch(r"msg_[a-z0-9_-]+", message), "goal-notice-unknown", request=request)
    return dict(message=message, source=sha256(reply.stdout), via="send")


def request_status(ctx, request):
    result = orca.call(ctx, "request-show", "--request", request)
    require(result.get("requestId") == request and result.get("status") in ("completed", "pending", "absent"),
            "goal-notice-unknown")
    return dict(request=request, status=result["status"], source=fingerprint(result))


def reconcile(ctx, attempt):
    """A lost result can only be matched inside the original Run. Absence proves nothing."""
    c = ctx.config
    data = orca.call(ctx, "inbox", "--run", c["run"], "--limit", "100")
    subject, body = notice(attempt)
    rows = [m for m in data["messages"] if m.get("run_id") == c["run"] and m.get("type") == "question"
            and m.get("from_handle") == c["coordinator"] and m.get("to_handle") == attempt["to"]
            and m.get("subject") == subject and m.get("body") == body]
    if len(rows) != 1 or not re.fullmatch(r"msg_[a-z0-9_-]+", rows[0]["id"]):
        raise Blocked("goal-notice-unknown")
    return dict(message=rows[0]["id"], source=fingerprint(rows[0]), via="inbox")
