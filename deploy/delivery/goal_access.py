"""Fixed-route foreground delegation. No Run adoption, dispatch or mailbox enumeration."""
import os
import re
from types import SimpleNamespace

from . import goal_coverage, goal_native as native, orca
from .common import digest, fields, fingerprint, require, sha256
from .flow import frame, wire
from .peers import UUID, check_dispatch, session


def seat(c, role, actor, bound_run, task, show):
    """Minimize coordinator originals before handing a seat to the authorized holder."""
    d = show["dispatch"]
    require(bound_run["id"] == task["run_id"] == c["run"]
            and type(task["created_by_run_generation"]) is type(bound_run["consumer_generation"]) is int
            and bound_run["consumer_generation"] == task["created_by_run_generation"] == c["generation"]
            and task["id"] == d["taskId"] and task["dispatch_id"] == d["id"]
            and task["status"] == "dispatched" and task["completed_at"] is None,
            "wrong-goal-membership")
    native.live(show)
    row = dict(role=role, session=actor, taskId=task["id"], dispatchId=d["id"],
               run=c["run"], generation=c["generation"], handle=task["assignee_handle"],
               spec=sha256(task["spec"].encode()))
    row["identity"] = native.worker_identity(c, row, row["handle"], show)
    return row


def validate(c):
    grant = fields(c["supervision"], "mode goal target coordinator at until seats")
    require(grant["mode"] in ("original", "receipt-test")
            and all(grant[k] == c[k] for k in ("goal", "target", "coordinator"))
            and type(grant["at"]) is type(grant["until"]) is int
            and c["received_at"] <= grant["at"] < grant["until"], "wrong-goal-delegation")
    seats = fields(grant["seats"], "observer owner origin" if grant["mode"] == "receipt-test" else "observer")
    for role, row in seats.items():
        fields(row, "role session taskId dispatchId run generation handle spec identity")
        check_dispatch(row)
        digest(row["spec"])
        digest(row["identity"])
        require(row["role"] == role and row["run"] == c["run"] and type(row["generation"]) is int
                and row["generation"] == c["generation"] and re.fullmatch("structworker_" + UUID, row["handle"])
                and row["session"] == "orca_session_id:" + session(row["session"])
                and row["session"] not in (c["coordinator"], c["owner"], c["origin"], c.get("verifier")),
                "wrong-goal-membership")
    for key in ("session", "taskId", "dispatchId", "handle"):
        require(len({r[key] for r in seats.values()}) == len(seats), "duplicate-goal-seat")


def scope(c, claim, authority):
    """Select only the original Run or the exact reference bound to this work."""
    if "coverage" in claim:
        require(authority is None, "wrong-goal-authority")
        return goal_coverage.scope(c, claim)
    if "authority" not in claim:
        require(authority is None, "wrong-goal-authority")
        return c
    require(authority and authority["kind"] == "execution-bound" and authority["goal"] == c["goal"]
            and authority["by"] == c["coordinator"] and sha256(wire(authority)) == claim["authority"]
            and authority["at"] <= claim["at"], "wrong-goal-authority")
    return dict(c, **{key: authority[key] for key in ("run", "generation", "coordinator")})


def subject(c, assigned, authority):
    row = frame(assigned)
    require(row["goal"] == c["goal"] and row["kind"] in ("assigned", "wait"), "wrong-goal-projection")
    if "coverage" in row:
        goal_coverage.validate(c, c.get("coverage"))
    return scope(c, row, frame(authority) if authority is not None else None), row


def unlinked(c, assigned, task, at, until, *, authority=None):
    """Hold a cleared index for corroboration. It cannot prove progress or an exit."""
    c, row = subject(c, assigned, authority)
    require("handover" in c and row["kind"] == "assigned" and native.task_binding(c, row, task)
            and type(at) is type(until) is int and row["at"] <= at < until <= c["supervision"]["until"],
            "wrong-goal-projection")
    status, clock = task["status"], task["completed_at"]
    source = native.index_source(c, row, status, clock)
    if clock is not None:
        native.observed_end(clock, at)
    obs = dict(state="unlinked", source=source, status=status, task_clock=clock)
    return wire(dict(goal=c["goal"], run=c["run"], generation=c["generation"], coordinator=c["coordinator"],
                     ref=sha256(assigned), at=at, until=until, observation=obs))


def project(c, assigned, task, show, at, until, *, authority=None, dispatch=None):
    """Reduce originals in the authorized source domain. Never fetch another seat's records."""
    c, row = subject(c, assigned, authority)
    require(show is not None, "goal-observation-unavailable")
    observation = native.inspect(SimpleNamespace(config=c), [task], {}, row, original=show, dispatch=dispatch)
    require(type(at) is int and observation["started"] <= row["at"] <= at, "invalid-goal-observation")
    if "clock" in observation:
        observation["at"] = native.observed_end(observation["clock"], at)
        require(all(o["at"] >= row["at"] for o in native.readings(observation, at)), "invalid-goal-exit")
    return wire(dict(goal=c["goal"], run=c["run"], generation=c["generation"], coordinator=c["coordinator"],
                     ref=sha256(assigned), at=at, until=until, observation=observation))


def projected(c, entry, claim, raw):
    p = fields(frame(raw), "goal run generation coordinator ref at until observation")
    require(type(p["generation"]) is int and all(p[k] == c[k] for k in ("goal", "run", "generation", "coordinator"))
            and type(p["at"]) is type(p["until"]) is int and p["at"] == entry["at"]
            and p["ref"] == entry["ref"] and p["at"] < p["until"] <= c["supervision"]["until"],
            "wrong-goal-projection")
    obs = p["observation"]
    if obs["state"] == "unlinked":
        fields(obs, "state status task_clock source")
        require("handover" in c and claim["kind"] == "assigned" and claim["at"] <= p["at"]
                and obs["source"] == native.index_source(c, claim, obs["status"], obs["task_clock"]),
                "wrong-goal-projection")
        if obs["task_clock"] is not None:
            native.observed_end(obs["task_clock"], p["at"])
        return dict(obs, observed=p["at"])
    fields(obs, "state started identity handle source", "clock at reason mail also linkage")
    require(type(obs["started"]) is int and obs["started"] <= claim["at"] <= p["at"]
            and digest(obs["identity"]) and digest(obs["source"]) and digest(obs["handle"]),
            "invalid-goal-observation")
    require(all(fingerprint(seat["handle"]) != obs["handle"] for seat in c["supervision"]["seats"].values()),
            "supervision-is-not-work")
    if obs["state"] == "active":
        require("clock" not in obs and "at" not in obs, "invalid-goal-observation")
    else:
        end = native.observed_end(obs["clock"], p["at"])
        require(obs["state"] in ("exited", "task-ended", "lost")
                and type(obs["at"]) is int and claim["at"] <= obs["at"] <= p["at"]
                and (obs["at"] == end or ("handover" not in c and obs["at"] == native.milliseconds(obs["clock"])))
                and (obs["state"] != "lost" or obs["reason"] == "goal-capability-revoked"),
                "invalid-goal-observation")
    if "linkage" in obs:
        link = fields(obs["linkage"], "index status dispatch")
        clock = obs["clock"] if obs["state"] == "task-ended" else obs.get("also", {}).get("task-ended")
        require((obs["state"] in ("exited", "lost") or
                 (obs["state"] == "task-ended" and "lost" in obs.get("also", {})))
                and digest(link["dispatch"])
                and link["index"] == native.index_source(c, claim, link["status"], clock),
                "wrong-goal-projection")
    return dict(obs, observed=p["at"], fresh_until=p["until"])


def pending_links(scopes, records, notices, sources):
    """Never infer a Dispatch exit from the Task index or extend an old active read."""
    if not notices:
        return []
    keys = {ref: goal_coverage.binding(domain, records[ref]) for ref, domain in scopes.items()}
    confirmed = {}
    for ref, observations in sources.items():
        for obs in observations:
            if "linkage" in obs:
                confirmed.setdefault(keys[ref], []).append(obs)
    pending = set()
    for ref, notice in notices:
        key = keys[ref]
        if not any(o["observed"] >= notice["observed"] and (
                o["linkage"]["index"] == notice["source"] or
                (notice["task_clock"] is None and notice["status"] in ("dispatched", o["linkage"]["status"])))
                for o in confirmed.get(key, ())):
            pending.add(key)
    return [ref for ref, key in keys.items() if key in pending]


def bind(ctx, role, clock):
    c = ctx.config
    if "supervision" not in c:
        require(role == "observer", "no-goal-delegation")
        orca.binding(ctx)
        return
    grant = c["supervision"]
    if "handover" in c and role in ("owner", "origin"):
        require(role == recipient(c) and grant["at"] <= clock() < grant["until"], "wrong-goal-recipient")
        if "origin_route" in c:
            # Only the caller can confirm its own local Run. No upstream terminal override.
            run, _ = native.current_run(ctx, c["owner"] if role == "owner" else None)
            bound = c if role == "owner" else c["origin_route"]
            require(run["id"] == bound["run"] and run["consumer_generation"] == bound["generation"],
                    "wrong-orca-run")
        elif role == "owner":
            orca.binding(ctx)
        require(grant["at"] <= clock() < grant["until"], "expired-goal-delegation")
        return
    require(role in grant["seats"] and grant["at"] <= clock() < grant["until"], "wrong-goal-delegation")
    own = grant["seats"][role]
    require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(own["session"]), "wrong-goal-caller")
    if "origin_route" in c and os.environ.get("ORCA_TERMINAL_HANDLE"):
        require(os.environ["ORCA_TERMINAL_HANDLE"] == own["handle"], "wrong-goal-caller")
    # dispatch-show exposes the consumer generation on the caller's own
    # task. Keep only the comparisons, never the brief or capability data.
    result, _ = native.local_read(ctx, "dispatch-show", "--task", own["taskId"])
    d = result["dispatch"]
    require(native.dispatch_binding(c, own, d) == own["handle"]
            and d["status"] == "dispatched" and d["completed_at"] is None
            and d["capability_revoked_at"] is None and d["termination_reason"] is None,
            "wrong-goal-membership")
    show, _ = native.local_read(ctx, "worker-show", "--dispatch", own["dispatchId"])
    native.live(show)
    require(native.worker_identity(c, own, own["handle"], show) == own["identity"]
            and d["dispatched_at"] == show["dispatch"]["dispatchedAt"]
            and native.milliseconds(d["dispatched_at"]) <= grant["at"], "changed-goal-seat")
    require(grant["at"] <= clock() < grant["until"], "expired-goal-delegation")


def destination_role(level):
    return "origin" if level == "origin" else "owner"


def route(c, level):
    role = destination_role(level)
    grant = c.get("supervision")
    if not grant:
        return c[role], {}
    sender = grant["seats"]["observer"]
    extra = dict(sender=sender["session"], mode=grant["mode"], dispatch=sender["dispatchId"])
    if grant["mode"] == "receipt-test":
        require(level in ("owner", "origin"), "invalid-receipt-probe")
        return "dispatch:" + grant["seats"][role]["dispatchId"], extra
    if c[role] == c["coordinator"]:
        return "run:" + c["run"], extra
    return c[role], extra


def recipient(c):
    grant = c.get("supervision")
    require(grant and (grant["mode"] == "receipt-test" or "handover" in c), "no-receipt-seat")
    actor = session(os.environ.get("ORCA_AGENT_SESSION_ID"))
    matches = [role for role in ("owner", "origin")
               if session(c[role] if "handover" in c else grant["seats"][role]["session"]) == actor]
    require(len(matches) == 1, "wrong-goal-recipient")
    return matches[0]


def issued_for(c, attempt, role):
    if attempt.get("historical") or attempt["goal"] != c["goal"]:
        return False
    level = attempt["level"]
    if level == "blocked":
        scope = attempt.get("scope")
        if role != "owner" or not scope or not set(scope) <= attempt["plan"]["blocked"].keys():
            return False
    else:
        scope = attempt["gap_since"]
        if level != role or scope + dict(native.LEVELS)[role] > attempt["issued_at"]:
            return False
    return attempt["key"] == fingerprint([c["goal"], level, scope])


def receiver_mail(ctx, role, message, attempts, at):
    c = ctx.config
    require("origin_route" not in c, "missing-goal-route-proof")
    seats = c["supervision"]["seats"]
    sender = seats["observer"]
    require(isinstance(message, str) and re.fullmatch(r"msg_[a-z0-9_-]+", message), "invalid-goal-message")
    address, extra = route(c, role)
    if "handover" in c:
        # No terminal override. The upstream session must see its own exact row.
        args = ("--run", c["run"]) if role == "owner" else ()
        senders = (sender["session"], sender["handle"], "dispatch:" + sender["dispatchId"])
        destination = c[role]
    else:
        own = seats[role]
        args = ("--dispatch", own["dispatchId"])
        senders = (sender["handle"],)
        destination = own["dispatchId"]
    inbox = orca.call(ctx, "check", *args, "--all", "--types", "question")
    rows = [m for m in inbox["messages"] if m.get("id") == message]
    require(len(rows) == 1, "missing-or-conflicting-goal-message")
    row = rows[0]
    require(row["run_id"] == c["run"] and row["type"] == "question"
            and row["from_handle"] in senders and row["to_handle"] == address, "wrong-goal-message")
    clock = row["created_at"]
    created, latest = native.bounds(clock)
    # SQLite mail clocks may be second-precision; preserve the actual clock
    # and require overlap with the issue interval, never synthesize precision.
    matches = [a for a in attempts if issued_for(c, a, role) and a["issued_at"] <= latest
               and a["to"] == address and all(a.get(k) == v for k, v in extra.items())
               and created <= at and native.notice(a) == (row["subject"], row["body"])]
    require(len(matches) == 1, "wrong-goal-message")
    return dict(key=matches[0]["key"], message=message, level=matches[0]["level"], goal=c["goal"], clock=clock,
                recipient=destination, source=fingerprint({k: row[k] for k in (
                    "id", "run_id", "type", "from_handle", "to_handle", "created_at", "subject", "body")}))
