"""Local effects after P0 reopens the same build, squash and CI receipts for this order."""
import time

from delivery.common import MAX_AGE, digest, fingerprint, require
from delivery.promotion import PREDECESSORS, subject

from . import formal, refs
from .actions import Station, unaffected, validate_health, validate_network
from .capacity import resources
from .matrix import program
from .readback import baseline as red_baseline, read_one
from .policy import SLOTS
from .resources import check_resource, resource, script
from .site_window import Window

BEFORE = "prepare-promotion"
ACTIVE = ("promote", "inspect-promotion")
RESTORED = ("restore", "inspect-restore")
CLOSED = ("close", "inspect-close")


def checks(ctx, facts, *, collect=False, verify=False):
    """Read the deployed image anew, without the candidate's expectations or any write capability."""
    launched = facts.prior(["promote"])
    instance = launched.get("instance")
    holder = instance["resources"]["probe"]["id"]
    database = formal.seed(launched)["database"]
    station = Station(ctx, facts, "promoted")
    bindings = program(ctx.bindings["promoted"])
    window = Window(ctx.site["local"]["name"], database) if getattr(ctx, "plan", None) else None
    result = {}
    for (case, kind), (probe, params) in bindings.items():
        require(kind in ("positive", "negative", "side_effects"), "unapproved-site-read")
        if collect and not result:
            station.active(first=True)
        result.setdefault(case, {})[kind] = read_one(station, instance, database, case, kind, probe, params,
                                                     collect=collect, verify=verify, window=window)
    if verify and window is not None:
        window.verify(station.machine, holder)
    elif verify:
        require(station.machine.run_probe(holder, script("probe.py"), "read-fixture") == database,
                "changed-site-data")
    require(result and all(set(row) == {"positive", "negative", "side_effects"} for row in result.values())
            and len({v for row in result.values() for v in row.values()}) == len(bindings),
            "incomplete-site-coverage")
    return result


def baseline(facts):
    return facts.prior(["provision"]).get("preflight")["inventory"]


def absent(machine, facts):
    machine.vacant_projects(SLOTS)
    inventory = machine.inventory()
    require(inventory == baseline(facts), "changed-local-inventory")
    return inventory


def state(ctx, facts, old, proof, candidate, *, action):
    """Recheck all owned groups, the stopped builder and unrelated inventory before each change."""
    prior = Station(ctx, facts, "previous")
    validation = Station(ctx, facts, "candidate")
    site = Station(ctx, facts, "promoted")
    if action in CLOSED:
        if getattr(ctx, "plan", None):
            from . import preparation
            inventory = preparation.closed(ctx, facts, proof)
            require(inventory == baseline(facts), "changed-local-inventory")
            return dict(inventory=inventory)
        return dict(inventory=absent(site.machine, facts))
    previous = ctx.originals["previous"]
    require(validation.inspect_build(facts.prior(["build"])) == proof, "changed-site-artifact")
    integrated = refs.integrated(ctx.job.repo, site.s, ctx.scope, proof)
    verified = validation.runtime(candidate, proof)
    if action == BEFORE:
        site.machine.vacant_projects(["promoted"])
        runtime = prior.runtime(old, previous)
        groups = [old, candidate]
    else:
        promotion = facts if action == "promote" else facts.prior(["promote"])
        promoted = promotion.get("instance")
        require(formal.seed(promotion) == formal.seed(facts.prior(["provision"])), "changed-isolated-fixture")
        groups = [old, candidate, promoted]
        if action in ACTIVE:
            prior.checked_resources(old, previous, stopped=promotion.get("parked"))
            runtime = site.runtime(promoted, proof)
        else:
            restoration = facts if action == "restore" else facts.prior(["restore"])
            site.checked_resources(promoted, proof, stopped=restoration.get("parked"))
            restored = restoration.get("instance")
            app = restored["resources"]["app"]
            wanted = dict(old["resources"]["app"], started=app["started"])
            require(app["started"] != old["resources"]["app"]["started"] and
                    restored == dict(old, resources=dict(old["resources"], app=wanted)), "wrong-restored-app")
            runtime = prior.runtime(restored, previous)
    builder = facts.prior(["build"]).get("inputs")["builder"]
    return dict(runtime=runtime, validation=verified, integrated=integrated,
                inventory=unaffected(site.machine, baseline(facts), groups, builder=builder))


def data_for(ctx, facts, proof, *, verify=False):
    action = facts.intent["action"]
    raw = facts.get("site")
    wanted = subject(ctx.scope)
    require(raw["scope"] == fingerprint(wanted) and raw["state"]["inventory"] == baseline(facts)
            and facts.intent["actor"] == ctx.flow["control"]["field_actors"][action], "wrong-site-subject")
    data = dict(subject=wanted, observed_at=formal.observed(facts, raw))
    if action in CLOSED:
        return dict(data, closed=True) if action == "close" else dict(
            data, environment_absent=True, volume_absent=True, network_absent=True, others_unchanged=True)
    runtime = raw["state"]["runtime"]
    active = proof if action in ACTIVE else ctx.originals["previous"]
    commit = active["artifact"]["commit"]
    image = active["artifact"]["images"][ctx.base["platform"]]
    validate_network(runtime["network"])
    validate_health(runtime["health"], dict(commit=commit, version=active["version"]))
    require(runtime["source"] == "colima-isolated" and runtime["commit"] == commit and runtime["image"] == image
            and runtime["config"] == active["config"] and runtime["binary"] == active["binary"]
            and runtime["platform"] == ctx.base["platform"], "wrong-active-application")
    data.update(active=dict(commit=commit, image=image))
    if action == BEFORE:
        available = resources(ctx.base["limits"], facts.get("capacity")["capacity"], ctx.site["capacity"])
        data.update(candidate=dict(commit=wanted["candidate"], image=wanted["image"]),
                    available=available, isolated=True)
    elif action in ("inspect-promotion", "inspect-restore"):
        data.update(ready=True, isolated=True)
        if action == "inspect-promotion":
            data.update(checks=checks(ctx, facts, verify=verify))
        if ctx.baseline is not None:
            data["comparison"] = red_baseline(ctx, facts, proof, verify=verify)
    return data


def dependency(ctx, facts, proof):
    action = ctx.action
    if action == BEFORE:
        return
    key, predecessor = PREDECESSORS[action]
    if action == "restore":
        # Only P0 authenticates the native independent-site-check. Its terminal is
        # not a field record. We can reopen our observations but cannot issue its approval.
        prior = facts.prior(["inspect-promotion"])
        require(digest(ctx.args[key]) != prior.terminal(data_for(ctx, prior, proof)), "missing-site-validation")
        return
    prior = facts.prior([predecessor])
    data = data_for(ctx, prior, proof)
    require(prior.terminal(data) == ctx.args[key], "wrong-site-predecessor")
    if action == "promote":
        require(ctx.job.request["until"] == data["observed_at"] + MAX_AGE, "wrong-promotion-expiry")


def close(ctx, facts, proof, candidate):
    owner = Station(ctx, facts, "candidate")
    build = facts.prior(["build"])
    item = resource(owner.s, "builder")
    state = check_resource(owner.machine, item, build.key, build.get("inputs")["builder"], "exited")
    require(state["exit"] == 0, "wrong-builder-state")
    restoration = facts.prior(["restore"])
    site = Station(ctx, facts, "promoted")
    prior = Station(ctx, facts, "previous")
    owner.active(first=True)
    site.retire_group(facts.prior(["promote"]).get("instance"), proof, restoration.get("parked"))
    owner.retire_group(candidate, proof)
    owner.retire(item, build.key, state)
    prior.retire_group(restoration.get("instance"), ctx.originals["previous"])
    if getattr(ctx, "plan", None):
        from . import preparation
        inventory = absent(owner.machine, facts)
        owner.active()
        preparation.retire(ctx, facts, owner.machine, inventory, proof)


def execute(ctx, facts, old, proof, candidate):
    action = ctx.action
    dependency(ctx, facts, proof)
    if action in ("promote", "restore", "close"):
        before = {"promote": BEFORE, "restore": "inspect-promotion", "close": "inspect-restore"}[action]
        observed = state(ctx, facts, old, proof, candidate, action=before)
        require(observed == facts.prior([before]).get("site")["state"], "changed-site-before-write")
        facts.save("before", observed)
        prior, site = Station(ctx, facts, "previous"), Station(ctx, facts, "promoted")
        if action == "promote":
            facts.save("instance", site.launch(proof))
            require(formal.seed(facts) == formal.seed(facts.prior(["provision"])), "changed-isolated-fixture")
            site.runtime(facts.get("instance"), proof)
            facts.save("parked", prior.park(old, ctx.originals["previous"]))
        elif action == "restore":
            promoted = facts.prior(["promote"])
            site.active(first=True)
            facts.save("parked", site.park(promoted.get("instance"), proof))
            restored = prior.restore(old, ctx.originals["previous"], promoted.get("parked"))
            facts.save("instance", restored)
        else:
            close(ctx, facts, proof, candidate)
    elif action == "inspect-promotion":
        before = state(ctx, facts, old, proof, candidate, action=action)
        require(before == facts.prior(["promote"]).get("site")["state"], "changed-site-before-read")
        checks(ctx, facts, collect=True)
        red_baseline(ctx, facts, proof, collect=True)
    elif action == "inspect-restore":
        before = state(ctx, facts, old, proof, candidate, action=action)
        require(before == facts.prior(["restore"]).get("site")["state"], "changed-site-before-read")
        red_baseline(ctx, facts, collect=True)
    snapshot = state(ctx, facts, old, proof, candidate, action=action)
    facts.save("site", dict(request=facts.key, scope=fingerprint(subject(ctx.scope)), state=snapshot,
                            observed_at=int(time.time())))


def receipt(ctx, facts, old, proof, candidate, *, verify):
    dependency(ctx, facts, proof)
    if verify:
        fresh = state(ctx, facts, old, proof, candidate, action=ctx.action)
        require(fresh == facts.get("site")["state"], "changed-site-observation")
        if ctx.baseline is not None and ctx.action in ("inspect-promotion", "inspect-restore"):
            # data_for reopens the comparison including the exact executable.
            return data_for(ctx, facts, proof, verify=True)
        if ctx.action in ACTIVE:
            creation = facts if ctx.action == "promote" else facts.prior(["promote"])
            Station(ctx, facts, "promoted").verify_executable(creation, proof)
        elif ctx.action in RESTORED:
            Station(ctx, facts, "previous").verify_executable(facts.prior(["provision"]), ctx.originals["previous"])
    return data_for(ctx, facts, proof, verify=verify)
