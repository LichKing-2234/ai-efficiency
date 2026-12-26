"""The ae-private-field-v2 provider. No runner, CLI, callback transport or action loop."""
import os
import subprocess
import tarfile
import time
import zipfile
import zlib
from pathlib import Path

from delivery.common import Blocked, MAX_AGE, decode, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file

from . import business, formal, policy, preparation, refs, store
from .actions import Station, driver_exit, select_probe, unaffected
from .capacity import backing_identity
from .evidence import check_capture
from .matrix import READS, program
from .policy import ACTIONS, POST, Scope, permit
from .readback import baseline as red_baseline, write_audit

ERRORS = (Blocked, OSError, EOFError, zlib.error, ValueError, TypeError, KeyError, IndexError, RecursionError,
          subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile)


def validate(config, site, actors):
    """Read-only bootstrap before any command is sent to Docker."""
    root = Path(config["custody"]["root"])
    base = policy.validated(config, site, actors, root)
    raw = raw_file(root / "flow.json")
    flow = decode(raw)
    policy.check_lane(flow, config)
    control, target = flow["control"], flow["intent"]["target"]
    require(flow["lane"] in ("private", policy.PUBLIC) and flow["before"] is None and flow["workspace"] == base["workspace"]
            and all(site[k] == control[k] for k in site) and control["field_actors"] == actors
            and target["context"] == target["namespace"] == site["local"]["name"]
            and target["repository"] == "ae-p1.invalid/" + site["local"]["name"]
            and (target["workload"], target["container"]) == ("ae", "app"), "wrong-isolated-target")
    refs.planned(flow)
    policy.check_target(dict(base, anchor=sha256(raw), platform=target["platform"]))
    if "prepare" not in config:
        paths = {k: config["backing"][k] for k in ("root", "data")}
        require(backing_identity(paths) == base["backing"], "wrong-colima-backing")
    originals = policy.originals(root, flow, config, target["platform"])
    policy.public_baseline(flow, config, originals["previous"])
    return True


def operation(ctx, action=None):
    name = action or ctx.action
    if name in ("assign", "measure", "resume-read"):
        key = [name, ctx.args["case"], ctx.args["step"]]
        if name == "measure" and action is None and ctx.args["mode"] == "read":
            path = ctx.job.root / "field" / ("once-" + store.slot_key(ctx.scope["anchor"], ["resume-read", *key[1:]]))
            if os.path.lexists(path):
                first = path.parent / ("once-" + store.slot_key(ctx.scope["anchor"], key))
                if frame(store.read(first))["request"] != ctx.job.accepted["request"]:
                    return [*key, "resumed"]
        return key
    return [name]


def check_link(ctx, prior, anchor, data):
    require(prior.intent["actor"] == ctx.flow["control"]["field_actors"][prior.intent["action"]]
            and prior.terminal(data) == digest(anchor), "wrong-field-dependency")


def previous(ctx, facts):
    prior = facts.prior(["provision"])
    data = formal.provision(ctx, prior)
    check_link(ctx, prior, ctx.scope["provision"], data)
    require(all(ctx.scope[k] == data[k] for k in ("environment", "fixture")), "wrong-site-identity")
    return prior.get("instance")


def checked_build(ctx, facts, station):
    built = facts.prior(["build"])
    verified = station.inspect_build(built)
    anchor = ctx.args["build"] if ctx.action == "inspect-artifact" else ctx.scope["build"]
    check_link(ctx, built, anchor, verified["artifact"])
    return verified


def inspection(ctx, facts):
    prior = facts.prior(["inspect-artifact"])
    # Only the oracle-free projection is loaded by the v1 executor.
    link = frame(store.read(prior.root / ("inspection-" + prior.key[7:])))
    require(link == dict(evidence=prior.result({})["evidence"], anchor=ctx.scope["artifact"])
            and prior.intent["actor"] == ctx.flow["control"]["field_actors"]["inspect-artifact"]
            and prior.intent["arguments"] == fingerprint(dict(build=ctx.scope["build"])), "wrong-inspection-link")
    projection, proof = prior.get("projection"), prior.get("inspection")
    artifact = proof["artifact"]
    require(all(projection[k] == ctx.scope[k] for k in ("order", "suite", "image", "environment", "fixture"))
            and artifact["images"] == {ctx.base["platform"]: ctx.scope["image"]}
            and artifact["commit"] == ctx.scope["candidate"] and artifact["tree"] == ctx.scope["tree"]
            and artifact["index"] == ctx.scope["index"] and artifact["build"] == ctx.scope["build_id"]
            and artifact["repository"] == ctx.scope["target"]["repository"], "wrong-field-projection")
    built = facts.prior(["build"])
    check_link(ctx, built, ctx.scope["build"], artifact)
    require(built.get("archive-intent") == proof, "wrong-isolated-artifact")
    return proof


def created(ctx, facts):
    result = facts.prior(["verify-local"])
    check_link(ctx, result, ctx.scope["local_verification"], formal.local(ctx, result))
    require(facts.owner(ctx.scope["anchor"], ["create", "candidate"]) == result.key
            and formal.seed(result) == formal.seed(facts.prior(["provision"])), "wrong-isolated-instance")
    return result


def assigned(ctx, facts):
    owner = created(ctx, facts)
    name = "resume-read" if len(facts.intent["effect"]) == 4 else "assign"
    assignment = facts.prior(operation(ctx, name))
    data = formal.assigned(ctx, owner)
    if name == "resume-read":
        data.update(proof=resume_proof(ctx, assignment))
        require(ctx.args["token"] != data["proof"]["token"], "reused-claim")
    check_link(ctx, assignment, ctx.args["assignment"], data)
    return owner.get("instance")


def resume_proof(ctx, facts):
    record = facts.get("review")
    return dict(source="independent-review", order=ctx.scope["order"], token=record["token"],
                instance=record["instance"], decision="retry-failed-read", evidence=facts.index["review"],
                checks=[dict(case=record["case"], step=record["step"], evidence=facts.index["read-original"])])


def read_original(ctx, facts, station, instance):
    """No inference of non-dispatch. Never retry unknown, withheld, browser or write operations."""
    stopped = fields(ctx.args["stopped"], "case step mode instance token expect outcome", "approved_instance")
    before = facts.prior(operation(ctx, "measure"))
    recorded = before.get("measurement")
    task = recorded["claim"]
    require(ctx.args["mode"] == "read" and stopped["outcome"] == "failed"
            and all(stopped[k] == task[k] for k in ("case", "step", "mode", "token", "instance"))
            and before.intent["actor"] != facts.intent["actor"] and recorded["instance"] == fingerprint(instance)
            and task["instance"] == instance["id"], "non-replayable")
    probe, params = select_probe(station.s, task, ctx.bindings["candidate"])
    require("number" not in params and probe.startswith("api.") and recorded["probe"] == probe, "non-replayable")
    raw, result = before.raw("events"), before.get("response")
    counts = check_capture(raw, before.key[7:], probe, params, result, site=ctx.site["local"]["name"])
    require(counts == before.get("counts") and counts["put"] == counts["unconfirmed"] == 0
            and "failure" not in result and fingerprint(result["vector"]) != stopped["expect"]
            and raw == station.capture(instance["resources"]["probe"]["id"], before.key[7:]),
            "unproven-read-failure")
    return dict(request=facts.key, source=before.key, events=sha256(raw), counts=counts,
                actual=fingerprint(result["vector"]))


def measurement(ctx, facts, station, verify):
    task = ctx.args
    instance, proof = assigned(ctx, facts), inspection(ctx, facts)
    probe, params = select_probe(station.s, task, ctx.bindings["candidate"])
    expected = dict(request=facts.key, claim=task, instance=fingerprint(instance), probe=probe, parameters=params,
                    classification="fault" if params.get("abort") is not None else "live")
    require(facts.get("measurement") == expected, "wrong-isolated-measurement")
    if getattr(ctx, "plan", None):
        require(facts.get("directory-step") == directory_step(ctx, facts, instance), "wrong-directory-step")
        driver_exit(facts, instance["resources"]["probe"]["id"], probe, params, facts.key[7:])
    if task["mode"] == "write":
        require(facts.owner(ctx.scope["anchor"], ["write", probe]) == facts.key, "wrong-write-reservation")
    if task["mode"] == "write" or ctx.baseline is not None:
        write_audit(station, instance["resources"]["probe"]["id"], probe, verify=verify)
    result, raw = facts.get("response"), facts.raw("events")
    counts = check_capture(raw, facts.key[7:], probe, params, result, site=ctx.site["local"]["name"])
    require(counts == facts.get("counts"), "wrong-isolated-events")
    if verify:
        # No browser launch, click, PUT, synthetic change or application replay.
        require(station.runtime(instance, proof) == facts.get("before")
                and station.capture(instance["resources"]["probe"]["id"]) == raw,
                "changed-isolated-measurement")
    actual = None
    if "failure" not in result:
        require(type(result["vector"]) is dict and result["vector"], "missing-isolated-facts")
        actual = (business.confirmed(ctx, facts, probe, params, facts.key[7:]) if "number" in params
                  else fingerprint(result["vector"]))
    record = measurement_record(result, facts)
    require({"measurement-proof", "measurement-incomplete"} & facts.index.keys() == {record}
            and facts.get(record) == measurement_proof(facts), "wrong-measurement-proof")
    data = {k: task[k] for k in ("case", "step", "instance", "token")}
    data.update(evidence=facts.index[record], actual=None, outcome="unknown")
    if record == "measurement-proof":
        data.update(outcome="observed", actual=actual)
    return data


def measurement_record(result, facts=None):
    if "failure" in result:
        return "measurement-incomplete"
    if facts is not None and "business" in facts.index:
        proof = facts.get("business")
        # A partial vector is not an observed v1 result. Keep independent
        # failures in the sealed proof even when the step cannot be finished
        # as a whole. In particular, never enable a failed-read handoff here.
        if proof["unproven"]:
            return "measurement-incomplete"
    return "measurement-proof"


def measurement_proof(facts):
    names = ["before", "measurement", "response", "events", "counts"]
    names.extend(k for k in ("directory-step", "driver-exit", "business") if k in facts.index)
    if "write-audit" in facts.index:
        names.extend(("witness-before", "witness-after", "write-audit"))
    return {key: facts.index[key] for key in names}


def directory_step(ctx, facts, instance):
    """A measured predecessor is mandatory. Before the one save, recheck the entire local prefix."""
    freeze = ctx.plan["freeze"]
    mapping = freeze["directory"]["mapping"]
    probes = program(ctx.bindings["candidate"])
    sequence = list(probes)
    location = sequence.index((ctx.args["case"], ctx.args["step"]))

    def step(i):
        case, name = sequence[i]
        operation, args = probes[case, name]
        row = mapping[i]
        require((row["case"], row["step"]) == (case, name), "wrong-directory-mapping")
        arrivals = [None, *[k+1 for k in args["order"]]] if operation == "browser.race" else []
        return dict(program=freeze["directory"]["program"], case=case, step=name, stable_id=row["stable_id"],
                    number=args["number"], generations=arrivals)

    current = step(location)
    latest = facts
    first = 0 if current["number"] == 210 else max(0, location-1)
    for i in reversed(range(first, location)):
        case, name = sequence[i]
        prior = latest.prior(["measure", case, name])
        record = prior.get("measurement")
        op, params = probes[case, name]
        claim = record["claim"]
        require(prior.intent["actor"] == ctx.flow["control"]["field_actors"]["measure"]
                and prior.intent["action"] == "measure" and prior.intent["arguments"] == fingerprint(claim)
                and (claim["case"], claim["step"], claim["instance"]) == (case, name, instance["id"])
                and record == dict(request=prior.key, claim=claim, instance=fingerprint(instance), probe=op,
                                   parameters=params, classification="live")
                and prior.get("directory-step") == step(i) and "measurement-incomplete" not in prior.index
                and "write-audit" in prior.index and prior.get("measurement-proof") == measurement_proof(prior),
                "missing-directory-predecessor")
        driver_exit(prior, instance["resources"]["probe"]["id"], op, params, prior.key[7:])
        observed = prior.get("response")
        require("failure" not in observed and check_capture(prior.raw("events"), prior.key[7:], op, params,
                observed, site=ctx.site["local"]["name"]) == prior.get("counts"), "unobserved-directory-step")
        business.confirmed(ctx, prior, op, params, prior.key[7:])
        require(measurement_record(observed, prior) == "measurement-proof", "unobserved-directory-step")
        latest = prior
    return current


def sample(facts, **values):
    return dict(request=facts.key, observed_at=int(time.time()), **values)


def previous_bytes(ctx, facts, *, collect=False):
    if ctx.baseline is None:
        return
    source = store.folder(getattr(ctx, "intake", ctx.job.root) / "field-inputs")
    for suffix, name, key in (("index", "previous-index.oci", "index"),
                              ("manifest", "previous-manifest.oci", "image"),
                              ("configuration", "previous-configuration", "configuration")):
        raw = store.read(source / ("previous." + suffix), 4 * 1024 * 1024)
        require(sha256(raw) == ctx.baseline[key], "wrong-red-digest")
        if collect:
            facts.save(name, raw)
        require(facts.raw(name) == raw, "changed-original-image")


def execute(ctx, facts):
    action = ctx.action
    fresh = getattr(ctx, "plan", None)
    if action in policy.EARLY:
        if action == "preflight":
            if fresh:
                preparation.preflight(ctx, facts)
            else:
                facts.save("preflight", sample(facts, **Station(ctx, facts, "previous").preflight()))
            previous_bytes(ctx, facts, collect=True)
            return
        prior = facts.prior(["preflight"])
        previous_bytes(ctx, prior)
        check = formal.preflight(ctx, prior)
        check_link(ctx, prior, ctx.args["preflight"], check)
        require(ctx.job.request["until"] == check["observed_at"] + MAX_AGE, "wrong-preflight-expiry")
        if fresh:
            preparation.provision(ctx, facts, prior)
        station = Station(ctx, facts, "previous")
        report = station.preflight()
        if fresh:
            require(report["inventory"] == facts.get("before-import")["inventory"]
                    and report["client"]["plugins"] == facts.get("before-import")["plugins"]
                    and report["client"]["configuration"] == facts.get("machine")["client"],
                    "changed-local-inventory")
        else:
            require(all(report.get(k) == prior.get("preflight").get(k) for k in ("inventory", "images", "client")),
                    "changed-local-inventory")
        facts.save("preflight", sample(facts, **report))
        instance = station.launch(ctx.originals["previous"])
        facts.save("instance", instance)
        facts.save("inventory", unaffected(station.machine, report["inventory"], [instance]))
        formal.seed(facts)
        red_baseline(ctx, facts, collect=True)
        facts.save("live", sample(facts, runtime=station.runtime(instance, ctx.originals["previous"])))
        return
    if fresh:
        preparation.resume(ctx, facts)
    old = previous(ctx, facts)
    station = Station(ctx, facts, "candidate")
    if not (fresh and action == "inspect-close"):
        facts.save("capacity", sample(facts, capacity=station.capacity()))
    if action in POST:
        from . import promotion
        promotion.execute(ctx, facts, old, inspection(ctx, facts), created(ctx, facts).get("instance"))
        return
    baseline = facts.prior(["provision"]).get("preflight")["inventory"]
    builder = None if action == "build" else facts.prior(["build"]).get("inputs")["builder"]
    groups = [old]
    if action in ("assign", "resume-read", "measure"):
        groups.append(created(ctx, facts).get("instance"))
    facts.save("inventory", unaffected(station.machine, baseline, groups, builder=builder))
    if action == "build":
        station.build()
        facts.save("built-inventory", unaffected(station.machine, baseline, groups,
                                                 builder=facts.get("inputs")["builder"]))
    elif action == "inspect-artifact":
        proof = checked_build(ctx, facts, station)
        facts.save("inspection", proof)
        data = formal.inspected(ctx, proof)
        facts.save("projection", formal.projection(data))
        return data
    elif action == "observe":
        inspection(ctx, facts)
        runtime = Station(ctx, facts, "previous").runtime(old, ctx.originals["previous"])
        facts.save("live", sample(facts, runtime=runtime))
    elif action == "verify-local":
        proof = inspection(ctx, facts)
        require(checked_build(ctx, facts, station) == proof, "wrong-candidate-install")
        instance = station.launch(proof)
        facts.save("instance", instance)
        facts.save("local-inventory", unaffected(station.machine, baseline, [old, instance], builder=builder))
        require(formal.seed(facts) == formal.seed(facts.prior(["provision"])), "changed-isolated-fixture")
        runtime = station.runtime(instance, proof)
        require(int(time.time()) > ctx.args["after"], "stale-local-runtime")
        facts.save("runtime", sample(facts, plan=ctx.args["plan"], after=ctx.args["after"], runtime=runtime))
    elif action in ("assign", "resume-read"):
        proof = inspection(ctx, facts)
        match = program(ctx.bindings["candidate"]).get((ctx.args["case"], ctx.args["step"]))
        require(match and ctx.args["mode"] == ("read" if match[0] in READS else "write"),
                "wrong-isolated-assignment")
        instance = created(ctx, facts).get("instance")
        facts.save("runtime", station.runtime(instance, proof))
        if action == "resume-read":
            original = read_original(ctx, facts, station, instance)
            facts.save("read-original", original)
            stop = ctx.args["stopped"]
            facts.save("review", dict(request=facts.key, original=facts.index["read-original"],
                                      **{k: stop[k] for k in ("case", "step", "instance", "token")}))
    else:
        require(action == "measure", "unsupported-field-action")
        instance = assigned(ctx, facts)
        if fresh:
            facts.save("directory-step", directory_step(ctx, facts, instance))
        station.measure(instance, inspection(ctx, facts), ctx.args)
        facts.save("after-inventory", unaffected(station.machine, baseline, groups, builder=builder))
        if fresh and "failure" not in facts.get("response"):
            record = facts.get("measurement")
            business.confirmed(ctx, facts, record["probe"], record["parameters"], facts.key[7:], collect=True)
        facts.save(measurement_record(facts.get("response"), facts), measurement_proof(facts))


def intent_matches(ctx, facts):
    job, intent = ctx.job, facts.intent
    require(intent["action"] == ctx.action and intent["effect"] == operation(ctx)
            and all(intent[k] == job.accepted[k] for k in ("request", "operation", "actor", "approval"))
            and intent["scope"] == fingerprint(ctx.scope) and intent["arguments"] == fingerprint(ctx.args)
            and intent["location"] == directory(facts.path)
            and intent["order"] == ctx.scope["anchor"], "wrong-field-intent")
    permit(job, ctx.flow, ctx.policy, intent["started_at"])


def reduce(ctx, facts, *, verify):
    """Derive the receipt from provider originals, never the executor's proposed result."""
    action = ctx.action
    intent_matches(ctx, facts)
    require(facts.seal["at"] <= ctx.policy["expires_at"], "expired-private-grant")
    if "failure" in facts.index:
        failure = fields(facts.get("failure"), "reason")
        return facts.result(failure, "failed" if action in ("preflight", "observe", "resume-read") else "unknown")
    if getattr(ctx, "plan", None):
        facts.volume(4 * ctx.base["limits"]["evidence"])
        preparation.resume(ctx, facts, verify=verify)
    if action == "preflight":
        data = formal.preflight(ctx, facts)
        previous_bytes(ctx, facts)
        if verify and not getattr(ctx, "plan", None):
            fresh = Station(ctx, facts, "previous").preflight()
            require(all(fresh.get(k) == facts.get("preflight").get(k) for k in ("images", "inventory", "client")),
                    "changed-isolated-images")
    elif action == "provision":
        data = formal.provision(ctx, facts)
        if ctx.baseline is not None:
            require(data["comparison"] == red_baseline(ctx, facts, verify=verify), "wrong-red-comparison")
        if verify:
            station = Station(ctx, facts, "previous")
            fresh = station.runtime(facts.get("instance"), ctx.originals["previous"])
            if ctx.baseline is None:  # Public comparison already checked the live file.
                station.verify_executable(facts, ctx.originals["previous"])
            require(fresh == facts.get("live")["runtime"], "changed-isolated-instance")
    else:
        old = previous(ctx, facts)
        station = Station(ctx, facts, "candidate")
        if action == "build":
            proof = station.inspect_build(facts) if verify else facts.get("archive-intent")
            require(facts.get("inputs")["implementation"] == ctx.args["implementation"], "wrong-implementation")
            data = proof["artifact"]
        elif action == "inspect-artifact":
            proof = facts.get("inspection")
            if verify:
                require(checked_build(ctx, facts, station) == proof, "changed-isolated-inspection")
            data = formal.inspected(ctx, proof)
            require(formal.projection(data) == facts.get("projection"), "wrong-field-projection")
            link = frame(store.read(facts.root / ("inspection-" + facts.key[7:])))
            require(link == dict(evidence=facts.result({})["evidence"], anchor=facts.terminal(data)),
                    "wrong-inspection-link")
        elif action == "observe":
            inspection(ctx, facts)
            data = formal.observations(ctx, facts, old)
            if verify:
                station.capacity()
                fresh = Station(ctx, facts, "previous").runtime(old, ctx.originals["previous"])
                require(fresh == facts.get("live")["runtime"], "changed-isolated-instance")
        elif action == "verify-local":
            data = formal.local(ctx, facts)
            require(data["plan"] == ctx.args["plan"] and facts.get("runtime")["after"] == ctx.args["after"]
                    and formal.seed(facts) == formal.seed(facts.prior(["provision"])), "wrong-local-plan")
            if verify:
                proof = inspection(ctx, facts)
                runtime = station.runtime(facts.get("instance"), proof)
                station.verify_executable(facts, proof)
                require(runtime == facts.get("runtime")["runtime"], "changed-isolated-instance")
        elif action in POST:
            from . import promotion
            data = promotion.receipt(ctx, facts, old, inspection(ctx, facts), created(ctx, facts).get("instance"),
                                     verify=verify)
        elif action in ("assign", "resume-read"):
            owner = created(ctx, facts)
            data = formal.assigned(ctx, owner)
            if verify:
                runtime = station.runtime(owner.get("instance"), inspection(ctx, facts))
                require(facts.get("runtime") == runtime, "changed-isolated-instance")
            if action == "resume-read":
                if verify:
                    require(facts.get("read-original") == read_original(ctx, facts, station, owner.get("instance")),
                            "unproven-read-failure")
                data.update(proof=resume_proof(ctx, facts))
        else:
            require(action == "measure", "unsupported-field-action")
            data = measurement(ctx, facts, station, verify)
    return facts.result(data)


def perform(job):
    ctx, facts = Scope(job), store.Facts(job.root, job.accepted["request"])
    now = int(time.time())
    permit(job, ctx.flow, ctx.policy, now)
    facts.begin(job, operation(ctx), now)
    inspection_data = None
    try:
        if getattr(ctx, "plan", None):
            facts.volume(4 * ctx.base["limits"]["evidence"], pending=True)
        inspection_data = execute(ctx, facts)
        if getattr(ctx, "plan", None):
            facts.volume(4 * ctx.base["limits"]["evidence"], pending=True)
    except ERRORS as error:
        inspection_data = None
        # Never echo argv, input bytes, stderr, credentials, host paths or response bodies.
        if isinstance(error, Blocked) and "capacity" in error.details:
            facts.save("shortfall", error.details["capacity"])
        reason = error.reason if isinstance(error, Blocked) else type(error).__name__
        facts.save("failure", dict(reason=reason))
    facts.finish(inspection=inspection_data)
    return reduce(ctx, facts, verify=False)


def interrupted(ctx, facts):
    """Look for conflicting IDs of this request only. A resource cannot replace an unsealed result."""
    slot = {"provision": "previous", "build": "candidate", "verify-local": "candidate",
            "promote": "promoted"}.get(ctx.action)
    if slot is None or not os.path.lexists(facts.path / "intent"):
        return
    facts.intent = frame(store.read(facts.path / "intent"))
    intent_matches(ctx, facts)
    effect = facts.intent["effect"]
    reservation = facts.root / ("once-" + store.slot_key(ctx.scope["anchor"], effect))
    if not os.path.lexists(reservation) or int(time.time()) >= ctx.policy["expires_at"]:
        return
    require(facts.owner(ctx.scope["anchor"], effect) == facts.key, "wrong-field-reservation")
    if getattr(ctx, "plan", None):
        if ctx.action == "provision":
            # Even a whole VM is not a receipt. Check the sealed ownership prefix only.
            record = facts.path / "profile-created"
            if os.path.lexists(record):
                item = frame(store.read(record))
                require(item["request"] == facts.key, "wrong-private-profile-owner")
                preparation.instance(ctx).assert_owner(item)
            return
        preparation.resume(ctx, facts)
    for role, current in Station(ctx, facts, slot).inventory().items():
        recorded = facts.path / ("created-" + role)
        if os.path.lexists(recorded):
            require(current and frame(store.read(recorded)) == dict(role=role, id=current["id"], request=facts.key),
                    "changed-interrupted-resource")


def obtain(job, *, verify):
    ctx, facts = Scope(job), store.Facts(job.root, job.accepted["request"])
    if not facts.present():
        # Absence or a torn write cannot be converted into "never issued".
        # No new timestamps, intents, copies or effects during reconciliation.
        interrupted(ctx, facts)
        return None
    return reduce(ctx, facts.load(), verify=verify)


def original(job):
    return obtain(job, verify=False)


def verify(job):
    return obtain(job, verify=True)


def wait(job, seconds):
    Scope(job)
    store.Facts(job.root, job.accepted["request"]).wait(seconds)
