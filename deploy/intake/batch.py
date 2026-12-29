"""Read-only intake of the existing holder's first goal evidence. No notification or journal creation."""
import fcntl
import os
from dataclasses import dataclass, field

from delivery import goal, goal_access, goal_facts as facts, goal_handover, goal_native, orca
from delivery.common import MAX_AGE, Blocked, canonical, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import frame, raw_file, wire
from delivery.journal import locked
from delivery.native_process import invoke
from delivery.peers import check_dispatch, session
from . import batch_clock, goal_link, handoff, origin, seed, sources

MISSING = "incomplete-goal-batch"
DRIFT = batch_clock.DRIFT
UNKNOWN = "unresolved-goal-write"
INVALID = "unverified-goal-work"
HOLDER = "wrong-goal-holder"


@dataclass(frozen=True)
class Batch:
    goal: str
    anchor: str
    head: str | None
    holder: str
    received: str
    through: int
    deliveries: tuple
    originals: tuple
    observations: tuple
    attempts: tuple
    missed: tuple
    checked_at: int = 0
    manifest: bytes | None = None
    # Original coordinator only. The monitor receives exactly its own projection format.
    terminal_sources: tuple = ()
    boundary: bytes | None = None

    def commitments(self):
        """Only the common fields for the original coordinator. This is not a handover manifest."""
        return dict(goal=self.goal, anchor=self.anchor, head=self.head, holder=self.holder, received=self.received,
                    **goal_handover.inventory(self.originals, self.observations, self.attempts))


def series(ctx, source, entries, reading):
    require(type(entries) is list and entries, MISSING)
    request = source["request"]
    for row in entries:
        fields(row, "id envelope")
        digest(row["envelope"])
    require(entries[0] == dict(id=request["handoff"], envelope=source["envelope"]), DRIFT)
    selected = dict(request, updates=[row["id"] for row in entries[1:]])
    timeline = []
    handoff.inbox(ctx, invoke, selected, timeline=timeline, reading=reading)
    require([row["envelope"] for row in timeline] == [row["envelope"] for row in entries], DRIFT)
    return timeline


def authority(watch, source, batch):
    """Re-read the actual delegation, including its tail if the owner has already answered."""
    c = watch.watch.config
    request = source["request"]
    require(c["owner"] == c["coordinator"] != c["origin"] == request["sender"], HOLDER)
    if "directive" in source:
        from . import directive
        from .issuer import mandate
        decision = fields(batch["decision"], "route expected")
        require(type(decision["route"]) is dict and "segment" not in batch and batch["pending"] == []
                and batch["series"] == [dict(id=request["handoff"], envelope=source["envelope"])], DRIFT)
        observed = directive.read(watch, decision["route"])
        previous = watch.instruction
        require(observed.proof == previous.proof and observed.instance == previous.instance
                and observed.receipt == previous.receipt and mandate(observed.proof) == digest(decision["expected"])
                and observed.proof["last"] <= batch["at"], DRIFT)
        return observed, [observed.receipt]
    here = dict(request=request, session=c["coordinator"])
    with goal_link.commands(watch.read_until):
        run = handoff.bound(watch.watch, invoke, here)
        with handoff.Reading(watch.trust, here["session"], run) as reading:
            timeline = series(watch.watch, source, batch["series"], reading)
            require(handoff.timestamp(timeline[-1]["delivered"]) <= batch["at"] * 1_000_000, DRIFT)
            if batch["decision"] is not None:
                from .issuer import mandate
                decision = fields(batch["decision"], "route expected")
                route = decision["route"]
                require(route["session"] == c["coordinator"] and route["orca"] == c["binaries"]["orca"]
                        and all(route["request"].get(k) == v for k, v in request.items())
                        and route["request"].get("updates", []) == [r["id"] for r in batch["series"][1:]], DRIFT)
                proof = origin.resolve(route, seed.CONTROL, trust=watch.trust)
                require(proof["key"] == watch.key and mandate(proof) == digest(decision["expected"])
                        and proof["last"] <= batch["at"], DRIFT)
            require(handoff.bound(watch.watch, invoke, here) == run, DRIFT)
            # A series without a decision never visits origin.resolve.
            # Keep an expanded read in the same chat as the first receipt.
            if reading.expanded:
                require((run, origin.identify(watch.watch, here["session"], chat=True)) == watch.origin_binding,
                        DRIFT)
            handoff.checkpoint()
    return run, timeline


def originals(watch, batch):
    ctx, references = watch.watch, batch["originals"]
    require(type(references) is list and references and len(set(references)) == len(references), MISSING)
    records = {}
    for ref in references:
        raw = sources.original(watch.trust, "goal-fact-" + digest(ref)[7:], MISSING)
        require(sha256(raw) == ref, DRIFT)
        row = frame(raw)
        facts.validate(ctx.config, row, batch["at"])
        if row["kind"] == "admitted":
            require(batch["decision"] is not None and watch.receipt(row["order"]) == (ref, raw), DRIFT)
        if "handover" in ctx.config:
            require(row["kind"] not in ("observed", "execution-bound", "notice-result", "dispatch-reviewed")
                    and "authority" not in row, "wrong-goal-authority")
            if row["kind"] == "holder-wait":
                require(row["holder"] == ctx.config["handover"]["holder"], HOLDER)
        goal.verify_proof(ctx, row)
        records[ref] = row
    facts.cross_check(ctx.config, records)
    for row in records.values():
        if row["kind"] in ("wait", "decision", "released"):
            require(row.get("ref", row.get("blocker")) in records, MISSING)
        require(row["kind"] not in facts.CLOSED, "goal-already-closed")
    return records


def readings(row, observed):
    """Use the monitor's individual witnesses without rewriting the native snapshot."""
    if type(row.get("started")) is str:
        row = dict(row, started=goal_native.milliseconds(row["started"]))
    if "task_observed" in row:
        require(type(row.get("also")) is dict and "task-ended" in row["also"]
                and type(row["task_observed"]) is int and row["task_observed"] <= observed, DRIFT)
    results = goal_native.readings(row, observed)
    for witness in results:
        if witness["state"] == "task-ended" and "task_observed" in row:
            # A reader unaware of the index bound must never widen it to the journal clock.
            require(witness["at"] == goal_native.observed_end(witness["clock"], row["task_observed"]), DRIFT)
    return results


def check_observation(records, row, observed):
    """Only a pinned primary Task end carries its own effective index bound."""
    for witness in readings(row, observed):
        ref, state, at = witness["ref"], witness["state"], witness["at"]
        require(ref in records and state in facts.ENDED | {"active", "lost", "unknown"}
                and type(at) is int and records[ref]["at"] <= at <= observed, DRIFT)
        if "started" in witness:
            require(type(witness["started"]) is int and witness["started"] <= records[ref]["at"], DRIFT)
        if (state in facts.ENDED or facts.lost(witness)) and "clock" in witness:
            clock = witness["clock"]
            first = goal_native.milliseconds(clock)
            limit = row.get("task_observed", observed) if state == "task-ended" else observed
            last = goal_native.observed_end(clock, limit)
            if at not in (first, last):  # Legacy whole seconds used the lower bound.
                require(state == row["state"] == "task-ended" and records[ref]["kind"] in facts.WORK
                        and first < at < last
                        and callable(getattr(goal_native, "task_source", None))
                        and goal_native.task_terminal(row) and digest(row.get("source")), DRIFT)
                # The independently fixed event supplies at. compare_terminal
                # must still reproduce its exact Task source before replay.
        if "task_clock" in witness:
            require(state == "unknown" and goal_native.task_terminal(witness), DRIFT)
            goal_native.observed_end(witness["task_clock"], at)


def notice_facts(ctx, row):
    """Compare the legacy sender's retained fields, without granting a lookup from an echo."""
    echoes = fields(row.get("echoes", {}), "", "from_handle created_at delivered_at delivery_contract request")
    members = [("requestId" if k == "request" else k, v) for k, v in echoes.items()]
    if row.get("request") is not None:
        members.append(("requestId", row["request"]))
    if "message" in row:
        members.append(("id", identifier(row["message"])))
    facts, conflicts = goal_native.mail_facts((members,))
    require(not conflicts and facts.get("from_handle", ctx.config["coordinator"]) == ctx.config["coordinator"],
            UNKNOWN)
    # A send may leave comparable signals even when status was unproven.
    # A later inbox row is a separate observation, not another copy of the send.
    delivery = fields(row.get("delivery", {}), "", "accepted queued delivered status")
    signals, invalid, mixed = goal_native.delivery_signals((delivery, row), facts)
    require(not invalid and not mixed, UNKNOWN)
    if "delivery" in row:
        require(delivery and signals == delivery, UNKNOWN)
    return facts, signals


def notice_history(ctx, events):
    """Project occupied keys and their outstanding inbox checks. Neither alone confirms a batch."""
    attempts, issues, unknown, messages, inbox = {}, {}, {}, {}, []
    for event in events:
        name, row, at = event["action"], event["data"], event["at"]
        if name == "issue":
            key = digest(row["key"])
            level, issued = row["level"], row["issued_at"]
            require(row["goal"] == ctx.config["goal"] and key not in attempts
                    and level in ("owner", "origin", "blocked")
                    and row["to"] == ctx.config["origin" if level == "origin" else "owner"]
                    and type(issued) is int and ctx.config["received_at"] <= issued <= at, DRIFT)
            if level != "blocked":
                gap = row.get("gap_since")
                require(type(gap) is int and ctx.config["received_at"] <= gap
                        and key == fingerprint([row["goal"], level, gap])
                        and gap + dict(goal_native.LEVELS)[level] <= issued, DRIFT)
            issues[key] = row
            attempts[key] = dict(key=key, level=level, at=issued, issue=fingerprint(row))
            continue
        if name not in ("request-status", "receipt", "foreground", "unknown"):
            continue
        key = row["key"]
        require(key in attempts and at >= attempts[key]["at"], DRIFT)
        attempt = attempts[key]
        prior = unknown.get(key)
        if name == "request-status":
            fields(row, "key request status source")
            require(attempt.get("status") == "unknown" and identifier(row["request"])
                    and prior["request"] == row["request"] and digest(row["source"])
                    and row["status"] in ("completed", "pending", "absent"), DRIFT)
            continue  # Advisory only, including completed.
        require("status" not in attempt or (attempt["status"] == "unknown" and name == "receipt"), DRIFT)
        if "message" in row:
            require(messages.setdefault(identifier(row["message"]), key) == key, UNKNOWN)
        if name == "unknown":
            fields(row, "key request", "source reason message echoes delivery")
            if "message" in row or "echoes" in row or "delivery" in row:
                digest(row.get("source"))
            notice_facts(ctx, row)
            unknown[key] = dict(row, observed_at=at)
        elif name == "foreground":
            require(attempt["level"] != "origin" and ctx.config["coordinator"] == ctx.config["owner"], DRIFT)
        else:
            known = (prior,) if prior is not None else ()
            if "clock" in row:
                fields(row, "key message source via clock")
                require(row["via"] == "inbox", UNKNOWN)
                goal_native.raw_time(row["clock"])
            else:
                fields(row, "key message source via", "request queued echoes")
            retained, signals = notice_facts(ctx, row)
            require(row["via"] in ("inbox", "send") and digest(row["source"])
                    and type(row.get("queued", False)) is bool, UNKNOWN)
            if prior is not None:
                require(row["via"] == "inbox" and row.get("request", prior["request"]) == prior["request"]
                        and goal_native.agrees_with(retained, known, later=signals), UNKNOWN)
                if "clock" in row:
                    require(prior.get("echoes", {}).get("created_at", row["clock"]) == row["clock"], UNKNOWN)
            if row["via"] == "inbox":
                # Sender-only fields never substitute for an original inbox row.
                require("supervision" not in ctx.config and not ({"request", "queued", "echoes"} & row.keys()),
                        UNKNOWN)
                inbox.append((row, at, issues[key], known))
        attempt.update(status=name, evidence=fingerprint(row))
    return attempts, tuple(inbox)


def ordinary_attempts(ctx, events):
    attempts, inbox = notice_history(ctx, events)
    require(all(a.get("status") not in (None, "unknown") for a in attempts.values()), UNKNOWN)
    return tuple(wire(a) for a in attempts.values()), inbox


def checked_attempts(ctx, events):
    attempts, inbox = ordinary_attempts(ctx, events)
    return attempts, missing_receipts(inbox)


def missing_receipts(inbox):
    """Replay literal clocks locally. Only the original monitor can resolve digest-only receipts."""
    if inbox:
        require(callable(getattr(goal.Goal, "check_local_mail", None))
                and callable(getattr(goal_native, "check_mail_time", None)), UNKNOWN)
    for row, at, issue, known in inbox:
        if "clock" in row:
            goal_native.check_mail_time(row["clock"], issue["issued_at"], at, known=known)
    return tuple(entry for entry in inbox if "clock" not in entry[0])


def history(ctx, head, records):
    """Compare the independently pinned head. Return any required legacy reads separately."""
    path, enrolled = ctx.root / "continuity", ctx.root / "enrolled"
    require(not os.path.lexists(ctx.root / "cancelled.original"), "goal-already-closed")
    if head is None:
        require(not os.path.lexists(path) and not os.path.lexists(enrolled), DRIFT)
        return (), (), ()
    with locked(path) as log:
        first = log.events[0]
        require(log.head == digest(head) and first["action"] == "entrusted" and first["data"] == ctx.anchor
                and raw_file(enrolled) == fingerprint(first).encode(), DRIFT)
        require(log.events[-1]["at"] <= batch_clock.sample(goal.now_ms()), DRIFT)
        observations, admitted = [], set()
        for event in log.events:
            name, row = event["action"], event["data"]
            if name == "facts":
                require(all(k in records and canonical(records[k]) == canonical(v) for k, v in row.items()), DRIFT)
                admitted.update(k for k, v in row.items() if v["kind"] == "admitted")
            elif name == "observation":
                check_observation(records, row, event["at"])
                observations.append((event["at"], row))
            else:
                require(name in ("issue", "unknown", "request-status", "receipt", "foreground", "check")
                        or (name == "entrusted" and event is first), DRIFT)
        require(admitted == {k for k, v in records.items() if v["kind"] == "admitted"}, UNKNOWN)
        attempts, missing = checked_attempts(ctx, log.events)
        return attempts, tuple(observations), missing


def missed(ctx, head, received, records, observations, attempts, state):
    """Closed gaps only. Preserve a coarse first clock as bounds, never as an exact delivery time."""
    spent = []
    if attempts:
        # Use the journal boundary before each local issue, not the order in
        # which the current projection happens to list terminal observations.
        with locked(ctx.root / "continuity") as log:
            require(log.head == head, DRIFT)
            spent = goal.attributed_attempts(log, ctx.config, records, observations, state)
    precision = len(received.removesuffix("Z").partition(".")[2])
    uncertainty = 10 ** max(0, 3 - precision) - 1
    result = []
    for gap, end in state["gaps"]:
        for level, due in goal.pending(dict(gap_since=gap), spent):
            if due < end:
                latest = due + (uncertainty if gap == ctx.config["received_at"] else 0)
                require(latest < end, "ambiguous-goal-clock")
                result.append(wire(dict(level=level, earliest=due, latest=latest, restored=end)))
    return tuple(result)


def clock_bounds(value):
    """Native UTC nanoseconds. A whole-second reading describes an interval."""
    require(type(value) is str, INVALID)
    seconds, nanos = goal_native.raw_time(value)
    first = seconds * 1_000_000_000 + nanos
    return first, first if "." in value else first + 999_999_999


def check_window(clock, assigned, observed, *, allow_equal=False):
    first, last = clock_bounds(clock)
    seen = observed * 1_000_000
    start, end = assigned * 1_000_000, min(last, seen)
    require(first <= seen and (start <= end if allow_equal else start < end), INVALID)


def index_digest(claim, handle, row):
    return fingerprint([claim["spec"], claim["taskId"], claim["dispatchId"], handle,
                        row["status"], row["completed_at"]])


def terminal_digests(claim, row, show, revoked):
    """Compare an independently pinned terminal index across a Dispatch transition.

    The earlier Task-only format bound just the index. The joint format
    includes the still-dispatched mapping. These are comparison digests only.
    The loss clock can come from an earlier sealed observation. Never
    insert that field into a later partial projection or move its witness.
    """
    spec = claim["spec"]
    status, clock = row["status"], row["completed_at"]
    legacy = index_digest(claim, show["dispatch"]["assigneeHandle"], row)
    mapping = orca.mapping(show)
    # Two old wire forms only named a Dispatch end. The Task could
    # still be dispatched or the old projector could omit an equal
    # companion. Neither digest supplies an independent Task clock.
    def single(projection):
        end = projection["dispatch"]["completedAt"]
        return (fingerprint([spec, projection, "dispatched", None]),
                fingerprint([spec, projection, status, None]),
                fingerprint([spec, projection, status, end]))

    checks = dict(full=fingerprint([spec, mapping, status, clock]), dispatch=single(mapping))
    if revoked:
        with_loss = dict(mapping, dispatch=dict(mapping["dispatch"], capabilityRevokedAt=revoked))
        checks["revoked"] = revoked
        checks["revoked_full"] = fingerprint([spec, with_loss, status, clock])
        checks["revoked_dispatch"] = single(with_loss)
    mapping["dispatch"].update(status="dispatched", completedAt=None)
    checks["index"] = (legacy, fingerprint([spec, mapping, status, clock]))
    if revoked:
        mapping["dispatch"]["capabilityRevokedAt"] = revoked
        checks["loss"] = (fingerprint([spec, mapping, "dispatched", None]),
                          fingerprint([spec, mapping, status, None]))
        checks["revoked_index"] = (fingerprint([spec, mapping, status, clock]),)
    return checks


def local_indexes(c, claim, task, show):
    """Comparison only. The original coordinator can see the index before worker-show."""
    status, clock = task["status"], task["completed_at"]
    d = show["dispatch"]
    handle = d["assigneeHandle"]
    checks = dict(handle=fingerprint(handle))
    if status not in ("completed", "failed"):
        return checks
    if task["dispatch_id"] is task["assignee_handle"] is None:
        checks["cleared"] = {phase: goal_native.index_source(c, claim, phase, None)
                             for phase in ("dispatched", status)}
    source = getattr(goal_native, "task_source", None)
    if source is not None:
        checks["linked"] = {value: source(c, claim, status, value, dispatch=d["id"], handle=handle)
                            for value in (None, clock)}
    # A first verified worker may have supplied neither terminal clock.
    # A later completion must not change the mapping at that earlier read.
    mapping = orca.mapping(show)
    checks["no_end"] = tuple(fingerprint([claim["spec"], dict(mapping, dispatch=dict(
        mapping["dispatch"], status=phase, completedAt=None)), status, None])
        for phase in ("dispatched", d["status"]))
    return checks


def task_identity(c, row, claim):
    return (row.get("run_id") == c["run"] and row.get("id") == claim["taskId"] and not row.get("truncated")
            and type(row.get("spec")) is str and row["spec"].strip()
            and type(row.get("created_by_run_generation")) is int
            and row["created_by_run_generation"] == c["generation"]
            and sha256(row["spec"].encode()) == claim["spec"])


def verify_task(c, row, claim):
    require(task_identity(c, row, claim) and "completed_at" in row
            and not (row.get("status") == "dispatched" and row["completed_at"] is not None), INVALID)
    cleared = goal_native.task_binding(c, claim, row)
    require(cleared or row["dispatch_id"] == claim["dispatchId"], INVALID)
    return cleared


def worker_sources(ctx, claim, cleared):
    """Only the original Run can corroborate a released Task. Never repair its row."""
    if cleared:
        result, _ = goal_native.local_read(ctx, "dispatch-show", "--task", claim["taskId"])
        batch_clock.checkpoint()
        show, _ = goal_native.local_read(ctx, "worker-show", "--dispatch", claim["dispatchId"])
        return show, result["dispatch"]
    return orca.call(ctx, "worker-show", "--dispatch", claim["dispatchId"], strict=True), None


def matches(source, candidates, linkage=None):
    # A cleared-index observation binds the entire original mapping and
    # the separately verified linkage. An older linked observation did not.
    return any(source == (fingerprint([value, linkage]) if linkage else value) for value in candidates)


@dataclass
class TerminalTask:
    """Evidence for one checkpoint only. No projection or link is written back."""
    claim: dict
    handle: str
    identity: str
    clock: str | None
    sources: dict
    clocks: dict
    verified_status: str | None = None
    verified_clock: str | None = None
    links: dict = field(default_factory=dict)
    status: str | None = None


def check_terminal_source(ctx, row, task):
    # A legacy Task-only digest can be compared directly while the linked
    # handle is still listed. Joint sources commit to the Dispatch mapping.
    claim = task.claim
    if task.clocks.keys() == {"task-ended"} and row["assignee_handle"] is not None and task.sources == {
            index_digest(claim, row["assignee_handle"], row): {"task-ended": task.clock}}:
        return
    cleared = row["dispatch_id"] is None
    show, dispatch = worker_sources(ctx, claim, cleared)
    if cleared:
        goal_native.corroborate(ctx.config, claim, row, show, dispatch)
    d = show["dispatch"]
    handle = d["assigneeHandle"]
    require(fingerprint(handle) == task.handle
            and goal_native.worker_identity(ctx.config, claim, handle, show) == task.identity, DRIFT)
    end, lost = d["completedAt"], d.get("capabilityRevokedAt")
    goal_native.check_end(d["dispatchedAt"], end, lost, row["completed_at"])
    require((end is None and d["status"] == "dispatched"
             or end is not None and d["status"] in ("completed", "failed"))
            and task.clocks.get("exited", end) == end
            and (lost is None or task.clocks.get("lost", lost) == lost), DRIFT)
    # Check every original that actually named a Task end. A later Dispatch
    # completion or revocation must not change an earlier Task-only digest.
    # Worker stage, current liveness and terminal release are not part of it.
    checks = terminal_digests(claim, row, show, task.clocks.get("lost"))
    for source, clocks in task.sources.items():
        if "exited" in clocks:
            allowed = (checks["revoked_full" if "lost" in clocks else "full"],)
        else:
            allowed = checks["revoked_index" if "lost" in clocks else "index"]
        require(matches(source, allowed, task.links.get(source)), DRIFT)


def check_terminal_index(ctx, rows, tasks):
    """Compare a listed Task with its own sealed clock. Never derive a new exit here."""
    by_task = {}
    for dispatch, original in tasks.items():
        require("authority" not in original.claim and "coverage" not in original.claim, "wrong-goal-authority")
        by_task.setdefault(original.claim["taskId"], []).append(dispatch)
    seen = {}
    for row in rows:
        task, linked = row.get("id"), row.get("dispatch_id")
        require(type(task) is str and task, MISSING)
        matches = by_task.get(task, ())
        if not matches and not (type(linked) is str and linked in tasks):
            continue  # A fully archived Task need not be listed.
        require(len(matches) == 1 and matches[0] not in seen, DRIFT)
        dispatch, = matches
        original = tasks[dispatch]
        ended = row.get("status") in ("completed", "failed")
        require(task_identity(ctx.config, row, original.claim) and row.get("error") is None
                and (ended or (row.get("status") == "dispatched" and row.get("completed_at") is None
                               and original.clock is None)) and original.status in (None, row["status"])
                and "completed_at" in row and (original.clock is None or row["completed_at"] == original.clock)
                and "dispatch_id" in row and "assignee_handle" in row,
                DRIFT)
        # Compare the Task first. A fresh assignment needs its own corroboration
        # even if the previous task-list still had both links.
        assignee = row["assignee_handle"]
        require((linked is None and assignee is None)
                or (linked == dispatch and type(assignee) is str and fingerprint(assignee) == original.handle), DRIFT)
        seen[dispatch] = row
    # Reject an ambiguous list before issuing any Task-specific lookup.
    for dispatch, row in seen.items():
        original = tasks[dispatch]
        check_terminal_source(ctx, row, original)
        require(original.verified_status in (None, row["status"])
                and original.verified_clock in (None, row["completed_at"]), DRIFT)
        if row["status"] in ("completed", "failed"):
            original.verified_status = row["status"]
            original.verified_clock = row["completed_at"]


class IncompleteHistory(Blocked):
    """An unavailable historical index cannot be masked by another active worker."""


def _index_snapshot(run, listing, *, direct):
    """Bind a direct Task clock to the return of this list, before validating its rows."""
    if direct:
        indexed_at = batch_clock.sample(goal.now_ms())
    else:
        batch_clock.checkpoint()
        indexed_at = None  # The delegated projection has its own witness.
    rows = listing["tasks"]
    require(listing["runId"] == run and type(rows) is list and all(type(row) is dict for row in rows)
            and not any(listing.get(k) for k in ("truncated", "nextCursor", "next_cursor", "hasMore", "has_more"))
            and all(type(listing.get(k, 0)) is int and listing.get(k, len(rows)) == len(rows)
                    for k in ("count", "total")), MISSING)
    if indexed_at is not None:
        batch_clock.checkpoint()  # Validation can expire, but cannot move the first sighting.
    return rows, indexed_at


def _read_index(ctx, terminal_tasks):
    run = ctx.config["run"]
    try:
        listing = orca.call(ctx, "task-list", "--run", run, strict=True)
        rows, indexed_at = _index_snapshot(run, listing, direct="supervision" not in ctx.config)
        if terminal_tasks:
            check_terminal_index(ctx, rows, terminal_tasks)
        return rows, indexed_at
    except goal.READ_ERRORS as error:
        if not terminal_tasks or (isinstance(error, Blocked) and error.reason == DRIFT):
            raise
        raise IncompleteHistory(MISSING) from None


def task_index(ctx, terminal_tasks):
    """Keep the rows-only interface for the separate projection reader."""
    return _read_index(ctx, terminal_tasks)[0]


def work(ctx, records, holder, *, projections=None, until=None, terminal_tasks=None, prior_losses=None):
    """Read only the caller's own Run and the exact dispatches independently assigned to it."""
    selected = [(ref, row) for ref, row in records.items() if row["kind"] in facts.WORK and "coverage" not in row]
    require(not any("authority" in row for _, row in selected), "wrong-goal-authority")
    if "dispatchId" in holder:
        selected.append((None, holder))
    if not selected:
        return ()
    c = ctx.config
    rows, indexed_at = _read_index(ctx, terminal_tasks)
    results, shows = [], {}
    for ref, claim in selected:
        matches = [r for r in rows if r.get("id") == claim["taskId"] or r.get("dispatch_id") == claim["dispatchId"]]
        require(len(matches) == 1, MISSING)
        row = matches[0]
        try:
            cleared = verify_task(c, row, claim)
        except Blocked as error:
            if terminal_tasks is not None and error.reason == "goal-link-unresolved":
                raise IncompleteHistory(MISSING) from None
            raise
        require(not cleared or ref is not None, HOLDER)
        if cleared and terminal_tasks is not None:
            # The tick still treats this claim as active. The source must
            # present a corroborated observation or the unresolved index
            # to its holder first. A gate is never a history update.
            raise IncompleteHistory("goal-link-unresolved")
        if claim["dispatchId"] not in shows:
            show, dispatch = worker_sources(ctx, claim, cleared)
            # Reusing one local worker-show is not another sighting.
            if indexed_at is None:
                batch_clock.checkpoint()  # The later projection has its own sample.
                read_at = None
            else:
                read_at = batch_clock.sample(goal.now_ms())
            shows[claim["dispatchId"]] = show, dispatch, read_at
        show, dispatch, worker_at = shows[claim["dispatchId"]]
        d, worker, terminal = show["dispatch"], show["worker"], show["terminalResource"]
        runtime = worker["startOptions"]["runtime"]
        require(d["id"] == worker["dispatchId"] == claim["dispatchId"] and d["taskId"] == claim["taskId"]
                and d["runId"] == c["run"] and show["coordinatedFrom"] is None and not show.get("handedOnTo")
                and d["hostScope"] == {"kind": "local", "hostId": "local"}
                and (cleared or d["assigneeHandle"] == row["assignee_handle"])
                and d["assigneeHandle"] == worker["agentTerminalHandle"]
                == terminal["terminalHandle"] and worker["worktreeId"] == terminal["worktreeId"]
                and terminal["endpointIncarnation"] == d["processIncarnation"] == "structured:" + session(claim["session"])
                and runtime["source"] == "admitted" and isinstance(runtime["model"], str)
                and runtime["model"] not in ("", "unknown", "default", "auto"), INVALID)
        observed = worker_at if worker_at is not None else batch_clock.sample(goal.now_ms())
        started, ended, indexed = d["dispatchedAt"], d["completedAt"], row["completed_at"]
        start, _ = clock_bounds(started)
        require(start <= claim["at"] * 1_000_000 and claim["at"] <= observed, INVALID)
        revoked = d.get("capabilityRevokedAt")
        require(revoked is None or ref is not None, INVALID)
        prior = (prior_losses or {}).get(d["id"])
        if prior is not None:
            require(revoked is None or revoked == prior, DRIFT)
            goal_native.check_end(started, prior)
        if ended is not None or indexed is not None or revoked is not None:
            # The Task may already be terminal while the Dispatch is still
            # indexed as dispatched. This is never an active assignment.
            if ended is None and indexed is None:
                # A delegated projection can carry an explicit revocation
                # before either permanent end. It can only cut off work.
                require("handover" in c and d["status"] == row["status"] == "dispatched", INVALID)
            else:
                require(row["status"] in ("completed", "failed") and indexed is not None
                        and ((ended is not None and d["status"] in ("completed", "failed"))
                             or (ref is not None and ended is None and d["status"] == "dispatched")), INVALID)
            # Task and Dispatch are independent witnesses. Check each against
            # the same assignment before converting either clock to journal units.
            # A handover may start and end together. The full set of
            # projections distinguishes first assignment from later progress.
            allow_equal = "handover" in c and ref is not None and claim["kind"] == "assigned"
            for clock in (v for v in (ended, revoked) if v is not None):
                check_window(clock, claim["at"], observed, allow_equal=allow_equal)
            if indexed is not None:
                check_window(indexed, claim["at"], observed if indexed_at is None else indexed_at,
                             allow_equal=allow_equal)
            at = goal_native.observed_end(ended or indexed or revoked, observed)
            require(claim["at"] <= at if allow_equal else claim["at"] < at, INVALID)
        else:
            live = show["observation"]
            require(indexed is None and d["status"] == row["status"] == "dispatched" and not d.get("terminationReason")
                    and terminal["ownerDispatchId"] == d["id"] and terminal["ownershipState"] == "owned"
                    and terminal["releaseState"] == "not_requested" and worker["state"] == "ready"
                    and worker["stage"] == "input_accepted" and live["exactWorker"] is live["addressable"] is True
                    and live["status"] == "live", INVALID)
            at = claim["at"]
        identity = fingerprint([d["processIncarnation"], d["assigneeHandle"], started,
                                worker["worktreeId"], runtime["model"], runtime["effort"]])
        if ref is None:
            require(ended is None and identity == digest(holder["identity"]), HOLDER)
            if "handover" in c:
                reply = orca.call(ctx, "run-current", strict=True)
                batch_clock.checkpoint()
                require(goal_access.seat(c, "observer", holder["session"], reply["run"], row, show)
                        == c["supervision"]["seats"]["observer"], HOLDER)
        else:
            if projections is not None:
                raw = goal_access.project(c, wire(claim), row, show, observed, until, dispatch=dispatch)
                projections.append(raw)
                native = frame(raw)["observation"]
            else:
                native = goal_native.inspect(ctx, [row], {}, claim, original=show, dispatch=dispatch)
            results.append(dict(ref=ref, state=native["state"], at=at, observed=observed,
                                started=started, completed=ended, task_completed=indexed, identity=identity,
                                source=native["source"]))
            results[-1].update({k: native[k] for k in ("linkage", "task_status") if k in native})
            if indexed is not None or revoked is not None or prior is not None:
                results[-1]["checks"] = terminal_digests(claim, row, show, revoked or prior)
                if indexed_at is not None:
                    require(indexed_at <= observed, DRIFT)
                    results[-1]["checks"].update(local_indexes(c, claim, row, show), indexed_at=indexed_at)
            if indexed is not None:
                results[-1].update(revoked=revoked, clock=native["clock"])
                if "also" in native:
                    results[-1]["also"] = native["also"]
            elif revoked is not None:
                require(native["state"] == "lost" and native["clock"] == revoked, INVALID)
                results[-1].update(revoked=revoked, clock=revoked)
    return tuple(results)


def fixed_work(first, last):
    """Compare the originals twice, checking each derived bound at its own read."""
    require(first["observed"] <= last["observed"], DRIFT)
    initial = first.get("checks", {}).get("indexed_at")
    expected = dict(first, observed=last["observed"])
    if initial is None:
        require(expected == last, DRIFT)
        return last
    final = last.get("checks", {}).get("indexed_at")
    require(type(initial) is type(final) is int
            and initial <= first["observed"] <= final <= last["observed"], DRIFT)
    expected["checks"] = dict(first["checks"], indexed_at=final)
    task = first["task_completed"]
    if first["state"] in facts.ENDED:
        # work() stamps the primary at worker-show on both passes. Its
        # provisional bound may advance even when the original is identical.
        clock = first.get("clock")
        require(type(clock) is str and task is not None and (first["state"] != "task-ended" or clock == task)
                and first["at"] == goal_native.observed_end(clock, first["observed"]), DRIFT)
        expected["at"] = goal_native.observed_end(clock, last["observed"])
    require(expected == last, DRIFT)
    if task is None:
        return last
    # Retain the last samples for the batch window. If either worker clock
    # would widen on replay, use the actual first worker-show for both.
    fixed = dict(last, at=first["at"])
    loss = first.get("also", {}).get("lost")
    if ((first["state"] == "exited" and first["at"] != last["at"])
            or (loss is not None and goal_native.observed_end(loss, first["observed"])
                < goal_native.observed_end(loss, last["observed"]))):
        fixed["checks"] = dict(last["checks"], worker_at=first["observed"])
    bound = goal_native.observed_end(task, initial)
    if first["state"] == "task-ended":
        fixed["at"] = bound
    elif "task-ended" in last.get("also", {}) and bound < goal_native.observed_end(task, last["observed"]):
        fixed["task_observed"] = initial
    return fixed


def compare_terminal(old, row):
    """A Task may be observed first. A later combined digest alone is never that original."""
    require(row["state"] in facts.ENDED, DRIFT)
    other, checks = old.get("also", {}), row["checks"]
    require(goal_native.task_terminal(old) in (None, row.get("task_status")), DRIFT)
    if "lost" in other:
        require(other["lost"] == checks.get("revoked"), DRIFT)
    if old["state"] == "task-ended":
        allowed = checks["revoked_index"] if "lost" in other else checks["index"]
        require(old["clock"] == row["task_completed"]
                and matches(old["source"], allowed, old.get("linkage")), DRIFT)
    else:
        expected = {checks["revoked_full" if "lost" in other else "full"]}
        if "clock" in old and "task-ended" not in other and "task_completed" not in old:
            expected.update(checks["revoked_dispatch" if "lost" in other else "dispatch"])
        require(row["state"] == "exited" and matches(old["source"], expected, old.get("linkage"))
                and old.get("clock", row["completed"]) == row["completed"]
                and other.get("task-ended", row["task_completed"]) == row["task_completed"]
                and old.get("completed", row["completed"]) == row["completed"]
                and old.get("task_completed", row["task_completed"]) == row["task_completed"], DRIFT)
        if "clock" not in old:
            require(old["at"] in (row["at"], goal_native.milliseconds(row["completed"])), DRIFT)


def compare_index(old, row):
    """An early Task terminal value is binding, not a substitute for an end clock."""
    status = goal_native.task_terminal(old)
    require(status in (None, row.get("task_status")), DRIFT)
    if old["state"] != "unknown" or status is None:
        return
    checks = row["checks"]
    clock = old.get("task_clock")
    if clock is not None:
        require(clock == row["task_completed"], DRIFT)
        goal_native.check_end(row["started"], clock)
        goal_native.observed_end(clock, old["at"])
    if "identity" in old:
        require(clock is None and old["source"] in checks["no_end"], DRIFT)
    elif "unlinked" not in old:
        require(digest(old["source"]) == checks.get("linked", {}).get(clock), DRIFT)


def compare_history(records, earlier, current):
    """One terminal observation per Dispatch. Do not conflate its exit with the Task index clock."""
    latest = {records[row["ref"]]["dispatchId"]: row for row in current}
    for old in earlier:
        claim = records[old["ref"]]
        if claim["kind"] not in facts.WORK:
            continue
        row = latest[claim["dispatchId"]]
        require(old.get("identity", row["identity"]) == row["identity"], DRIFT)
        if "dispatch_clock" in old:
            require(old["dispatch_clock"] == row["started"], DRIFT)
        if "started" in old:
            start = old["started"]
            require(start == (row["started"] if type(start) is str else goal_native.milliseconds(row["started"])),
                    DRIFT)
        compare_index(old, row)
        if "handle" in old and "checks" in row:
            require(old["handle"] == row["checks"]["handle"], DRIFT)
        if "unlinked" in old:
            notice = old["unlinked"]
            require("linkage" in row and goal_native.matches_index(notice, row["linkage"])
                    and notice["status"] in ("dispatched", row.get("task_status")), DRIFT)
            if notice["task_clock"] is not None:
                require(notice["task_clock"] == row["task_completed"], DRIFT)
                goal_native.observed_end(notice["task_clock"], old["at"])
            else:
                require(digest(notice["source"]) == row["checks"]["cleared"].get(notice["status"]), DRIFT)
        if old["state"] == "lost" and "clock" in old:
            require(old["clock"] == row.get("revoked"), DRIFT)
        if old["state"] in facts.ENDED:
            compare_terminal(old, row)
    # Legacy journals did not distinguish a lost worker from an inconclusive read.
    # A fresh live lookup alone cannot renew the old progress attestation.
    uncertain = {o["ref"] for o in earlier if o["state"] == "lost" and not facts.lost(o)}
    snapshots = []
    for row in current:
        if row["state"] == "active" and row["ref"] in uncertain:
            continue
        snapshot = dict(row)
        checks = snapshot.pop("checks", {})
        if "worker_at" in checks:
            snapshot["observed"] = checks["worker_at"]
        snapshots.append(snapshot)
    return tuple(snapshots)


def ordinary_witnesses(earlier, current):
    """Keep direct read times outside the native terminal, just as the monitor's journal does."""
    for at, row in earlier:
        for witness in readings(row, at):
            yield goal.witnessed_at(witness, at)
    for fixed in current:
        # Only this batch's own direct snapshots have an outer read stamp.
        # Never strip a historical or delegated observation's provenance.
        row = dict(fixed)
        at = row.pop("observed")
        for witness in readings(row, at):
            yield goal.witnessed_at(witness, at)


def check_reads(previous, current, start, now, through, *, local_records=None):
    """Recheck the local samples still present, before projecting earlier end bounds."""
    with batch_clock.serial():
        batch_clock.begin(start, through)
        for rows in (previous, current):
            # Even when the first claims are active, the shared task-list
            # preceded every worker read. No index is inferred if absent.
            rows = tuple(rows)
            index = None
            for row in rows:
                checks = row.get("checks", {})
                if "indexed_at" in checks:
                    at = checks["indexed_at"]
                    if index is None:
                        index = batch_clock.sample(at)
                    else:
                        require(type(at) is int and at == index, DRIFT)
            cached = {}
            for row in rows:
                if local_records is not None:
                    dispatch = local_records[row["ref"]]["dispatchId"]
                    if dispatch in cached:
                        require(type(row["observed"]) is int and row["observed"] == cached[dispatch], DRIFT)
                        continue
                    cached[dispatch] = row["observed"]
                batch_clock.sample(row["observed"])
        batch_clock.sample(now)


def check_holder(watch, source, batch, records):
    c = watch.watch.config
    if "handover" in c:
        grant = c["supervision"]
        expected = watch.holder()
        require(canonical(batch["holder"]) == canonical(expected)
                and fingerprint(expected) == source["holder"] == c["handover"]["holder"]
                and grant["at"] <= batch["at"] < batch["through"] <= grant["until"], HOLDER)
        return
    holder = fields(batch["holder"], "key anchor session", "taskId dispatchId spec at until identity")
    require(fingerprint(holder) == digest(source.get("holder")) and holder["key"] == watch.key
            and holder["anchor"] == watch.watch.anchor, HOLDER)
    who = facts.address(holder["session"])
    if who == c["coordinator"]:
        fields(holder, "key anchor session")
    else:
        fields(holder, "key anchor session taskId dispatchId spec at until identity")
        check_dispatch(holder)
        require(who not in (c["origin"], c.get("verifier")) and digest(holder["spec"])
                and type(holder["at"]) is type(holder["until"]) is int
                and c["received_at"] <= holder["at"] <= batch["at"] < batch["through"] <= holder["until"], HOLDER)
        for row in records.values():
            if row["kind"] == "verifier-bound":
                require(row["session"] != who, HOLDER)
            if row["kind"] in facts.WORK:
                require(all(row[k] != holder[k] for k in ("session", "taskId", "dispatchId")), HOLDER)


def read_index(watch, identity):
    c = watch.watch.config
    batch = fields(sources.fact(watch.trust, "goal-batch", MISSING),
                   "link holder at through series decision originals head attempts pending"
                   + (" observations coverage" if "handover" in c else ""),
                   "segment" if "origin_route" in c else "")
    start = goal.now_ms()
    require(batch["link"] == watch.link and type(batch["at"]) is type(batch["through"]) is int
            and batch["at"] <= start < batch["through"] <= batch["at"] + MAX_AGE * 1000, DRIFT)
    through = goal_link.earliest(batch["through"], identity["through"] * 1000, goal_link.command_limit())
    if "directive" in watch.initial:
        through = min(through, watch.instruction.live["through"])
    batch_clock.begin(start, through)
    return batch, start, through


@batch_clock.serial()
def prepare(trust):
    """Project to the single existing holder. Do not enroll, append, check, send or assume import."""
    ports = sources.Sources(trust, probe_source=True)
    identity = ports.identity(os.getpid(), "origin")
    watch = goal_link.Watch(trust, identity["subject"], expected=ports.scope, until=identity["through"] * 1000)
    ctx, source = watch.watch, watch.source()
    delegated = "handover" in ctx.config
    require(identity["session"] == ctx.config["coordinator"], DRIFT)
    batch, start, through = read_index(watch, identity)
    require(batch["pending"] == [], UNKNOWN)
    records = originals(watch, batch)
    require(batch["head"] is not None or not any(r["kind"] == "admitted" for r in records.values()), UNKNOWN)
    check_holder(watch, source, batch, records)
    # The first recheck is already inside this batch. Use the same
    # pre-spawn guard as the recheck between the two reads.
    with goal_link.commands(through):
        initial = authority(watch, source, batch)
        if "directive" in source:
            require(initial[0] == watch.instruction, DRIFT)
        goal_link.check_deadline(through)
    if delegated:
        from . import supervised
        load_history = lambda: (*supervised.sources_before(watch, batch, records), ())
    else:
        def load_history():
            attempts, earlier, missing = history(ctx, batch["head"], records)
            return attempts, earlier, {}, missing
    attempts, earlier, losses, missing = load_history()
    require(batch["attempts"] == [sha256(a) for a in attempts], UNKNOWN)
    # Outside both locks, after the batch commitment. The monitor verifies
    # the same Run on both sides of each original read, bounded by its old receipt.
    for original in missing:
        with goal_link.commands(through):
            ctx.check_local_mail(*original)
            goal_link.check_deadline(through)
    # A late first read cannot authorize the intervening check or another read.
    with goal_link.commands(through):
        previous = work(ctx, records, batch["holder"], prior_losses=losses)
        goal_link.check_deadline(through)
        repeated = authority(watch, source, batch)
        goal_link.check_deadline(through)
        require(repeated == initial, DRIFT)
        projections = [] if delegated else None
        current = work(ctx, records, batch["holder"], projections=projections, until=batch["through"],
                       prior_losses=losses)
        if "directive" in source:
            initial[0].recheck(watch, batch)
        goal_link.check_deadline(through)
    current = tuple(fixed_work(old, new) for old, new in zip(previous, current, strict=True))
    batch_clock.checkpoint()
    fresh = sources.Sources(trust, probe_source=True)
    require(fresh.scope == watch.link and fresh.identity(os.getpid(), "origin") == identity, DRIFT)
    batch_clock.checkpoint()
    # Hold only the supervisor's nonblocking root lock during the final local comparison.
    fd = os.open(ctx.root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Include the mandate check itself between lock entry and return.
        batch_clock.checkpoint()
        ctx.verify(sample=batch_clock.sample)
        batch_clock.checkpoint()
        require(watch.source() == source and canonical(sources.fact(trust, "goal-batch", MISSING)) == canonical(batch)
                and originals(watch, batch) == records
                and load_history() == (attempts, earlier, losses, missing), DRIFT)
        now = batch_clock.sample(goal.now_ms())
        check_reads(previous, current, start, now, through,
                    local_records=records if "supervision" not in ctx.config else None)
        _, timeline = initial
        if delegated:
            result = supervised.review(watch, batch, timeline, records, earlier, projections, attempts, now, through,
                                       current=current)
            if "directive" in source:
                initial[0].confirm(watch)
            require(now <= batch_clock.sample(goal.now_ms()) < result.through, DRIFT)
            return result
        current = compare_history(records, [row for _, row in earlier], current)
        snapshots = earlier + tuple((row["observed"], row) for row in current)
        witnessed = tuple(ordinary_witnesses(earlier, current))
        state = facts.replay(ctx.config, records, witnessed, now)
        require(not any(b["reason"] in facts.UNKNOWN for b in state["plan"]["blocked"].values()), UNKNOWN)
        require(state["covered"], "goal-uncovered")
        result = Batch(ctx.config["goal"], ctx.anchor, batch["head"], source["holder"], timeline[0]["delivered"],
                       min(through, state["expiry"] or through), tuple(map(wire, timeline)),
                       tuple((k, wire(v)) for k, v in records.items()), tuple(wire(row) for _, row in snapshots), attempts,
                       missed(ctx, batch["head"], timeline[0]["delivered"], records, witnessed, attempts, state))
        require(now <= batch_clock.sample(goal.now_ms()) < result.through, DRIFT)
        return result
    except BlockingIOError:
        raise Blocked("goal-busy") from None
    finally:
        os.close(fd)
