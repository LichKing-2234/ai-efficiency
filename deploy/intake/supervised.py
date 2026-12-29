"""Only the original coordinator prepares. Only the original observer imports. Reads never tick."""
import os
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from delivery import goal, goal_access as access, goal_facts as facts, goal_handover as transfer
from delivery import goal_coverage as coverage, goal_route as routing, goal_segment as segment
from delivery.common import MAX_AGE, Blocked, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, wire
from . import batch, goal_link, sources
from .goal_link import STALE

WRONG = "wrong-goal-handover"


def pinned(trust, kind, refs):
    require(type(refs) is list and len(refs) == len(set(refs)), batch.MISSING)
    for ref in refs:
        raw = sources.original(trust, "goal-" + kind + "-" + digest(ref)[7:], batch.MISSING)
        require(sha256(raw) == ref, batch.DRIFT)
        yield raw


def sources_before(watch, index, records):
    """The pre-existing custody head is distinct from the as yet uncreated observer journal."""
    ctx = watch.watch
    require(digest(index["head"]) and directory(ctx.root.parent) == ctx.config["handover"]["registry"], WRONG)
    for path in (ctx.cancel, ctx.root / "enrolled", ctx.root / "continuity",
                 ctx.root.parent / ("goal-holder-" + ctx.config["goal"][7:])):
        require(not os.path.lexists(path), "recover-original-handover")
    goal.verify_proof(ctx, dict(proof=digest(index["coverage"])))
    attempts = tuple(pinned(watch.trust, "attempt", index["attempts"]))
    for raw in attempts:
        row = transfer.prior(ctx.config, raw, index["at"])
        goal.verify_proof(ctx, row)
    earlier = tuple(pinned(watch.trust, "observation", index["observations"]))
    losses = {}
    for raw in earlier:
        entry = frame(transfer.observation(raw))
        require(entry["ref"] in records and entry["at"] <= index["at"], batch.DRIFT)
        claim = records[entry["ref"]]
        require(claim["kind"] in facts.WORK, WRONG)
        scope = access.scope(ctx.config, claim, None)
        obs = access.projected(scope, entry, claim, raw)
        if "coverage" in claim:
            continue  # The source domain, never another Run's worker-show, supplies these.
        for reading in goal.native.readings(obs, entry["at"]):
            if facts.lost(reading):
                clock = reading["clock"]
                batch.check_window(clock, claim["at"], entry["at"], allow_equal=claim["kind"] == "assigned")
                require(losses.setdefault(claim["dispatchId"], clock) == clock, batch.DRIFT)
    return attempts, earlier, losses


def projected_batch(ctx, records, observations, current, now):
    """Check the same reductions as import, without writing generated proofs into the holder's root."""
    c = ctx.config
    records = dict(records)
    scopes = {ref: access.scope(c, claim, None) for ref, claim in records.items() if claim["kind"] in facts.WORK}
    sources_by_ref, identities, clocks, statuses, notices = {}, {}, {}, {}, []
    latest = {row["ref"]: row for row in current}

    def bind(key, readings):
        for reading in readings:
            goal.bind_terminal(statuses, key, goal.native.task_terminal(reading))
            if "identity" in reading:
                identity = tuple(reading[k] for k in ("identity", "handle", "started"))
                require(identities.setdefault(key, identity) == identity, batch.DRIFT)
            clock = reading.get("clock", reading.get("task_clock"))
            if clock is not None:
                field = "task-ended" if reading["state"] == "unlinked" else reading["state"]
                require(clocks.setdefault((key, field), clock) == clock, batch.DRIFT)

    for raw in observations:
        reduced = transfer.observation(raw)
        entry = records[sha256(reduced)] = frame(reduced)
        facts.validate(c, entry, now)
        ref = entry["ref"]
        claim = records[ref]
        require(claim["kind"] in facts.WORK, WRONG)
        obs = access.projected(scopes[ref], entry, claim, raw)
        key = coverage.binding(scopes[ref], claim)
        if obs["state"] == "unlinked":
            bind(key, [obs])
            notices.append((ref, obs))
            continue
        # As in Goal.projections, replay every bound in the original snapshot
        # at its own observation time. A later companion is not prior evidence.
        readings = goal.native.readings(obs, entry["at"])
        if "coverage" not in claim:
            row = latest[ref]
            if obs["state"] in facts.ENDED:
                batch.compare_terminal(obs, row)
            elif facts.lost(obs):
                require(batch.matches(obs["source"], row["checks"]["loss"], obs.get("linkage")), batch.DRIFT)
        bind(key, readings)
        for reading in readings:
            require(reading.get("at", entry["at"]) >= claim["at"], batch.DRIFT)
        sources_by_ref.setdefault(ref, []).extend(readings)
    facts.cross_check(c, records)
    if "coverage" in c:
        workers = coverage.complete(ctx, records, now, goal.verify_proof)
        for ref, readings in coverage.linked_ends(records, scopes, sources_by_ref, workers, bind):
            sources_by_ref[ref].extend(readings)
    require(not access.pending_links(scopes, records, notices, sources_by_ref), "goal-link-unresolved")
    require(not facts.progress_conflicts(records, sources_by_ref)[0], "closed-goal-dispatch")
    transfer.coverage(records, sources_by_ref, now, now)
    return records, sources_by_ref


def comparison(c, index, records, received, now):
    """Only derive addresses and the exact inventory. All substantive evidence comes from custody."""
    selected = fields(index["segment"], "recovery epochs proofs")
    start = selected["recovery"]["at"]
    return wire(dict(goal=c["goal"], target=c["target"], anchor=sha256(wire(c)), holder=c["handover"]["holder"],
                     head=index["head"], received=received, through=now, owner=c["owner"], origin=c["origin"],
                     observer=fingerprint(c["supervision"]["seats"]["observer"]),
                     carried=sorted(key for key, r in records.items() if r["at"] <= start), **selected))


def initial_state(clock, records, readings, now):
    """Both manifests require every due assignment, including local work without a coverage grant."""
    require(not coverage.pending(records, readings, now)
            and not facts.pending_terminals(records, readings, now), "incomplete-goal-coverage")
    state = goal.checked_timeline(clock, records, readings, now)
    require(state["covered"] and not state["indeterminate"], "goal-uncovered")
    require(not any(b["reason"] in facts.UNKNOWN for b in state["plan"]["blocked"].values()), batch.UNKNOWN)
    return state


def review(watch, index, timeline, records, earlier, projections, attempts, now, through, *, current):
    """Apply the monitor's own grammar before a manifest can be committed by external custody."""
    ctx, c = watch.watch, watch.watch.config
    received = timeline[0]["delivered"]
    observations = tuple(dict.fromkeys((*earlier, *projections)))
    originals = tuple((key, wire(row)) for key, row in records.items())
    records, sources_by_ref = projected_batch(ctx, records, observations, current, now)
    limited = "segment" in index
    m = dict(at=now, received=received)
    if "origin_route" in c:
        require(c["origin_route"]["at"] <= now < c["origin_route"]["until"], "wrong-goal-route-window")
        through = min(through, c["origin_route"]["until"])
    if limited:
        m["segment"] = dict(start=index["segment"]["recovery"]["at"])
    clock = transfer.timeline(c, m, records)
    history = list(map(frame, attempts))
    if "directive" in watch.initial:
        watch.instruction.duties(records)
        require(all(row["status"] != "unknown" for row in history), batch.UNKNOWN)
    readings = goal.check_attempts(ctx, m, records, sources_by_ref, history)
    state = initial_state(clock, records, readings, now)
    if "directive" in watch.initial:
        require(any(records[ref]["stage"] == watch.stage and "coverage" not in records[ref]
                    and "authority" not in records[ref] for ref in state["active"]), "goal-not-available")
    # verify_attempts has already checked the exact segment at issue time,
    # including any later refinement. Never spend this key in another gap.
    missed = []
    for start, end in state["gaps"]:
        spent = [dict(a, segment=start) for a in history if start <= a["issued_at"] < end]
        missed.extend(wire(dict(level=level, due_at=due, restored=end))
                      for level, due in goal.pending(dict(gap_since=start), spent) if due < end)
    result = batch.Batch(c["goal"], ctx.anchor, index["head"], c["handover"]["holder"], received,
                         min(through, state["expiry"] or through), tuple(map(wire, timeline)), originals,
                         observations, attempts, tuple(missed), now)
    boundary = None
    if limited:
        boundary = comparison(c, index, records, received, now)
        raw = segment.manifest(c, ctx.root, result, at=now, until=result.through, proof=index["coverage"],
                               boundary=boundary)
        # The observer stores projections only at import. Verify the exact
        # proposed bytes in memory here. Other proofs must already exist.
        pending = {sha256(item): item for item in (*observations, boundary)}

        def proof(context, row):
            return pending.get(row["proof"]) or goal.verify_proof(context, row)

        recovery = segment.originals(ctx, dict(manifest=frame(raw), records=records, attempts=history), proof)
        segment.recovery(clock, recovery, records, readings)
    else:
        raw = transfer.manifest(c, ctx.root, result, at=now, until=result.through, proof=index["coverage"])
    terminals = tuple(wire({k: row[k] for k in ("ref", "source", "started", "completed", "task_completed")})
                      for row in current if row["state"] in facts.ENDED)
    return replace(result, manifest=raw, terminal_sources=terminals, boundary=boundary)


def import_bound(trust):
    """Observer-only foreground call. No coordinator membership, item, mail or signing inputs."""
    ref = fields(sources.fact(trust, "goal-import", WRONG), "root anchor expected")
    ctx = goal.Goal(Path(ref["root"]), ref["anchor"])
    raw = sources.original(trust, "goal-manifest", WRONG)
    require(sha256(raw) == digest(ref["expected"]), WRONG)
    limited = "segment" in frame(raw)
    m = transfer.header(ctx.config, raw, limited=limited)
    transfer.holder(ctx, raw)
    access.bind(ctx, "observer", goal.now_ms)
    # A receipt lookup must not recreate a missing enrollment or journal.
    require(os.path.lexists(ctx.root / "enrolled") == os.path.lexists(ctx.root / "continuity"),
            "missing-goal-history")
    originals = tuple((sha256(b), b) for b in pinned(trust, "fact", m["originals"]))
    observations = tuple(pinned(trust, "observation", m["observations"]))
    attempts = tuple(pinned(trust, "attempt", m["attempts"]))
    require(sources.fact(trust, "goal-import", WRONG) == ref, batch.DRIFT)
    accept = ctx.handover_segment if limited else ctx.handover
    return accept(ref["expected"], raw, originals=originals, observations=observations, attempts=attempts)


def observe_bound(trust, ref):
    """Original coordinator only. Reduce a known assignment for the observer, even during a hold.

    This is evidence transport, not a gate. A missing Dispatch on a verified
    cleared Task produces only the unresolved index, never a guessed exit.
    """
    ports = sources.Sources(trust, probe_source=True)
    identity = ports.identity(os.getpid(), "origin")
    watch = goal_link.Watch(trust, identity["subject"], expected=ports.scope, until=identity["through"] * 1000)
    ctx, source = watch.watch, watch.source()
    index = sources.fact(trust, "goal-batch", batch.MISSING)
    require("handover" in ctx.config and identity["session"] == ctx.config["coordinator"]
            and index["link"] == watch.link, WRONG)
    batch.check_holder(watch, source, index, {})
    authority, _ = batch.authority(watch, source, index)
    with ctx.owner_history() as log:
        require(ctx._handover["head"] == index["head"] and ctx._handover["proof"] == index["coverage"], WRONG)
        if "directive" in source:
            authority.imported(ctx._handover, index)
        records = {k: r for group in goal.history(log, "facts") for k, r in group.items()}
        facts.cross_check(ctx.config, records)
        if "directive" in source:
            authority.duties(records)
        claim = records.get(digest(ref))
        require(claim and claim["kind"] == "assigned" and "coverage" not in claim and "authority" not in claim,
                "wrong-goal-authority")
        head = log.head
    at = goal.now_ms()
    through = min(identity["through"] * 1000, ctx.config["supervision"]["until"], at + MAX_AGE * 1000)
    if "directive" in source:
        through = min(through, authority.live["through"])
    with goal_link.commands(through):
        row, cleared = goal.native.lookup(ctx.config, batch.task_index(ctx, None), claim)
        require(batch.verify_task(ctx.config, row, claim) == cleared, batch.INVALID)
        try:
            show, dispatch = batch.worker_sources(ctx, claim, cleared)
            raw = access.project(ctx.config, wire(claim), row, show, goal.now_ms(), through, dispatch=dispatch)
        except goal.READ_ERRORS:
            if not cleared:
                raise
            raw = access.unlinked(ctx.config, wire(claim), row, goal.now_ms(), through)
        if "directive" in source:
            authority.recheck(watch, index)
        with ctx.owner_history() as log:
            require(log.head == head and watch.source() == source and ports.identity(os.getpid(), "origin") == identity
                    and canonical(sources.fact(trust, "goal-batch", batch.MISSING)) == canonical(index), batch.DRIFT)
            if "directive" in source:
                authority.confirm(watch)
        require(at <= frame(raw)["at"] <= goal.now_ms() < through, STALE)
        return raw


def terminal_history(records, sources):
    """Compare all sealed originals, including ends not selected by replay."""
    clocks_by_dispatch, tasks, snapshots, statuses = {}, {}, {}, {}
    for ref, readings in sources.items():
        claim = records[ref]
        if "authority" in claim or "coverage" in claim:
            continue  # Only the original domain can re-read its own task index.
        dispatch = claim["dispatchId"]
        for reading in readings:
            status = goal.native.task_terminal(reading)
            goal.bind_terminal(statuses, dispatch, status)
            if "clock" not in reading:
                continue
            # A renewed progress record can name the same Dispatch. Task,
            # Dispatch and revocation each bind only their own original text.
            clocks = clocks_by_dispatch.setdefault(dispatch, {})
            clock = reading["clock"]
            require(clocks.setdefault(reading["state"], clock) == clock, batch.DRIFT)
            # native.readings splits one observation into its individual
            # bounds. Only companions of this exact source belong together.
            source = reading["source"]
            bounds = snapshots.setdefault((dispatch, source), {})
            bounds[reading["state"]] = clock
            # Even a Dispatch-only snapshot pins its own end and revocation.
            # It does not imply that any Task terminal value was available.
            task = tasks.setdefault(dispatch, batch.TerminalTask(
                claim, reading["handle"], reading["identity"], None, {}, clocks))
            require(all(task.claim[k] == claim[k] for k in ("taskId", "spec", "session"))
                    and task.handle == reading["handle"] and task.identity == reading["identity"], batch.DRIFT)
            # A historical wake supplies clocks and status but no original
            # index linkage. Only recompute digests of actual work projections.
            if reading["state"] == "task-ended" and "fresh_until" in reading:
                task.sources[source] = bounds
                if "linkage" in reading:
                    task.links[source] = reading["linkage"]
    for dispatch, task in tasks.items():
        task.status = statuses.get(dispatch)
        task.clock = task.clocks.get("task-ended")
        # Comparable joint records must agree even after full archival. A
        # lone Task reading also has a legacy index-only digest, so it needs
        # the actual mapping for comparison with the newer representation.
        joint = {}
        for source, bounds in task.sources.items():
            if len(bounds) > 1:
                key = (frozenset(bounds), fingerprint(task.links.get(source)))
                require(joint.setdefault(key, source) == source, batch.DRIFT)
    return tasks


def observer(ctx, terminal_tasks=None):
    """The owner checks its own authorizations and its own worker. Never act as that worker."""
    grant = ctx.config["supervision"]
    own = grant["seats"]["observer"]
    access.bind(ctx, "owner", goal.now_ms)
    batch.work(ctx, {}, dict(own, at=grant["at"]), terminal_tasks=terminal_tasks)


def current_steps(ctx, records, state, observations, *, projections, terminal_tasks=None):
    """Narrow a sealed check, never promote new work or reconstruct a past transition."""
    active = []
    for ref in state["active"]:
        claim = records[ref]
        try:
            if claim["kind"] == "direct":
                goal.direct.observe(ctx.config, claim, goal.verify_proof(ctx, claim))
            else:
                # Only the authorized execution coordinator may inspect another Run.
                require(claim["kind"] == "assigned" and "authority" not in claim and "coverage" not in claim,
                        batch.INVALID)
                readings = goal.handed_over(ctx, records, ref, projections)
                require(all(r["state"] == "active" for r in readings), batch.INVALID)
                original = max(readings, key=coverage.recency)
                require(goal.now_ms() < original["fresh_until"], STALE)
                live, = batch.work(ctx, {ref: claim}, {}, terminal_tasks=terminal_tasks)
                require(original["state"] == live["state"] == "active"
                        and original["identity"] == live["identity"] and original["source"] == live["source"],
                        batch.INVALID)
        except batch.IncompleteHistory:
            raise
        except goal.READ_ERRORS as error:
            # Each additional task-list is also evidence about sealed history.
            # A contradiction cannot be hidden by another active assignment.
            if isinstance(error, Blocked) and error.reason == batch.DRIFT:
                raise
            continue  # A failed read cannot certify either execution or an exit.
        active.append(ref)
    latest = {r["ref"]: r for r in observations}
    waiting = {}
    for blocker, ref in state["waiting"].items():
        row = records[ref]
        # Only the bound observer probes its listener. Its protected tick
        # records actual reachability, distinct from a wait registration.
        if row["kind"] == "decision" or (row["kind"] == "holder-wait"
                and row["holder"] == ctx.config["handover"]["holder"]
                and latest.get(ref, {}).get("state") == "active"):
            waiting[blocker] = ref
    plan = state["plan"]
    require(active or (not plan["available"] and plan["blocked"] and plan["blocked"].keys() <= waiting.keys()),
            STALE)
    steps = {records[ref]["stage"] + "/" + records[ref]["next"] for ref in active}
    unverified = sorted((set(state["unverified"]) | set(state["active"])) - set(active))
    return dict(state, active=active, waiting=waiting, unverified=unverified,
                plan=dict(plan, available=[step for step in plan["available"] if step in steps]))


def check_withdrawals(events):
    """Read the whole chain. A lease is not a ruling on an earlier withdrawal."""
    read = getattr(routing, "withdrawals", None)
    if read is None:
        # This reader predates proof-backed withdrawals. No label alone
        # establishes a verified revocation or permits the route to resume.
        require(not any(e["action"] in ("route-revocation-pending", "route-revoked",
                                        "route-revocation-verified") for e in events),
                "unconfirmed-goal-revocation")
        return
    pending, legacy = read(events)  # The monitor alone recognizes a confirmed withdrawal.
    require(not pending and not legacy, "unconfirmed-goal-revocation")


def route_until(ctx, log, state):
    """Compare with the observer's durable witness. A read cannot renew a grant."""
    if "origin_route" not in ctx.config:
        return ctx.config["supervision"]["until"]
    check_withdrawals(log.events)
    try:
        row = routing.witness(ctx, goal.now_ms, goal.verify_proof)
    except Blocked as error:
        if error.reason == "revoked-goal-route" and "revocation" in error.details:
            raise Blocked("unconfirmed-goal-revocation") from None
        raise
    require(routing.transition(log.events, row) is None, STALE)
    if "segment" in ctx._handover:
        position = ctx.position(log)
        if "retired" not in ctx._recovery:
            segment.review_history(ctx, ctx._handover, log.events, goal.verify_proof)
        proof = segment.authorized(ctx, ctx._handover, row, goal.verify_proof)
        segment.current(position, proof, goal.now_ms())
        require(canonical(position) == canonical(state["segment"]), STALE)
    return row["until"]


def checked_sources(ctx, log, records):
    """Mirror the read side of ingest. Never append a challenge or clear one here."""
    readings = goal.projections(ctx, records, events=log.events)
    require(type(readings) is dict, STALE)
    new, rejected, disputes = transfer.adjudicate(log.events, records, readings, {})
    require(not (new or rejected or disputes or ctx._pending_links), STALE)
    ctx.verify_dispositions(log, records)
    manifest = ctx._handover
    if "segment" not in manifest:
        waiting = segment.checkpoints(manifest, log.events)[0]
        require(not segment.pending_full(ctx, waiting, records, readings, goal.verify_proof, log.events), STALE)
    return readings


def checked_duties(timeline, records, projected, observations, check):
    """Audit the pinned check without granting credit for a copied observation or today's live read."""
    # The originals supply affirmative evidence. Journal losses may shorten
    # its interval. Use the monitor's post-import handling of empty intervals.
    evidence = [*projected, *(o for o in observations if facts.lost(o))]
    audit = goal.checked_timeline(timeline, records, evidence, check["at"])
    active = set(audit["active"])
    require(not audit.get("pending_coverage") and all(
        ref in active for ref in check["data"]["state"]["active"] if records[ref]["kind"] == "assigned"), STALE)
    return evidence


def checkpoint(watch, event, originals=()):
    """Read a completed observer tick under the external head. Never create or advance its log."""
    ctx, source = watch.watch, watch.source()
    pin = fields(sources.fact(watch.trust, "goal-checkpoint", STALE), "link holder imported head")
    require(pin["link"] == watch.link and pin["holder"] == source["holder"] == ctx.config["handover"]["holder"],
            WRONG)
    index = sources.fact(watch.trust, "goal-batch", STALE)
    require(index["link"] == watch.link and fingerprint(index["holder"]) == pin["holder"]
            and index["pending"] == [], STALE)
    authority, _ = batch.authority(watch, source, index)
    with ctx.owner_history() as log:
        require(log.head == digest(pin["head"]) and len(log.events) >= 3, STALE)
        imported, last = ctx._entry, log.events[-1]
        require(fingerprint(imported) == digest(pin["imported"])
                and last["action"] == "check" and last["data"]["event"] == event, STALE)
        m = ctx._handover
        if "directive" in source:
            authority.imported(m, index)
        require(m["head"] == index["head"] and m["proof"] == index["coverage"]
                and m["holder"] == pin["holder"] and m["anchor"] == ctx.anchor
                and ("segment" in m) == ("segment" in index), STALE)
        if "segment" in m:
            cut = comparison(ctx.config, index, imported["data"]["records"], m["received"], m["at"])
            require(sha256(cut) == m["segment"]["boundary"], STALE)
        records = {k: row for group in goal.history(log, "facts") for k, row in group.items()}
        facts.cross_check(ctx.config, records)
        if "directive" in source:
            authority.duties(records)
        require(all(k in records and wire(records[k]) == raw for k, raw in originals), STALE)
        require(not any(r["kind"] in facts.CLOSED for r in records.values()), "goal-already-closed")
        state = last["data"]["state"]
        require(type(state["next_at"]) is int, STALE)
        deadline = min(last["at"] + MAX_AGE * 1000, state["next_at"], ctx.config["supervision"]["until"],
                       route_until(ctx, log, state))
        if "directive" in source:
            deadline = min(deadline, authority.live["through"])
        require(last["at"] <= goal.now_ms() < deadline, STALE)
        require(("segment" in m) == ("segment" in state)
                and ("segment" in m or state["audit_through"] == imported["at"])
                and state["covered"] and not state["indeterminate"]
                and not any(state.get(k) for k in ("pending_coverage", "pending_inputs", "pending_dispatches"))
                and not any(b["reason"] in facts.UNKNOWN for b in state["plan"]["blocked"].values()), STALE)
        projections = checked_sources(ctx, log, records)
        terminal_tasks = terminal_history(records, projections)
        projected = goal.check_attempts(ctx, m, records, projections, imported["data"]["attempts"])
        observations = goal.retained(ctx, log, originals=projections)
        timeline = transfer.timeline(ctx.config, m, records)
        evidence = checked_duties(timeline, records, projected, observations, last)
        if "segment" in m:
            segment.recovery(timeline, ctx._recovery, records, evidence)
        attempts = goal.attributed_attempts(log, timeline, records, observations, state)
        # Only the observer can recheck a routed sender's original. Its
        # protected tick can dispute even a receipt still present in the log.
        # Conversely, an empty tick cannot settle a missing disposition.
        unresolved = state.get("unresolved")
        require(unresolved == [] and {a["key"] for a in attempts} <= goal.accounted(log), batch.UNKNOWN)
        accounting = goal.accounting(log, state, attempts, unresolved)
        if state["order"] is not None:
            expected, raw = watch.receipt(state["order"])
            require(expected in records and wire(records[expected]) == raw, STALE)
    # Do not hold the journal while consulting authorized native sources. If
    # the observer advanced in the meantime, require its new protected head.
    with goal_link.commands(deadline) if "directive" in source else nullcontext():
        observer(ctx, terminal_tasks)
        state = current_steps(ctx, records, state, observations, projections=projections, terminal_tasks=terminal_tasks)
        if "directive" in source:
            authority.recheck(watch, index)
    with ctx.owner_history() as log:
        require(log.head == pin["head"] and fingerprint(ctx._entry) == pin["imported"], STALE)
        deadline = min(deadline, route_until(ctx, log, state))
        require(not os.path.lexists(ctx.cancel) and sources.fact(watch.trust, "goal-checkpoint", STALE) == pin
                and canonical(sources.fact(watch.trust, "goal-batch", STALE)) == canonical(index),
                STALE)
        if "directive" in source:
            authority.confirm(watch)
        now = goal.now_ms()
        require(last["at"] <= now < deadline, STALE)
        return dict({**state, **accounting}, head=log.head, foreground=[], issued=[], wake=None, closed=None,
                    can_return=True, next_at=deadline)
