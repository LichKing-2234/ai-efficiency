"""Read-only foreign work and closed historical waits under original custody."""
import re
from bisect import bisect_left
from types import SimpleNamespace

from . import goal_native as native
from .common import decode, digest, fields, fingerprint, identifier, require, sha256
from .flow import frame, wire
from .peers import UUID, check_dispatch, session, worker_message, worker_time

IDENTITY = ("stage", "next", "session", "taskId", "dispatchId", "spec")
DOMAIN = ("run", "generation", "coordinator")
WAIT = "stage blocker target holder run generation coordinator session trigger woke_at until"
WORK = {"assigned", "wait"}
ENDED = {"exited", "task-ended"}
LOSSES = {"goal-worker-unavailable", "missing-goal-proof", "goal-listener-unavailable",
          "goal-capability-revoked", "direct-process-changed"}


def principal(value):
    require(value == "orca_session_id:" + session(value), "wrong-goal-coverage")
    return value


def domain(c, row):
    require("handover" in c and c["supervision"]["mode"] == "original"
            and row["goal"] == c["goal"] and row["target"] == c["target"]
            and row["holder"] == c["handover"]["holder"] and digest(row["proof"])
            and re.fullmatch("run_[a-z0-9_-]+", identifier(row["run"]))
            and type(row["generation"]) is int and row["generation"] > 0
            and type(row["at"]) is type(row["until"]) is int
            and c["received_at"] <= row["at"] < row["until"] and row["stage"] in c["stages"],
            "wrong-goal-coverage")
    observer = c["supervision"]["seats"]["observer"]["session"]
    require(principal(row["session"]) not in (observer, row["coordinator"])
            and principal(row["coordinator"]) != observer, "supervision-is-not-work")
    if row["run"] == c["run"]:
        require(row["generation"] == c["generation"] and row["coordinator"] == c["coordinator"],
                "wrong-goal-coverage")
    else:
        require(row["coordinator"] != c["coordinator"], "wrong-goal-coverage")
    route = c.get("origin_route", {})
    if (row["run"], row["generation"]) == (route.get("run"), route.get("generation")):
        require(row["coordinator"] == c["origin"], "wrong-goal-coverage")


def validate(c, policy):
    fields(policy, "work waits")
    work, waits = policy["work"], policy["waits"]
    require("handover" in c and type(work) is dict and type(waits) is list and (work or waits)
            and all(digest(key) for key in waits) and waits == sorted(set(waits)), "wrong-goal-coverage")
    owners, dispatches, proofs = {}, set(), set()
    for ref, grant in work.items():
        fields(grant, "goal target holder run generation coordinator role stage next session taskId "
                      "dispatchId spec at until proof")
        domain(c, grant)
        check_dispatch(grant)
        seat = c["supervision"]["seats"]["observer"]
        identity = grant["run"], grant["generation"]
        dispatch = (*identity, grant["dispatchId"])
        require(sha256(wire(grant)) == digest(ref) and grant["run"] != c["run"]
                and owners.setdefault(identity, grant["coordinator"]) == grant["coordinator"]
                and grant["role"] in ("implementation", "review", "verification")
                and grant["next"] == c["stages"][grant["stage"]]["next"] and digest(grant["spec"])
                and grant["session"] not in (c["coordinator"], c["origin"])
                and grant["dispatchId"] != seat["dispatchId"] and grant["taskId"] != seat["taskId"]
                and dispatch not in dispatches and grant["proof"] not in proofs, "wrong-goal-coverage")
        dispatches.add(dispatch)
        proofs.add(grant["proof"])


def pin(c, *, work=(), waits=()):
    """Comparison value for a new mandate, before the anchor. Creates no files or grants."""
    require(type(work) is tuple and type(waits) is tuple, "wrong-goal-coverage")
    policy = dict(work={sha256(raw): frame(raw) for raw in work}, waits=sorted(map(sha256, waits)))
    require(len(policy["work"]) == len(work), "duplicate-goal-source")
    validate(c, policy)
    for raw in waits:
        row = frame(raw)
        wait_fields(c, row)
        digest(row["wake"])
    return policy


def scope(c, claim):
    """Only the referenced native Task and Dispatch may be projected in this domain."""
    grant = c.get("coverage", {}).get("work", {}).get(digest(claim["coverage"]))
    require(grant and claim["kind"] == "assigned" and "authority" not in claim
            and claim["goal"] == c["goal"] and claim["by"] == c["owner"]
            and all(claim[k] == grant[k] for k in IDENTITY)
            and type(claim["at"]) is type(claim["until"]) is int
            and grant["at"] <= claim["at"] < claim["until"] <= grant["until"]
            and grant["proof"] != digest(claim["proof"]), "wrong-goal-coverage")
    return dict(c, **{k: grant[k] for k in DOMAIN})


def wait_fields(c, row):
    fields(row, "goal kind at by proof " + WAIT, "wake")
    domain(c, row)
    require(row["kind"] == "historical-wait" and row["by"] == c["owner"]
            and row["trigger"] in ("worker_done", "handoff") and digest(row["blocker"])
            and type(row["woke_at"]) is int and row["at"] <= row["woke_at"], "wrong-historical-wait")


def wake_clock(wait, clock):
    seconds, nanos = native.raw_time(clock)
    latest = seconds * 1000 + (nanos // 1_000_000 if "." in clock else 999)
    require(latest >= wait["at"] and native.milliseconds(clock) <= wait["woke_at"], "wrong-historical-wake")


def wakeup(c, wait, bound_run, message, *, task=None, show=None, dispatch=None):
    """The old listener's custodian reduces a verified wait result, never a current inbox."""
    wait_fields(c, wait)
    require("wake" not in wait and bound_run["id"] == wait["run"]
            and type(bound_run["consumer_generation"]) is int
            and bound_run["consumer_generation"] == wait["generation"], "wrong-historical-wait")
    row = decode(message)
    require(row["type"] == wait["trigger"] and row["run_id"] == wait["run"]
            and row["to_handle"] == "run:" + wait["run"] and "from" not in row, "wrong-historical-wake")
    data = dict(wait=fingerprint(wait), source=sha256(message), message=row["id"],
                sender=row["from_handle"], created_at=row["created_at"])
    if wait["trigger"] == "worker_done":
        require(task is not None and show is not None, "missing-historical-worker")
        handle, payload = worker_message(row)
        check_dispatch(payload)
        require(payload["outcome"] in ("succeeded", "failed"), "wrong-historical-wake")
        assignment = dict(session=wait["session"], taskId=payload["taskId"], dispatchId=payload["dispatchId"],
                          spec=sha256(task["spec"].encode()))
        observer = c["supervision"]["seats"]["observer"]
        require(handle != observer["handle"] and assignment["dispatchId"] != observer["dispatchId"]
                and assignment["taskId"] != observer["taskId"], "supervision-is-not-work")
        ctx = SimpleNamespace(config={k: wait[k] for k in DOMAIN})
        obs = native.inspect(ctx, [task], {}, assignment, original=show, dispatch=dispatch)
        require(obs["state"] in ("exited", "task-ended") and obs["handle"] == fingerprint(handle),
                "wrong-historical-wake")
        # The same Dispatch can be the resolver for a different stage.
        # Retain its actual fields, separately from the listener's wake time.
        terminal = dict(spec=assignment["spec"], dispatch_clock=show["dispatch"]["dispatchedAt"],
                        **{k: obs[k] for k in ("state", "clock", "also", "task_status") if k in obs})
        data.update(worker=obs["source"], identity=obs["identity"], taskId=assignment["taskId"],
                    dispatchId=assignment["dispatchId"], terminal=terminal)
    else:
        require(task is show is dispatch is None, "wrong-historical-wake")
    validate_wake(wait, data)
    return wire(data)


def validate_wake(row, data):
    base = "wait source message sender created_at"
    if row["trigger"] == "worker_done":
        fields(data, base + " worker identity taskId dispatchId", "terminal")
        check_dispatch(data)
        require(digest(data["worker"]) and digest(data["identity"])
                and re.fullmatch("structworker_" + UUID, identifier(data["sender"])), "wrong-historical-wake")
        if "terminal" in data:
            end = fields(data["terminal"], "spec dispatch_clock state clock", "also task_status")
            require(digest(end["spec"]) and end["state"] in ("exited", "task-ended")
                    and type(end.get("also", {})) is dict, "wrong-historical-wake")
            native.task_terminal(end)
            native.check_end(end["dispatch_clock"], end["clock"], *end.get("also", {}).values())
            wake_clock(row, end["clock"])
    else:
        fields(data, base)
        require(data["sender"] == row["session"], "wrong-historical-wake")
    wake_clock(row, data["created_at"])
    require(data["wait"] == fingerprint({k: v for k, v in row.items() if k != "wake"})
            and digest(data["source"]) and re.fullmatch("msg_[a-z0-9_-]+", identifier(data["message"])),
            "wrong-historical-wake")


def terminal_readings(wait, data, through):
    """Only the primary completion was bounded by the wait. Other fields may arrive later."""
    if "terminal" not in data:
        return []  # A legacy digest cannot reconstruct an original clock.
    end = data["terminal"]
    obs = dict(identity=data["identity"], handle=fingerprint(data["sender"]), source=data["worker"],
               started=native.milliseconds(end["dispatch_clock"]), observed=through,
               at=native.observed_end(end["clock"], wait["woke_at"]),
               **{k: end[k] for k in ("state", "clock", "also", "task_status") if k in end})
    return native.readings(obs, through)


def complete(ctx, records, through, verify):
    """All independently pinned sources are mandatory. Historical waits can never be live."""
    policy = ctx.config["coverage"]
    work = {row["coverage"] for row in records.values() if "coverage" in row}
    waits = {ref for ref, row in records.items() if row["kind"] == "historical-wait"}
    require(work == policy["work"].keys() and waits == set(policy["waits"]), "incomplete-goal-coverage")
    owners = {(g["run"], g["generation"]): g["coordinator"] for g in policy["work"].values()}
    messages, sources, workers = set(), set(), []
    for ref in sorted(waits):
        row = records[ref]
        wait_fields(ctx.config, row)
        block = records.get(row["blocker"])
        releases = [r for r in records.values() if r["kind"] == "released" and r["ref"] == ref]
        require(owners.setdefault((row["run"], row["generation"]), row["coordinator"]) == row["coordinator"]
                and block and block["kind"] == "blocked" and block["stage"] == row["stage"]
                and block["resolver"] == row["session"] and block["reason"] in ("dependency", "permission", "failure")
                and block["at"] <= row["at"] and len(releases) == 1
                and releases[0]["reason"] != "answered"
                and row["woke_at"] <= releases[0]["at"] <= through, "incomplete-historical-wait")
        data = frame(verify(ctx, dict(proof=digest(row["wake"]))))
        validate_wake(row, data)
        # The original mailbox row has a Run, but no consumer generation.
        # A later holder cannot turn the same message into a second wake.
        key = row["run"], data["message"]
        require(key not in messages and data["source"] not in sources, "reused-historical-wake")
        messages.add(key)
        sources.add(data["source"])
        if row["trigger"] == "worker_done":
            observer = ctx.config["supervision"]["seats"]["observer"]
            require(data["sender"] != observer["handle"] and data["dispatchId"] != observer["dispatchId"]
                    and data["taskId"] != observer["taskId"], "supervision-is-not-work")
            workers.append((row, data, terminal_readings(row, data, through)))
    return workers


def binding(scope, row):
    return scope["run"], scope["generation"], row["dispatchId"]


def dispatch_key(row):
    # A pinned foreign scope uniquely binds Run, generation and Dispatch.
    if "coverage" in row:
        return row["coverage"], row["dispatchId"]
    return row.get("dispatchId")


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


def cutoffs(records, observations, through=None):
    """Bind each registration before applying releases, losses and permanent exits."""
    starts = {dispatch_key(records[o["ref"]]): o["started"] for o in observations
              if "identity" in o and "started" in o and records[o["ref"]]["kind"] in WORK}
    premature = {ref for ref, row in records.items() if row["kind"] in WORK
                 and row["at"] < starts.get(dispatch_key(row), 0)}
    ends, losses = {}, {}

    def stop(ref, at, dispatch_loss):
        if ref in premature or (through is not None and at > through):
            return
        ends[ref] = min(ends.get(ref, at), at)
        claim = records.get(ref)
        if dispatch_loss and claim and claim["kind"] in WORK:
            key = dispatch_key(claim)
            if key in starts:  # No cross-claim effect until the original start is known.
                losses.setdefault(key, []).append(at)

    for row in records.values():
        if row["kind"] == "released":
            stop(row["ref"], row["at"], row["reason"] == "lost")
    for obs in observations:
        if lost(obs) and records[obs["ref"]]["kind"] in WORK:
            stop(obs["ref"], obs["at"], True)
    exited = dispatch_ends(records, observations)
    for times in losses.values():
        times.sort()
    for ref, claim in records.items():
        if claim["kind"] not in WORK or ref in premature:
            continue
        key = dispatch_key(claim)
        if key in exited:
            stop(ref, exited[key]["at"], False)
        times = losses.get(key)
        if times:
            # Later recovery starts a new lease. An equal start has no duration.
            i = bisect_left(times, claim["at"])
            if i < len(times):
                stop(ref, times[i], False)
    return ends, premature


def witnessed(obs, claim, ends):
    """The cutoff can be shared. The evidence of work must belong to this registration."""
    if obs["state"] == "active":
        limit = min(claim["until"], ends.get(obs["ref"], claim["until"]))
        return "observed" in obs and claim["at"] <= obs["observed"] <= limit
    # Only a projection of the assignment itself carries its observation
    # window. A linked historical wake supplies clocks, never work.
    return obs["state"] in ENDED and ("observed" not in obs or "fresh_until" in obs)


def linked_ends(records, scopes, sources, workers, bind):
    """Correlate only the same native Dispatch, never a stage or an open issue."""
    duties, owners, starts, links = {}, {}, {}, []
    for ref, scope in scopes.items():
        duties.setdefault(binding(scope, records[ref]), []).append(ref)
    for wait, data, readings in workers:
        key = binding(wait, data)
        identity = wait["session"], data["taskId"], data["identity"], data["sender"]
        require(owners.setdefault(key, identity) == identity, "changed-goal-dispatch")
        if readings:
            terminal = data["terminal"]
            assignment = terminal["spec"], terminal["dispatch_clock"]
            require(starts.setdefault(key, assignment) == assignment, "changed-goal-dispatch")
            bind(key, readings)
        refs = duties.get(key, ())
        if not refs:
            continue  # A wait can have a resolver with no business assignment.
        for ref in refs:
            claim = records[ref]
            require(scopes[ref]["coordinator"] == wait["coordinator"]
                    and claim["session"] == wait["session"] and claim["taskId"] == data["taskId"]
                    and ("terminal" not in data or claim["spec"] == data["terminal"]["spec"]),
                    "changed-goal-dispatch")
            for obs in sources.get(ref, ()):
                require(obs["identity"] == data["identity"] and obs["handle"] == fingerprint(data["sender"]),
                        "changed-goal-dispatch")
        if not readings:
            # Old, already pinned projections have only a digest. Require
            # the matching original exit rather than manufacturing its time.
            require(any(obs["state"] in ("exited", "task-ended") and obs["source"] == data["worker"]
                        for ref in refs for obs in sources.get(ref, ())), "missing-historical-terminal")
            continue
        for ref in refs:
            if not any(obs["state"] in ("active", "exited", "task-ended") for obs in sources.get(ref, ())):
                continue  # Never convert a wake into a work observation.
            claim = records[ref]
            require(readings[0]["started"] <= claim["at"], "changed-goal-dispatch")
            # A loss before a genuine recovery is historical. A permanent
            # exit still fences every later progress claim on this Dispatch.
            links.append((ref, [r for r in readings if r["state"] != "lost" or r["at"] >= claim["at"]]))
    return links


def recency(obs):
    # Two observations of the same instant can only attest their common interval.
    return obs["observed"], -obs["fresh_until"]


def active_readings(observations):
    latest = {}
    for obs in observations:
        if obs["state"] == "active" and "fresh_until" in obs:
            ref = obs["ref"]
            latest[ref] = max(latest.get(ref, obs), obs, key=recency)
    return latest


def pending(records, observations, at):
    """An expired grant or a failed read cannot certify the end of unresolved work."""
    ends, _ = cutoffs(records, observations, at)
    # A handover fixes every registration, including subsequent work
    # projected by the original coordinator without a foreign grant.
    claims = {ref: row for ref, row in records.items() if row["kind"] == "assigned" and row["at"] <= at}
    if not claims:
        return []
    confirmed, fresh = set(), {}
    for obs in observations:
        ref = obs["ref"]
        if ref not in claims:
            continue
        if not witnessed(obs, claims[ref], ends) or (obs["state"] == "active" and obs["observed"] > at):
            continue
        confirmed.add(ref)
        if obs["state"] == "active":
            fresh[ref] = max(fresh.get(ref, obs), obs, key=recency)
    return sorted(ref for ref, row in claims.items() if ref not in confirmed or (
        ref not in ends and at >= min(row["until"], fresh[ref]["fresh_until"])))
