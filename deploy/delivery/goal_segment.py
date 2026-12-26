"""An explicitly limited, independently fenced interval of the original mandate.

These functions only compare custody records. They cannot certify completeness,
write a holder record, change an address or supply an operational permission.
"""
import re

from . import goal_access as access, goal_facts as facts, goal_handover as transfer, goal_native as native
from .common import Blocked, decode, digest, fields, fingerprint, identifier, require, sha256
from .flow import frame, wire

BOUNDARY_PROOFS = "lineage exclusive intents queue returns work waits decisions closures revocations"
CURRENT_PROOFS = "permission coverage exclusive"
CHANGES = {"facts", "issue", "submitted", "return-seen", "suppressed", "unknown", "rejected", "receipt", "received",
           "handled", "request-status", "segment-input", "segment-reconciled", "dispatch-conflict"}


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


def references(value):
    """Only identities already known to the custody protocol, including inventory keys."""
    if type(value) is dict:
        for key, item in value.items():
            yield from references(key)
            yield from references(item)
    elif type(value) in (tuple, list):
        for item in value:
            yield from references(item)
    elif type(value) is str and value.startswith("sha256:"):
        yield value


def output_keys(raw):
    # A digest string or the same canonical record without its final LF
    # cannot stand in for an independent business artifact.
    body = raw.rstrip(b"\n")
    keys = {sha256(raw), sha256(body), sha256(body + b"\n")}
    literal = raw.strip().strip(b'"')
    if re.fullmatch(rb"(?:sha256:)?[a-f0-9]{64}", literal):
        keys.add("sha256:" + literal[-64:].decode("ascii"))
    elif raw.lstrip().startswith((b"{", b"[")):
        try:
            keys.add(fingerprint(decode(raw)))
        except (Blocked, ValueError, RecursionError):
            pass  # An opaque artifact still has its exact byte identity.
    return keys


def control_keys(*values):
    """Reserve both protocol references and the records they denote, including envelopes."""
    keys = set(references(values))

    def index(value):
        if type(value) in (dict, list):
            keys.update((fingerprint(value), sha256(wire(value))))
            for part in value.values() if type(value) is dict else value:
                index(part)

    for value in values:
        index(value)
    return keys


def custody_keys(ctx, m, verify):
    _, binding = transfer.commitment(ctx.config, wire(m))
    keys = control_keys(ctx.config, m, frame(binding))
    if "origin_route" in ctx.config:
        keys.update(control_keys(frame(verify(ctx, ctx.config["origin_route"]))))
    if "segment" in m:
        cut = frame(verify(ctx, dict(proof=m["segment"]["boundary"])))
        keys.update(control_keys(cut, frame(verify(ctx, cut["recovery"]))))
    return keys


def record_keys(ctx, records, verify, *, pending=False):
    """Reserve the projection itself and every embedded control identity."""
    keys = control_keys(records)
    for row in records.values():
        if row["kind"] == "observed":
            raw = verify(ctx, row)
        elif row["kind"] == "historical-wait":
            raw = verify(ctx, dict(proof=row["wake"]))
        else:
            continue
        if pending:
            # Read-ahead precedes validation. An invalid original can still
            # be independently excluded. A missing one cannot be inspected.
            keys.update(output_keys(raw))
            try:
                projection = decode(raw)
            except (Blocked, ValueError, RecursionError):
                continue
        else:
            projection = frame(raw)
        keys.update(control_keys(projection))
    return keys


def distinct(recovery, *items):
    # An embedded projection (for example, either original route capture)
    # is the same control record as its separately supplied wire bytes.
    require(recovery["output"].isdisjoint(control_keys(*items)), "unproved-goal-recovery")


def check_records(ctx, recovery, records, verify):
    require(recovery["output"].isdisjoint(record_keys(ctx, records, verify)), "unproved-goal-recovery")


def originals(ctx, data, verify, events=()):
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
            and work["action"] == "business-progress" and digest(work["source"]),
            "unproved-goal-recovery")
    evidence = dict(recovery, output=output_keys(verify(ctx, dict(proof=work["source"]))))
    mapping = frame(verify(ctx, ctx.config["origin_route"]))
    distinct(evidence, ctx.config, cut, data, mapping, sha256(wire(m)))
    check_records(ctx, evidence, initial, verify)
    for event in events:
        if event["action"] == "facts":
            check_records(ctx, evidence, event["data"], verify)
        if event["action"] == "segment-reconciled":
            verify_ruling(ctx, m, event["data"], evidence, verify)
    if any(event["action"] == "segment-reconciled" for event in events):
        evidence["retired"] = review_history(ctx, m, events, verify)
    return evidence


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
    distinct(ctx._recovery, row, route)
    boundary = frame(verify(ctx, dict(proof=m["segment"]["boundary"])))
    require(not set(row["proofs"].values()).intersection(boundary_refs(ctx.config, m, boundary)),
            "reused-goal-proof")
    for ref in row["proofs"].values():
        verify(ctx, dict(proof=ref))
    return row


def scoped(c, records, batch):
    """A foreign subject or unbound submitter cannot put the holder on hold."""
    known = {**records, **batch}
    reviewers = {c.get("verifier")} | {r["session"] for r in known.values() if r["kind"] == "verifier-bound"}
    coordinators = {c["coordinator"]} | {r["coordinator"] for r in known.values() if r["kind"] == "execution-bound"}
    coordinators.update(r["coordinator"] for r in c.get("coverage", {}).get("work", {}).values())
    for ref, row in batch.items():
        source = known.get(row.get("ref"), {})
        if row["kind"] == "observed":
            if row["by"] not in coordinators:
                continue
            if source.get("kind") in facts.WORK:
                authority = known.get(source.get("authority"))
                grant = c.get("coverage", {}).get("work", {}).get(source.get("coverage"))
                if row["by"] != (grant or authority or c).get("coordinator"):
                    continue
        elif row["kind"] == "entity-accepted" and row["by"] not in reviewers:
            continue
        elif row["kind"] == "released" and source and row["by"] != source.get("resolver", c["owner"]):
            continue
        elif row["kind"] == "holder-wait" and row["holder"] != c["handover"]["holder"]:
            continue
        yield ref


def presentations(events, waiting):
    """Connected submissions, including earlier pending members seen together later."""
    if not waiting:
        return []
    groups = []
    for event in events:
        if event["action"] != "segment-input":
            continue
        presented = set(event["data"])
        separate = []
        for group in groups:
            if presented.isdisjoint(group):
                separate.append(group)
            else:
                presented.update(group)
        groups = [*separate, presented]
    return [group & waiting.keys() for group in groups if not group.isdisjoint(waiting)]


def check_peers(waiting, added):
    """Old delta-only checkpoints can still show two claims to one exclusive slot."""
    def slot(row):
        kind = row["kind"]
        if kind in ("verifier-bound", "execution-bound", "direct"):
            return kind
        if kind in ("notice-result", "dispatch-reviewed"):
            return kind, row["ref"]

    selected = {slot(row) for row in added.values()} - {None}
    require(all(slot(waiting[key]) not in selected for key in waiting.keys() - added.keys()),
            "incomplete-goal-resubmission")


def pending_full(ctx, waiting, records, sources, verify, events):
    """An immutable, already established field cannot be replaced by a rejected reread."""
    if not waiting:
        return {}
    witnessed, statuses, presented = {}, {}, {}
    for event in events:
        if event["action"] == "handover":
            presented[None] = event["at"]  # Linked historical waits.
            presented.update(dict.fromkeys(event["data"]["records"], event["at"]))
        elif event["action"] in ("segment-input", "facts"):
            for key in event["data"]:
                presented.setdefault(key, event["at"])
    for ref, readings in sources.items():
        dispatch = facts.dispatch_key(records[ref])
        for item in readings:
            if "clock" in item:
                field = dispatch, item["state"]
                if field not in witnessed or witnessed[field]["at"] > item["at"]:
                    witnessed[field] = item
    closing, _ = facts.closure(records)
    pending = dict(waiting)
    projected, first, cleared = {}, {}, set()

    def note(key, dispatch, obs):
        status = native.task_terminal(obs)
        if status:
            at = presented[key]
            pair = dispatch, status
            first[pair] = min(first.get(pair, at), at)
            if obs["state"] == "unlinked" or "linkage" in obs:
                cleared.add(dispatch)

    for key, dispatch, obs in ctx._task_inputs:
        note(key, dispatch, obs)
        if obs["state"] != "unlinked":
            statuses.setdefault(dispatch, []).append(obs)
    for key, row in waiting.items():
        if facts.after_close(row, closing):
            # Keep the presentation. It cannot change any interval before
            # the accepted close. Limited custody still needs its own ruling.
            del pending[key]
            continue
        if row["kind"] != "observed" or row["ref"] not in records:
            continue
        claim = records[row["ref"]]
        scope = access.scope(ctx.config, claim, records.get(claim.get("authority")))
        try:
            raw = verify(ctx, row)
            data = frame(raw)
            if any(k in data and data[k] != scope[k] for k in ("goal", "run", "generation", "coordinator")):
                del pending[key]  # Explicitly outside the admitted binding.
                continue
            obs = access.projected(scope, row, claim, raw)
            readings = native.readings(obs, row["at"])
        except (Blocked, OSError, ValueError, KeyError, TypeError, RecursionError):
            continue  # Absence or an unclassified projection proves nothing.
        if facts.after_close(row, closing, readings):
            del pending[key]
            continue
        dispatch = facts.dispatch_key(claim)
        projected[key] = dispatch, obs, readings
        note(key, dispatch, obs)

    # Inspect both sides before making any resolution, independent of input order.
    for key, (dispatch, obs, readings) in projected.items():
        status = native.task_terminal(obs)
        if status:
            # A terminal Task value is a separate source, even without a
            # Task clock. No member of a refused group fixes the outcome.
            original = statuses.get(dispatch)
            if not original:
                continue
            fixed = native.task_terminal(original[0])
            if fixed != status:
                # Neither a first conflicting value nor its later-arriving
                # opposite can itself be the read after the disagreement.
                disputed = max(presented[key], first[dispatch, fixed])
                if not any(item["observed"] > disputed and (dispatch not in cleared or "linkage" in item)
                           and ("identity" not in obs or item["identity"] == obs["identity"])
                           for item in original):
                    continue
                if obs["state"] == "unlinked":
                    if obs["task_clock"] is None or (dispatch, "task-ended") in witnessed:
                        del pending[key]
                    continue
            elif obs["state"] == "unlinked":
                if any("linkage" in item and item["observed"] >= obs["observed"]
                       and native.matches_index(obs, item["linkage"]) for item in original):
                    del pending[key]
                continue
        # A different clock on a frozen source is inadmissible. Keep a
        # hold for any new field or a tighter whole-second witness, though.
        if all("clock" in item and (old := witnessed.get((dispatch, item["state"])))
               and (old["clock"] != item["clock"] or old["at"] <= item["at"]) for item in readings):
            del pending[key]
    return pending


def checkpoints(m, events):
    """Only confirmed facts or a bound custody ruling can clear presented originals."""
    waiting, excluded, heads, retired = {}, set(), {m["head"]}, set()
    for event in events:
        kind, data = event["action"], event["data"]
        if kind == "segment-input":
            require(all(sha256(wire(row)) == ref for ref, row in data.items()), "wrong-goal-original")
            waiting.update(data)
        elif kind == "dispatch-conflict" and "segment" not in m:
            # The precise, durable Dispatch challenge now owns these inputs.
            # A missing or unrelated peer is still pending. Limited custody
            # additionally needs its original, independently bound ruling.
            for ref in data["inputs"]:
                waiting.pop(ref, None)
        elif kind == "facts":
            for ref in data:
                waiting.pop(ref, None)
        elif kind == "check":
            head = data["state"].get("segment", {}).get("head")
            if head:
                heads.add(head)
        elif kind == "segment-reconciled":
            keys = data["excluded"].keys()
            require(keys <= waiting.keys() and data["review"]["head"] not in heads, "wrong-goal-ruling")
            excluded.update(keys)
            for ref in keys:
                del waiting[ref]
            retired.update(heads)
            heads.add(data["review"]["head"])
    return waiting, excluded, heads, retired


def status(c, m, events, *, retired_views=()):
    value, changed = cursor(m, events)
    waiting, _, _, retired = checkpoints(m, events)
    result = dict(mode="limited", unverified=[c["received_at"], m["segment"]["start"]],
                  received=m["received"], verified_from=m["segment"]["start"], boundary=m["segment"]["boundary"],
                  cursor=value, changed_at=changed, through=m["at"], pending=True)
    if events:  # Keep the immutable import receipt byte-compatible.
        result.update(pending_inputs=sorted(waiting), retired_heads=sorted(retired.union(retired_views)))
        cases, decisions = transfer.disputes(events, {k: row for e in events if e["action"] == "facts"
                                                    for k, row in e["data"].items()})
        if cases.keys() - decisions.keys():
            result["pending_dispatches"] = sorted(cases.keys() - decisions.keys())
    return result


def reconciliation(c, raw, *, head, cursor, at, excluded):
    """Comparison only. An independent original for each disproved pending input."""
    m = transfer.header(c, raw, limited=True)
    require(digest(head) != m["head"] and digest(cursor) and type(at) is int and m["at"] <= at
            and type(excluded) is dict and excluded and all(digest(k) and digest(v) for k, v in excluded.items())
            and excluded.keys().isdisjoint(excluded.values()) and len(set(excluded.values())) == len(excluded),
            "wrong-goal-ruling")
    return wire(dict(kind="segment-reconciliation", manifest=sha256(raw), head=head,
                     cursor=cursor, at=at, excluded=excluded))


def verify_ruling(ctx, m, data, recovery, verify):
    row, excluded = data["review"], data["excluded"]
    require(row["prompt"] is None and row["manifest"] == sha256(wire(m))
            and verify(ctx, dict(proof=sha256(wire(row)))) == wire(row), "wrong-goal-ruling")
    expected = reconciliation(ctx.config, wire(m), head=row["head"], cursor=row["cursor"],
                              at=row["at"], excluded=excluded)
    require(verify(ctx, dict(proof=row["proofs"]["coverage"])) == expected, "wrong-goal-ruling")
    distinct(recovery, row, list(excluded.values()))
    for ref in (*row["proofs"].values(), *excluded.values()):
        verify(ctx, dict(proof=ref))


def route_controls(ctx, route, verify):
    """A witnessed lease is control evidence even if it expired before the next check."""
    raw = verify(ctx, dict(proof=route["permission"]))
    reserved = control_keys(route)
    try:
        comparison = frame(raw)
    except (Blocked, ValueError, RecursionError):
        # An opaque permission is still reserved. It cannot certify a head.
        return reserved, None
    reserved.update(control_keys(comparison))
    # Prove retention, not current authority. The old comparison never
    # authorizes a new action, and expiry does not erase its dependencies.
    if "segment" in ctx._handover and comparison.get("manifest") == sha256(wire(ctx._handover)):
        proofs = comparison.get("proofs")
        if type(proofs) is dict and proofs.keys() == set(CURRENT_PROOFS.split()):
            for ref in proofs.values():
                reserved.update(output_keys(verify(ctx, dict(proof=digest(ref)))))
    return reserved, comparison


def review_history(ctx, m, events, verify):
    """Replay in order. Do not infer source freshness from a successful check or send."""
    manifest = sha256(wire(m))
    rulings = sum(e["action"] == "segment-reconciled" for e in events)
    reserved = custody_keys(ctx, m, verify) if rulings else set()
    seen, retired, leases = {}, set(), set()
    for event in events:
        kind, data = event["action"], event["data"]
        if isinstance(data, dict) and "route" in data:
            route = data["route"]
            key = fingerprint(route)
            if key not in leases:
                leases.add(key)
                controls, view = route_controls(ctx, route, verify)
                reserved.update(controls)
                if view and view.get("manifest") == manifest:
                    try:
                        head = digest(view.get("head"))
                    except Blocked:
                        pass  # No valid head, but the control bytes remain reserved.
                    else:
                        seen.setdefault(head, set()).add(route["permission"])
        if not rulings:
            continue  # Verify archived dependencies, but no exclusion needs a source inventory.
        if kind == "segment-reconciled":
            review = data["review"]
            head = review["head"]
            # A read of these same ruling bytes (including an interrupted
            # comparison) is harmless. A different view of H makes H old.
            require(seen.get(head) == {sha256(wire(review))}, "wrong-goal-ruling")
            retired.update(seen.keys() - {head})
            for proof in data["excluded"].values():
                raw = verify(ctx, dict(proof=proof))
                identities = output_keys(raw)
                require(identities.isdisjoint(reserved), "reused-goal-proof")
                reserved.update(identities)
            rulings -= 1
        if kind == "segment-input":
            # No disposition can borrow from a peer, including one still
            # unverified. Later presentations do not change an earlier ruling.
            reserved.update(record_keys(ctx, data, verify, pending=True))
        if kind in ("facts", "handover", "dispatch-conflict"):
            records = data if kind == "facts" else data["inputs" if kind == "dispatch-conflict" else "records"]
            reserved.update(record_keys(ctx, records, verify))
            for row in records.values():
                if row["kind"] == "dispatch-reviewed":
                    proof = digest(frame(verify(ctx, row))["proof"])
                    reserved.update(output_keys(verify(ctx, dict(proof=proof))))
        reserved.update(control_keys(event))
    return retired


def ruling(ctx, m, events, row, at, verify):
    """Reconcile only disputed inputs. No replacement or removal of an accepted fact."""
    waiting, _, heads, _ = checkpoints(m, events)
    position, changed = cursor(m, events)
    require(waiting and row["cursor"] == position and changed <= row["at"] <= at < row["until"]
            and row["head"] not in heads and row["prompt"] is None, "wrong-goal-ruling")
    decision = frame(verify(ctx, dict(proof=row["proofs"]["coverage"])))
    excluded = decision.get("excluded")
    require(type(excluded) is dict and excluded.keys() <= waiting.keys(), "wrong-goal-ruling")
    data = dict(review=row, excluded=excluded)
    verify_ruling(ctx, m, data, ctx._recovery, verify)
    ctx._recovery["retired"] = review_history(
        ctx, m, [*events, dict(action="segment-reconciled", data=data)], verify)
    return data


def current(state, row, at):
    require(not state.get("pending_inputs") and not state.get("pending_dispatches")
            and row["head"] not in state.get("retired_heads", ())
            and row["cursor"] == state["cursor"] and state["changed_at"] <= row["at"] <= at < row["until"],
            "stale-goal-review")
    state.update(through=row["at"], until=row["until"], head=row["head"], pending=False)


def check_prompt(c, row, level, gap):
    expected = dict(level=level, gap_since=gap, key=fingerprint([c["goal"], level, gap]))
    require(row["prompt"] == expected, "missing-goal-prompt-review")
