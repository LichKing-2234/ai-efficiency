"""The only private continuation after both natural CI receipts. No tag, release or production gate."""
from .common import MAX_AGE, digest, fields, fingerprint, require
from .flow_checks import equal
from .local_acceptance import capacity

PREDECESSORS = {"promote": ("prepared", "prepare-promotion"),
                "inspect-promotion": ("promotion", "promote"),
                "restore": ("validation", "independent-site-check"),
                "inspect-restore": ("restoration", "restore"),
                "close": ("restored", "inspect-restore"),
                "inspect-close": ("closure", "close")}


def subject(scope):
    # Both the candidate (artifact provenance) and actual squash commit
    # (deployment authorization) are required. They are not interchangeable.
    keys = ("anchor", "grant", "target", "site", "provision", "environment", "fixture", "candidate", "tree",
            "suite", "round", "build", "build_id", "artifact", "index", "image", "application", "number",
            "pr", "pr_ci", "merge", "integrated", "main_receipt", "main_ci")
    return {k: scope[k] for k in keys}


def check_handoff(op):
    """Reopen the accepted build and inspection before each site effect."""
    scope = op.scope
    build = op.prior(scope["build"], {"build"})
    inspection = op.prior(scope["artifact"], {"inspect-artifact"})
    site = op.prior(scope["provision"], {"provision"}).terminal["data"]
    artifact = build.terminal["data"]
    require(inspection.args["build"] == scope["build"]
            and inspection.terminal["actor"] != build.terminal["actor"]
            and inspection.terminal["data"]["artifact"] == artifact
            and fingerprint(inspection.terminal["data"]["order"]) == scope["order"]
            and artifact["commit"] == scope["candidate"] and artifact["tree"] == scope["tree"]
            and artifact["repository"] == scope["target"]["repository"]
            and artifact["images"][scope["target"]["platform"]] == scope["image"]
            and artifact["index"] == scope["index"] and artifact["build"] == scope["build_id"]
            and site["environment"] == scope["environment"] and site["fixture"] == scope["fixture"]
            and site["target"] == scope["target"] and site["local"] == scope["site"]["local"],
            "wrong-promotion-source")
    if op.action == "prepare-promotion":
        landed = op.prior(scope["main_ci"], {"main-ci"})
        require(landed.terminal["data"]["tested"] == scope["integrated"], "wrong-integration")
    else:
        key, predecessor = PREDECESSORS[op.action]
        earlier = op.prior(op.args[key], {predecessor})
        equal(subject(earlier.scope), subject(scope))


def finish_private(run, order, suite, independent):
    from .workflow import checks

    scope = run.scope
    wanted = subject(scope)
    previous = order["previous_release"]
    prior = {k: previous[k] for k in ("commit", "image")}
    candidate = dict(commit=scope["candidate"], image=scope["image"])
    policy = run.order["control"]
    receipts = {k: scope[k] for k in ("build", "artifact", "application", "pr", "pr_ci",
                                         "merge", "main_receipt", "main_ci")}

    def observed(action, arguments, expected, *, extra="", distinct=(), until=None):
        public = run.order["lane"] == "public-rehearsal"
        comparison = public and action in ("inspect-promotion", "inspect-restore")
        if comparison or (public and action == "restore"):
            arguments["baseline"] = run.native.baseline
        if comparison:
            extra += " comparison"
        result = run.external(action, dict(arguments, subject=wanted), independent=set(distinct), until=until)
        require(result is not None, "expired-local-preflight")
        data = fields(result.data, "subject observed_at " + " ".join(expected) + " " + extra)
        equal(data["subject"], wanted)
        require(type(data["observed_at"]) is int and result.sent <= data["observed_at"] <= result.at,
                "stale-flow-observation")
        equal({k: data[k] for k in expected}, expected)
        if comparison:
            from .public_baseline import compare
            compare(run, data, green=action == "inspect-promotion")
        receipts[action] = result.anchor
        return result

    ready = observed("prepare-promotion", dict(previous_release=previous),
                     dict(active=prior, candidate=candidate, isolated=True), extra="available",
                     distinct={run.native.actor("promote")})
    capacity(scope["site"]["capacity"], ready.data["available"])
    run.bind(ready.data["available"])
    promoted = observed("promote", dict(prepared=ready.anchor), dict(active=candidate),
                        distinct={ready.actor}, until=ready.data["observed_at"] + MAX_AGE)
    inspected = observed("inspect-promotion", dict(promotion=promoted.anchor),
                         dict(active=candidate, ready=True, isolated=True), extra="checks",
                         distinct={promoted.actor, run.native.actor("build")})
    # These are new, read-only site observations. No earlier case or write
    # claim is reissued. The native validator must inspect the source bytes.
    results = inspected.data["checks"]
    require(type(results) is dict and results.keys() == suite["requirements"].keys(), "incomplete-review-coverage")
    run.bind_rows(results)
    for check in results.values():
        for reference in fields(check, "positive negative side_effects").values():
            run.original(digest(reference))

    measurements = [inspected.anchor]
    proof = run.external("independent-site-check", dict(acceptance=wanted, measurements=measurements),
                         independent=independent | {promoted.actor, inspected.actor})
    data = fields(proof.data, "acceptance measurements model checks")
    equal(data["acceptance"], wanted)
    require(data["model"] == policy["workers"]["validator"]["model"]
            and data["measurements"] == fingerprint(measurements), "wrong-acceptance-receipt")
    checks(run, suite, data["checks"])
    if getattr(run.native, "site_required", False):
        from . import site_validation
        queue, auth = site_validation.history(run.native)
        worker = site_validation.only(queue, site_validation.ACTION)
        require(site_validation.verify(worker, auth, final=True) == proof.anchor, site_validation.CHANGED)
    receipts["independent-site-check"] = proof.anchor
    restored = observed("restore", dict(validation=proof.anchor, previous_release=previous), dict(active=prior))
    verified = observed("inspect-restore", dict(restoration=restored.anchor),
                        dict(active=prior, ready=True, isolated=True), distinct={restored.actor})
    closed = observed("close", dict(restored=verified.anchor), dict(closed=True))
    observed("inspect-close", dict(closure=closed.anchor),
             dict(environment_absent=True, volume_absent=True, network_absent=True, others_unchanged=True),
             distinct={closed.actor})
    if getattr(run.native, "site_required", False):
        site_validation.closed(run.native, receipts)
    run.stage = "private-closed"
    result = ("public-rehearsal-restored-and-closed" if run.order["lane"] == "public-rehearsal"
              else "private-restored-and-closed")
    return dict(result=result, candidate=scope["candidate"],
                integration_ref=fingerprint(policy["integration"]), protection=policy["protection"],
                integrated=scope["integrated"], image=scope["image"], receipts=receipts)
