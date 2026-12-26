"""The narrow Orca port for an existing goal. No dispatch, reply, ack or new Run."""
import json
import os
import re

from . import orca
from .common import Blocked, decode, fingerprint, invalid_number, require, sha256
from .orca import REFUSALS, no_failure, status_code
from .peers import UUID, session, worker_message, worker_time

WAKE = "worker_done,escalation,handoff,question,decision_gate"
LEVELS = (("owner", 900_000), ("origin", 1_800_000))
DISPATCH_FIELDS = {"host_scope", "run_id", "consumer_generation", "id", "task_id", "assignee_handle",
                   "creator_orca_session_id", "assignee_orca_session_id", "process_incarnation",
                   "dispatched_at", "status", "completed_at", "capability_revoked_at", "termination_reason"}


def valid_request(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", value)


def local_read(ctx, verb, *args, timeout=45):
    """Require an unambiguous read result, preserving the exact envelope for its caller."""
    if verb == "inbox":
        run = ctx.config["run"]
        require("supervision" not in ctx.config and args[:2] in (("--run", run), ("--terminal", "run:" + run))
                and args[2:] == ("--limit", "100"), "native-read-unavailable")
    else:
        require(verb in ("run-current", "check", "worker-show", "dispatch-show", "request-show"),
                "native-read-unavailable")
    command = ["orchestration", verb, "--environment", "local", *args, "--json", "--full"]
    reply = orca.invoke(ctx, "orca", command, timeout=timeout)
    require(type(reply.returncode) is int and reply.returncode == 0 and reply.stdout, "native-read-unavailable")
    try:
        body = decode(reply.stdout)
    except (ValueError, RecursionError, AttributeError):
        raise Blocked("native-read-unavailable") from None
    return orca.read_result(body), reply.stdout


def current_run(ctx, actor=None):
    if actor is not None:
        require(actor == "orca_session_id:" + session(os.environ.get("ORCA_AGENT_SESSION_ID")),
                "wrong-goal-caller")
    result, raw = local_read(ctx, "run-current", *(["--from", actor] if actor else []))
    run = result.get("run")
    require(type(run) is dict and run.get("error") is None and type(run.get("id")) is str
            and re.fullmatch(r"run_[a-z0-9_-]+", run["id"])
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


def mail_interval(clock):
    # An exact instant just before issue must not round up into the window.
    seconds, nanos = raw_time(clock)
    first = seconds * 1_000_000_000 + nanos
    return first, first if "." in clock else first + 999_999_999


def check_mail_time(created, start, at, delivered=None, known=()):
    """Intersect the original clocks with the command's millisecond bounds."""
    first, last = mail_interval(created)
    lower = max(first, start * 1_000_000)

    def check(observed, delivery):
        upper = (observed + 1) * 1_000_000
        require(lower <= last and lower < upper, "wrong-goal-message-time")
        if delivery is not None:
            earliest, latest = mail_interval(delivery)
            require(earliest < upper and lower <= latest, "wrong-goal-message-time")

    check(at, delivered)
    # A later lookup cannot postpone the first sighting of a creation or
    # delivery clock. An identifier alone says nothing about either time.
    for entry in known:
        echoes = entry.get("echoes", {})
        if "created_at" in echoes or "delivered_at" in echoes:
            require(echoes.get("created_at", created) == created, "conflicting-goal-receipt")
            check(entry["observed_at"], echoes.get("delivered_at"))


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
        witness = primary.get("task_observed", observed) if state == "task-ended" else observed
        require(type(witness) is int and witness <= observed, "invalid-goal-observation")
        end = observed_end(clock, witness)
        require(end >= primary["started"], "invalid-goal-exit")
        row = dict(primary, state=state, clock=clock, at=end)
        if state == "lost":
            row.update(reason="goal-capability-revoked")
            row.pop("mail", None)
        results.append(row)
    return [*results, primary]


def tasks(ctx):
    c = ctx.config
    data = orca.call(ctx, "task-list", "--run", c["run"], "--from", c["coordinator"], strict=True)
    require(data.get("runId") == c["run"] and not data.get("truncated")
            and type(data.get("tasks")) is list and all(type(r) is dict for r in data["tasks"]),
            "wrong-goal-task")
    return data["tasks"]


def exits(ctx, claims):
    """Recent read and unread originals. The task and Dispatch clocks remain authoritative."""
    run = ctx.config["run"]
    inbox, _ = local_read(ctx, "inbox", "--terminal", "run:" + run, "--limit", "100", timeout=30)
    pinned = {(c["taskId"], c["dispatchId"]) for c in claims}
    done = {}
    rows = orca.message_rows(inbox)
    indexed = mail_index((row, None) for row in rows)
    for row in rows:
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
            key = (payload["taskId"], payload["dispatchId"], sender)
        except (Blocked, KeyError, TypeError, ValueError):
            continue  # unbound mail has no authority over any live Dispatch
        # A disputed row can prompt a recheck, but cannot be attached to
        # an independently verified terminal clock as the original.
        unique = type(row.get("id")) is str and indexed.get(row["id"]) is not None
        done[key] = fingerprint(row) if unique and key not in done else None
    return done


def worker_identity(c, a, handle, show):
    d, w, r = show["dispatch"], show["worker"], show["terminalResource"]
    runtime = w["startOptions"]["runtime"]
    require(all(p.get("error") is None for p in (show, d, w, r, runtime))
            and d["runId"] == c["run"] and d["id"] == w["dispatchId"] == a["dispatchId"]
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


def dispatch_binding(c, row, d):
    """Compare a dispatch-show row against the original domain and assignment."""
    require(type(d) is dict and d.get("error") is None and DISPATCH_FIELDS <= d.keys(), "wrong-goal-membership")
    scope = d["host_scope"]
    if type(scope) is str:
        scope = decode(scope.encode())
    require(d["run_id"] == c["run"] and type(d["consumer_generation"]) is int
            and d["consumer_generation"] == c["generation"]
            and d["id"] == row["dispatchId"] and d["task_id"] == row["taskId"]
            and type(d["assignee_handle"]) is str and re.fullmatch("structworker_" + UUID, d["assignee_handle"])
            and scope == {"kind": "local", "hostId": "local"}
            and session(d["creator_orca_session_id"]) == session(c["coordinator"])
            and session(d["assignee_orca_session_id"]) == session(row["session"])
            and d["process_incarnation"] == "structured:" + session(row["session"]),
            "wrong-goal-membership")
    return d["assignee_handle"]


def task_binding(c, a, task):
    require(type(task) is dict and task.get("error") is None
            and task.get("id") == a["taskId"] and task.get("run_id") == c["run"]
            and type(task.get("created_by_run_generation")) is int and type(task.get("spec")) is str
            and task["created_by_run_generation"] == c["generation"]
            and sha256(task["spec"].encode()) == a["spec"], "wrong-goal-task")
    require("dispatch_id" in task and "assignee_handle" in task
            and (task["dispatch_id"] is None) == (task["assignee_handle"] is None),
            "goal-link-unresolved")
    require(task.get("status") in ("dispatched", "completed", "failed")
            and (task.get("completed_at") is None or task["status"] != "dispatched"), "wrong-goal-task")
    cleared = task["dispatch_id"] is None
    require(not cleared or {"completed_at", "status"} <= task.keys(), "goal-link-unresolved")
    return cleared


def task_source(c, a, status, clock, *, dispatch=None, handle=None):
    """Bind only the Task row. Its status can be known before either end clock."""
    return fingerprint([c["run"], c["generation"], a["taskId"], a["spec"], dispatch, handle, status, clock])


def index_source(c, a, status, clock):
    """Only the Task row, including both explicit nulls. No inferred Dispatch."""
    require(status in ("dispatched", "completed", "failed") and
            (clock is None or status != "dispatched"), "goal-link-unresolved")
    if clock is not None:
        raw_time(clock)
    return task_source(c, a, status, clock)


def index_notice(c, a, task, observed):
    status, clock = task["status"], task["completed_at"]
    source = index_source(c, a, status, clock)
    if clock is not None:
        observed_end(clock, observed)
    return dict(state="unlinked", source=source, status=status, task_clock=clock)


def matches_index(notice, link):
    return link["index"] == notice["source"] or (
        notice["task_clock"] is None and notice["status"] in ("dispatched", link["status"]))


def task_terminal(obs):
    """Only compare explicit terminal Task values. Dispatch and process states are independent."""
    status = obs.get("task_status")
    index = obs if obs["state"] == "unlinked" else obs.get("linkage", obs.get("unlinked"))
    if "task_status" in obs:
        require(obs["state"] != "active" and status in ("completed", "failed")
                and (index is None or status == index["status"]), "wrong-goal-projection")
    if index and index["status"] in ("completed", "failed"):
        return index["status"]  # Includes the original cleared-index format.
    return status


def lookup(c, rows, a, *, known_handle=None):
    matches = [r for r in rows if r.get("id") == a["taskId"] or r.get("dispatch_id") == a["dispatchId"]]
    require(matches, "goal-task-unresolved")
    require(len(matches) == 1, "wrong-goal-task")
    task = matches[0]
    cleared = task_binding(c, a, task)
    if not cleared:
        require(task["dispatch_id"] == a["dispatchId"] and type(task["assignee_handle"]) is str
                and (not known_handle or fingerprint(task["assignee_handle"]) == known_handle),
                "wrong-goal-task")
    return task, cleared


def corroborate(c, a, task, show, dispatch):
    handle = dispatch_binding(c, a, dispatch)
    d = show["dispatch"]
    require(show.get("error") is None and d.get("error") is None and not show.get("handedOnTo")
            and show["terminalResource"].get("ownerDispatchId") in (None, a["dispatchId"])
            and dispatch["dispatched_at"] == d["dispatchedAt"] and dispatch["status"] == d["status"]
            and dispatch["completed_at"] == d.get("completedAt")
            and dispatch["capability_revoked_at"] == d.get("capabilityRevokedAt")
            and ("terminationReason" not in d or dispatch["termination_reason"] == d["terminationReason"]),
            "wrong-goal-dispatch")
    # The terminal can remain live. Only the immutable clocks on this
    # specific Dispatch can corroborate a cleared linkage.
    require((d.get("completedAt") or d.get("capabilityRevokedAt"))
            and d["status"] in ("dispatched", "completed", "failed"), "goal-link-unresolved")
    identity = worker_identity(c, a, handle, show)
    index = index_source(c, a, task["status"], task["completed_at"])
    source = fingerprint({name: dispatch[name] for name in DISPATCH_FIELDS})
    return identity, handle, dict(index=index, status=task["status"], dispatch=source)


def inspect(ctx, rows, done, assignment, *, known_handle=None, known_start=None, known_identity=None,
            known_status=None, task_observed=None, original=None, dispatch=None):
    """Only an independently scoped, exact business Dispatch can occupy an interval."""
    c, a = ctx.config, assignment
    task, cleared = lookup(c, rows, a, known_handle=known_handle)
    task_clock = task.get("completed_at")
    terminal = task["status"] in ("completed", "failed")
    disputed = known_status is not None and task["status"] != known_status
    ended = task_clock is not None and terminal and not disputed
    if cleared:
        try:
            if original is None:
                # Only the original coordinator reads its own exact Task.
                require("supervision" not in c, "goal-link-unresolved")
                result, _ = local_read(ctx, "dispatch-show", "--task", a["taskId"])
                dispatch = result["dispatch"]
                show, _ = local_read(ctx, "worker-show", "--dispatch", a["dispatchId"])
            else:
                show = original
            identity, handle, linkage = corroborate(c, a, task, show, dispatch)
            require((not known_handle or fingerprint(handle) == known_handle)
                    and (not known_start or known_start == show["dispatch"]["dispatchedAt"]),
                    "changed-goal-dispatch")
        except (Blocked, KeyError, ValueError, TypeError, AttributeError):
            # A missing or conflicting link proves neither loss nor exit.
            raise Blocked("goal-link-unresolved") from None
    else:
        require(dispatch is None, "wrong-goal-task")
        try:
            show = original if original is not None else orca.call(
                ctx, "worker-show", "--dispatch", a["dispatchId"], strict=True)
        except (Blocked, OSError, ValueError, KeyError, TypeError) as error:
            if isinstance(error, Blocked) and error.reason == "conflicting-native-read":
                raise
            # Never use this fallback for a Task that released its links.
            if ended and known_handle and known_start:
                check_end(known_start, task_clock)
                return dict(state="task-ended", at=milliseconds(task_clock), clock=task_clock,
                            task_status=task["status"],
                            handle=known_handle, source=fingerprint([a["spec"], task["id"], task["dispatch_id"],
                                                                   task["assignee_handle"], task["status"], task_clock]))
            raise
        try:
            identity = worker_identity(c, a, task["assignee_handle"], show)
        except (KeyError, ValueError, TypeError, AttributeError):
            raise Blocked("wrong-goal-dispatch") from None
    d = show["dispatch"]
    completed = d.get("completedAt")
    revoked = d.get("capabilityRevokedAt")
    # A worker or host state is not a Dispatch status. The Task may lag
    # the Dispatch, or supply its own terminal clock while this one is absent.
    require(d.get("status") in ("completed", "failed") or
            (d.get("status") == "dispatched" and completed is None), "conflicting-goal-exit")
    # The index and Dispatch have independent clocks. Neither completion
    # nor a revocation can predate the Dispatch that it claims to end.
    check_end(d["dispatchedAt"], completed, revoked, task_clock if ended else None)
    projection = orca.mapping(dict(show, dispatch=dict(d, completedAt=completed)))
    if revoked is not None:
        projection["dispatch"]["capabilityRevokedAt"] = revoked
    proof = dict(source=fingerprint([a["spec"], projection, task["status"], task_clock]),
                 identity=identity, started=milliseconds(d["dispatchedAt"]), handle=fingerprint(d["assigneeHandle"]))
    if disputed:
        # Preserve an independently bound Dispatch clock without ratifying
        # the changed Task field, or using it for the fallback above.
        require(known_handle and known_start and not cleared and (completed or revoked),
                "conflicting-goal-task-status")
        proof["index_disputed"] = True
    elif terminal:
        proof["task_status"] = task["status"]
    if cleared:
        proof["linkage"] = linkage
        proof["source"] = fingerprint([proof["source"], linkage])
    if original is None:
        # Local journal only. A delegated projection never authorizes a direct fallback read.
        proof["dispatch_clock"] = d["dispatchedAt"]
    done_key = (task["id"], d["id"], d["assigneeHandle"])
    if completed or ended:
        clock = completed or task_clock
        other = {}
        if revoked:
            other["lost"] = revoked
        # A projection must distinguish an absent Task clock from one
        # which independently agrees with the Dispatch at this instant.
        if completed and ended and (original is not None or task_clock != completed
                                   or (task_observed is not None and task_observed < bounds(task_clock)[1])):
            other["task-ended"] = task_clock
        if other:
            proof["also"] = other
        return dict(proof, state="exited" if completed else "task-ended", at=milliseconds(clock),
                    clock=clock, mail=(done or {}).get(done_key))
    if revoked:
        return dict(proof, state="lost", at=milliseconds(revoked), clock=revoked, reason="goal-capability-revoked")
    if original is None and terminal and task_clock is None:
        # A first observation can bind the worker while neither end clock
        # is available. This is not a positive observation of work.
        return dict(proof, state="unknown", reason="goal-exit-clock-unavailable")
    require(done_key not in (done or {}) and not task_clock and task["status"] == d["status"] == "dispatched",
            "goal-exit-clock-unavailable")
    require(done is not None, "native-read-unavailable")
    # A different endpoint's loss cannot terminate the bound worker.
    require(not known_identity or identity == known_identity, "changed-goal-dispatch")
    live(show)
    return dict(proof, state="active")


def listen(ctx, delay):
    # Never consume another reader's mail. Mail content cannot add evidence.
    grant = ctx.config.get("supervision")
    target = ("--dispatch", grant["seats"]["observer"]["dispatchId"]) if grant else ("--run", ctx.config["run"])
    result, _ = local_read(ctx, "check", *target, "--peek", "--wait", "--types", WAKE,
                           "--timeout-ms", str(delay), timeout=delay / 1000 + 10)
    return bool(orca.message_rows(result))


def probe(ctx):
    dispatch = ctx.config["supervision"]["seats"]["observer"]["dispatchId"]
    result, _ = local_read(ctx, "check", "--dispatch", dispatch, "--peek", "--types", "handoff", timeout=30)
    orca.message_rows(result)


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

    def timeout_evidence(raw):
        # A captured stdout can constrain reconciliation, but cannot prove
        # acceptance or a terminal rejection without the actual exit.
        _, _, _, details = send_evidence(raw, binding=(ctx.config, attempt))
        return dict(details, prefix_bytes=len(raw))

    ctx.before_send()
    reply = orca.invoke(ctx, "orca", argv, timeout=30, issue=guard or ctx.before_send,
                        timeout_evidence=timeout_evidence)
    return reply if mapped else send_result(reply, binding=(ctx.config, attempt))


def senders(c):
    if "supervision" not in c:
        return (c["coordinator"],)
    seat = c["supervision"]["seats"]["observer"]
    if c["supervision"]["mode"] == "receipt-test":
        return (seat["handle"],)
    return seat["session"], seat["handle"], "dispatch:" + seat["dispatchId"]


def _members(row):
    """Strictly decoded objects are dicts. Rejected objects retain every member in order."""
    return row.items() if type(row) is dict else row


def matches_notice(c, attempt, facts, *, complete=False):
    """Compare supplied fields, optionally requiring one complete literal question."""
    run, to = c["run"], attempt["to"]
    if "origin_route" in c:
        role = "origin" if attempt["level"] == "origin" else "owner"
        if role == "origin":
            run = c["origin_route"]["run"]
        to = "run:" + run
        allowed = (c["origin_route"]["sender"][role],)
    else:
        allowed = senders(c)
    subject, body = notice(attempt)
    expected = dict(run_id=(run,), from_handle=allowed, to_handle=(to,), type=("question",),
                    subject=(subject,), body=(body,))
    seen = {}
    for key, value in _members(facts):
        if key not in expected:
            continue
        if value not in expected[key] or seen.setdefault(key, value) != value:
            return False
    return not complete or seen.keys() == expected.keys()


def incomplete_layers(raw):
    """Comparison only. Stop at the first undecodable member, never search through text."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        text = raw[:exc.start].decode("utf-8")
    commands, messages = [], []
    decoder = json.JSONDecoder(parse_float=invalid_number, parse_constant=invalid_number)
    spaces = re.compile(r"[ \n\r\t]*").match
    children = {"root": ("result", "mutation", "message"), "result": ("mutation", "message"),
                "mutation": ("message",), "message": ()}

    def visit(pos, layer):
        # Preserve object boundaries as well as repeated keys. Equal members
        # can still identify this copy, but cannot make a rejected send valid.
        rows = messages if layer == "message" else commands
        row = []
        rows.append(row)
        pos = spaces(text, pos + 1).end()
        if text[pos] == "}":
            return pos + 1
        while True:
            key, pos = decoder.raw_decode(text, pos)
            pos = spaces(text, pos).end()
            if type(key) is not str or text[pos] != ":":
                raise ValueError
            pos = spaces(text, pos + 1).end()
            if key in children[layer] and text[pos] == "{":
                pos = visit(pos, key)
            else:
                value, pos = decoder.raw_decode(text, pos)
                row.append((key, value))
            pos = spaces(text, pos).end()
            if text[pos] == "}":
                break
            if text[pos] != ",":
                raise ValueError
            pos = spaces(text, pos + 1).end()
        return pos + 1

    try:
        start = spaces(text).end()
        if text[start] == "{":
            visit(start, "root")
    except (Blocked, IndexError, ValueError, RecursionError):
        pass  # No parsing after the break and no permission to query or accept.
    return commands, messages


def send_layers(raw):
    """Return strict command parts separately from all independently readable evidence."""
    try:
        body = decode(raw)
    except (Blocked, ValueError, RecursionError):
        commands, messages = incomplete_layers(raw)
        return (), commands, messages, ()

    def child(rows, name):
        return tuple(row[name] for row in rows if type(row.get(name)) is dict)

    top = (body,) if type(body) is dict else ()
    result = child(top, "result")
    supported = (*top, *result, *child(result, "mutation"))
    commands = (*supported, *child(top, "mutation"))
    messages = child(commands, "message")
    return orca.command_parts(body), commands, messages, supported


# Only these direct fields describe the same native message. A command's
# own id, a pending question, quoted payload and tracing metadata do not.
COMMAND_IDS = dict(messageId="id", message_id="id", requestId="request", request_id="request",
                   run_id="run_id", runId="run_id",
                   from_handle="from_handle", fromHandle="from_handle", to_handle="to_handle", toHandle="to_handle")
COMMAND_FIELDS = dict(COMMAND_IDS, delivered_at="delivered_at", deliveredAt="delivered_at")
MAIL_FIELDS = {**COMMAND_FIELDS, "id": "id", "from": "from_handle", "to": "to_handle",
               "created_at": "created_at", "createdAt": "created_at",
               "delivery_contract": "delivery_contract", "deliveryContract": "delivery_contract",
               "type": "type", "subject": "subject", "body": "body"}


def mail_facts(messages, parts=()):
    """An invalid or disputed field cannot erase or decide a different fact."""
    facts, conflicts = {}, set()
    for rows, names in ((parts, COMMAND_FIELDS), (messages, MAIL_FIELDS)):
        for row in rows:
            for alias, value in _members(row):
                if alias not in names:
                    continue
                field = names[alias]
                if field == "request":
                    valid = valid_request(value)
                elif field == "id":
                    valid = type(value) is str and re.fullmatch(r"msg_[a-z0-9_-]+", value)
                else:
                    valid = (type(value) is str and not re.search(r"[\ud800-\udfff]", value)
                             or value is None and field in ("delivered_at", "delivery_contract"))
                if not valid or facts.setdefault(field, value) != value:
                    conflicts.add(field)
    for field in conflicts:
        facts.pop(field, None)
    return facts, conflicts


SEND_STATUSES = ("accepted", "queued", "sent", "delivered")


def delivery_signals(rows, facts, known=()):
    """Compare one observation. A later recipient read is a separate observation."""
    values, disputed = {}, set()
    error = False

    def observe(name, value):
        prior = values.setdefault(name, value)
        if type(prior) is not type(value) or prior != value:
            disputed.add(name)

    for row in rows:
        for name, value in _members(row):
            if name == "error":
                error |= value is not None
            elif name in ("status", "ok", "accepted", "queued", "delivered", "refused", "rejected", "replayed"):
                observe("refused" if name == "rejected" else name, value)

    invalid = any(type(v) is not bool for k, v in values.items() if k != "status")
    status = values.get("status")
    refusal = status_code(status) in (*REFUSALS, "failed")
    if "status" in values and status not in SEND_STATUSES and not refusal:
        invalid = True  # In particular, explicit null is not omission or proof of refusal.
    if "status" not in disputed and status in ("queued", "delivered"):
        observe(status, True)
    if "delivered_at" in facts:
        clock = facts["delivered_at"]
        if clock is None:
            observe("delivered", False)
        else:
            try:
                raw_time(clock)
            except Blocked:
                invalid = True
            else:
                observe("delivered", True)

    # Further custody lookups refer to the very same send. Compare observed
    # signals without using a previous copy to supply required fields.
    for prior in known:
        for key, value in prior.get("delivery", {}).items():
            observe(key, value)
    denied = (error or refusal or values.get("accepted") is False
              or values.get("refused") is True or values.get("replayed") is True)
    positive = (values.get("status") in SEND_STATUSES
                or any(values.get(k) is True for k in ("accepted", "queued", "delivered")))
    # An id on a failed command can identify a later independent read.
    # It does not by itself assert acceptance, queueing or delivery.
    conflict = (bool(disputed) or ((positive or values.get("ok") is True) and denied)
                or (positive and values.get("ok") is False)
                or (refusal and values.get("refused") is False)
                or (values.get("queued") is True and values.get("delivered") is True))
    # Only retain comparable, typed facts from an unconfirmed send. Other
    # command diagnostics and arbitrary status text stay outside the ledger.
    signals = {k: v for k, v in values.items() if k not in disputed
               and ((k in ("accepted", "queued", "delivered") and type(v) is bool)
                    or (k == "status" and v in SEND_STATUSES))}
    return signals, invalid, conflict


def disagreements(facts, known, *, later=None):
    """Missing optional fields say nothing. Explicit disagreements survive a weaker read."""
    conflicts = set()
    for prior in known:
        if (prior.get("reason") in ("conflicting-identifiers", "reused-message")
                or ("id" in facts and prior.get("message") not in (None, facts["id"]))
                or ("request" in facts and prior.get("request") not in (None, facts["request"]))):
            conflicts.add("identity")
        conflicts.update(k for k, v in prior.get("echoes", {}).items() if facts.get(k, v) != v)
        if prior.get("reason") == "conflicting-delivery" or prior.get("delivery_conflict"):
            conflicts.add("delivery")
        if later is not None:
            # A recipient can observe a subsequent delivery. An explicit
            # regression cannot confirm this send, nor repair a mixed result.
            delivered = (prior.get("delivery", {}).get("delivered") is True
                         or prior.get("echoes", {}).get("delivered_at") is not None)
            if delivered and (later.get("delivered") is False or later.get("queued")):
                conflicts.add("delivery")
    return conflicts


def agrees_with(facts, known, *, later=None):
    return not disagreements(facts, known, later=later)


def check_mail(row, known, *, received=False):
    """Compare a unique original row with the attempt, even after a lost reply."""
    require(type(row) is dict and "id" in row and no_failure(row), "wrong-goal-message")
    facts, conflicts = mail_facts((row,))
    signals, invalid, mixed = delivery_signals((row,), facts)
    require(not (conflicts or invalid or mixed), "wrong-goal-message")
    if received:
        require(signals.get("delivered") is not False and not signals.get("queued"), "wrong-goal-delivery")
    require(agrees_with(facts, known, later=signals), "conflicting-goal-receipt")
    return facts


def mail_index(entries):
    """Index the whole read before any routing filters. An alias can conflict but never supply the id."""
    index = {}
    for row, raw in entries:
        ids = [row[k] for k in ("id", "messageId", "message_id") if k in row]
        for message in {v for v in ids if type(v) is str}:
            unique = message not in index and row.get("id") == message and all(v == message for v in ids)
            index[message] = (row, raw) if unique else None
    return index


def unique_mail(entries, message):
    entry = mail_index(entries).get(message) if type(message) is str else None
    require(entry is not None, "missing-or-conflicting-goal-message")
    return entry


def refusal(parts, status):
    """Only a single, unambiguous native refusal can close an attempt as rejected."""
    codes = []
    for part in parts:
        if part.get("refused") is False or part.get("rejected") is False:
            return None
        error = part.get("error")
        if error is not None:
            code = error.get("code") if type(error) is dict else error
            if type(code) is not str:
                return None
            codes.append(status_code(code))
    status = status_code(status)
    code = codes[0] if codes else status
    if (code in REFUSALS and all(c == code for c in codes)
            and status in (None, "rejected", "refused", code)):
        return code


def send_evidence(raw, binding, known=None, *, copies=()):
    """Preserve each independent fact before deciding whether the command succeeded."""
    prior = tuple(known or ())
    parts, commands, messages, supported = send_layers(raw)
    facts, conflicts = mail_facts(messages, commands)
    signals, invalid, mixed = delivery_signals((*commands, *messages), facts, prior)
    if copies:
        # Compare every attributable copy as one sender observation. Only
        # the current reply can supply a required field or prove success.
        # A previous malformed reply may constrain it without having to
        # parse as a success itself (e.g. explicit null vs absent status).
        all_commands, all_messages = list(commands), list(messages)
        for old_commands, old_messages in copies:
            all_commands.extend(old_commands)
            all_messages.extend(old_messages)
        combined, disputed = mail_facts(all_messages, all_commands)
        conflicts.update(disputed)
        signals, _, contrary = delivery_signals((*all_commands, *all_messages), combined, prior)
        mixed |= contrary
    # Only documented request fields can authorize a lookup. An inconsistent
    # echo anywhere on this command invalidates that lookup as well.
    echo = facts.get("request")
    request = echo if any("requestId" in r for r in supported) else None
    details = dict(source=sha256(raw), request=request)
    if "id" in facts:
        details["message"] = facts["id"]
    echoes = {k: facts[k] for k in ("from_handle", "created_at", "delivered_at", "delivery_contract")
              if facts.get(k) is not None}
    if echo and not request:
        echoes["request"] = echo
    if echoes:
        details["echoes"] = echoes
    if signals:
        details["delivery"] = signals
    if invalid:
        details["invalid_delivery"] = True
    conflicts.update(disagreements(facts, prior))
    if mixed or conflicts & {"delivery", "delivered_at"}:
        details["delivery_conflict"] = True
    if conflicts - {"delivery", "delivered_at"} or (binding and not matches_notice(*binding, facts)):
        details["conflict"] = True
    if known is not None and binding:
        # A recovery lookup can return the wrong attachment. Only an actual
        # copy of this question can bind a newly discovered fact.
        if any(matches_notice(*binding, row, complete=True) for row in messages):
            details["identified"] = True
    return parts, messages, supported, details


def send_result(reply, *, mapped=False, binding=None, known=None, copies=()):
    code = getattr(reply, "returncode", None)
    return send_bytes(reply.stdout, mapped=mapped, failed=code != 0 if type(code) is int else None,
                      binding=binding, known=known, copies=copies)


def send_bytes(raw, *, mapped, failed=False, binding=None, known=None, copies=()):
    """Check the command bytes, including those retained under an earlier successful exit."""
    parts, messages, supported, details = send_evidence(raw, binding, known, copies=copies)
    require(parts and not details.get("conflict") and not details.get("invalid_delivery")
            and not details.get("delivery_conflict") and type(failed) is bool, "goal-notice-unknown", **details)
    body, result = parts[:2]
    envelope = (*parts, *messages)
    require(all("message" not in r or type(r["message"]) is dict for r in parts),
            "goal-notice-unknown", **details)
    full = result.get("message", {})
    message = result.get("messageId", full.get("id"))
    require("message" not in result or "id" in full, "goal-notice-unknown", **details)
    require((not mapped or any("replayed" in r for r in supported) or body.get("ok") is False)
            and all(r.get("replayed", False) is False for r in envelope)
            and all(r.get("ok", body.get("ok")) is body.get("ok") for r in envelope),
            "goal-notice-unknown", **details)
    status = next((r["status"] for r in envelope if "status" in r), None)
    if (failed and body.get("ok") is False and not messages and "message" not in details
            and (code := refusal(parts, status))
            and not any(r.get(k) for r in parts for k in ("accepted", "queued", "delivered"))):
        raise Blocked("goal-notice-rejected", reason_code=code, **details)
    require(not failed and body.get("ok") is True and all(no_failure(r) for r in envelope)
            and (status is None or status in SEND_STATUSES)
            and message is not None,
            "goal-notice-unknown", **details)
    queued = details.pop("delivery", {}).get("queued", False)
    return dict(details, via="send", queued=queued)


def request_status(ctx, request, *, message=None):
    require(valid_request(request), "goal-notice-unknown")
    result, raw = local_read(ctx, "request-show", "--request", request)
    state = result.get("state", result.get("status"))
    require(result.get("requestId") == request and state in ("completed", "pending", "absent")
            and result.get("status", state) == state, "goal-notice-unknown")
    # The read has no mutation of its own. Its trace/query identifiers
    # are not a substitute for the original request in the result.
    parts = orca.command_parts(decode(raw))
    copies = [r["message"] for r in parts if "message" in r]
    require(all(type(r) is dict and no_failure(r) for r in copies), "goal-notice-unknown")
    facts, conflicts = mail_facts(copies, parts)
    # The query's own status describes the lookup, not message delivery.
    _, invalid, mixed = delivery_signals(copies, facts)
    require(not (conflicts or invalid or mixed) and facts.get("request") == request
            and (message is None or facts.get("id", message) == message), "goal-notice-unknown")
    return dict(request=request, status=state, source=fingerprint(result))


def reconcile(ctx, attempt, clock, known=(), *, original_at=None):
    """A lost result can only be matched inside the original Run. Absence proves nothing."""
    c = ctx.config
    # Workers cannot consult the Run's mail or another Dispatch's inbox.
    require("supervision" not in c, "goal-notice-unknown")
    orca.binding(ctx, strict=True)
    data, _ = local_read(ctx, "inbox", "--run", c["run"], "--limit", "100", timeout=30)
    observed = clock()
    orca.binding(ctx, strict=True)
    subject, body = notice(attempt)
    inbox = orca.message_rows(data)
    rows = [m for m in inbox if m.get("run_id") == c["run"] and m.get("type") == "question"
            and m.get("from_handle") == c["coordinator"] and m.get("to_handle") == attempt["to"]
            and m.get("subject") == subject and m.get("body") == body]
    require(len(rows) == 1, "goal-notice-unknown")
    row, _ = unique_mail(((m, None) for m in inbox), rows[0].get("id"))
    facts = check_mail(row, known)
    limit = observed if original_at is None else min(original_at, observed)
    check_mail_time(row.get("created_at"), attempt["issued_at"], limit, facts.get("delivered_at"), known)
    return dict(message=row["id"], source=fingerprint(row), via="inbox", clock=row["created_at"]), observed
