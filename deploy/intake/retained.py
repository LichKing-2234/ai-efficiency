"""Verify each retained prefix of the controller's linked validator request.

Only already-open journal values and the bytes being archived are inputs. This
does not authorize an operation, consult an independent store or decide a result.
"""
import struct

from delivery.common import (MAX_AGE, Blocked, canonical, decode, digest, fields, fingerprint, identifier,
                             require, sha256)
from delivery.flow import check_receipt, frame, wire
from delivery.peers import check_dispatch, check_source_record, session, worker_message, worker_time
from delivery.private_order import natural
from delivery.public_order import LANE
from . import sighting, site_link, sources

CHANGED = "changed-controller-original"
ACTION = "independent-site-check"
DONE = "validator.done.json"


def _admission(get, ready, driver, authority, executor):
    """The three native openings must be the ones pinned before the original handoff."""
    opening, launch, inputs = get("open"), get("launch"), get("inputs")
    permit = opening["anchor"]["permit"]
    order, grant = inputs["flow.json"], inputs["grant.json"]
    roots = frame(ready)
    header = dict(order=order, grant=grant, repo=launch["repo"], site=True,
                  home=roots["native"], location=opening["anchor"]["order"])
    require(digest(permit["goal"]) and digest(opening["registration"]["site"])
            and launch["anchor"] == order and launch["grant"] == grant, CHANGED)
    for name, rows in (("driver", driver), ("authority", authority), ("executor", executor)):
        require(rows[0]["action"] == "open" and canonical(rows[0]["data"]) == canonical(header)
                and roots[name] == fingerprint(rows[0]), CHANGED)
    require([e["action"] for e in driver[1:4]] == ["site-intent", "site-observed", "site-received"]
            and not any(e["action"].startswith("site-") for e in driver[4:]), CHANGED)
    intent, observed, result = (e["data"] for e in driver[1:4])
    value = result["association"]
    site_link.readback(value, order, permit["pin"]["source"])
    require(type(observed.get("seen")) is str and digest(get("receipt-site")["record"]), CHANGED)
    note = frame(observed["seen"].encode())
    # The original reply is checkable without resolving the driver's protected
    # challenge. Only the controller can attest to that challenge and the peer.
    reply = wire(dict(request=digest(note["reply_to"]), association=value))
    require(note["side"] == "driver" and note["order"] == order and note["stage"] == "return"
            and sighting.matches(note["received"], struct.pack("!I", len(reply)) + reply)
            and note["received"]["complete"] is True and note["received"]["at"] == result["received"]
            and note["until"] == intent["until"], CHANGED)
    require(intent["key"] == permit["origin"]["key"] == observed["key"] and intent["order"] == order
            and intent["grant"] == grant and intent["ready"] == sha256(ready)
            and observed["intent"] == fingerprint(driver[1]) and observed["member"] == fingerprint(intent["member"])
            and observed["reason"] is None and observed["returned"] == fingerprint(value)
            and value["binding"] == get("receipt-site")["binding"]
            and natural(intent["at"]) <= natural(result["received"]) <= natural(observed["at"])
            <= natural(result["checked"]) <= natural(result["trusted"]) <= natural(result["at"]) < natural(intent["until"])
            and driver[3]["at"] == result["at"] // 1000
            and all(value[k] == inputs[k + ".json"] for k in ("field", "requirement", "previous")), CHANGED)
    return fingerprint(driver[3])


def _approved(get, authority, accepted, issued):
    data = accepted["data"]
    request, approval, ack = data["request"], data["approval"], data["accepted"]
    scope, key = request["scope"], fingerprint(request)
    launch, layout, grant = get("launch"), get("layout"), get("receipt-grant")["grant"]
    anchor = get("open")["anchor"]
    run = layout["binding"]
    require(canonical(run) == canonical(anchor["permit"]["binding"]) and grant["issuer"] == anchor["keys"][sources.POLICY]
            and grant["source"] == anchor["permit"]["pin"]["source"] and grant["mode"] == LANE
            and grant["decision"] == "authorize" and grant["method"] == "policy", CHANGED)
    worker = layout["workers"]["validator"]
    actor = fingerprint([run["id"], run["consumer_generation"], worker])
    matches = [i for i, e in enumerate(authority) if e["action"] == "approved" and e["data"]["request"] == key]
    require(len(matches) == 1 and request["manual"] is False and request["until"] is None
            and scope["lane"] == LANE and scope["anchor"] == launch["anchor"] == grant["order"]
            and scope["repo"] == launch["repo"] and scope["authority"] == grant["issuer"]
            and canonical(scope["source"]) == canonical(grant["source"])
            and scope["grant"] == launch["grant"] == sha256(wire(grant)) and ACTION in grant["actions"], CHANGED)
    event = authority[matches[0]]
    # check_seals already matches each seal to its terminal. Bind the one
    # preceding this approval to the original measurement named in the request.
    prior = authority[matches[0] - 1]
    require(prior["action"] == "sealed" and fingerprint(prior) == event["previous"] and prior["at"] <= event["at"]
            and request["arguments"]["measurements"] == [prior["data"]["anchor"]], CHANGED)
    proof = dict(grant=launch["grant"], issuer=grant["issuer"], method="policy", action=ACTION, actor=actor,
                 order=launch["anchor"], request=key, at=event["at"], previous=event["previous"])
    fields(approval, "request actor issuer method decision issued_at expires_at evidence")
    require(canonical(event["data"]) == canonical(dict(request=key, proof=proof, approval=approval))
            and approval["request"] == key and approval["evidence"] == sha256(wire(proof))
            and approval["actor"] == actor and approval["issuer"] == grant["issuer"]
            and approval["method"] == "policy" and approval["decision"] == "authorize"
            and grant["issued_at"] <= natural(approval["issued_at"]) == event["at"] <= natural(accepted["at"])
            < natural(approval["expires_at"]) <= min(grant["expires_at"], event["at"] + MAX_AGE)
            and canonical(ack) == canonical(dict(request=key, approval=sha256(wire(approval)), actor=actor,
                                                 at=accepted["at"], operation=digest(ack["operation"]))), CHANGED)
    if issued is not None:
        require(prior["at"] < issued and accepted["at"] <= issued < approval["expires_at"], CHANGED)
    for seal in authority:
        if seal["action"] == "sealed" and seal["data"]["request"] == key:
            require(seal["previous"] == fingerprint(event) and seal["at"] < grant["expires_at"], CHANGED)
    return run["id"], prior["data"], prior["at"], grant["expires_at"], worker


# These are writes by one executor, not an ordering of the three native
# completion clocks. The controller can stop at any boundary in this list.
_CHAIN = ("spec", "dispatch.json", "task.json", "validator.mapping.json", DONE,
          "site-receipt.json", "validator.report.json", "source.json")
# Optional writes sit in the gap immediately before the named mandatory write.
_OPTIONAL = {"launch.json": "dispatch.json", "completion.json": "task.json",
             "site-consumption.json": "site-receipt.json"}


def _prefix(executor, position, key, operation):
    """Validate the selected request's actual segment, including a lost done event."""
    end = next((i for i in range(position + 1, len(executor))
                if executor[i]["action"] == "accepted"), len(executor))
    events = executor[position + 1:end]
    # Filtering by request first would silently drop a mismatched operation
    # or let a later record under a different request complete this prefix.
    for event in executor[:position] + executor[end:]:
        data = event["data"]
        require(data.get("request") != key and data.get("operation") != operation, CHANGED)
    issued = arrival = None
    prior = executor[position]["at"]
    stage = 0
    hinted = projected = False
    for index, event in enumerate(events):
        action = event["action"]
        data = fields(event["data"], "request operation value")
        require(data["request"] == key and data["operation"] == operation
                and prior <= natural(event["at"]), CHANGED)
        prior = event["at"]
        if action == "issued":
            require(issued is None and data["value"] == "dispatch"
                    and stage < len(_CHAIN) and _CHAIN[stage] == "dispatch.json", CHANGED)
            issued = prior
        elif action == "retained":
            name = data["value"]["name"]
            require(type(name) is str, CHANGED)
            if name in _CHAIN:
                require(stage < len(_CHAIN) and name == _CHAIN[stage], CHANGED)
                stage += 1
            elif name in _OPTIONAL:
                require(stage < len(_CHAIN) and _OPTIONAL[name] == _CHAIN[stage], CHANGED)
            elif name.startswith("ac-"):
                require(stage == len(_CHAIN), CHANGED)
                projected = True
            if name in ("launch.json", "dispatch.json"):
                require(issued is not None, CHANGED)
            if name == DONE:
                arrival = event
        elif action == "event" and data["value"].get("source") == "orca":
            require(stage == len(_CHAIN) and not hinted and not projected, CHANGED)
            hinted = True
        elif action in ("terminal", "blocked"):
            require(index == len(events) - 1 and (action == "blocked" or stage == len(_CHAIN)), CHANGED)
    return events, issued, arrival


def validator(executor, *, get=None, ready=None, driver=None, authority=None):
    """Select one linked request, never a role or a filename shared by other reviews."""
    positions = [i for i, e in enumerate(executor)
                 if e["action"] == "accepted" and e["data"]["request"]["action"] == ACTION]
    if not positions:
        return None
    if get is None and "site" not in executor[0]["data"]:
        return None
    if get is not None and "goal" not in get("open")["anchor"]["permit"]:
        require(not any("site" in log[0]["data"] for log in (driver, authority, executor))
                and not any(e["action"].startswith("site-") for e in driver), CHANGED)
        return None
    require(len(positions) == 1, CHANGED)
    position = positions[0]
    accepted = executor[position]
    request, ack = accepted["data"]["request"], accepted["data"]["accepted"]
    key = fingerprint(request)
    events, issued, arrival = _prefix(executor, position, key, ack["operation"])
    if get is None:
        # The standalone byte archive cannot confirm a linked message.
        require(arrival is None, CHANGED)
        return None
    admission = _admission(get, ready, driver, authority, executor)
    run, measurement, floor, until, worker = _approved(get, authority, accepted, issued)
    prior = next((e["data"]["request"] for e in reversed(executor[:position]) if e["action"] == "accepted"), None)
    outcome = next((e["data"]["value"] for e in reversed(executor[:position]) if e["action"] == "terminal"), None)
    require(prior and prior["action"] == "inspect-promotion" and fingerprint(prior) == measurement["request"]
            and outcome and outcome["outcome"] == "done" and sha256(wire(outcome)) == measurement["anchor"], CHANGED)
    # A linked job exists at acceptance. Its receipt clocks exist only once observed.
    job = dict(request=key, ack=ack, admission=admission, run=run, worker=worker,
               scope=request["scope"], events=events, issued=issued, measurement=measurement,
               floor=floor, grant_until=until, permit_until=accepted["data"]["approval"]["expires_at"],
               arguments=request["arguments"])
    if arrival is not None:
        seen = natural(fields(arrival["data"]["value"], "name anchor seen")["seen"])
        require(issued <= seen // 1000 <= natural(arrival["at"]), CHANGED)
        job.update(seen=seen, at=arrival["at"])
    return job


def row(event, accepted, job):
    data = event["data"]
    value = data["value"]
    if type(value) is dict and value.get("name") == DONE:
        require(accepted and data["request"] == fingerprint(accepted["request"]), CHANGED)
        if job and data["request"] == job["request"]:
            fields(data, "request operation value")
            fields(value, "name anchor seen")
            require(data["operation"] == job["ack"]["operation"] and natural(value["seen"]) == job["seen"]
                    and event["at"] == job["at"], CHANGED)
            return value
    return fields(value, "name anchor")


# These are the only bytes needed beyond the ordinary archive's digest check.
PROOFS = {"spec", "dispatch.json", "completion.json", "task.json", "validator.mapping.json", DONE, "site-receipt.json",
          "site-consumption.json", "source.json"}


def _native_span(stamp, *, completion=None):
    """Inclusive UTC nanosecond range. Truncated native timestamps name intervals."""
    require(type(stamp) is str, CHANGED)
    seconds, nanos = worker_time(stamp, completion="T" in stamp if completion is None else completion)
    fraction = stamp.partition(".")[2].split("+")[0].rstrip("Z")
    lo = seconds * 1_000_000_000 + nanos
    return lo, lo + 10 ** (9 - len(fraction)) - 1


def _relative(at, stamp):
    """Compare a millisecond with a native interval at their shared precision."""
    lo, hi = _native_span(stamp)
    return (at > hi // 1_000_000) - (at < lo // 1_000_000)


def _items(job, raw):
    items, times, terminal = {}, {}, None
    for event in job["events"]:
        data = event["data"]["value"]
        if event["action"] == "retained":
            name = data["name"]
            require(name not in items, CHANGED)
            items[name] = digest(data["anchor"])
            times[name] = event["at"]
            if name in PROOFS:
                require(name in raw and sha256(raw[name]) == items[name], CHANGED)
        if event["action"] == "terminal":
            terminal = data
    return items, times, terminal


def _spec(job, body):
    """Compare only the public references in a site specification. Never use its command."""
    args = job["arguments"]
    _, separator, metadata = body.rpartition(b"\n")
    if not separator and "acceptance" not in args:
        # An opaque projection has only a digest to compare against the task.
        return
    require(separator and metadata, CHANGED)
    try:
        info = decode(metadata)
    except ValueError:
        raise Blocked(CHANGED) from None
    require(type(info) is dict and canonical(info) == metadata
            and info.get("order") == job["scope"]["anchor"] and info.get("request") == job["request"]
            and info.get("operation") == job["ack"]["operation"] and info.get("approval") == job["ack"]["approval"]
            and info.get("measurements") == args["measurements"]
            and ("acceptance" not in args or info.get("acceptance") == fingerprint(args["acceptance"])), CHANGED)


def _dispatch(job, body, recorded):
    """Identify the original dispatch before any completion is visible."""
    assignment = fields(frame(body), "task dispatch sender session created_at dispatched_at",
                        "opened previous_seal runtime instance worktree")
    check_dispatch(dict(taskId=assignment["task"], dispatchId=assignment["dispatch"]))
    session(assignment["session"])
    identifier(assignment["sender"])
    starts = assignment["created_at"], assignment["dispatched_at"]
    created = _native_span(starts[0])
    start = _native_span(starts[1], completion=False)
    opened = start[0] // 1_000_000_000
    require(job["issued"] <= created[0] // 1_000_000_000 and created[0] <= start[1]
            and opened < job["permit_until"] and opened <= recorded
            and ("opened" not in assignment or natural(assignment["opened"]) == opened)
            and ("previous_seal" not in assignment or natural(assignment["previous_seal"]) == job["floor"]), CHANGED)
    _shared(("instance", "worktree"), assignment, job["worker"])
    _shared(("model", "effort"), assignment.get("runtime", {}), job["worker"])
    return assignment, starts, opened, max(created[0], start[0])


def _completion(stamp, earliest, recorded, *, dispatch=False):
    """Each event follows creation and dispatch and precedes its own retention."""
    lo, hi = _native_span(stamp, completion=True if dispatch else None)
    require(earliest <= hi and lo // 1_000_000_000 <= recorded, CHANGED)
    return lo


def _first(items, raw, times, earliest):
    if "completion.json" not in items:
        return {}
    record = fields(frame(raw["completion.json"]), "source clock")
    source, clock = record["source"], record["clock"]
    require(source in ("task", "dispatch"), CHANGED)
    _completion(clock, earliest, times["completion.json"])
    # Only a later copy of this exact source must repeat its original field.
    return {source: clock}


def _shared(names, *records):
    """Compare repeated fields in the archived projections. Never fill a missing value."""
    require(all(type(record) is dict for record in records), CHANGED)
    for name in names:
        values = {canonical(record[name]) for record in records if name in record}
        require(len(values) <= 1, CHANGED)


def _mapping(job, assignment, mapping):
    fields(mapping, "dispatch", "worker terminalResource")
    dispatch = fields(mapping["dispatch"], "taskId id assigneeHandle status dispatchedAt completedAt",
                      "processIncarnation")
    require(dispatch["taskId"] == assignment["task"] and dispatch["id"] == assignment["dispatch"]
            and dispatch["status"] == "completed" and dispatch["dispatchedAt"] == assignment["dispatched_at"]
            and dispatch["assigneeHandle"] == assignment["sender"], CHANGED)
    incarnation = "structured:" + session(assignment["session"])
    if "processIncarnation" in dispatch:
        require(dispatch["processIncarnation"] == incarnation, CHANGED)
    if "terminalResource" in mapping:
        resource = mapping["terminalResource"]
        require(resource["terminalHandle"] == assignment["sender"]
                and resource["endpointIncarnation"] == incarnation, CHANGED)
    runtime = {}
    if "worker" in mapping:
        worker = mapping["worker"]
        require(worker["agentTerminalHandle"] == assignment["sender"]
                and worker["dispatchId"] == assignment["dispatch"], CHANGED)
        runtime = worker["startOptions"]["runtime"]
        _shared(("source", "model", "effort"), assignment.get("runtime", {}), runtime)
        _shared(("model", "effort"), job["worker"], runtime)
    return dispatch["completedAt"], runtime


def _message(job, assignment, mapped, message, items, terminal):
    sender, payload = worker_message(message)
    check_dispatch(payload)
    require(payload["taskId"] == assignment["task"] and payload["dispatchId"] == assignment["dispatch"]
            and message["type"] == "worker_done" and sender == assignment["sender"]
            and message["run_id"] == job["run"] and message["to_handle"] == "run:" + job["run"], CHANGED)
    settings = payload.get("workerSettings", {})
    require(type(settings) is dict or "source.json" not in items, CHANGED)
    reported = settings.get("runtime", {}) if type(settings) is dict else {}
    if reported is None and "source.json" not in items:
        # A failed worker may leave a message without an admitted runtime.
        reported = {}
    runtimes = (assignment.get("runtime", {}), mapped, reported)
    _shared(("source", "model", "effort"), *runtimes)
    _shared(("model", "effort"), job["worker"], reported)
    if terminal is not None:
        _shared(("model",), job["worker"], *runtimes, terminal["data"])
    # The optional native hint is written only after the source is retained.
    for event in job["events"]:
        if event["action"] == "event":
            hint = event["data"]["value"]
            if hint["source"] == "orca":
                require(hint["id"] == message.get("id") and hint["observed"] == fingerprint(
                    dict(dispatch=assignment["dispatch"], receipt=items[DONE])), CHANGED)
    return payload


def _evidence(items, report, result, terminal):
    """Reconcile the two public projections, without evaluating any check."""
    saved = {name: anchor for name, anchor in items.items() if name.startswith("ac-")}
    if "checks" not in report and "checks" not in result:
        require(not saved, CHANGED)
        return
    rows, checks = report.get("checks"), result.get("checks")
    require(type(rows) is type(checks) is dict and rows.keys() == checks.keys(), CHANGED)
    expected = {}
    for key, row in rows.items():
        fields(row, "positive negative check observed side_effects")
        evidence = sha256(wire(dict(ac=key, **row)))
        projection = dict(positive=row["positive"], negative=row["negative"], evidence=evidence)
        require(canonical(checks[key]) == canonical(projection), CHANGED)
        expected["ac-" + fingerprint(key)[7:] + ".json"] = evidence
    # Projection can be interrupted after any subset. A terminal uses every row.
    require(saved.items() <= expected.items() and (terminal is None or saved == expected), CHANGED)


def _report(job, items, result, terminal):
    """Compare existing copies only. Decision, measurements and seal remain with their owners."""
    report = result["report"]
    require(report["at"] < job["grant_until"], CHANGED)
    _shared(("round",), report, job["scope"])
    _shared(("acceptance",), report, job["arguments"])
    if "measurements" in report:
        require(report["measurements"] == fingerprint(job["arguments"]["measurements"]), CHANGED)
    if "subject" in report:
        from delivery.orca import subject
        require(canonical(report["subject"]) == canonical(subject(job["scope"], job["scope"]["suite"])), CHANGED)
    # The original rejection is retained, then the controller stops before
    # writing the standalone report, source or terminal.
    if "reasons" in result or "verdict" in report:
        reasons = result.get("reasons")
        require(reasons in ([], ["business-failure"], ["unproven"], ["business-failure", "unproven"])
                and report.get("verdict") == ("reject" if reasons else "accept"), CHANGED)
        if reasons:
            require(result.get("checks") == report.get("checks") == {}, CHANGED)
    _evidence(items, report, result, terminal)
    if "validator.report.json" in items:
        require(("verdict" not in report or report["verdict"] == "accept")
                and items["validator.report.json"] == sha256(wire(report)), CHANGED)
    if terminal is not None:
        # Report and terminal use the same references. The terminal copies
        # the receipt's checks, not the differently shaped report checks.
        for name, origin in (("acceptance", report), ("measurements", report), ("checks", result)):
            data = terminal["data"]
            require((name in origin) == (name in data)
                    and (name not in data or canonical(data[name]) == canonical(origin[name])), CHANGED)


def originals(job, raw):
    """Only journaled evidence is visible. Check every join before the next optional stop."""
    items, times, terminal = _items(job, raw)
    if "spec" in items:
        _spec(job, raw["spec"])
    if "dispatch.json" not in items:
        return
    assignment, starts, opened, earliest = _dispatch(job, raw["dispatch.json"], times["dispatch.json"])
    first = _first(items, raw, times, earliest)
    if "task.json" not in items:
        return
    task = fields(frame(raw["task.json"]), "id dispatch run spec created_at completed_at status")
    require(task["id"] == assignment["task"] and task["dispatch"] == assignment["dispatch"]
            and task["run"] == job["run"] and task["status"] == "completed"
            and task["spec"] == items["spec"] and task["created_at"] == assignment["created_at"]
            and ("task" not in first or first["task"] == task["completed_at"]), CHANGED)
    finished = _completion(task["completed_at"], earliest, times["task.json"])
    if "validator.mapping.json" not in items:
        return
    dispatch, mapped = _mapping(job, assignment, frame(raw["validator.mapping.json"]))
    require("dispatch" not in first or first["dispatch"] == dispatch, CHANGED)
    completed = _completion(dispatch, earliest, times["validator.mapping.json"], dispatch=True)
    if DONE not in items:
        return
    message = decode(raw[DONE])
    payload = _message(job, assignment, mapped, message, items, terminal)
    sent = _completion(message["created_at"], earliest, times[DONE])
    # No order between the three native events. The first arrival bounds all of them.
    require(max(finished, completed, sent) // 1_000_000 <= job["seen"]
            and times["validator.mapping.json"] <= job["seen"] // 1000, CHANGED)
    end = completed // 1_000_000_000
    if terminal is not None:
        recorded = job["events"][-1]["at"]
        require(job["at"] <= min(finished, completed, sent) // 1_000_000_000 + MAX_AGE
                and recorded <= end + MAX_AGE and recorded < job["grant_until"], CHANGED)
    clocks = (task["completed_at"], dispatch, message["created_at"])

    # The message is retained before the worker outcome and the independent
    # receipt are known. A failure or interruption still has a first arrival.
    witness = None
    if "site-consumption.json" in items:
        witness = fields(frame(raw["site-consumption.json"]),
                         "order grant request assignment result report task mapping message original")
        require(payload["outcome"] == "succeeded" and digest(witness["result"]) and digest(witness["report"]), CHANGED)
        require(witness["order"] == job["scope"]["anchor"] and witness["grant"] == job["scope"]["grant"]
                and witness["request"] == job["request"] and witness["assignment"] == fingerprint(assignment)
                and witness["task"] == items["task.json"] and witness["mapping"] == items["validator.mapping.json"]
                and witness["message"] == items[DONE] and digest(witness["original"]), CHANGED)
    if "site-receipt.json" not in items:
        return
    result = frame(raw["site-receipt.json"])
    report, at = result["report"], natural(result["at"])
    require(digest(result["receipt"]) and result["measurement"] == job["measurement"]["request"]
            and result["terminal"] == job["measurement"]["anchor"]
            and result["order"] == job["scope"]["anchor"] and result["grant"] == job["scope"]["grant"]
            and result["admission"] == job["admission"] and result["assignment"] == fingerprint(assignment)
            and result["request"] == report["request"] == job["request"]
            and result["operation"] == job["ack"]["operation"] and payload["outcome"] == "succeeded"
            and result["reportPath"] == payload["reportPath"] and report["session"] == assignment["session"]
            and all(report[k] == payload[k] for k in ("taskId", "dispatchId"))
            and natural(report["at"]) == at // 1000 and at <= job["seen"]
            and all(_relative(at, t) >= 0 for t in starts) and all(_relative(at, t) <= 0 for t in clocks), CHANGED)
    if witness is not None or any(_relative(at, t) == 0 for t in clocks):
        require(witness and witness["result"] == fingerprint(result) and witness["report"] == sha256(wire(report)),
                CHANGED)
    _report(job, items, result, terminal)
    if "source.json" in items:
        src = check_source_record(frame(raw["source.json"]), intake=True)
        require("validator.report.json" in items and src["session"] == assignment["session"]
                and natural(src["opened_at"]) == opened and natural(src["received_at"]) == job["at"]
                and all(src[k] == payload[k] for k in ("taskId", "dispatchId", "reportPath"))
                and src["mapping"] == items["validator.mapping.json"] and src["receipt"] == items[DONE]
                and src["report"] == items["validator.report.json"], CHANGED)
    if terminal is not None:
        ack = job["ack"]
        check_receipt(terminal, job["request"], ack["approval"], ack["actor"], worker=True)
        # Neither native clock depends on whether the last seal has arrived.
        require(terminal["outcome"] == "done" and natural(terminal["started_at"]) == opened
                and natural(terminal["at"]) == end
                and terminal["evidence"] == items["task.json"] and terminal["worker"] == assignment["session"]
                and wire(terminal["data"]["source"]) == raw.get("source.json"), CHANGED)
