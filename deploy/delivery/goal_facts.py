"""Goal evidence projections and event-time replay. No commands or wall clock here."""
import re
from collections import Counter

from . import goal_access, goal_coverage, goal_direct, goal_native as native, goal_route
from .common import digest, fields, identifier, require
from .peers import check_dispatch, session, worker_time

WORK = {"assigned", "wait"}
ENDED = {"exited", "task-ended"}
LOSSES = {"goal-worker-unavailable",
          "missing-goal-proof", "goal-listener-unavailable", "goal-capability-revoked", "direct-process-changed"}
HOLDS = WORK | {"blocked", "decision", "direct", "holder-wait", "historical-wait"}
CLOSED = {"entity-accepted", "cancelled"}
UNKNOWN = {"identity-unknown", "scope-unknown", "admission-unknown", "write-unknown"}
EXTRA = {
    "assigned": "stage next session taskId dispatchId spec until",
    "direct": "stage next until",
    "observed": "ref",
    "wait": "stage blocker session taskId dispatchId spec until trigger",
    "holder-wait": "stage blocker holder channel trigger until",
    "historical-wait": goal_coverage.WAIT + " wake",
    "blocked": "stage reason resolver condition",
    "decision": "stage blocker basis choices until",
    "released": "ref reason",
    "stage-done": "stage",
    "admitted": "order",
    "execution-bound": "order run generation coordinator",
    "notice-result": "ref status",
    "dispatch-reviewed": "ref",
    "verifier-bound": "session",
    "entity-accepted": "target",
    "cancelled": "target",
}


def code(value):
    require(re.fullmatch(r"[a-z][a-z0-9-]{0,39}", identifier(value)), "invalid-goal-step")
    return value


def address(value):
    require(value == "orca_session_id:" + session(value), "invalid-goal-address")
    return value


def independent_verifier(c, value):
    seats = c.get("supervision", {}).get("seats", {}).values()
    require(address(value) not in (c["coordinator"], c["owner"])
            and all(value != seat["session"] for seat in seats), "non-independent-goal-receipt")


def mandate(c):
    fields(c, "version location goal received_at target owner origin coordinator run generation binaries stages",
           "verifier supervision direct handover origin_route coverage")
    require(type(c["version"]) is int and c["version"] == 1 and type(c["received_at"]) is int
            and c["received_at"] > 0 and type(c["generation"]) is int and c["generation"] > 0
            and re.fullmatch(r"run_[a-z0-9_-]+", identifier(c["run"])), "invalid-goal")
    for name in ("owner", "origin", "coordinator"):
        address(c[name])
    digest(c["target"])
    digest(fields(c["binaries"], "orca")["orca"])
    if "supervision" in c:
        goal_access.validate(c)
    if "handover" in c:
        binding = fields(c["handover"], "registry holder")
        require(digest(binding["registry"]) and digest(binding["holder"])
                and c.get("supervision", {}).get("mode") == "original"
                and c["owner"] == c["coordinator"] != c["origin"], "wrong-goal-handover")
    if "origin_route" in c:
        goal_route.validate(c, c["origin_route"])
    if "coverage" in c:
        goal_coverage.validate(c, c["coverage"])
    if "verifier" in c:
        independent_verifier(c, c["verifier"])
    if "direct" in c:
        goal_direct.command(c)
        require(c["origin"] != c["owner"] and c.get("supervision", {}).get("mode") != "receipt-test",
                "wrong-direct-authority")
    stages = c["stages"]
    require(type(stages) is dict and stages, "invalid-goal-stages")
    for stage, step in stages.items():
        code(stage)
        code(fields(step, "next needs")["next"])
        needs = step["needs"]
        require(type(needs) is list and len(needs) == len(set(needs)) and set(needs) <= stages.keys(),
                "invalid-goal-stages")
    reached = set()
    while len(reached) < len(stages):
        more = {s for s, step in stages.items() if set(step["needs"]) <= reached} - reached
        require(more, "circular-goal-stages")
        reached.update(more)


def validate(c, row, now):
    kind = row["kind"]
    require(kind in EXTRA, "not-goal-evidence")
    optional = "authority" if kind in WORK and "handover" in c else ""
    if kind == "assigned" and "coverage" in c:
        optional = "authority coverage"
    fields(row, "goal at kind by proof " + EXTRA[kind], "request message" if kind == "notice-result" else optional)
    authority = "origin" if kind in ("cancelled", "verifier-bound", "direct") else "owner"
    if kind == "observed":
        authority = "coordinator"
        require(c.get("supervision", {}).get("mode") == "original" and digest(row["ref"]),
                "wrong-goal-projection")
    if kind in ("released", "entity-accepted", "observed"):
        address(row["by"])  # check the referenced resolver or verifier in the same batch
    else:
        require(row["by"] == c[authority], "wrong-goal-original")
    require(row["goal"] == c["goal"] and type(row["at"]) is int
            and c["received_at"] <= row["at"] <= now, "wrong-goal-original")
    digest(row["proof"])
    if "stage" in row:
        require(row["stage"] in c["stages"], "wrong-goal-stage")
    if "until" in row:
        require(type(row["until"]) is int and row["at"] < row["until"], "invalid-goal-window")
    if kind in WORK:
        check_dispatch(row)
        if "coverage" in row:
            goal_coverage.scope(c, row)
        if "authority" in row:
            digest(row["authority"])
        digest(row["spec"])
        seats = c.get("supervision", {}).get("seats", {}).values()
        require(address(row["session"]) != c["coordinator"] and not any(
            row["session"] == s["session"] or row["dispatchId"] == s["dispatchId"]
            or row["taskId"] == s["taskId"] for s in seats), "supervision-is-not-work")
        if kind == "assigned":
            require(row["next"] == c["stages"][row["stage"]]["next"], "wrong-goal-step")
        else:
            require(row["trigger"] == "worker_done", "non-waking-trigger")
            digest(row["blocker"])
    elif kind == "direct":
        require("direct" in c and all(row[k] == c["direct"][k] for k in ("stage", "next", "until")),
                "wrong-direct-stage")
    elif kind == "historical-wait":
        require("coverage" in c, "wrong-historical-wait")
        goal_coverage.wait_fields(c, row)
    elif kind == "holder-wait":
        require("handover" in c and digest(row["blocker"]) and digest(row["holder"])
                and row["trigger"] == "handoff" and row["until"] <= c["supervision"]["until"]
                and row["channel"] == "dispatch:" + c["supervision"]["seats"]["observer"]["dispatchId"],
                "wrong-goal-channel")
    elif kind == "blocked":
        address(row["resolver"])
        require(row["reason"] in UNKNOWN | {"dependency", "permission", "failure", "user-decision"},
                "invalid-goal-blocker")
        code(row["condition"])
        if row["reason"] in UNKNOWN:
            require(row["condition"] == "read-original", "unknown-is-read-only")
    elif kind == "decision":
        digest(row["blocker"])
        require(row["basis"] in ("permission", "cost", "scope", "irreversible")
                and type(row["choices"]) is list and len(set(map(code, row["choices"]))) >= 2,
                "not-user-decision")
    elif kind == "released":
        digest(row["ref"])
        require(row["reason"] in ("resolved", "failed", "exited", "lost", "invalid-route", "answered"),
                "invalid-goal-release")
    elif kind == "admitted":
        digest(row["order"])
    elif kind == "execution-bound":
        require("handover" in c and digest(row["order"]) and type(row["generation"]) is int
                and row["generation"] > 0 and re.fullmatch(r"run_[a-z0-9_-]+", identifier(row["run"]))
                and row["run"] not in (c["run"], c.get("origin_route", {}).get("run"))
                and address(row["coordinator"]) not in (
                    c["owner"], c["origin"], c["supervision"]["seats"]["observer"]["session"]),
                "wrong-goal-authority")
    elif kind == "dispatch-reviewed":
        require("handover" in c and digest(row["ref"]), "wrong-goal-review")
    elif kind == "notice-result":
        require("handover" in c and digest(row["ref"]), "wrong-goal-attempt")
    elif kind == "verifier-bound":
        independent_verifier(c, row["session"])
    elif kind in CLOSED:
        require(row["target"] == c["target"], "wrong-goal-result")


def dispatch_key(row):
    # A pinned foreign scope uniquely binds Run, generation and Dispatch.
    if "coverage" in row:
        return row["coverage"], row["dispatchId"]
    return row.get("dispatchId")


def closure(records):
    """The same effective time and original break ties on admission and replay."""
    return min(((r["at"], key) for key, r in records.items() if r["kind"] in CLOSED), default=(None, None))


def reading_at(obs, journal_at=None):
    # For active reads, "at" is the start of the claim. Projected reads
    # carry their own witness time. Local probes use the journal event.
    if obs["state"] == "active":
        return obs.get("observed", journal_at)
    return obs["at"]


def after_close(row, closing, readings=()):
    """Only a known effective time can rule a submission out of the history."""
    if closing is None or row["at"] <= closing or row["kind"] in ("notice-result", "dispatch-reviewed"):
        return False
    if row["kind"] != "observed":
        return True
    # A later read may include an earlier revocation or an unresolved link.
    return bool(readings) and all(o["state"] != "unlinked" and reading_at(o) > closing for o in readings)


def check_reference(c, facts, row):
    source = facts.get(row["ref"])
    if row["kind"] == "observed":
        require(source and source["kind"] in WORK and source["at"] <= row["at"], "wrong-goal-projection")
        scope = goal_access.scope(c, source, facts.get(source.get("authority")))
        require(row["by"] == scope["coordinator"], "wrong-goal-original")
        return scope
    if source:
        require(source["kind"] in HOLDS and row["at"] >= source["at"], "wrong-goal-release")
        if source["kind"] == "blocked":
            require(row["reason"] == "resolved" and row["by"] == source["resolver"], "unresolved-goal-blocker")
        else:
            require(row["by"] == c["owner"], "wrong-goal-release")


def proof_uses(c, rows):
    uses = Counter(row["proof"] for row in rows)
    uses.update(grant["proof"] for grant in c.get("coverage", {}).get("work", {}).values())
    return uses


def cross_check(c, facts):
    """A withdrawal can precede its source in delivery order, never in event time."""
    orders, tasks = set(), {}
    scopes = c.get("coverage", {}).get("work", {})
    proofs = proof_uses(c, facts.values())
    verifiers = [(r["session"], r["at"]) for r in facts.values() if r["kind"] == "verifier-bound"]
    if "verifier" in c:
        verifiers.append((c["verifier"], c["received_at"]))
    require(len(verifiers) <= 1, "goal-verifier-changed")
    if verifiers:
        independent_verifier(c, verifiers[0][0])
    authorities = [r for r in facts.values() if r["kind"] == "execution-bound"]
    require(len(authorities) <= 1, "changed-goal-authority")
    for grant in authorities:
        require(any(r["kind"] == "admitted" and r["order"] == grant["order"] and r["at"] <= grant["at"]
                    for r in facts.values()) and not any(key == grant["coordinator"] for key, _ in verifiers),
                "wrong-goal-authority")
    require(sum(row["kind"] == "direct" for row in facts.values()) <= 1, "duplicate-direct-operation")
    for row in facts.values():
        require(proofs[row["proof"]] == 1, "reused-goal-proof")
        kind = row["kind"]
        if kind == "admitted":
            orders.add(row["order"])
        if kind in ("observed", "released"):
            check_reference(c, facts, row)
        if kind == "entity-accepted":
            require(verifiers and row["by"] == verifiers[0][0] and row["at"] >= verifiers[0][1],
                    "wrong-goal-original")
        if kind in WORK:
            scope = goal_access.scope(c, row, facts.get(row.get("authority")))
            require(row["session"] != scope["coordinator"], "supervision-is-not-work")
            if "coverage" not in row:
                require(not any(grant["run"] == scope["run"] and grant["generation"] == scope["generation"]
                                and grant["dispatchId"] == row["dispatchId"] for grant in scopes.values()),
                        "wrong-goal-coverage")
            identity = [row.get(k) for k in ("taskId", "session", "stage", "spec", "kind", "authority")]
            require(tasks.setdefault(dispatch_key(row), identity) == identity, "conflicting-goal-assignment")
        if kind in ("wait", "decision", "holder-wait"):
            block = facts.get(row["blocker"])
            if kind == "holder-wait":
                require(block and block["kind"] == "blocked" and block["resolver"] == c["owner"]
                        and block["reason"] in ("dependency", "permission", "failure"), "wrong-goal-resolver")
            if block:
                require(block["kind"] == "blocked" and block["stage"] == row["stage"]
                        and block["at"] <= row["at"], "wrong-goal-blocker")
                if kind == "wait":
                    require(block["resolver"] == row["session"] and block["reason"] != "user-decision",
                            "wrong-goal-resolver")
                elif kind == "decision":
                    require(block["resolver"] == c["origin"] and block["reason"] == "user-decision",
                            "not-user-decision")
    require(len(orders) <= 1, "goal-order-changed")


def lost(obs):
    # Pre-upgrade journals used "lost" for failed reads, too.
    return obs["state"] == "lost" and obs.get("reason") in LOSSES


def exit_key(obs):
    # Compare original ticks before rounding either source up. Whole-second
    # originals keep the conservative bound established by their witness.
    tick, clock = obs["at"], obs.get("clock", "")
    if "." in clock:
        seconds, nanos = worker_time(clock, completion="T" in clock)
        tick = seconds * 1000 + nanos // 1_000_000
    return tick, int(obs["state"] != "exited"), obs["at"]


def dispatch_ends(facts, observations):
    ended = {}
    for obs in observations:
        if obs["state"] in ENDED:
            dispatch = dispatch_key(facts[obs["ref"]])
            if dispatch not in ended or exit_key(obs) < exit_key(ended[dispatch]):
                ended[dispatch] = obs
    return ended


def progress_conflicts(records, sources):
    """Test the entire duty, not just registrations from the most recent delivery."""
    first, witnesses = {}, {}
    for row in records.values():
        if row["kind"] in WORK:
            key = dispatch_key(row)
            first[key] = min(first.get(key, row["at"]), row["at"])
    for ref, readings in sources.items():
        key = dispatch_key(records[ref])
        for obs in readings:
            if obs["state"] in ENDED:
                field = key, obs["state"]
                # Keep the original field and its tightest verified witness.
                if field not in witnesses or obs["at"] < witnesses[field]["at"]:
                    witnesses[field] = dict(obs, ref=ref)
    ends = dispatch_ends(records, witnesses.values())
    conflicts = {}
    for ref, row in records.items():
        if row["kind"] not in WORK:
            continue
        key = dispatch_key(row)
        end = ends.get(key)
        if end and row["at"] >= end["at"] and not first[key] == row["at"] == end["at"]:
            # A first claim can have zero duration. Progress cannot renew a closed Dispatch.
            conflicts[ref] = dict(claim=row, end={k: end[k] for k in ("state", "clock", "at", "identity")})
    return conflicts, witnesses


def windows(facts, observations):
    """Half-open intervals. Loss closes a lease. Only fresh scoped evidence can renew one."""
    ends, verified, losses = {}, set(), {}
    closing, _ = closure(facts)
    # A verified start may arrive after the first read. A claim predating
    # that start cannot cover time or withdraw a later, valid assignment.
    starts = {dispatch_key(facts[o["ref"]]): o["started"] for o in observations
              if "identity" in o and "started" in o and facts[o["ref"]]["kind"] in WORK}
    for ref, row in facts.items():
        if row["kind"] in ("holder-wait", "historical-wait"):
            verified.add(ref)
        if row["kind"] == "historical-wait":
            ends[ref] = min(ends.get(ref, row["woke_at"]), row["woke_at"])
        if row["kind"] == "released" and not after_close(row, closing):
            # A late close can follow an already journaled release. Keep the
            # original bytes, but never grant earlier credit from a later exit.
            old = row["ref"]
            ends[old] = min(ends.get(old, row["at"]), row["at"])
            claim = facts.get(old, {})
            if claim.get("kind") in WORK and row["reason"] == "lost":
                losses.setdefault(dispatch_key(claim), []).append(row["at"])
            if claim.get("kind") == "direct":
                # Ingestion verifies both the independently scoped process
                # observation and its matching native wait result.
                verified.add(old)
    exited, uncertain = dispatch_ends(facts, observations), set()
    for obs in observations:
        ref = obs["ref"]
        if facts[ref]["at"] < starts.get(dispatch_key(facts[ref]), 0):
            continue
        if obs["state"] == "unknown" or (obs["state"] == "lost" and not lost(obs)):
            uncertain.add(ref)
            continue
        uncertain.discard(ref)
        # The first observation can already prove loss. A cutoff applies to
        # all older attestations, even ones whose proof arrives afterwards.
        if lost(obs) and facts[ref]["kind"] in WORK:
            losses.setdefault(dispatch_key(facts[ref]), []).append(obs["at"])
        if obs["state"] == "active" or obs["state"] in ENDED:
            verified.add(ref)
        if lost(obs):
            ends[ref] = min(ends.get(ref, obs["at"]), obs["at"])
    if closing is not None:
        # A registration without a reading inside the interval or a
        # captured start alone proves neither a gap nor continuing work.
        seen = {o["ref"] for o in observations}
        uncertain.update(ref for ref, row in facts.items() if
                         (row["kind"] in WORK and ref not in seen) or
                         (row["kind"] == "direct" and ref not in verified))
    for ref, row in facts.items():
        if "until" in row:
            limit = min(ends.get(ref, row["until"]), row["until"])
            dispatch = dispatch_key(row)
            # An older note arriving after disconnection cannot renew that
            # worker. Only evidence originating strictly after loss can do so.
            cutoff = min((t for t in losses.get(dispatch, ()) if t >= row["at"]), default=limit)
            ends[ref] = min(limit, cutoff, exited[dispatch]["at"] if dispatch in exited else limit)
    return ends, verified, uncertain


def snapshot(c, facts, ends, verified, at):
    stages = c["stages"]
    current = {k: f for k, f in facts.items() if f["at"] <= at and (k not in ends or at < ends[k])}
    blocks = {k: f for k, f in current.items() if f["kind"] == "blocked"}
    held = {f["stage"] for f in blocks.values()}
    finished = {f["stage"] for f in current.values() if f["kind"] == "stage-done"}
    # A successful descendant cannot release an unresolved prerequisite.
    done, free = set(), set()
    while True:
        ready = {s for s, step in stages.items() if s not in held and set(step["needs"]) <= done}
        if ready <= done | free:
            break
        done.update(ready & finished)
        free.update(ready - finished)
    active = sorted(k for k, f in current.items()
                    if f["kind"] in ("assigned", "direct") and k in verified and f["stage"] in free)
    # Only the coordinator can hear another Dispatch's worker_done.
    wait_kind = "holder-wait" if "supervision" in c else "wait"
    waiting = {f["blocker"]: k for k, f in current.items()
               if (f["kind"] == "decision" or (f["kind"] in (wait_kind, "historical-wait") and k in verified))
               and f["blocker"] in blocks}
    # An unrelated hold cannot hide work still available to the original owner.
    covered = bool(active or (not free and blocks and blocks.keys() <= waiting.keys()))
    plan = dict(available=[s + "/" + stages[s]["next"] for s in sorted(free)],
                blocked={k: {a: f[a] for a in ("stage", "reason", "resolver", "condition")}
                         for k, f in sorted(blocks.items())},
                recovery="verify-entity-original" if not free and not blocks else None, return_to=c["owner"])
    return dict(active=active, waiting=waiting, covered=covered, plan=plan)


def pending_terminals(facts, observations, at, ends=None):
    """A withdrawal can carry a Task outcome without a permanent end clock."""
    terminal = {dispatch_key(facts[o["ref"]]) for o in observations
                if lost(o) and o["at"] <= at and native.task_terminal(o)}
    if not terminal:
        return []
    if ends is None:
        ends, _, _ = windows(facts, observations)
    # Earlier claims retain their actual cutoffs. A still open claim on
    # this same Dispatch cannot establish new work from a stale live row.
    return [ref for ref, row in facts.items() if row["kind"] == "assigned"
            and dispatch_key(row) in terminal and row["at"] <= at < ends[ref]]


def replay(c, facts, observations, now):
    ends, verified, uncertain = windows(facts, observations)
    # The foreground check can cross a deadline after its last read.
    # Losing freshness withdraws current credit, not evidence of past work.
    pending = []
    if "supervision" in c:
        pending = pending_terminals(facts, observations, now, ends)
        uncertain.update(pending)
        uncertain.update(ref for ref, obs in goal_coverage.active_readings(observations).items()
                         if obs["fresh_until"] <= now < ends[ref])
    # Group simultaneous transitions before deciding whether a gap exists.
    # Discovery times, check calls and message timestamps never create coverage.
    times = {c["received_at"], now, *ends.values(), *(f["at"] for f in facts.values())}
    if "audit_from" in c:
        # Earlier facts can carry into the boundary, but the time before
        # that affirmative recovery cannot be used to infer a gap.
        start = c["audit_from"]
        times = {min(start, now), *(t for t in times if t >= start)}
    gap, gaps = None, []
    for at in sorted(t for t in times if t <= now):
        # Work obscured by a failed read can neither authorize a return
        # nor prove a gap. Use the latest possible end to gate reminders.
        state = snapshot(c, facts, ends, verified | uncertain, at)
        if state["covered"]:
            if gap is not None:
                gaps.append((gap, at))
            gap = None
        elif gap is None:
            gap = at
    possible = state["covered"]
    state = snapshot(c, facts, ends, verified - uncertain, now)
    if pending and "handover" in c:
        state["pending_coverage"] = sorted(pending)
    state["unverified"] = sorted(ref for ref in uncertain if now < ends[ref])
    state["indeterminate"] = possible and not state["covered"]
    state["gap_since"] = gap
    state["gaps"] = gaps
    state["expiry"] = min((t for t in ends.values() if t > now), default=None)
    return state
