"""An explicitly limited, independently fenced interval of the original mandate.

These functions only compare custody records. They cannot certify completeness,
write a holder record, change an address or supply an operational permission.
"""
import re

from . import goal_access as access, goal_facts as facts, goal_handover as transfer, goal_native as native
from .common import digest, fields, fingerprint, identifier, require, sha256
from .flow import frame, wire

BOUNDARY_PROOFS = "lineage exclusive intents queue returns work waits decisions closures revocations"
CURRENT_PROOFS = "permission coverage exclusive"
CHANGES = {"facts", "issue", "submitted", "suppressed", "unknown", "rejected", "receipt", "received", "handled",
           "request-status"}


def manifest(c, root, batch, *, at, until, proof, boundary):
    """Bind the original address, first batch, cut evidence and previously unknown period."""
    m = transfer.contents(c, root, batch, at, until, proof)
    cut = frame(boundary)
    require(type(cut) is dict and type(cut.get("recovery")) is dict, "wrong-goal-segment")
    m.update(version=2, segment=dict(start=cut["recovery"].get("at"), boundary=sha256(boundary)))
    raw = wire(m)
    transfer.header(c, raw, limited=True)
    boundary_refs(c, m, cut)
    return raw


def boundary_refs(c, m, cut):
    fields(cut, "goal target anchor holder head received through owner origin observer "
                "recovery epochs carried proofs")
    require(all(cut[k] == m[k] for k in ("goal", "anchor", "holder", "head", "received"))
            and all(cut[k] == c[k] for k in ("target", "owner", "origin"))
            and cut["observer"] == fingerprint(c["supervision"]["seats"]["observer"])
            and type(cut["through"]) is int and cut["through"] == m["at"], "wrong-goal-segment")
    recovery = fields(cut["recovery"], "at claim observation role proof")
    require(type(recovery["at"]) is int and recovery["at"] == m["segment"]["start"]
            and recovery["role"] in ("implementation", "review", "verification")
            and digest(recovery["claim"]) in m["originals"]
            and digest(recovery["observation"]) in m["observations"], "unproved-goal-recovery")
    refs = [digest(recovery["proof"]), *fields(cut["proofs"], BOUNDARY_PROOFS).values()]
    # Never infer retirement from an empty directory or an expired worker.
    # Even a generation without a sender needs independent non-issuance evidence.
    require(type(cut["epochs"]) is list and cut["epochs"], "missing-goal-retirement")
    generations, attempts = set(), []
    for epoch in cut["epochs"]:
        require(type(epoch) is dict, "wrong-goal-generation")
        if "unissued" in epoch:
            fields(epoch, "run generation unissued")
            refs.append(epoch["unissued"])
        else:
            fields(epoch, "run generation retired_at grant send reopen recover attempts")
            require(type(epoch["retired_at"]) is int and c["received_at"] <= epoch["retired_at"] <= m["at"],
                    "missing-goal-retirement")
            require(type(epoch["attempts"]) is list and all(digest(ref) for ref in epoch["attempts"])
                    and sorted(epoch["attempts"]) == epoch["attempts"], "wrong-goal-attempt")
            attempts.extend(epoch["attempts"])
            refs.extend(epoch[k] for k in ("grant", "send", "reopen", "recover"))
        identity = epoch["run"], epoch["generation"]
        require(re.fullmatch("run_[a-z0-9_-]+", identifier(epoch["run"]))
                and type(epoch["generation"]) is int and epoch["generation"] > 0
                and identity not in generations, "wrong-goal-generation")
        generations.add(identity)
    require(sorted(attempts) == m["attempts"], "incomplete-goal-attempts")
    require(all(digest(ref) for ref in refs) and len(set(refs)) == len(refs)
            and not set(refs).intersection((m["proof"], m["segment"]["boundary"], c["origin_route"]["proof"])),
            "reused-goal-proof")
    return refs


def originals(ctx, data, verify):
    """Reread the underlying originals even after a successful first import."""
    m, initial = data["manifest"], data["records"]
    cut = frame(verify(ctx, dict(proof=m["segment"]["boundary"])))
    refs = boundary_refs(ctx.config, m, cut)
    require(not set(refs).intersection(r["proof"] for r in (*initial.values(), *data["attempts"])),
            "reused-goal-proof")
    retired = {ref: e["retired_at"] for e in cut["epochs"] for ref in e.get("attempts", [])}
    require(all(r["issued_at"] <= retired[sha256(wire(r))] for r in data["attempts"]), "wrong-goal-attempt")
    for ref in refs:
        verify(ctx, dict(proof=ref))
    start = m["segment"]["start"]
    carried = sorted(key for key, r in initial.items() if r["at"] <= start)
    require(cut["carried"] == carried, "incomplete-goal-boundary")
    recovery = cut["recovery"]
    claim = initial[recovery["claim"]]
    require(claim["kind"] == "assigned" and claim["at"] == start, "unproved-goal-recovery")
    scope = access.scope(ctx.config, claim, initial.get(claim.get("authority")))
    obs = frame(verify(ctx, dict(proof=recovery["observation"])))
    require(obs["ref"] == recovery["claim"] and obs["observation"]["state"] in facts.ENDED | {"active"},
            "unproved-goal-recovery")
    # The progress original and the coordinator's native projection are
    # different evidence. Mere dispatch, liveness or a new mandate do not cut a gap.
    work = fields(frame(verify(ctx, recovery)), "goal target holder run generation taskId dispatchId session "
                  "identity role stage next at until action source")
    require(all(work[k] == scope[k] for k in ("goal", "target", "run", "generation"))
            and type(work["generation"]) is int and work["holder"] == m["holder"]
            and work["identity"] == obs["observation"]["identity"] and work["role"] == recovery["role"]
            and all(work[k] == claim[k] for k in ("stage", "next", "taskId", "dispatchId", "session", "at", "until"))
            and type(work["at"]) is type(work["until"]) is int
            and work["action"] == "business-progress"
            and digest(work["source"]) not in refs and work["source"] not in (
                claim["proof"], recovery["observation"], obs["observation"]["source"], m["proof"]),
            "unproved-goal-recovery")
    verify(ctx, dict(proof=work["source"]))
    return recovery


def recovery(c, evidence, records, readings):
    """A dispatch, question, status or supervisor alone cannot cut an old gap."""
    ref, start = evidence["claim"], evidence["at"]
    claim = records.get(ref)
    require(claim and claim["kind"] == "assigned" and claim["at"] == start
            and claim["session"] not in (c["owner"], c["origin"])
            and not any(r["kind"] in facts.CLOSED and r["at"] <= start for r in records.values())
            and any(row["kind"] == "observed" and row["ref"] == ref
                    and row["proof"] == evidence["observation"] for row in records.values()),
            "unproved-goal-recovery")
    if "coverage" in claim:
        require(c["coverage"]["work"][claim["coverage"]]["role"] == evidence["role"],
                "wrong-goal-coverage")
    require(ref in facts.replay(c, records, readings, start)["active"], "unproved-goal-recovery")


def cursor(m, events):
    # Read-only checks and renewals do not invalidate a comparison. Any
    # change of evidence or any new effect does, including an unknown write.
    for entry in reversed(events):
        if entry["action"] in CHANGES or (entry["action"] == "observation" and "observed" not in entry["data"]):
            return fingerprint(entry), entry["at"]
    return sha256(wire(m)), m["at"]


def review(c, raw, *, head, cursor, at, until, proofs, prompt=None):
    """Independent custody's comparison bytes for the existing route lease."""
    m = transfer.header(c, raw, limited=True)
    require(type(at) is type(until) is int and m["at"] <= at < until <= c["origin_route"]["until"]
            and digest(head) and digest(cursor), "wrong-goal-review-window")
    refs = fields(proofs, CURRENT_PROOFS).values()
    require(all(digest(r) for r in refs) and len(set(refs)) == len(refs)
            and not set(refs).intersection((m["proof"], m["segment"]["boundary"])), "reused-goal-proof")
    if prompt is not None:
        fields(prompt, "level gap_since key")
        level, gap = prompt["level"], prompt["gap_since"]
        require(level in dict(native.LEVELS) and type(gap) is int and m["segment"]["start"] <= gap
                and gap + dict(native.LEVELS)[level] <= at
                and prompt["key"] == fingerprint([c["goal"], level, gap]), "wrong-goal-prompt")
    return wire(dict(manifest=sha256(raw), head=head, cursor=cursor, at=at, until=until,
                     proofs=proofs, prompt=prompt))


def authorized(ctx, m, route, verify):
    """Only the independent route registry can bind a review to the two live endpoints."""
    raw = verify(ctx, dict(proof=route["permission"]))
    row = fields(frame(raw), "manifest head cursor at until proofs prompt")
    expected = review(ctx.config, wire(m), head=row["head"], cursor=row["cursor"], at=route["at"],
                      until=route["until"], proofs=row["proofs"], prompt=row["prompt"])
    require(raw == expected, "wrong-goal-review")
    boundary = frame(verify(ctx, dict(proof=m["segment"]["boundary"])))
    require(not set(row["proofs"].values()).intersection(boundary_refs(ctx.config, m, boundary)),
            "reused-goal-proof")
    for ref in row["proofs"].values():
        verify(ctx, dict(proof=ref))
    return row


def status(c, m, events):
    value, changed = cursor(m, events)
    return dict(mode="limited", unverified=[c["received_at"], m["segment"]["start"]],
                received=m["received"], verified_from=m["segment"]["start"], boundary=m["segment"]["boundary"],
                cursor=value, changed_at=changed, through=m["at"], pending=True)


def current(state, row, at):
    require(row["cursor"] == state["cursor"] and state["changed_at"] <= row["at"] <= at < row["until"],
            "stale-goal-review")
    state.update(through=row["at"], until=row["until"], head=row["head"], pending=False)


def check_prompt(c, row, level, gap):
    expected = dict(level=level, gap_since=gap, key=fingerprint([c["goal"], level, gap]))
    require(row["prompt"] == expected, "missing-goal-prompt-review")
