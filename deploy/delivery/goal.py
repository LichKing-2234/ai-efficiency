"""Foreground supervision of one original mandate, independent of order admission."""
import fcntl
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from . import goal_access as access, goal_direct as direct, goal_facts as facts, goal_native as native
from . import goal_coverage as coverage, goal_handover as transfer, goal_route as routing, goal_segment as segment
from .common import ROOT, Blocked, digest, fields, fingerprint, require, sha256
from .flow import directory, frame, raw_file, wire
from .journal import locked
from .private_order import put

EVENTS = ("entrusted", "before-return", "task-exit", "admitted", "blocked", "native", "resume", "timeout")
READ_ERRORS = (Blocked, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError)
WORKER_CONFLICTS = {"wrong-goal-dispatch", "changed-goal-dispatch", "conflicting-native-read", "conflicting-goal-exit"}
SOURCE_CONFLICTS = WORKER_CONFLICTS | {"wrong-goal-task", "goal-link-unresolved", "conflicting-goal-task-status",
                                      "goal-task-unresolved", "goal-exit-clock-unavailable",
                                      "invalid-goal-exit", "invalid-worker-time"}


def now_ms():
    return time.time_ns() // 1_000_000


def append(log, action, data, *, at=None):
    at = now_ms() if at is None else at
    require(not log.events or log.events[-1]["at"] <= at, "goal-clock-regressed")
    log.append(action, data, at=at)


def events(log):
    keys = {}
    for row in log.events:
        if row["action"] == "observation" and "also" in row["data"]:
            for obs in native.readings(row["data"], row["at"]):
                yield dict(row, data=obs)
            continue
        yield row
        if row["action"] == "handover":
            data = row["data"]
            yield dict(action="facts", data=data["records"], at=row["at"])
            yield from transfer.audit_rows(data)
            keys = {sha256(wire(a)): a["key"] for a in data["attempts"]}
        elif row["action"] == "facts" and keys:
            for entry in row["data"].values():
                if entry["kind"] == "notice-result":
                    yield transfer.outcome(dict(entry, key=keys[entry["ref"]]), entry["at"])


def history(log, name):
    return [row["data"] for row in events(log) if row["action"] == name]


def verify_proof(ctx, row):
    folder = ctx.root / "proofs"
    try:
        directory(folder)
        proof = raw_file(folder / row["proof"][7:])
    except OSError:
        raise Blocked("missing-goal-proof") from None
    require(proof and sha256(proof) == row["proof"], "missing-goal-proof")
    return proof


def bind_terminal(statuses, key, status):
    if status in ("completed", "failed"):
        require(statuses.setdefault(key, status) == status, "conflicting-goal-task-status")


def projections(ctx, records, *, events=()):
    """Use the same authorized originals for live observation and historical accounting."""
    sources, identities, clocks, bounds, notices, statuses = {}, {}, {}, {}, [], {}
    scopes = {ref: access.scope(ctx.config, claim, records.get(claim.get("authority")))
              for ref, claim in records.items() if claim["kind"] in facts.WORK}

    def bind(dispatch, readings, *, disputed=False, confirmed=False):
        obs = readings[0]
        bind_terminal(statuses, dispatch, native.task_terminal(obs))
        identity = (obs["identity"], obs["handle"], obs["started"])
        require(identities.setdefault(dispatch, identity) == identity, "changed-goal-dispatch")
        if "handover" in ctx.config:
            # Each projected clock identifies one native field, including
            # revocation whether standalone or a companion. Pin the original
            # string, not the bound narrowed by a whole-second witness.
            for reading in readings:
                if "clock" in reading:
                    source = (dispatch, reading["state"])
                    clock = reading["clock"]
                    require(clocks.setdefault(source, clock) == clock, "conflicting-goal-clock")
                    if confirmed:
                        require(source in bounds and bounds[source] <= reading["at"], "unconfirmed-goal-exit")
                    if not disputed:
                        bounds[source] = min(bounds.get(source, reading["at"]), reading["at"])

    # Keep the original event keys for the timing of a Task disagreement.
    # Several observations can carry the same Dispatch clock.
    task_inputs = []
    for key, entry in records.items():
        if entry["kind"] != "observed":
            continue
        ref = entry["ref"]
        obs = access.projected(scopes[ref], entry, records[ref], verify_proof(ctx, entry))
        if native.task_terminal(obs):
            task_inputs.append((key, facts.dispatch_key(records[ref]), obs))
        if obs["state"] == "unlinked":
            bind_terminal(statuses, coverage.binding(scopes[ref], records[ref]), obs["status"])
            if obs["task_clock"] is not None:
                # Pin the original Task field without counting it as a
                # Dispatch exit until the missing linkage is demonstrated.
                field = coverage.binding(scopes[ref], records[ref]), "task-ended"
                require(clocks.setdefault(field, obs["task_clock"]) == obs["task_clock"],
                        "conflicting-goal-clock")
            notices.append((ref, obs))
            continue
        readings = native.readings(obs, entry["at"])
        require(all(o.get("at", entry["at"]) >= records[ref]["at"] for o in readings), "invalid-goal-observation")
        bind(coverage.binding(scopes[ref], records[ref]), readings)
        sources.setdefault(ref, []).extend(readings)
    if "coverage" in ctx.config:
        workers = coverage.complete(ctx, records, ctx._handover["at"], verify_proof)
        linked = coverage.linked_ends(records, scopes, sources, workers, bind)
        for ref, readings in linked:
            sources[ref].extend(readings)
            if readings and native.task_terminal(readings[0]):
                # Historical waits are fixed in the initial inventory.
                task_inputs.append((None, facts.dispatch_key(records[ref]), readings[0]))
    if events:
        # An unaccepted snapshot cannot confer coverage. Its already checked
        # clocks, including the secondary ones, cannot disappear at review.
        cases, decisions = transfer.disputes(events, records)
        for key, event in cases.items():
            inputs = event["data"]["inputs"]
            for item in inputs.values():
                if item["kind"] != "observed":
                    continue
                raw = verify_proof(ctx, item)
                require(transfer.observation(raw) == wire(item), "wrong-goal-projection")
                claim = records.get(item["ref"]) or inputs[item["ref"]]
                scope = access.scope(ctx.config, claim, records.get(claim.get("authority")))
                obs = access.projected(scope, item, claim, raw)
                dispatch = coverage.binding(scope, claim)
                if obs["state"] == "unlinked":
                    bind_terminal(statuses, dispatch, obs["status"])
                    # A rejected registration need not have been admitted.
                    # Its Task index can only be corroborated on that binding.
                    if obs["task_clock"] is not None:
                        field = dispatch, "task-ended"
                        require(clocks.setdefault(field, obs["task_clock"]) == obs["task_clock"],
                                "conflicting-goal-clock")
                    refs = [ref for ref, domain in scopes.items() if coverage.binding(domain, records[ref]) == dispatch]
                    require(refs or key not in decisions, "unconfirmed-goal-exit")
                    if refs:
                        notices.append((refs[0], obs))
                    continue
                bind(dispatch, native.readings(obs, item["at"]),
                     disputed=True, confirmed=key in decisions)
    ctx._task_inputs = task_inputs
    ctx._pending_links = access.pending_links(scopes, records, notices, sources)
    return sources


def projected_history(ctx, ref, claim, sources, closed_at=None):
    """Keep loss cutoffs and irreversible exits distinct, regardless of batch order."""
    observations = []
    for source in sources:
        if closed_at is not None and facts.reading_at(source) > closed_at:
            continue
        observations.append(dict(source, ref=ref, at=source.get("at", claim["at"])))
    if any(obs["state"] == "active" for obs in observations):
        verify_proof(ctx, claim)
    return observations


def check_attempts(ctx, manifest, records, sources, attempts):
    closing, _ = facts.closure(records)
    readings = [o for ref, values in sources.items()
                for o in projected_history(ctx, ref, records[ref], values, closing)]
    timeline = transfer.timeline(ctx.config, manifest, records)
    transfer.verify_attempts(timeline, records, readings, attempts)
    return readings


def source_reviews(records, observations):
    """Rebuild coordinator read barriers in journal order, not in terminal-clock order."""
    pending = {}
    for obs in observations:
        row = records[obs["ref"]]
        if row["kind"] not in facts.WORK or obs.get("index_disputed"):
            continue
        key = facts.dispatch_key(row)
        if "unlinked" in obs:
            pending[key] = obs
        elif key in pending and "unlinked" in pending[key]:
            # A stale linked Task (or a copied previous end) cannot
            # corroborate an index that explicitly released both links.
            if "linkage" in obs and native.matches_index(pending[key]["unlinked"], obs["linkage"]):
                del pending[key]
        elif "disputed_index" in obs:
            pending[key] = obs
        elif "disputed_index" in pending.get(key, {}):
            continue  # Only a new, consistent cleared index can replace this hold.
        elif obs.get("reason") in WORKER_CONFLICTS and pending.get(key, {}).get("reason") not in WORKER_CONFLICTS:
            pending[key] = obs
        elif obs.get("reason") in SOURCE_CONFLICTS:
            pending.setdefault(key, obs)
        elif obs["state"] in facts.ENDED or obs["state"] == "active" or obs.get("reason") in (
                "goal-capability-revoked", "goal-worker-unavailable"):
            pending.pop(key, None)
    return pending


def review_timeline(c, records, observations, at, state):
    """An unrelated executor can make the current gap independent of a disputed source."""
    pending = source_reviews(records, observations)
    if not pending:
        return
    affected = {ref for ref, r in records.items() if facts.dispatch_key(r) in pending}
    independent = facts.replay(c, records, [o for o in observations if o["ref"] not in affected], at)
    # A dispute cannot manufacture missed notices. Keep the gaps that
    # are the same with and without the uncorroborated intervals.
    known = set(independent["gaps"])
    state["gaps"] = [gap for gap in state["gaps"] if gap in known]
    state["active"], state["waiting"], state["covered"] = (
        independent["active"], independent["waiting"], independent["covered"])
    if independent["gap_since"] == state["gap_since"]:
        return
    # Keep the previous diagnostic for a changed binding or an already
    # proven Dispatch end. Never use it to schedule, send or charge a miss.
    ends = facts.dispatch_ends(records, observations)
    if all(ends.get(k, {}).get("state") == "exited" and "unlinked" not in o for k, o in pending.items()):
        state["provisional_since"] = state["gap_since"]
    elif all(o["reason"] == "changed-goal-dispatch" for o in pending.values()):
        state["provisional_since"] = max(o["at"] for o in pending.values())
    state.update(indeterminate=True, pending_coverage=sorted(affected), gap_since=None)


def pending_subjects(c, records, waiting):
    """Trace a hold to its subject without taking evidence from the pending group."""
    known = records | waiting
    rows = list(waiting.values())
    if "audit_from" in c:
        # The same original cannot attest two roles. Include the other
        # users of a disputed proof, even under a different reference.
        proofs = {row["proof"] for row in rows}
        shared = [r for r in records.values() if r["proof"] in proofs]
        rows.extend(shared)
        grants = c.get("coverage", {}).get("work", {})
        disputed = {ref for ref, grant in grants.items() if grant["proof"] in proofs}
        # Only work referencing the unique execution binding depends on it.
        orders = {r["order"] for r in known.values() if r["kind"] == "admitted"}
        execution = (len(orders) > 1 or any(r["kind"] == "execution-bound" for r in rows)
                     or any(r["kind"] == "admitted" for r in shared))
        rows.extend(r for r in records.values() if r.get("coverage") in disputed
                    or (execution and "authority" in r))
    return [known.get(r["ref"], {}) if r["kind"] in ("observed", "released") else r for r in rows]


def checked_timeline(c, records, observations, at, disputes=(), pending_links=(), pending_inputs=None):
    state = facts.replay(c, records, observations, at)
    if "supervision" not in c:
        review_timeline(c, records, observations, at, state)
    limited = "audit_from" in c
    missing = coverage.pending(records, observations, at) if "handover" in c else []
    if missing:
        # Unobserved registrations still need their own work evidence unless
        # a confirmed permanent exit proves their entire interval empty.
        ends = facts.dispatch_ends(records, observations)
        missing = [k for k in missing if not (end := ends.get(facts.dispatch_key(records[k])))
                   or records[k]["at"] < end["at"]]
    if pending_links or ("handover" in c and "pending_coverage" in state):
        missing = sorted(set(missing).union(pending_links, state.get("pending_coverage", ())))
    if missing:
        # Never invent an end from an expired read. Keep the independently
        # known prefix and defer accounting from the first unresolved duty.
        cutoff = min(records[key]["at"] for key in missing)
        state["active"] = [key for key in state["active"] if key not in missing]
        if not state["active"] and state["plan"]["available"]:
            state["covered"] = False
        state.update(indeterminate=True, pending_coverage=missing, gap_since=None,
                     gaps=[(s, e) for s, e in state["gaps"] if e <= cutoff])
    if disputes:
        # A rejected batch is not a source of positive coverage or of missed
        # notices. Withhold the disputed suffix, never a different worker.
        state.update(indeterminate=True, pending_dispatches=sorted(disputes))
        uncertain = [(d, t) for group in disputes.values() for d, t in group.items() if t is not None]
        if uncertain:
            affected = {d for d, _ in uncertain}
            cutoff = min(t for _, t in uncertain)
            state["active"] = [ref for ref in state["active"] if facts.dispatch_key(records[ref]) not in affected]
            if not state["active"] and state["plan"]["available"]:
                state["covered"] = False
            state.update(gap_since=None, gaps=[(s, e) for s, e in state["gaps"] if e <= cutoff])
    if pending_inputs:
        # A missing peer may hide an earlier exit, recovery or effective
        # cancellation. It earns no credit and cannot erase other duties.
        subjects = pending_subjects(c, records, pending_inputs)
        affected = {facts.dispatch_key(r) for r in subjects
                    if r.get("kind") in facts.WORK or r.get("kind") == "direct"}
        cutoff = min(r.get("at", c["received_at"]) for r in subjects)
        state["active"] = [ref for ref in state["active"] if facts.dispatch_key(records[ref]) not in affected]
        state.update(indeterminate=True, covered=False, gap_since=None,
                     gaps=[(s, e) for s, e in state["gaps"] if e <= cutoff])
        if not limited:  # Limited custody lists the same keys under segment.
            state["pending_inputs"] = sorted(pending_inputs)
    return state


def handed_over(ctx, records, ref, originals):
    # A worker's own inbox does not receive another worker's worker_done.
    require(records[ref]["kind"] == "assigned", "goal-listener-unavailable")
    sources = originals.get(ref)
    require(sources, "goal-observation-unavailable")
    # Replay checks current freshness separately. A newer live display
    # cannot replace this registration's earlier, in-window witness.
    return projected_history(ctx, ref, records[ref], sources)


def witnessed_at(obs, at):
    # A coordinator's native snapshot stores the observation time on the
    # journal event. Keep the original bytes and the assignment start intact.
    if obs["state"] == "active" and "identity" in obs and "observed" not in obs:
        return dict(obs, observed=at)
    return obs


def retained(ctx, log, closed_at=None, *, originals=None):
    seen = [witnessed_at(row["data"], row["at"]) for row in events(log) if row["action"] == "observation"
            and (closed_at is None or facts.reading_at(row["data"], row["at"]) <= closed_at)]
    if "supervision" not in ctx.config:
        return seen
    # Older refreshes could copy a different progress claim's exit. It is
    # still a Dispatch-wide cutoff, never this claim's affirmative evidence.
    if originals is None:
        # The originals cannot currently distinguish copies. As with a
        # linked wake, keep the clock without a positive observation window.
        return [{k: v for k, v in o.items() if k != "fresh_until"} if o["state"] in facts.ENDED else o
                for o in seen]
    return [o for o in seen if o["state"] not in facts.ENDED or
            any(o == dict(original, ref=o["ref"]) for original in originals.get(o["ref"], ()))]


def closing_observations(ctx, log, records, closed_at):
    """Fold the sealed projections, never probe present-day liveness to reconstruct the past."""
    if ctx.config.get("supervision", {}).get("mode") != "original":
        return retained(ctx, log, closed_at)
    originals = ctx._sources if "handover" in ctx.config else projections(ctx, records)
    seen = retained(ctx, log, closed_at, originals=originals)
    for ref, sources in originals.items():
        claim = records[ref]
        if claim["kind"] != "assigned":
            continue
        for obs in projected_history(ctx, ref, claim, sources, closed_at):
            if obs not in seen:
                seen.append(obs)
    return sorted(seen, key=lambda o: (o["at"], o["state"] != "active"))


def linked_task_guard(c, claim, task, binding, known, disputed, observed):
    """Pin a Task on a proven binding before reading the inbox or worker."""
    status, clock = task["status"], task.get("completed_at")
    if status == "dispatched":
        return
    source = native.task_source(c, claim, status, clock, dispatch=task["dispatch_id"],
                                handle=task["assignee_handle"])
    if known and known != status:
        require(binding, "conflicting-goal-task-status")
        if source != disputed:
            return dict(reason="conflicting-goal-task-status", disputed_task=source)
        return
    if clock is not None:
        native.observed_end(clock, observed)
        if binding and "dispatch_clock" in binding:
            native.check_end(binding["dispatch_clock"], clock)
    if known or not binding:
        return
    if clock is None:
        return dict(reason="goal-exit-clock-unavailable", task_status=status, source=source)
    if "dispatch_clock" in binding:
        # This index alone does not corroborate a contradictory worker.
        return dict(reason="goal-task-unresolved", task_status=status, task_clock=clock, source=source)


def coordinator_indexes(ctx, log, claims, seen, bindings, finished):
    """Retain independently bound Task facts before the next fallible native call."""
    observed = [o for o in seen if o["ref"] in claims]
    pending = source_reviews(claims, observed)
    statuses, disputed = {}, {}
    for obs in observed:
        key = facts.dispatch_key(claims[obs["ref"]])
        bind_terminal(statuses, key, native.task_terminal(obs))
        if "disputed_task" in obs or "disputed_index" in obs:
            disputed[key] = obs.get("disputed_task") or obs["disputed_index"]
    try:
        rows = native.tasks(ctx)
    except READ_ERRORS as error:
        rows = error if isinstance(error, Blocked) else Blocked("goal-task-list-unavailable")
    indexed_at = now_ms()
    indexes = {}
    for ref, claim in claims.items():
        key = facts.dispatch_key(claim)
        if key in indexes or bindings.get(key, {}).get("started", claim["at"]) > claim["at"]:
            continue
        prior = pending.get(key, {}).get("unlinked")
        guard = None
        try:
            if isinstance(rows, Blocked):
                # A Task-only end has no independent Dispatch clock to
                # rely on when the original index can no longer be read.
                if rows.reason not in SOURCE_CONFLICTS and finished.get(key, {}).get("state") == "task-ended":
                    raise Blocked("goal-task-unresolved")
                raise rows
            task, cleared = native.lookup(ctx.config, rows, claim, known_handle=bindings.get(key, {}).get("handle"))
            require(cleared or not (prior or "disputed_index" in pending.get(key, {})), "goal-link-unresolved")
            previous = disputed.get(key) if key in pending else None
            if cleared:
                try:
                    notice = native.index_notice(ctx.config, claim, task, indexed_at)
                    start = bindings.get(key, {}).get("dispatch_clock")
                    if start and notice["task_clock"] is not None:
                        native.check_end(start, notice["task_clock"])
                except Blocked as error:
                    # The two cleared links still require a fresh corroborated
                    # index. A bad clock cannot pin a fictitious time forever.
                    source = native.task_source(ctx.config, claim, task["status"], task["completed_at"])
                    if source != previous:
                        guard = dict(reason=error.reason, disputed_index=source)
                    raise
                if key in statuses and notice["status"] != statuses[key]:
                    # Keep the conflicting source separate from both a pending
                    # cleared row and the Task value the ledger has accepted.
                    if notice["source"] != previous:
                        guard = dict(reason="conflicting-goal-task-status", disputed_index=notice["source"])
                    raise Blocked("conflicting-goal-task-status")
                require(not prior or native.matches_index(
                    prior, dict(index=notice["source"], status=notice["status"])), "goal-link-unresolved")
                if notice != prior:
                    guard = dict(reason="goal-link-unresolved", unlinked=notice)
            else:
                guard = linked_task_guard(ctx.config, claim, task, bindings.get(key),
                                          statuses.get(key), previous, indexed_at)
            indexes[key] = task
        except READ_ERRORS as error:
            reason = error.reason if isinstance(error, Blocked) else "wrong-goal-task"
            indexes[key] = Blocked(reason)
            if not guard and reason in SOURCE_CONFLICTS and key not in pending:
                guard = dict(reason=reason)
        if guard:
            guard.update(ref=ref, state="unknown", at=indexed_at)
            append(log, "observation", guard)
            seen.append(guard)
    return indexes, pending, statuses, indexed_at


def record_native(log, seen, prev, snapshot, readings, observed, recheck):
    """Keep the actual read. A previously known end is a cutoff, not a new witness."""
    current = readings[-1]
    if current["state"] == "unknown":
        if (prev and prev["state"] == "unknown" and prev["reason"] == current["reason"]
                and ("task_status" not in current or prev.get("task_status") == current["task_status"])):
            return
        if prev and (prev["state"] in facts.ENDED or facts.lost(prev)) and current["reason"] not in SOURCE_CONFLICTS:
            return  # Mere transport failure cannot contradict an established end.
    elif current["state"] == "active":
        if prev and (prev == witnessed_at(current, prev.get("observed")) or (facts.lost(prev) and not recheck)):
            return
    elif facts.lost(current) and "clock" not in current:
        if prev and (prev["state"] in facts.ENDED or facts.lost(prev)) and not recheck:
            return
    else:
        # A fresh confirmation must follow the pending observation in
        # journal order, even if it has the same bytes and millisecond.
        confirmation = "linkage" in current or (
            (recheck or (prev and prev["state"] == "unknown")) and not current.get("index_disputed"))
        if not confirmation and all(obs in seen for obs in readings):
            return
    # All clocks from one native read survive interruption together.
    append(log, "observation", snapshot, at=observed)
    seen.extend(witnessed_at(obs, observed) for obs in readings)


def check_listener(row, failure):
    if failure:
        reason, at = failure
        if row["at"] <= at < row["until"]:
            raise Blocked(reason, listener_at=at)


def failed_reading(ref, error, observed):
    reason = error.reason if isinstance(error, Blocked) else "native-read-unavailable"
    # The native wait ran outside the lock. The journal write may be later.
    at = error.details.get("listener_at", observed) if isinstance(error, Blocked) else observed
    return dict(ref=ref, state="lost" if reason in facts.LOSSES else "unknown", reason=reason, at=at)


def refresh(ctx, log, records, listener_error):
    """Use native originals even after the corresponding mail was read."""
    delegated = "supervision" in ctx.config
    originals = projection_error = None
    if delegated:
        try:
            originals = ctx._sources if "handover" in ctx.config else projections(ctx, records)
        except READ_ERRORS as error:
            projection_error = error
    seen = retained(ctx, log, originals=originals)
    last = {o["ref"]: o for o in seen}
    released = {r["ref"] for r in records.values() if r["kind"] == "released"}
    for ref, row in records.items():
        if (row["kind"] == "holder-wait" and ref not in released and row["blocker"] not in released
                and row["until"] > (listener_error[1] if listener_error else now_ms())
                and not (ref in last and facts.lost(last[ref]))):
            try:
                check_listener(row, listener_error)
                verify_proof(ctx, row)
                native.probe(ctx)
                reading = dict(ref=ref, state="active", at=row["at"])
            except READ_ERRORS as error:
                reading = failed_reading(ref, error, now_ms())
            if last.get(ref, {}).get("state") != reading["state"]:
                append(log, "observation", reading)
                seen.append(reading)
        if row["kind"] == "direct":
            if row["until"] <= now_ms() or (ref in last and facts.lost(last[ref])):
                continue
            if ref in released:
                continue
            try:
                current = direct.observe(ctx.config, row, verify_proof(ctx, row))
            except READ_ERRORS as error:
                reason = error.reason if isinstance(error, Blocked) else "direct-read-unavailable"
                current = dict(state="lost" if reason in facts.LOSSES else "unknown", at=now_ms(), reason=reason)
            observation = dict(current, ref=ref)
            if observation != last.get(ref):
                append(log, "observation", observation)
                seen.append(observation)
        if row["kind"] == "decision" and ref not in last and row["until"] > now_ms():
            try:
                verify_proof(ctx, row)
            except Blocked:
                loss = dict(ref=ref, state="lost", at=now_ms(), reason="missing-goal-proof")
                append(log, "observation", loss)
                seen.append(loss)
    finished = facts.dispatch_ends(records, seen)
    claims = {ref: row for ref, row in records.items() if row["kind"] in facts.WORK}
    if not claims:
        return seen
    bindings = {facts.dispatch_key(records[o["ref"]]): o for o in seen if "identity" in o and "handle" in o}
    done = None
    if not delegated:
        indexes, recheck, statuses, indexed_at = coordinator_indexes(ctx, log, claims, seen, bindings, finished)
        last = {o["ref"]: o for o in seen}
        try:
            done = native.exits(ctx, claims.values())
        except READ_ERRORS:
            pass
    identities = {facts.dispatch_key(records[o["ref"]]): o["identity"] for o in seen if "identity" in o}
    current_tasks = {}
    for ref, row in claims.items():
        prev = last.get(ref)
        dispatch = facts.dispatch_key(row)
        prior = bindings.get(dispatch, {})
        # Neither the Task fallback nor another claim's retained end can
        # prove progress before the same verified Dispatch first started.
        if prior.get("started", row["at"]) > row["at"]:
            continue
        try:
            if row["kind"] == "wait":
                check_listener(row, listener_error)
            if delegated:
                if projection_error is not None:
                    raise projection_error
                readings = handed_over(ctx, records, ref, originals)
            else:
                task = indexes[dispatch]
                if isinstance(task, Blocked):
                    raise task
                if dispatch not in current_tasks:
                    try:
                        # A live-looking Task cannot settle a pending terminal value.
                        # Its Dispatch may still independently supply a cutoff.
                        compare = task["status"] != "dispatched" or dispatch in recheck
                        current_tasks[dispatch] = native.inspect(
                            ctx, [task], done, row, known_handle=prior.get("handle"),
                            known_start=prior.get("dispatch_clock"), task_observed=indexed_at,
                            known_status=statuses.get(dispatch) if compare else None,
                            known_identity=None if dispatch in finished else prior.get("identity"))
                    except READ_ERRORS as error:
                        current_tasks[dispatch] = error
                if isinstance(current_tasks[dispatch], Exception):
                    raise current_tasks[dispatch]
                current = dict(current_tasks[dispatch], ref=ref)
                # A Task-only fallback can date an ordinary read outage.
                # It cannot settle a contradictory worker identity or Dispatch status.
                if "identity" not in current and dispatch in recheck:
                    require(recheck[dispatch]["reason"] not in WORKER_CONFLICTS,
                            "goal-observation-unavailable")
                observed = now_ms()
                if current["state"] == "active":
                    if dispatch in finished:
                        continue  # A stale live display cannot contradict a permanent exit.
                    require(dispatch not in statuses, "conflicting-goal-task-status")
                    verify_proof(ctx, row)
                    current["at"] = row["at"]
                elif current["state"] == "unknown":
                    current["at"] = observed
                else:
                    witness = indexed_at if current["state"] == "task-ended" else observed
                    current["at"] = native.observed_end(current["clock"], witness)
                    # A later worker read cannot widen the Task's whole-second
                    # witness. Preserve that bound when replaying a combined row.
                    companion = current.get("also", {}).get("task-ended")
                    if companion and native.observed_end(companion, indexed_at) < native.observed_end(companion, observed):
                        current["task_observed"] = indexed_at
                readings = native.readings(current, observed)
            for obs in readings:
                if "identity" in obs:
                    require(obs["started"] <= row["at"], "goal-before-dispatch")
                    require(identities.setdefault(dispatch, obs["identity"]) == obs["identity"],
                            "changed-goal-dispatch")
                require(row["at"] <= obs["at"] <= now_ms(), "invalid-goal-exit")
        except READ_ERRORS as error:
            observed = now_ms()
            current = failed_reading(ref, error, observed)
            readings = [current]
        if not delegated:
            record_native(log, seen, prev, current, readings, observed, dispatch in recheck)
            continue
        if len(readings) > 1:
            # The delegated originals already share a durable facts entry.
            for obs in readings:
                if obs not in seen:
                    append(log, "observation", obs)
                    seen.append(obs)
            continue
        current, = readings
        # Dispatch-wide ends constrain replay. Never journal a sibling's
        # terminal projection as if it had been observed for this claim.
        if prev:
            if facts.lost(prev) and current["state"] not in facts.ENDED and (
                    not facts.lost(current) or current["at"] >= prev["at"]):
                continue
            if current["state"] == "unknown" and prev["state"] == "unknown" and current["reason"] == prev["reason"]:
                continue
        observation = dict(current, ref=ref)
        if observation != prev:
            append(log, "observation", observation)
            seen.append(observation)
    return seen


def attributed_attempts(log, timeline, records, readings, state):
    """Associate immutable issue keys with the segments they can actually cover."""
    known, attempts = [], []
    for event in events(log):
        row = event["data"]
        if event["action"] == "observation":
            known.append(witnessed_at(row, event["at"]))
        if event["action"] != "issue":
            continue
        segment = None
        if row["level"] != "blocked":
            issued, gap = row["issued_at"], row["gap_since"]
            start = state["gap_since"]
            if start is None or issued < start:
                start = next((s for s, end in state["gaps"] if s <= issued < end), None)
            # A locally journaled attempt which actually occurred after
            # this segment's deadline already served it. An earlier issue
            # can carry over only with proof of a same-Dispatch refinement.
            local = not row.get("historical")
            timely = start is not None and issued >= start + dict(native.LEVELS)[row["level"]]
            if (local and timely) or transfer.same_gap(timeline, records, readings, issued, gap, start,
                                                       known=known if local else None):
                segment = start
        attempts.append(dict(row, segment=segment))
    return attempts


def pending(state, attempts):
    """Deduplicate across delayed corrections to the start of the same gap."""
    gap = state["gap_since"]
    if gap is None:
        return []
    spent = {a["level"] for a in attempts if a["segment"] == gap}
    return [(level, gap + offset) for level, offset in native.LEVELS
            if level not in spent and gap + offset > state.get("audit_through", 0)]


def accounted(log):
    return {r["key"] for name in ("receipt", "foreground", "rejected", "received", "suppressed")
            for r in history(log, name)}


def earlier_message(log, key, message):
    """An observed identifier constrains later attempts, never the original one."""
    for event in log.events:
        row = event["data"]
        if event["action"] == "issue" and row["key"] == key:
            break
        if event["action"] == "unknown" and row.get("message") == message:
            return True
    return False


def notice_record(key, details, reason):
    """Keep observations for comparison independently of the command verdict."""
    if details.get("delivery_conflict"):
        reason = "conflicting-delivery"
    if details.get("conflict"):
        reason = "conflicting-identifiers"
    return dict(key=key, source=details.get("source"), request=details.get("request"),
                reason=reason, **{k: details[k] for k in ("message", "echoes", "delivery") if k in details})


def pin_return(log, key, result, *, custody=None):
    """A crash at the last authority check must not let a different stdout take its place."""
    row = dict(key=key, source=result["source"], observed=result["observed"], returncode=0)
    if custody is not None:
        row["custody"] = custody
    seen = [r for r in history(log, "return-seen") if r["key"] == key]
    if seen:
        # Recovery of a direct command can add custody, never change its bytes or time.
        return len(seen) == 1 and all(row.get(k) == v for k, v in seen[0].items())
    append(log, "return-seen", row)
    return True


def return_history(log, key):
    # Only local attempts can acquire sender observations or custody copies.
    return [e["data"] for e in log.events if e["action"] in ("unknown", "return-seen")
            and e["data"]["key"] == key]


def mail_sources(log):
    """The sender's local evidence can narrow, never extend, a mailbox time window."""
    by_key = {}
    for event in log.events:
        action, row = event["action"], event["data"]
        if action == "unknown" or (action == "receipt" and row["via"] == "send"):
            by_key.setdefault(row["key"], []).append(dict(row, observed_at=event["at"]))
    return by_key


def accounting(log, state, attempts, unresolved, closed_at=None, *, rechecked=None):
    """Return private, replayable per-level facts, including missed deadlines at closure."""
    notices = {a["key"]: dict(level=a["level"], issued_at=a["issued_at"], gap_since=a["gap_since"],
                              status="unknown", due_at=(a["gap_since"] + dict(native.LEVELS)[a["level"]]
                                                        if a["level"] != "blocked" else None)) for a in attempts}
    for a in attempts:
        if a.get("historical"):
            notices[a["key"]]["historical"] = True
    for e in events(log):
        name, row = e["action"], e["data"]
        if name not in ("foreground", "unknown", "rejected", "receipt", "received", "handled", "suppressed"):
            continue
        if name == "receipt" and rechecked:
            row = rechecked.get(row["key"], row)
        n = notices[row["key"]]
        n[name] = dict(row, observed_at=e["at"])
        if name == "unknown" and "receipt" in n:
            continue  # A later comparison cannot replace the receipt. Unresolved keys take precedence below.
        n["status"] = name
        if name == "receipt":
            n["status"] = "inbox" if row["via"] == "inbox" else "queued" if row.get("queued") else "accepted"
    for key in unresolved:
        notices[key]["status"] = "unknown"  # Preserve the original event, not its disputed conclusion.
    gaps = list(state["gaps"])
    if closed_at is not None and state["gap_since"] is not None:
        gaps.append((state["gap_since"], closed_at))
    missed = [dict(level=level, gap_since=start, due_at=start + delay, ended_at=end)
              for start, end in gaps for level, delay in native.LEVELS
              if start + delay < end and not any(a["level"] == level and a["segment"] == start
                                                  and a["issued_at"] < end
                                                  and notices[a["key"]]["status"] != "suppressed"
                                                  for a in attempts)]
    if closed_at is None and state["gap_since"] is not None and "audit_through" in state:
        start, cutoff = state["gap_since"], state["audit_through"]
        missed.extend(dict(level=level, gap_since=start, due_at=start + delay, ended_at=None,
                           audit_through=cutoff) for level, delay in native.LEVELS
                      if start + delay <= cutoff and not any(
                          a["level"] == level and a["segment"] == start and a["issued_at"] <= cutoff
                          for a in attempts))
    return dict(notices=notices, missed=missed, unresolved=unresolved,
                rejected=sorted(k for k, n in notices.items() if n["status"] == "rejected"))


def due(state, attempts, at):
    for level, deadline in pending(state, attempts):
        if at >= deadline:
            return level, state["gap_since"]
    if "segment" in state:
        return None  # No additional authority to issue guidance on the limited path.
    # Guidance is scoped to a newly evidenced blocker, even while another
    # executor is working. An owner reminder in the same check already covers it.
    advised = {ref for a in attempts if a["level"] != "origin" and not a.get("historical")
               for ref in a["plan"]["blocked"]}
    new = state["plan"]["blocked"].keys() - advised - set(state.get("historical_blocks", ()))
    if new and state["plan"]["available"]:
        return "blocked", sorted(new)
    return None


def summary(state):
    # Keep identities, evidence and dispatch keys out of the CLI response.
    keys = ("closed", "can_return", "gap_since", "covered", "indeterminate", "next_at", "issued", "foreground", "wake")
    result = {k: state[k] for k in keys if k in state}
    if state.get("pending_dispatches"):
        result["pending_dispatches"] = len(state["pending_dispatches"])
    if state.get("pending_inputs"):
        result["pending_inputs"] = len(state["pending_inputs"])
    if "segment" in state:
        result["segment"] = {k: state["segment"][k] for k in
                             ("mode", "unverified", "verified_from", "through", "pending")}
    result.update(unknown_notices=len(state["unresolved"]), refused_notices=len(state["rejected"]),
                  missed=[item["level"] for item in state["missed"]])
    if state["closed"] is None:
        plan = state["plan"]
        result.update(available=plan["available"], recovery=plan["recovery"],
                      blocked=[{k: v[k] for k in ("stage", "condition", "reason")}
                               for v in plan["blocked"].values()])
    return result


class Goal:
    """Only the trusted custodian passes independently pinned originals, never a wake payload."""

    def __init__(self, root, anchor):
        self.root, self.anchor = Path(root), digest(anchor)
        self.cancel = self.root / "cancelled.original"
        require(self.root.is_absolute() and self.root.resolve(strict=True) == self.root
                and not self.root.is_relative_to(ROOT.parent.parent), "unsafe-goal-root")
        self.last = None
        self.config = frame(raw_file(self.root / "mandate.json"))
        facts.mandate(self.config)
        self.verify()

    def verify(self, *, sample=None):
        c = self.config
        raw, original = raw_file(self.root / "mandate.json"), raw_file(self.root / "original")
        require(directory(self.root) == c["location"] and sha256(raw) == self.anchor and frame(raw) == c
                and original and sha256(original) == digest(c["goal"])
                and c["received_at"] <= (verified_at := now_ms()), "wrong-goal-mandate")
        # Only the intake caller owns a serial batch window. Give it this
        # exact read, without moving the mandate checks or taking a new one.
        if sample is not None:
            sample(verified_at)
        if "origin_route" in c:
            routing.verify_mapping(self, verify_proof)
        for grant in c.get("coverage", {}).get("work", {}).values():
            verify_proof(self, grant)

    @contextmanager
    def journal(self, role="observer", *, importing=None, readonly=False):
        # Serialize creation, observations, final recheck and at most one send.
        # Never hold either lock while waiting for a future wake.
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.verify()
            access.bind(self, role, now_ms)
            path = self.root / "continuity"
            create = not path.exists()
            require(not create or importing or "handover" not in self.config, "missing-goal-handover")
            if create and importing:
                require(importing["at"] <= now_ms() < importing["until"], "expired-goal-handover")
            marker = self.root / "enrolled"
            require(not create or not marker.exists(), "missing-goal-history")
            require(not create or role == "observer", "missing-goal-history")
            with locked(path, create=create) as log:
                if create:
                    append(log, "entrusted", self.anchor)
                first = log.events[0]
                require(first["action"] == "entrusted" and first["data"] == self.anchor
                        and log.events[-1]["at"] <= now_ms(), "wrong-goal-history")
                if "handover" in self.config:
                    self._entry = transfer.reopen(self, log.events, verify_proof)
                    if self._entry is None:
                        require(importing, "missing-goal-handover")
                        self._handover = importing
                    else:
                        self._handover = self._entry["data"]["manifest"]
                        require(not importing or self._handover == importing, "wrong-goal-handover")
                        if "segment" in self._handover:
                            self._recovery = segment.originals(self, self._entry["data"], verify_proof, log.events)
                if readonly:
                    require(raw_file(marker) == fingerprint(first).encode(), "missing-goal-history")
                else:
                    put(marker, fingerprint(first).encode())
                self._journal = log
                try:
                    yield log
                finally:
                    del self._journal
        except BlockingIOError:
            raise Blocked("goal-busy") from None
        finally:
            os.close(fd)

    def handover(self, expected, raw, *, originals, observations=(), attempts=()):
        """Import once under the observer's own grant, without issuing anything."""
        return self._import(expected, raw, originals, observations, attempts, limited=False)

    def handover_segment(self, expected, raw, *, originals, observations, attempts=()):
        """Explicitly limited history on the same original holder. Never a second enrollment."""
        return self._import(expected, raw, originals, observations, attempts, limited=True)

    def _import(self, expected, raw, originals, observations, attempts, *, limited):
        m = transfer.batch(self, expected, raw, originals, observations, attempts, limited=limited)
        verify_proof(self, m)
        with self.journal(importing=m) as log:
            if self._entry is None:
                require(m["at"] <= now_ms() < m["until"], "expired-goal-handover")
                records = self.ingest(log, transfer.entries(self.root, originals, observations), initial=True)
                sources = projections(self, records)
                require(not self._pending_links, "goal-link-unresolved")
                require(not facts.progress_conflicts(records, sources)[0], "closed-goal-dispatch")
                rows = [transfer.prior(self.config, r, m["at"]) for r in attempts]
                for row in rows:
                    verify_proof(self, row)
                readings = check_attempts(self, m, records, sources, rows)
                data = dict(manifest=m, records=records, attempts=rows)
                if limited:
                    self._recovery = segment.originals(self, data, verify_proof)
                    segment.recovery(transfer.timeline(self.config, m, records), self._recovery, records, readings)
                access.bind(self, "observer", now_ms)
                transfer.holder(self, raw)
                if "origin_route" in self.config:
                    require(self.config["origin_route"]["at"] <= m["at"], "wrong-goal-route-window")
                    data["route"] = self.route_snapshot(log)
                    if limited:
                        review = self._review
                        segment.current(segment.status(self.config, m, ()), review, now_ms())
                        require(review["head"] == m["head"] and review["prompt"] is None, "wrong-goal-review")
                cutoff = now_ms()
                require("route" not in data or cutoff < data["route"]["until"], "expired-goal-route")
                require(m["at"] <= cutoff < m["until"], "expired-goal-handover")
                transfer.coverage(records, sources, m["at"], cutoff)
                require(not coverage.pending(records, readings, cutoff)
                        and not facts.pending_terminals(records, readings, cutoff), "incomplete-goal-coverage")
                append(log, "handover", data, at=cutoff)
                self._entry = log.events[-1]
            else:
                self.ingest(log, ())
            entry = self._entry
            result = dict(head=fingerprint(entry), holder=m["holder"], cutoff=entry["at"])
            if limited:
                # This is the immutable import receipt, never the current dispatch permission.
                result["segment"] = segment.status(self.config, m, ())
            return result

    def segment_status(self):
        """Read-only custody cursor. It cannot certify completeness or authorize a prompt."""
        require("origin_route" in self.config, "wrong-goal-segment")
        with self.journal(readonly=True) as log:
            require("segment" in self._handover, "wrong-goal-segment")
            return self.position(log)

    def position(self, log):
        return segment.status(self.config, self._handover, log.events, retired_views=self._recovery.get("retired", ()))

    def reconcile_segment(self):
        """Record an independent disposition. Never issue or amend a business fact here."""
        require("origin_route" in self.config, "wrong-goal-segment")
        with self.journal() as log:
            require("segment" in self._handover, "wrong-goal-segment")
            self.ingest(log, ())
            route = self.route_snapshot(log)
            access.bind(self, "observer", now_ms)
            transfer.holder(self, wire(self._handover))
            require(self.route_snapshot(log) == route, "changed-goal-route")
            ruling = segment.ruling(self, self._handover, log.events, self._review, now_ms(), verify_proof)
            at = now_ms()
            require(at < route["until"], "expired-goal-route")
            append(log, "segment-reconciled", ruling, at=at)
            return self.position(log)

    def candidates(self, records, originals, closed_at, observed):
        """Check envelope and scope only. These rows are not yet facts."""
        batch = {}
        for ref, raw in originals:
            try:
                if sha256(raw) != digest(ref) or ref in records:
                    continue
                row = frame(raw)
                facts.validate(self.config, row, observed)
                if closed_at is None or row["kind"] in ("notice-result", "observed", "released", "dispatch-reviewed"):
                    batch[ref] = row
            except READ_ERRORS:
                # An unrelated or malformed input has no authority over the
                # holder. The strict ingestion pass below still rejects it.
                continue
        return batch

    def stage_inputs(self, log, records, batch):
        # Write ahead of proof I/O and joint validation. A failed check
        # must not leave the preceding per-prompt review usable on reopen.
        waiting, excluded, _, _ = segment.checkpoints(self._handover, log.events)
        groups = segment.presentations(log.events, waiting)
        eligible = {k: batch[k] for k in segment.scoped(self.config, records, batch) if k not in excluded}
        if "segment" not in self._handover:
            # Check scope with the whole batch (including any authority).
            # A disposition or lookup has its own existing hold. Historical
            # waits form a closed inventory at the original import.
            effects = (facts.HOLDS - {"historical-wait"}) | facts.CLOSED | {"observed", "released", "stage-done"}
            eligible = {k: r for k, r in eligible.items() if r["kind"] in effects}
        # Preserve the actual joint presentation, not just its unseen delta.
        # A duplicate cannot move the cursor. A newly witnessed link must.
        if eligible and not any(eligible.keys() <= group for group in groups):
            append(log, "segment-input", eligible)
        partial = {k for group in groups if not group <= batch.keys() for k in group.intersection(batch)}
        return waiting, excluded.intersection(batch), partial

    def verify_dispositions(self, log, records):
        decisions = {key: row for key, row in records.items() if row["kind"] == "dispatch-reviewed"}
        if not decisions:
            return
        m = wire(self._handover)
        reserved = segment.custody_keys(self, self._handover, verify_proof)
        reserved.update(segment.record_keys(self, records, verify_proof))
        # A pending original is not a fact, but it cannot independently
        # certify an exit. Require it only for decisions at or after it.
        outstanding = set(decisions)
        for entry in log.events:
            reserved.update(segment.control_keys(entry))
            if entry["action"] == "facts":
                outstanding.difference_update(entry["data"])
            if outstanding and entry["action"] == "segment-input":
                reserved.update(segment.record_keys(self, entry["data"], verify_proof, pending=True))
            if isinstance(entry["data"], dict) and "route" in entry["data"]:
                controls, _ = segment.route_controls(self, entry["data"]["route"], verify_proof)
                reserved.update(controls)
            if entry["action"] == "dispatch-conflict":
                inputs = entry["data"]["inputs"]
                for key, source in inputs.items():
                    require(sha256(wire(source)) == key, "wrong-goal-original")
                    verify_proof(self, source)
                reserved.update(segment.record_keys(self, inputs, verify_proof))
        for row in decisions.values():
            raw = verify_proof(self, row)
            proof = digest(fields(frame(raw), "kind manifest ref at proof")["proof"])
            expected = transfer.dispatch_review(self.config, m, ref=row["ref"], at=row["at"], proof=proof)
            require(expected == raw and proof not in reserved, "wrong-goal-review")
            identities = segment.output_keys(verify_proof(self, dict(proof=proof)))
            require(identities.isdisjoint(reserved), "reused-goal-proof")
            reserved.update(identities)

    def history_evidence(self, sources, row, closing, initial):
        claim = sources.get(row["ref"])
        allowed = facts.WORK if row["kind"] == "observed" else facts.HOLDS
        require(claim and claim["kind"] in allowed and claim["at"] <= closing
                and (initial or claim["kind"] != "historical-wait"), "wrong-goal-history")
        scope = facts.check_reference(self.config, sources, row)
        if row["kind"] == "released":
            require(not facts.after_close(row, closing), "post-close-goal-event")
            proof = verify_proof(self, row)
            if claim["kind"] == "direct":
                direct.check_exit(verify_proof(self, claim), row, proof)
        else:
            obs = access.projected(scope, row, claim, verify_proof(self, row))
            require(not facts.after_close(row, closing, native.readings(obs, row["at"])), "post-close-goal-event")

    def additions(self, records, originals, closed_at, observed, initial):
        # Resolve the authorized subjects and the cut before their evidence,
        # even when the corresponding originals arrive in reverse order.
        added, evidence = {}, {}
        for anchor, raw in originals:
            require(sha256(raw) == digest(anchor), "wrong-goal-original")
            if anchor in records:
                continue
            row = frame(raw)
            if row["kind"] in ("observed", "released"):
                evidence[anchor] = row
                continue
            if closed_at is not None and row["kind"] not in ("notice-result", "dispatch-reviewed"):
                continue
            facts.validate(self.config, row, observed)
            proof = verify_proof(self, row)
            if row["kind"] == "dispatch-reviewed":
                require(not initial, "wrong-goal-review")
            if row["kind"] == "direct":
                direct.validate(self.config, row, proof)
            if row["kind"] == "holder-wait":
                require(row["holder"] == self.config["handover"]["holder"], "wrong-goal-holder")
            if self.config.get("supervision", {}).get("mode") == "receipt-test":
                require(row["kind"] == "cancelled", "invalid-receipt-probe")
            added[anchor] = row
        closing = closed_at if closed_at is not None else facts.closure(added)[0]
        if closing is not None:
            for key, row in list(added.items()):
                if facts.after_close(row, closing):
                    require(not initial, "post-close-goal-event")
                    del added[key]
        if not evidence:
            return added, None
        sources = records | added if closing is not None else None
        rejected = None
        for key, row in evidence.items():
            try:
                facts.validate(self.config, row, observed)
                require(self.config.get("supervision", {}).get("mode") != "receipt-test", "invalid-receipt-probe")
                if closing is None:
                    verify_proof(self, row)
                else:
                    self.history_evidence(sources, row, closing, initial)
            except READ_ERRORS as error:
                if initial or closing is None:
                    raise  # A committed first inventory is indivisible.
                # A malformed supporting projection can fail while decoding
                # its nested fields. No write has been attempted in this loop.
                rejected = rejected or (error if isinstance(error, Blocked) else Blocked("goal-read-unavailable"))
                continue
            added[key] = row
        if closing is not None and not initial:
            # Check every eligible supplement against the frozen subjects
            # and its peers. Never choose between two uses by arrival order.
            uses = facts.proof_uses(self.config, (records | added).values())
            for key in evidence.keys() & added.keys():
                if uses[added[key]["proof"]] != 1:
                    del added[key]
                    rejected = rejected or Blocked("reused-goal-proof")
        return added, rejected

    def validate_changes(self, log, records, added, waiting, initial):
        """Read-only joint checks. Return a new dispute for the caller to journal."""
        if added and not initial and "handover" in self.config and "segment" in self._handover:
            segment.check_records(self, self._recovery, added, verify_proof)
            segment.check_peers(waiting, added)
        if added and "handover" not in self.config:
            # Handover rechecks all persisted proofs on open. A direct
            # ledger must also verify the prior grant used by a new result.
            if any(r["kind"] == "entity-accepted" for r in added.values()):
                for grant in records.values():
                    if grant["kind"] == "verifier-bound":
                        verify_proof(self, grant)
            # Direct observation has no projected batch with which to
            # refine this bound. Handover checks the complete set below.
            ended = facts.dispatch_ends(records, history(log, "observation"))
            for row in added.values():
                dispatch = facts.dispatch_key(row)
                if dispatch in ended:
                    require(row["at"] < ended[dispatch]["at"], "closed-goal-dispatch")
        if added:
            records = records | added
        # Reopening an older journal must not ratify a conflicting verifier.
        facts.cross_check(self.config, records)
        if added:
            if any(row["kind"] == "notice-result" for row in added.values()):
                require(not initial, "wrong-goal-attempt")
                messages = {r["message"] for r in history(log, "receipt") + history(log, "received")}
                transfer.readback(self.config, self._entry["data"], added, messages)
                resolved = {r["ref"] for r in records.values() if r["kind"] == "notice-result"}
                require(len(resolved) == sum(r["kind"] == "notice-result" for r in records.values()),
                        "conflicting-goal-attempt")
            for row in records.values():
                if row["kind"] == "released" and records.get(row["ref"], {}).get("kind") == "direct":
                    direct.check_exit(verify_proof(self, records[row["ref"]]), row, verify_proof(self, row))
        self._disputes = {}
        self._pending_links = []
        self._pending_inputs = {}
        self._reviewed_dispatch = any(r["kind"] == "dispatch-reviewed" for r in added.values())
        if not initial:
            # A wait, decision or release can change the historical timeline
            # without adding an observed row. Recheck imports on reopen, too.
            first = self._entry["data"] if "handover" in self.config else None
            if first or any(row["kind"] == "observed" for row in added.values()):
                sources = projections(self, records, events=log.events if first else ())
                self._sources = sources
                if first:
                    new, rejected, self._disputes = transfer.adjudicate(log.events, records, sources, added)
                    if new:
                        affected = {facts.dispatch_key(pair["claim"]) for pair in new.values()}
                        inputs = {key: r for key, r in added.items()
                                  if facts.dispatch_key(records[r["ref"]] if r["kind"] == "observed" else r)
                                  in affected}
                        return dict(conflicts=new, inputs=inputs)
                    require(not rejected, "closed-goal-dispatch")
                    self.verify_dispositions(log, records)
                if first and first["attempts"]:
                    check_attempts(self, first["manifest"], records, sources, first["attempts"])

    def independent_stop(self, log, records, batch, observed, waiting, blocked):
        """Only an explicitly submitted stop and its required authority may stand alone."""
        stops = {k: r for k, r in batch.items() if r["kind"] in facts.CLOSED}
        if not stops:
            return {}
        grants = {k: r for k, r in batch.items() if r["kind"] == "verifier-bound"}
        if "verifier" in self.config or any(r["kind"] == "verifier-bound" for r in records.values()):
            grants = {}
        submitted = waiting | batch
        uses = facts.proof_uses(self.config, (records | submitted).values())
        confirmed = []
        for key, row in stops.items():
            unit = {key: row}
            if row["kind"] == "entity-accepted" and grants:
                # Do not choose a new verifier from mutually exclusive
                # role assignments. A previously pinned verifier stays fixed.
                if any(r["kind"] == "execution-bound" and r["coordinator"] == row["by"]
                       and r["at"] <= row["at"] for r in submitted.values()):
                    continue
                unit.update(grants)
            if blocked.intersection(unit) or any(uses[r["proof"]] != 1 for r in unit.values()):
                continue
            try:
                added, _ = self.additions(records, [(k, wire(r)) for k, r in unit.items()], None, observed, False)
                if not self.validate_changes(log, records, added, waiting, False):
                    confirmed.append((row["at"], added))
            except READ_ERRORS:
                continue  # The original rejection still applies.
        # Match additions' effective cut, including all same-time originals.
        # A later outcome cannot introduce a new verifier after the cut.
        cut = min((at for at, _ in confirmed), default=None)
        return {k: r for at, rows in confirmed if at == cut for k, r in rows.items()}

    def ingest(self, log, originals, *, initial=False):
        records = {k: v for batch in history(log, "facts") for k, v in batch.items()}
        closed_at, stop = facts.closure(records)
        if stop and originals:
            verify_proof(self, records[stop])
        imported = not initial and "handover" in self.config
        observed = now_ms()
        waiting, excluded, partial = {}, set(), set()
        if imported and originals:
            batch = self.candidates(records, originals, closed_at, observed)
            waiting, excluded, partial = self.stage_inputs(log, records, batch)
        dispute = isolated = None
        try:
            require(not excluded, "excluded-goal-input")
            if partial:
                # An interrupted presentation is never proof. Only an
                # explicitly resubmitted, independently verified stop can
                # be separated from its outstanding peers.
                isolated = self.independent_stop(log, records, batch, observed, waiting, excluded)
                require(partial <= isolated.keys(), "incomplete-goal-resubmission")
            added, rejected_evidence = self.additions(records, originals, closed_at, observed, initial)
            dispute = self.validate_changes(log, records, added, waiting, initial)
            require(not dispute, "closed-goal-dispatch")
        except READ_ERRORS:
            # No append is inside the validation attempt. A lost write
            # response always goes back to the original journal, never here.
            if dispute:
                append(log, "dispatch-conflict", dispute)
                isolated = None
            if not initial and not stop and originals:
                if not imported:
                    batch = self.candidates(records, originals, closed_at, observed)
                if isolated is None:
                    isolated = self.independent_stop(log, records, batch, observed, waiting, excluded)
                if isolated:
                    append(log, "facts", isolated)
            raise
        records.update(added)
        if not initial and added:
            append(log, "facts", added)
        if imported:
            waiting = segment.checkpoints(self._handover, log.events)[0]
            # Limited custody needs an explicit ruling even on a frozen field.
            if "segment" not in self._handover:
                waiting = segment.pending_full(self, waiting, records, self._sources, verify_proof, log.events)
            self._pending_inputs = waiting
        # Never roll back a verified stop because of an inadmissible
        # supplement. Only the jointly validated originals became facts.
        if rejected_evidence:
            raise rejected_evidence
        return records

    def retain_cancel(self, originals):
        # A second authorized caller cannot take the journal lock across an
        # in-flight send. Retain an independently verifiable stop without
        # acknowledging it, replacing another fact, or borrowing a sender.
        for anchor, raw in originals:
            require(sha256(raw) == digest(anchor), "wrong-goal-original")
            row = frame(raw)
            if row["kind"] != "cancelled":
                continue
            self.verify()
            access.bind(self, "observer", now_ms)
            facts.validate(self.config, row, now_ms())
            verify_proof(self, row)
            put(self.cancel, raw)

    def before_send(self):
        # This is the last local observation, not a transaction with Orca.
        grant = self.config.get("supervision")
        if "handover" in self.config:
            try:
                self.verify()
                log = self._journal
                first = transfer.reopen(self, log.events, verify_proof)
                require(first == self._entry, "wrong-goal-history")
                if "segment" in self._handover:
                    evidence = segment.originals(self, first["data"], verify_proof, log.events)
                    if "retired" not in evidence:
                        segment.review_history(self, self._handover, log.events, verify_proof)
                self.ingest(log, ())
                require(not (self._pending_inputs or self._disputes or self._pending_links),
                        "goal-send-suppressed")
            except READ_ERRORS:
                raise Blocked("goal-send-suppressed") from None
        if os.path.lexists(self.cancel) or (grant and now_ms() >= grant["until"]):
            raise Blocked("goal-send-suppressed")

    def confirm_revocation(self, log, claim, *, legacy=False):
        routing.revocation(self, claim, now_ms)
        try:
            verify_proof(self, claim)
        except (Blocked, OSError):
            return  # A second, independently provable withdrawal can still close the route.
        # Old ledgers already have the terminal label, but not a proof
        # check. Preserve that label verbatim and record verification once.
        append(log, "route-revocation-verified" if legacy else "route-revoked", claim)
        raise Blocked("revoked-goal-route")

    def route_snapshot(self, log):
        """Persist independent evidence before any fallible operation can discard it."""
        pending, legacy = routing.withdrawals(log.events)
        for claim in pending:
            self.confirm_revocation(log, claim, legacy=claim in legacy)
        try:
            row = routing.witness(self, now_ms, verify_proof)
        except Blocked as error:
            if error.reason == "unconfirmed-goal-revocation":
                claim = error.details["revocation"]
                if claim not in pending:
                    append(log, "route-revocation-pending", claim)
                    self.confirm_revocation(log, claim)
            raise
        try:
            change = routing.transition(log.events, row)
        except Blocked as error:
            # A genuine, superseded comparison is still an old source. It
            # must never lower the watermark or count as permission to send.
            if (error.reason == "stale-goal-route" and "segment" in self._handover
                    and not any(isinstance(e["data"], dict) and e["data"].get("route") == row
                                for e in log.events)):
                append(log, "route-stale", dict(route=row))
            raise
        if change:
            append(log, change, dict(route=row))
            require(change == "route-seen", "conflicting-goal-route")
        require(not pending, "unconfirmed-goal-revocation")
        require(row["at"] <= now_ms() < row["until"], "expired-goal-route")
        if "segment" in self._handover:
            self._review = segment.authorized(self, self._handover, row, verify_proof)
        return row

    def check_attempt_route(self, attempt):
        role = access.destination_role(attempt["level"])
        destination, sender = access.route(self.config, attempt["level"])
        require(access.issued_for(self.config, attempt, role) and attempt["to"] == destination
                and all(attempt[k] == v for k, v in sender.items()), "wrong-goal-route")

    def routed_send(self, log, attempt):
        submitted = None
        self.check_attempt_route(attempt)

        def guard():
            nonlocal submitted
            try:
                access.bind(self, "observer", now_ms)
                self.before_send()
                require(self.route_snapshot(log) == attempt["route"], "changed-goal-route")
                submitted = now_ms()
                require(attempt["issued_at"] <= submitted < attempt["route"]["until"],
                        "expired-goal-route")
            except READ_ERRORS:
                raise Blocked("goal-send-suppressed") from None
            append(log, "submitted", dict(key=attempt["key"], at=submitted), at=submitted)
            self.before_send()
            try:
                require(self.route_snapshot(log) == attempt["route"] and not os.path.lexists(self.cancel)
                        and submitted <= now_ms() < attempt["route"]["until"], "goal-send-suppressed")
            except READ_ERRORS:
                raise Blocked("goal-send-suppressed") from None

        reply = native.notify(self, attempt, guard=guard)
        observed = now_ms()
        if not reply.stdout:
            raise Blocked("goal-notice-unknown", source=sha256(b""), empty=True)
        try:
            result = routing.result(self.config, attempt, reply, submitted, observed)
        except Blocked as error:
            code = getattr(reply, "returncode", None)
            error.details.update(returncode=code if type(code) is int else None, observed=observed)
            raise
        return result, reply.stdout

    def check_request_access(self, log, attempt):
        # Admission to the journal predates ingestion and possibly other
        # reads. Check this observer and the current lease at each lookup.
        access.bind(self, "observer", now_ms)
        self.verify()
        if "handover" in self.config:
            transfer.holder(self, wire(self._handover))
        if "origin_route" in self.config:
            self.check_attempt_route(attempt)
            self.route_snapshot(log)

    def original_status(self, log, attempt, row):
        key, request = attempt["key"], row["request"]
        if "origin_route" in self.config:
            # Recovery can constrain the original command, never grant or
            # redirect a lookup, even after an interrupted receipt.
            _, _, known = self.send_history(log, key)
            identifiers = dict(request=request)
            if "message" in row:
                identifiers["id"] = row["message"]
            require(routing.same_observation(known) and native.agrees_with(identifiers, known)
                    and not self.reused(log, key, row),
                    "conflicting-goal-receipt")
        self.check_request_access(log, attempt)
        try:
            status = dict(native.request_status(self, request, message=row.get("message")), key=key)
        except READ_ERRORS:
            status = None  # An inconclusive query does not rule out an independent inbox read.
        self.check_request_access(log, attempt)
        return status

    def check_local_mail(self, row, at, attempt, known):
        """Recheck old coordinator and recipient records without rewriting a receipt."""
        if row.get("via") == "inbox" and "clock" not in row:
            # Old inbox receipts retained only the fingerprint. A different
            # or newly created row cannot justify that earlier observation.
            current, _ = native.reconcile(self, attempt, now_ms, known, original_at=at)
            require(all(row[k] == current[k] for k in ("source", "message")), "conflicting-goal-receipt")
            return
        native.check_mail_time(row["clock"], attempt["issued_at"], at, known=known)

    def resolve(self, log, attempts, checked, *, rechecked=None):
        receipts = accounted(log)
        sources = mail_sources(log) if "origin_route" not in self.config else {}
        # Only the original command can supply a queryable request id.
        unknown = {r["key"]: r for r in history(log, "unknown") if "custody" not in r}
        prior = {r["key"]: r for r in history(log, "request-status")}
        for a in attempts:
            key = a["key"]
            if key in checked or key in receipts or a.get("historical"):
                continue
            checked.add(key)
            row = unknown.get(key, {})
            if row.get("request"):
                # Even "absent" does not prove a send never happened. The
                # original request is advisory, never a license to retry.
                try:
                    status = self.original_status(log, a, row)
                except READ_ERRORS:
                    continue  # A changed caller cannot consult the original inbox either.
                if status and status != prior.get(key):
                    append(log, "request-status", status)
            if "supervision" in self.config:
                continue  # Only the original coordinator reads its Run inbox.
            try:
                result, observed = native.reconcile(self, a, now_ms, sources.get(key, ()))
            except READ_ERRORS:
                continue
            if not self.reused(log, key, result):
                append(log, "receipt", dict(result, key=key), at=observed)
                receipts.add(key)
        pending = {a["key"] for a in attempts} - receipts
        # Reopening an older mapped journal must not release the next level
        # on a disputed send. Only inspect the sender's own retained bytes.
        if "origin_route" in self.config:
            for row in history(log, "receipt"):
                if "mail" in row:
                    try:
                        current = self.checked_receipt(log, row, observer=True)
                        if rechecked is not None:
                            rechecked[row["key"]] = current
                    except READ_ERRORS:
                        pending.add(row["key"])
        else:
            local = {a["key"]: a for a in attempts if not a.get("historical")}
            for event in log.events:
                action, row = event["action"], event["data"]
                if action == "received" or (action == "receipt" and row["via"] == "inbox"):
                    key = row["key"]
                    try:
                        self.check_local_mail(row, row.get("at", event["at"]), local[key], sources.get(key, ()))
                    except READ_ERRORS:
                        pending.add(key)
        return sorted(pending)

    def issue(self, log, state, action, checked):
        level, scope = action
        c = self.config
        recipient, sender = access.route(c, level)
        key = fingerprint([c["goal"], level, scope])
        self.verify()
        access.bind(self, "observer", now_ms)
        if "origin_route" in c:
            require(not any(a["key"] == key for a in history(log, "issue")), "conflicting-goal-attempt")
            sender["route"] = self.route_snapshot(log)
            if "segment" in self._handover:
                review = self._review
                segment.current(self.position(log), review, now_ms())
                segment.check_prompt(c, review, level, scope)
        attempt = dict(level=level, key=key, goal=c["goal"], to=recipient, issued_at=now_ms(), plan=state["plan"],
                       gap_since=state["gap_since"], **sender)
        if level == "blocked" and "handover" in c:
            attempt["scope"] = scope
        if sender:
            require(attempt["issued_at"] < c["supervision"]["until"], "expired-goal-delegation")
        if "route" in attempt:
            require(attempt["issued_at"] < attempt["route"]["until"], "expired-goal-route")
        append(log, "issue", attempt, at=attempt["issued_at"] if "route" in attempt else None)
        checked.add(key)
        if recipient == c["coordinator"]:
            # The waiting foreground caller is the addressee. Return the prompt
            # directly, with no claim of a delivered message or a second Run.
            append(log, "foreground", dict(key=key))
            return level
        try:
            if "route" in attempt:
                result, raw = self.routed_send(log, attempt)
            else:
                result = native.notify(self, attempt)
        except READ_ERRORS as error:
            if isinstance(error, Blocked) and error.reason == "goal-send-suppressed":
                append(log, "suppressed", dict(key=key))
                return level
            details = error.details if isinstance(error, Blocked) else {}
            rejected = isinstance(error, Blocked) and error.reason == "goal-notice-rejected"
            row = notice_record(key, details, details.get("reason_code") if rejected else "send-unconfirmed")
            if "route" in attempt:
                row.update({k: details[k] for k in ("observed", "returncode", "empty", "prefix_bytes") if k in details})
            append(log, "rejected" if rejected else "unknown", row)
            return level
        if "route" in attempt:
            # An uncertain journal write must propagate. It is not a failed native send.
            require(pin_return(log, key, result), "wrong-goal-send-proof")
            try:
                routing.retain(self, raw)
                result["route"] = self.route_snapshot(log)
            except READ_ERRORS:
                _, _, _, details = native.send_evidence(raw, (c, attempt))
                row = notice_record(key, details, "send-unconfirmed")
                append(log, "unknown", dict(row, observed=result["observed"], returncode=0))
                return level
        if self.reused(log, key, result):
            row = notice_record(key, result, "reused-message")
            if "route" in attempt:
                row["observed"] = result["observed"]
            append(log, "unknown", row)
        else:
            append(log, "receipt", dict(result, key=key))
        return level

    def reused(self, log, key, result):
        prior = history(log, "receipt") + history(log, "received")
        if "origin_route" in self.config:
            prior += history(log, "rejected")
            if any(r.get("request") == result["request"] for r in prior):
                return True
            # An unconfirmed command can have a request id without a message id.
            if "message" not in result:
                return False
        return (any(r.get("message") == result["message"] for r in prior)
                or earlier_message(log, key, result["message"]))

    def segment_review(self, log, timeline, records, observations, state):
        """A changed ledger, even a late original, needs fresh independent coverage."""
        m = self._handover
        status = state["segment"] = self.position(log)
        try:
            segment.recovery(timeline, self._recovery, records, observations)
            self.route_snapshot(log)
            if "retired" not in self._recovery:
                segment.review_history(self, m, log.events, verify_proof)
            review = self._review
            require(not state["indeterminate"], "incomplete-goal-coverage")
            segment.current(status, review, now_ms())
            return review
        except READ_ERRORS:
            # checked_timeline already withheld affected duties. Independent
            # work is diagnostic only, never evidence of a gap or permission.
            state.update(indeterminate=True, covered=False, gap_since=None, gaps=[])
            return None

    def tick(self, event, originals, checked, listener_error):
        with self.journal() as log:
            if os.path.lexists(self.cancel):
                raw = raw_file(self.cancel)
                require(frame(raw)["kind"] == "cancelled", "invalid-goal-stop")
                originals = (*originals, (sha256(raw), raw))
            records = self.ingest(log, originals)
            timeline = self.config
            if "handover" in self.config:
                timeline = transfer.timeline(self.config, self._handover, records)
            rechecked = {}
            unresolved = self.resolve(log, history(log, "issue"), checked, rechecked=rechecked)
            _, ref = facts.closure(records)
            if ref:
                row = records[ref]
                verify_proof(self, row)
                observations = closing_observations(self, log, records, row["at"])
                final = checked_timeline(timeline, records, observations, row["at"], self._disputes, self._pending_links,
                                         self._pending_inputs)
                if "audit_from" in timeline:
                    self.segment_review(log, timeline, records, observations, final)
                attempts = attributed_attempts(log, timeline, records, observations, final)
                deferred = {k: final[k] for k in ("pending_coverage", "pending_dispatches", "pending_inputs",
                                                  "indeterminate", "segment")
                            if final.get(k)}
                return dict(closed=row["kind"], at=row["at"], original=ref, next_at=None, head=log.head,
                            **deferred, **accounting(log, final, attempts, unresolved, row["at"],
                                                   rechecked=rechecked)), None
            observations = refresh(self, log, records, listener_error)
            at = now_ms()
            state = checked_timeline(timeline, records, observations, at, self._disputes, self._pending_links,
                                     self._pending_inputs)
            limited = "audit_from" in timeline
            if limited:
                review = self.segment_review(log, timeline, records, observations, state)
            attempts = attributed_attempts(log, timeline, records, observations, state)
            state["order"] = next((r["order"] for r in records.values() if r["kind"] == "admitted"), None)
            state["unresolved"] = unresolved
            paused = bool(state.get("pending_coverage"))
            if "handover" in self.config:
                entry = self._entry
                if not limited:
                    state["audit_through"] = entry["at"]
                state["historical_blocks"] = [k for k, r in records.items()
                                              if r["kind"] == "blocked" and r["at"] <= entry["at"]]
                paused = state["unresolved"] or state["indeterminate"] or self._reviewed_dispatch
            action = None if paused else due(state, attempts, at)
            if limited and action:
                try:
                    segment.check_prompt(self.config, review, *action)
                except Blocked:
                    state["segment"]["pending"] = state["indeterminate"] = paused = True
                    action = None
            deadlines = [t for _, t in pending(state, attempts) if not paused or t > at]
            if limited and review:
                deadlines.append(review["until"])
            if state["expiry"] is not None:
                deadlines.append(state["expiry"])
            if "supervision" in self.config:
                deadlines.append(self.config["supervision"]["until"])
                latest = coverage.active_readings(observations)
                deadlines.extend(latest[ref]["fresh_until"] for ref in state["active"]
                                 if ref in latest and latest[ref]["fresh_until"] > at)
            state["next_at"] = min(deadlines, default=None)
            append(log, "check", dict(event=event, state=state))
            sent = self.issue(log, state, action, checked) if action else None
            if not sent:  # After issue, check reopens the journal before returning any state.
                state.update(accounting(log, state, attempts, unresolved, rechecked=rechecked))
                if "provisional_since" in state:
                    state["gap_since"] = state["provisional_since"]
            return dict(state, closed=None, head=log.head), sent

    @staticmethod
    def send_history(log, key):
        attempts = [a for a in history(log, "issue") if a["key"] == key and "route" in a]
        starts = [r["at"] for r in history(log, "submitted") if r["key"] == key]
        require(len(attempts) == len(starts) == 1, "wrong-goal-attempt")
        return attempts[0], starts[0], return_history(log, key)

    def keep_comparison(self, log, attempt, known, record, raw, error=None):
        """Preserve a bound comparison, even if another source or the final check is unavailable."""
        custody = sha256(wire(record))
        if any(r.get("custody") == custody for r in known):
            return
        details = error.details if isinstance(error, Blocked) else {}
        if not details.get("identified"):
            _, _, _, current = native.send_evidence(raw, (self.config, attempt), known)
            if not current.get("identified"):
                return
            details = dict(current, **{k: True for k in ("conflict", "delivery_conflict") if details.get(k)})
        if not routing.same_observation(known, record["at"]):
            details = dict(details, delivery_conflict=True)
        row = notice_record(attempt["key"], details, "send-unconfirmed")
        row.update(observed=record["at"], returncode=record["returncode"], custody=custody)
        append(log, "unknown", row)

    def checked_receipt(self, log, receipt, *, observer=False):
        """Re-open the sender's complete evidence before relying on a recovered result."""
        key = receipt["key"]
        if receipt["via"] != "original":
            require(routing.same_observation(return_history(log, key), receipt.get("observed")),
                    "conflicting-goal-receipt")
            return routing.rechecked_receipt(self, receipt, verify_proof)
        attempt, submitted, known = self.send_history(log, key)
        external = routing.external(self, "goal-return-" + key[7:])
        record = frame(external)
        if sha256(external) != receipt["custody"]:
            # Never substitute a new attachment for a sealed success. Only
            # its original observer can compare a newly presented source.
            if observer:
                self.route_snapshot(log)
                raw = routing.return_source(self, attempt, record, submitted, now_ms, verify_proof, known)
                # A receipt can predate return-seen. Its clock still binds later comparisons.
                self.keep_comparison(log, attempt, [*known, receipt], record, raw)
            raise Blocked("wrong-goal-send-proof")
        current = routing.original(self, attempt, record, submitted, now_ms, verify_proof, known=known)
        require(all(current[k] == receipt[k] for k in (
            "message", "request", "source", "submitted", "observed", "mail", "clock", "delivered_at")),
                "wrong-goal-send-proof")
        return dict(receipt, queued=current["queued"] or receipt.get("queued", False))

    def checked_arrival(self, log, row):
        if "origin_route" not in self.config:
            attempts = [a for a in history(log, "issue") if a["key"] == row["key"] and not a.get("historical")]
            require(len(attempts) == 1, "wrong-goal-attempt")
            return self.check_local_mail(row, row["at"], attempts[0], mail_sources(log).get(row["key"], ()))
        receipts = [r for r in history(log, "receipt") if r["key"] == row["key"]]
        require(len(receipts) == 1 and receipts[0]["source"] == row["sent"], "wrong-goal-send-proof")
        self.checked_receipt(log, receipts[0])
        routing.verify_received(self, row, verify_proof)
        native.check_mail_time(row["clock"], receipts[0]["submitted"], row["at"], row["delivered_at"])

    def recover(self, key):
        """The original observer can reconcile only an independently retained native result."""
        require("origin_route" in self.config and digest(key), "wrong-goal-route")
        with self.journal() as log:
            attempt, submitted, known = self.send_history(log, key)
            prior = [r for r in history(log, "receipt") if r["key"] == key]
            if prior:
                require(len(prior) == 1, "conflicting-goal-receipt")
                receipt = prior[0]
                self.check_request_access(log, attempt)
                if receipt["via"] == "send":
                    # Only an explicit recovery presents another sender record.
                    # Ordinary replay and recipients need no such attachment.
                    external = routing.external(self, "goal-return-" + key[7:], optional=True)
                    if external is not None:
                        record = frame(external)
                        # The direct receipt itself pins the full bytes and clock
                        # even on a ledger which predates return-seen.
                        bound = [*known, receipt]
                        raw = routing.return_source(self, attempt, record, submitted, now_ms, verify_proof, bound)
                        if record["at"] != receipt["observed"]:
                            self.keep_comparison(log, attempt, bound, record, raw)
                            raise Blocked("conflicting-goal-receipt")
                current = self.checked_receipt(log, receipt, observer=True)
                self.check_request_access(log, attempt)
                return dict(current, duplicate=True)
            require(key not in accounted(log), "wrong-goal-attempt")
            require(not any(r.get("reason") in ("conflicting-identifiers", "reused-message") for r in known),
                    "conflicting-goal-receipt")
            self.route_snapshot(log)
            raw = routing.external(self, "goal-return-" + key[7:])
            record = frame(raw)
            source = routing.return_source(self, attempt, record, submitted, now_ms, verify_proof, known)
            try:
                result = routing.compare_return(self, attempt, record, submitted, source, verify_proof, known)
                require(not self.reused(log, key, result), "conflicting-goal-receipt", conflict=True)
            except READ_ERRORS as error:
                self.keep_comparison(log, attempt, known, record, source, error)
                raise
            if not pin_return(log, key, result, custody=sha256(raw)):
                self.keep_comparison(log, attempt, known, record, source)
                raise Blocked("wrong-goal-send-proof")
            access.bind(self, "observer", now_ms)
            current = self.route_snapshot(log)
            receipt = dict(result, key=key, via="original", custody=sha256(raw), route=current)
            self.checked_receipt(log, receipt, observer=True)
            at = now_ms()
            require(at < current["until"], "expired-goal-route")
            append(log, "receipt", receipt, at=at)
            return dict(receipt, duplicate=False)

    def routed_mail(self, log, role, message):
        receipts = [r for r in history(log, "receipt") if r["message"] == message and "mail" in r]
        require(len(receipts) == 1, "missing-goal-send-proof")
        receipt = receipts[0]
        attempts = [a for a in history(log, "issue") if a["key"] == receipt["key"]
                    and access.issued_for(self.config, a, role)]
        require(len(attempts) == 1, "wrong-goal-attempt")
        self.checked_receipt(log, receipt)
        self.route_snapshot(log)
        row = routing.read_mail(self, role, attempts[0], receipt, now_ms)
        access.bind(self, role, now_ms)
        row["route"] = self.route_snapshot(log)
        self.checked_receipt(log, receipt)
        return row

    def receive(self, message):
        """Only a pinned recipient may prove arrival from its own native mailbox."""
        role = access.recipient(self.config)
        with self.journal(role) as log:
            prior = [r for r in history(log, "received") if r["message"] == message]
            if prior:
                require(len(prior) == 1 and access.destination_role(prior[0]["level"]) == role,
                        "wrong-goal-recipient")
                if not any(r["key"] == prior[0]["key"] for r in history(log, "handled")):
                    self.checked_arrival(log, prior[0])
                return dict(prior[0], duplicate=True)
            if "origin_route" in self.config:
                row = self.routed_mail(log, role, message)
            else:
                row = access.receiver_mail(self, role, message, history(log, "issue"), now_ms, mail_sources(log))
                access.bind(self, role, now_ms)
            key = row["key"]
            require(not earlier_message(log, key, message)
                    and not any(r["key"] == key for r in history(log, "received") + history(log, "rejected"))
                    and all((r["message"] == message) == (r["key"] == key) for r in history(log, "receipt")),
                    "conflicting-goal-receipt")
            row["at"] = now_ms()
            require(row["at"] < self.config["supervision"]["until"], "expired-goal-delegation")
            if "route" in row:
                require(row["at"] < row["route"]["until"], "expired-goal-route")
            append(log, "received", row, at=row["at"] if "route" in row else None)
            return dict(row, duplicate=False)

    def handle(self, message):
        """Record local processing once. Never acknowledge or reply to Orca mail."""
        role = access.recipient(self.config)
        with self.journal(role) as log:
            found = [r for r in history(log, "received") if r["message"] == message
                     and access.destination_role(r["level"]) == role]
            require(len(found) == 1, "unverified-goal-message")
            row = found[0]
            previous = [r for r in history(log, "handled") if r["key"] == row["key"]]
            if previous:
                return dict(previous[0], duplicate=True)
            closed = any(r["kind"] in facts.CLOSED for batch in history(log, "facts") for r in batch.values())
            route = None
            if "origin_route" in self.config:
                self.route_snapshot(log)
                access.bind(self, role, now_ms)
                route = self.route_snapshot(log)
            self.checked_arrival(log, row)
            result = dict(message=message, key=row["key"], level=role, at=now_ms(), original=fingerprint(row),
                          event="closed-no-action" if closed else "receipt-checked")
            if route:
                require(result["at"] < route["until"], "expired-goal-route")
                result["route"] = route
            require(result["at"] < self.config["supervision"]["until"], "expired-goal-delegation")
            append(log, "handled", result, at=result["at"] if route else None)
            return dict(result, duplicate=False)

    def attach(self, ctx):
        """Join an already admitted controller. Never infer admission from a wake."""
        require(all(self.config[k] == ctx.config[k] for k in ("run", "generation", "coordinator"))
                and self.config["binaries"]["orca"] == ctx.config["binaries"]["orca"]
                and not any(self.root.is_relative_to(p) or p.is_relative_to(self.root)
                            for p in (ctx.root, ctx.repo)), "wrong-goal-controller")
        with self.journal() as log:
            records = self.ingest(log, ())
            for r in records.values():
                if r["kind"] == "admitted":
                    verify_proof(self, r)
            require({r["order"] for r in records.values() if r["kind"] == "admitted"} == {ctx.anchor}
                    and not any(r["kind"] in facts.CLOSED for r in records.values()), "wrong-goal-order")
        ctx.goal = self
        self.boundary("admitted")

    def wait_limit(self):
        """Only shorten an existing provider wait, never extend its authorization."""
        deadline = self.last.get("next_at")
        if deadline is not None and deadline <= now_ms():
            self.boundary("timeout")
            deadline = self.last.get("next_at")
        return 300 if deadline is None else min(300, max(1, (deadline - now_ms() + 999) // 1000))

    def sleep_limit(self):
        """Unlike provider waits, local evidence backoff can honor millisecond deadlines."""
        seconds = self.wait_limit()
        deadline = self.last.get("next_at")
        return seconds if deadline is None else min(seconds, max(1, deadline - now_ms()) / 1000)

    def boundary(self, event):
        # The observer has no write capability on either order channel. A
        # failure to observe must never turn an issued effect into a retry.
        try:
            self.last = self.check(event)
        except READ_ERRORS as error:
            self.last = dict(wake="supervision-unavailable", can_return=False,
                             reason=error.reason if isinstance(error, Blocked) else "goal-read-unavailable")

    def check(self, event, wait_ms=0, *, originals=()):
        """One supervised foreground call. Release locks across each bounded native wait."""
        require(event in EVENTS and type(wait_ms) is int and 0 <= wait_ms <= 1_800_000, "invalid-goal-event")
        stop = time.monotonic_ns() + wait_ms * 1_000_000
        issued, checked = [], set()
        wake = listener_error = None
        while True:
            originals = tuple(originals)
            try:
                state, level = self.tick(event, originals, checked, listener_error)
            except Blocked as error:
                if error.reason == "goal-busy" and originals:
                    self.retain_cancel(originals)
                raise
            originals = ()
            if level:
                issued.append(level)
                # A late invocation can cross both thresholds. Reopen, rebind
                # and re-read actual coverage before considering the next one.
                event = "resume"
                continue
            foreground = [l for l in issued if "supervision" not in self.config
                          and self.config["origin" if l == "origin" else "owner"] == self.config["coordinator"]]
            # Independent work remains visible, but cannot settle a pending review.
            needs_review = bool(state.get("indeterminate") or ("handover" in self.config and state["unresolved"]))
            if needs_review and not wake:
                wake = "read-original"
            result = dict(state, issued=issued, foreground=foreground, wake=wake,
                          can_return=state["closed"] is not None or (state["covered"] and not needs_review))
            if state["next_at"] is not None and state["next_at"] <= now_ms():
                event = "timeout"
                continue
            remaining = (stop - time.monotonic_ns() + 999_999) // 1_000_000
            if state["closed"] or remaining <= 0 or wake or state["next_at"] is None or self._reviewed_dispatch:
                return result
            if foreground:
                return result
            start = now_ms()
            delay = min(remaining, state["next_at"] - start)
            event = "timeout"
            if delay <= 0:
                continue
            try:
                if native.listen(self, delay):
                    # A stale unread batch would wake every peek. Return it to
                    # its owner after one authoritative refresh, never consume.
                    wake, event = "unread", "native"
                elif (returned := now_ms()) < start + delay:
                    wake = "listener-unavailable"
                    listener_error = ("goal-listener-unavailable", returned)
                elif returned < state["next_at"]:
                    wake = "budget-ended"
            except READ_ERRORS as error:
                # A failed read cannot establish that the underlying route
                # ended. A confirmed early return above does establish loss.
                reason = error.reason if isinstance(error, Blocked) else "native-read-unavailable"
                listener_error = (reason, now_ms())
                wake, event = "listener-unavailable", "native"
