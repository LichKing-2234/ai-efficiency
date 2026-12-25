"""Fixed-route foreground delegation. No Run adoption, dispatch or mailbox enumeration."""
import os
import re
from types import SimpleNamespace

from . import goal_native as native, orca
from .common import decode, digest, fields, fingerprint, require, sha256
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


def project(c, assigned, task, show, at, until):
    """Reduce an authorized coordinator's Task and Dispatch. No coordinator call or mail."""
    row = frame(assigned)
    observation = native.inspect(SimpleNamespace(config=c), [task], {}, row, original=show)
    return wire(dict(goal=c["goal"], run=c["run"], generation=c["generation"], coordinator=c["coordinator"],
                     ref=sha256(assigned), at=at, until=until, observation=observation))


def projected(c, entry, claim, raw):
    p = fields(frame(raw), "goal run generation coordinator ref at until observation")
    require(type(p["generation"]) is int and all(p[k] == c[k] for k in ("goal", "run", "generation", "coordinator"))
            and type(p["at"]) is type(p["until"]) is int and p["at"] == entry["at"]
            and p["ref"] == entry["ref"] and p["at"] < p["until"] <= c["supervision"]["until"],
            "wrong-goal-projection")
    obs = fields(p["observation"], "state started identity handle source", "clock at reason mail")
    require(type(obs["started"]) is int and obs["started"] <= claim["at"] <= p["at"]
            and digest(obs["identity"]) and digest(obs["source"]) and digest(obs["handle"]),
            "invalid-goal-observation")
    if obs["state"] == "active":
        require("clock" not in obs and "at" not in obs, "invalid-goal-observation")
    else:
        require(obs["state"] in ("exited", "task-ended", "lost")
                and type(obs["at"]) is int and claim["at"] <= native.milliseconds(obs["clock"]) == obs["at"] <= p["at"]
                and (obs["state"] != "lost" or obs["reason"] == "goal-capability-revoked"),
                "invalid-goal-observation")
    return dict(obs, observed=p["at"], fresh_until=p["until"])


def bind(ctx, role, clock):
    c = ctx.config
    if "supervision" not in c:
        require(role == "observer", "no-goal-delegation")
        orca.binding(ctx)
        return
    grant = c["supervision"]
    require(role in grant["seats"] and grant["at"] <= clock() < grant["until"], "wrong-goal-delegation")
    own = grant["seats"][role]
    require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(own["session"]), "wrong-goal-caller")
    # dispatch-show exposes the consumer generation on the caller's own
    # task. Keep only the comparisons, never the brief or capability data.
    d = orca.call(ctx, "dispatch-show", "--task", own["taskId"])["dispatch"]
    scope = d["host_scope"]
    if type(scope) is str:
        scope = decode(scope.encode())
    require(d["run_id"] == c["run"] and type(d["consumer_generation"]) is int
            and d["consumer_generation"] == c["generation"]
            and d["id"] == own["dispatchId"] and d["task_id"] == own["taskId"]
            and d["assignee_handle"] == own["handle"] and scope == {"kind": "local", "hostId": "local"}
            and session(d["creator_orca_session_id"]) == session(c["coordinator"])
            and session(d["assignee_orca_session_id"]) == session(own["session"])
            and d["process_incarnation"] == "structured:" + session(own["session"])
            and d["status"] == "dispatched" and d["completed_at"] is None
            and d["capability_revoked_at"] is None and d["termination_reason"] is None,
            "wrong-goal-membership")
    show = orca.call(ctx, "worker-show", "--dispatch", own["dispatchId"])
    native.live(show)
    require(native.worker_identity(c, own, own["handle"], show) == own["identity"]
            and d["dispatched_at"] == show["dispatch"]["dispatchedAt"]
            and native.milliseconds(d["dispatched_at"]) <= grant["at"], "changed-goal-seat")
    require(grant["at"] <= clock() < grant["until"], "expired-goal-delegation")


def route(c, level):
    role = "origin" if level == "origin" else "owner"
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
    require(grant and grant["mode"] == "receipt-test", "no-receipt-seat")
    actor = session(os.environ.get("ORCA_AGENT_SESSION_ID"))
    matches = [role for role in ("owner", "origin") if session(grant["seats"][role]["session"]) == actor]
    require(len(matches) == 1, "wrong-goal-recipient")
    return matches[0]


def receiver_mail(ctx, role, message, attempts, at):
    c = ctx.config
    seats = c["supervision"]["seats"]
    own, sender = seats[role], seats["observer"]
    require(isinstance(message, str) and re.fullmatch(r"msg_[a-z0-9_-]+", message), "invalid-goal-message")
    inbox = orca.call(ctx, "check", "--dispatch", own["dispatchId"], "--all", "--types", "question")
    rows = [m for m in inbox["messages"] if m.get("id") == message]
    require(len(rows) == 1, "missing-or-conflicting-goal-message")
    row = rows[0]
    address, extra = route(c, role)
    require(row["run_id"] == c["run"] and row["type"] == "question"
            and row["from_handle"] in (sender["session"], sender["handle"], "dispatch:" + sender["dispatchId"])
            and row["to_handle"] in (address, own["handle"]), "wrong-goal-message")
    clock = row["created_at"]
    created = native.milliseconds(clock)
    # SQLite mail clocks may be second-precision; preserve the actual clock
    # and require overlap with the issue interval, never synthesize precision.
    precision = 999 if "." not in clock else 0
    matches = [a for a in attempts if a["level"] == role and a["goal"] == c["goal"]
               and a["key"] == fingerprint([c["goal"], role, a["gap_since"]])
               and a["to"] == address and all(a.get(k) == v for k, v in extra.items())
               and a["gap_since"] + dict(native.LEVELS)[role] <= a["issued_at"] <= created + precision
               and created <= at and native.notice(a) == (row["subject"], row["body"])]
    require(len(matches) == 1, "wrong-goal-message")
    return dict(key=matches[0]["key"], message=message, level=role, goal=c["goal"], clock=clock,
                recipient=own["dispatchId"], source=fingerprint({k: row[k] for k in (
                    "id", "run_id", "type", "from_handle", "to_handle", "created_at", "subject", "body")}))
