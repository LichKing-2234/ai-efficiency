"""Independent, private comparison of a finished directory step. Never a field action."""
from delivery import assurance
from delivery.common import ROOT, Blocked, canonical, digest, fingerprint, require, sha256
from delivery.flow import directory, wire
from delivery.journal import locked
from delivery.local_acceptance import LocalProgress

from . import business, field, formal, matrix, policy, store


def _frozen(ctx, facts):
    """Reconstruct the single order already bound by the independent artifact inspection."""
    source = ctx.scope["source"]
    assurance.check_source(source)
    require(assurance.tool_version() == source["tool"], "wrong-assurance-tool")
    require(sha256(assurance.CRITERIA.read_bytes()) == source["criteria"], "wrong-assurance-criteria")
    result = formal.inspected(ctx, field.inspection(ctx, facts))
    field.check_link(ctx, facts.prior(["inspect-artifact"]), ctx.scope["artifact"], result)
    require(all(ctx.scope[k] == v for k, v in formal.projection(result).items()), "wrong-field-projection")
    return result["order"], formal.assigned(ctx, field.created(ctx, facts))["instance"]


def _finished(ctx, order, instance, result, finish):
    """The authenticated inspector reads v1 after finish. Never append or try to resume it."""
    job, task = ctx.job, ctx.args
    state = job.root / "state"
    directory(state)
    with locked(state / "v1") as log:
        progress = LocalProgress(order, log)
        progress.check_evidence()
        require(progress.baseline is not None and not progress.conflict and progress.admission
                and progress.binding == ctx.scope["order"] and order["suite"] == ctx.scope["suite"]
                and progress.instances.get(task["instance"]) == instance, "wrong-settlement-order")
        # The request is anchored to the claim head, not to the latest status.
        # A later successful step must not change an earlier step's identity.
        pairs = [(a, b) for a, b in zip(log.events, log.events[1:])
                 if b["previous"] == job.request["v1"]]
        require(len(pairs) == 1, "missing-settlement-finish")
        claim, end = pairs[0]
        require(claim["action"] == "claim" and fingerprint(claim) == job.request["v1"]
                and claim["data"] == dict(instance=instance, write=task["mode"] == "write",
                                           **{k: task[k] for k in ("case", "step", "token")})
                and end["action"] == "finish" and fingerprint(end) == digest(finish)
                and canonical(end["data"]) == canonical(result)
                and progress.results[task["token"]] == result, "wrong-settlement-finish")
        steps = [s for c, s in progress.steps if c == task["case"] and s["id"] == task["step"]]
        require(len(steps) == 1 and steps[0]["mode"] == task["mode"], "wrong-settlement-step")
        frozen = digest(steps[0]["expect"])
        status = result["outcome"]
        if status == "observed":
            status = "passed" if result["actual"] == frozen else "failed"
        require(status == "passed" or (log.head == finish and progress.stop
                and progress.stop["token"] == task["token"] and progress.stop["outcome"] == status),
                "unbound-settlement-stop")
        return frozen, status


def _compare(ctx, facts, predicates, frozen):
    task = facts.get("measurement")
    definition = business.definition_for(ctx.plan, task["probe"], task["parameters"])
    response = facts.get("response")
    require(business.expectation(definition=definition, predicates=predicates) == frozen,
            "changed-business-predicates")
    if "failure" in response:
        # A prefix is not a vector. Do not even compare missing operands.
        return dict(verdict="unobserved", unobserved=sorted(predicates["checks"]),
                    unproven=[], confirmed_differences=[], failure=response["failure"])
    result = business.judge(definition=definition, predicates=predicates, frozen=frozen,
                            raw=facts.raw("events"), key=facts.key[7:], result=response,
                            site=ctx.site["local"]["name"])
    require(wire({k: result[k] for k in facts.get("business")}) == facts.raw("business"),
            "changed-business-observation")
    return dict(unobserved=[], **{k: result[k] for k in ("verdict", "unproven", "confirmed_differences")})


def _record(*, job, inspector, custody, predicates, finish):
    # The host authenticates the independent custodian and retains both heads.
    # A role identifier is a binding, never an alternative grant.
    ctx = field.Scope(job)
    require(ctx.action == "measure" and ctx.scope["lane"] == policy.PUBLIC and ctx.plan
            and digest(inspector) == ctx.plan["freeze"]["inspector"]
            and inspector not in ctx.flow["control"]["field_actors"].values(), "wrong-settlement-inspector")
    store.folder(custody)
    for path in (job.root, job.repo, ROOT.parent.parent):
        require(not custody.is_relative_to(path) and not path.is_relative_to(custody),
                "wrong-settlement-location")
    facts = store.Facts(job.root, job.accepted["request"])
    writing = ctx.args["mode"] == "write"
    missing = "unresolved-write-operation" if writing else "unresolved-measurement-operation"
    require(facts.present(), missing)
    original = field.reduce(ctx, facts.load(), verify=False)
    require(original["outcome"] == "done", missing)
    order, instance = _frozen(ctx, facts)
    data = original["data"]
    frozen, status = _finished(ctx, order, instance, data, finish)
    comparison = _compare(ctx, facts, predicates, frozen)
    gap = bool(comparison["unproven"] or comparison["unobserved"])
    mismatch = bool(comparison["confirmed_differences"])
    require(status == ("unknown" if gap else "failed" if mismatch else "passed"),
            "inconsistent-settlement")
    write = "not-applicable"
    if writing:
        audit = facts.get("write-audit")
        if facts.get("measurement")["probe"] == "browser.save":
            write = "committed" if audit["after"]["committed"] == 1 else "unresolved"
        else:
            write = "unresolved" if comparison["unobserved"] else "source-checked"
    reasons = [reason for reason, present in (("business-failure", mismatch),
               ("unproven", comparison["unproven"]), ("unobserved", comparison["unobserved"]),
               ("unresolved-write", write == "unresolved")) if present]
    record = dict(version=1, inspector=inspector, location=directory(custody),
                  scope={k: ctx.scope[k] for k in ("anchor", "order", "suite", "round", "source")},
                  request=facts.key, operation=original["operation"], original=original["evidence"],
                  claim=job.request["v1"], finish=finish, step=facts.get("directory-step"),
                  instance=fingerprint(instance), frozen=frozen, v1=data, status=status, write=write,
                  originals=field.measurement_proof(facts), counts=facts.get("counts"),
                  denominators=matrix.directory_contract(ctx.bindings["candidate"]),
                  reasons=reasons, must_stop=bool(reasons), replay=False, **comparison)
    return custody / ("settlement-" + facts.key[7:]), record


def seal(*, job, inspector, custody, predicates, finish):
    """One independent original, outside the order. Return its digest for separate retention."""
    path, record = _record(job=job, inspector=inspector, custody=custody, predicates=predicates, finish=finish)
    return dict(anchor=store.put(path, wire(record)), record=record)


def reopen(*, job, inspector, custody, predicates, finish, anchor):
    """No fallback to seal. Recheck every source and the exact separately retained digest."""
    path, record = _record(job=job, inspector=inspector, custody=custody, predicates=predicates, finish=finish)
    try:
        raw = store.read(path)
    except FileNotFoundError:
        raise Blocked("missing-independent-settlement") from None
    require(sha256(raw) == digest(anchor) and raw == wire(record), "changed-independent-settlement")
    return dict(anchor=anchor, record=record)
