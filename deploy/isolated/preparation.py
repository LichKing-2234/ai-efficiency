"""The public-rehearsal preparation phases of the existing, independently issued FieldJob."""
import os
import time

from delivery.common import digest, fields, fingerprint, require, sha256
from delivery.flow import wire

from . import bounds, capacity, colima, materials, policy, profile, public_inputs
from .capacity import GIB, MIB

AUTHORITY = "anonymous-public-read-create-private-vz-retire-owned"
VM_MAX = dict(cpu=128, memory=512, root=1024, data=4096)


def budget(limits, vm):
    """Conservative simultaneous peak. No cache, compression or thin disk savings."""
    demand = capacity.peak(limits)
    images = limits["images"]
    inputs = public_inputs.DISK_MAX + 4*MIB + images["previous"]["packed"]
    helpers = sum(images[k]["packed"] for k in materials.HELPERS)
    packages = sum(images[k]["unpacked"] for k in ("probe", "builder"))
    # originals + all downloaded packages + uncompressed overlays + untagged load archives
    transfer = inputs + helpers + packages
    staging = transfer + packages + helpers + limits["scratch"]
    # Lima can stage a second raw disk during VZ conversion, including additional disks.
    # The guest must still hold originals, candidate and recovery slots at the same time.
    virtual = 2 * (vm["root"] + vm["data"]) * GIB
    guest = {k: demand[k] + demand["reserve"] for k in ("root", "data")}
    remaining = virtual + demand["host"] + demand["reserve"]
    result = dict(transfer=transfer, staging=staging, virtual=virtual, guest=guest, runtime=demand,
                  host=staging + remaining, remaining=remaining)
    require(all(vm[k] * GIB >= guest[k] for k in guest), "insufficient-planned-disk", capacity=result)
    return result


def validate_plan(config, required):
    from . import business, directory, intake
    plan = fields(config["prepare"], "version authority vm sources bounds", "freeze egress")
    freeze = intake.check_freeze(plan)
    directory.verify(freeze["directory"], config["bindings"]["candidate"])
    business.verify_scopes(freeze)
    require(type(plan["version"]) is int and plan["version"] == 1 and plan["authority"] == AUTHORITY,
            "missing-profile-authority")
    return validate_resources(plan, required, clients=config["clients"], limits=config["limits"],
                              previous=fields(config["inputs"], "previous")["previous"],
                              probe_index=freeze["references"][public_inputs.PROBE_INDEX])


def validate_resources(resources, required, *, clients, limits, previous, probe_index):
    """Check inputs known before registration. Issued jobs must still pass validate_plan."""
    for pin in fields(clients, "colima docker limactl compose buildx").values():
        digest(pin)
    vm = fields(resources["vm"], "cpu memory root data")
    require(all(type(n) is int and 0 < n <= VM_MAX[k] for k, n in vm.items())
            and vm["cpu"] >= 2 and vm["cpu"] * 1000 >= required["cpu_millis"]
            and vm["memory"] * GIB >= required["memory_bytes"]
            and min(vm["data"], vm["root"]) * GIB >= required["disk_bytes"] + limits["reserve"],
            "insufficient-planned-profile")
    public_inputs.validate_sources(resources["sources"])
    parent = sha256(resources["sources"]["probe_index"].encode())
    require(parent == probe_index, "wrong-probe-index")
    old = fields(previous, "index child reproduce")
    require(old["reproduce"] == dict(origin=policy.RED, storage="local-oci")
            and len({digest(old["index"]), digest(old["child"]), policy.RED["record"], parent,
                     *resources["sources"]["images"].values()}) == 8, "wrong-prepared-predecessor")
    return approved_peak(limits, resources, old)


def approved_peak(limits, plan, previous):
    peak = budget(limits, plan["vm"])
    certified = bounds.validate(plan, previous, limits)
    return bounds.guest(peak, plan["vm"], certified)


def planned(ctx):
    return approved_peak(ctx.base["limits"], ctx.plan,
                         dict(index=ctx.baseline["index"], child=ctx.baseline["image"]))


def recovery(config, local):
    """Deterministic launch inputs before any physical evidence or order anchor exists."""
    from .resources import application_environment
    s = dict(local=local, slot="previous", red=policy.RED["commit"], commit=policy.RED["commit"])
    return wire(dict(version=2, platform="linux/arm64", local=local, adapter=config["adapter"],
                     clients=config["clients"], limits=config["limits"], prepare=config["prepare"],
                     previous=config["inputs"]["previous"], command="/app/ai-efficiency-server",
                     environment=list(application_environment(s))))


def instance(ctx):
    require(ctx.refs["public"] and ctx.plan and ctx.baseline is not None, "dedicated-profile-required")
    return profile.Profile(ctx.job.root, ctx.scope["anchor"], ctx.base["clients"])


def available(ctx, report, *, prepared=False):
    """Only already measured host resources are exposed to preflight, never a hypothetical VM sample."""
    fields(report, "disk sample vacant clients budget")
    fields(report["disk"], "device free")
    fields(report["sample"], "cpu_millis memory_bytes")
    vm = ctx.plan["vm"]
    peak = planned(ctx)
    require(digest(report["vacant"]) and report["clients"] == fingerprint(ctx.base["clients"])
            and report["budget"] == peak, "wrong-preparation-sample")
    host = report["sample"]
    free = capacity.size(report["disk"]["free"], 0)
    values = dict(cpu_millis=capacity.size(host["cpu_millis"], 0),
                  memory_bytes=capacity.size(host["memory_bytes"], 0),
                  disk_bytes=free - ctx.base["limits"]["reserve"])
    require(free >= peak["remaining" if prepared else "host"] and values["cpu_millis"] >= vm["cpu"] * 1000
            and values["memory_bytes"] >= vm["memory"]*GIB + ctx.base["limits"]["scratch"]
            and all(values[k] >= n for k, n in ctx.site["capacity"].items()),
            "insufficient-preparation-capacity", capacity=report)
    return values


def host(ctx, *, prepared=False):
    machine = instance(ctx)
    report = dict(disk=capacity.local_disk(ctx.job.root), sample=capacity.host_sample(),
                  vacant=machine.vacant(), clients=profile.checked_clients(ctx.base["clients"]),
                  budget=planned(ctx))
    available(ctx, report, prepared=prepared)
    return report


def preflight(ctx, facts):
    require(ctx.action == "preflight" and not os.path.lexists(ctx.intake)
            and not os.path.lexists(ctx.job.root / "field" / "isolated-oci")
            and not os.path.lexists(ctx.job.root / "field" / ("docker-" + ctx.scope["anchor"][7:])),
            "isolated-profile-conflict")
    first = host(ctx)
    facts.save("host-before", first)
    policy.permit(ctx.job, ctx.flow, ctx.policy, int(time.time()))
    materials.capture(ctx, facts, first["budget"]["transfer"])
    materials.reopen(ctx, facts)
    report = host(ctx, prepared=True)
    require(first["vacant"] == report["vacant"] and first["disk"]["device"] == report["disk"]["device"],
            "changed-private-profile")
    facts.save("preflight", dict(host=report, request=facts.key, observed_at=int(time.time()),
                                 materials=facts.index["materials"]))


def projection(ctx, facts, at):
    raw = fields(facts.get("preflight"), "request observed_at host materials")
    first = facts.get("host-before")
    available(ctx, first)
    require(first["vacant"] == raw["host"]["vacant"] and raw["materials"] == facts.index["materials"]
            and first["disk"]["device"] == raw["host"]["disk"]["device"]
            and facts.index["previous-index.oci"] == ctx.baseline["index"]
            and facts.index["previous-manifest.oci"] == ctx.baseline["image"]
            and facts.index["previous-configuration"] == ctx.baseline["configuration"], "wrong-input-owner")
    return dict(local=ctx.base["local"], target=ctx.scope["target"], observed_at=at,
                available=available(ctx, raw["host"], prepared=True), isolated=True, vacant=True, baseline=ctx.baseline)


def recheck(ctx, prior):
    fresh = host(ctx, prepared=True)
    previous = prior.get("preflight")["host"]
    require(previous["vacant"] == fresh["vacant"] and previous["disk"]["device"] == fresh["disk"]["device"]
            and not os.path.lexists(ctx.job.root / "field" / "isolated-oci")
            and not os.path.lexists(ctx.job.root / "field" / ("docker-" + ctx.scope["anchor"][7:])),
            "changed-private-profile")
    return fresh


def bindings(ctx, record, inputs, control):
    machine = instance(ctx)
    require(record["order"] == ctx.scope["anchor"] and record["context"] == machine.context,
            "wrong-private-profile-owner")
    ctx.paths = machine.paths
    helpers = {k: dict(source=v["source"], config=v["config"]) for k, v in inputs["helpers"].items()}
    ctx.base.update(backing=digest(record["backing"]), helpers=helpers, managed=dict(
        profile=record, locks=inputs["locks"], negative=profile.check_negative(control),
        transports={k: digest(v["transport"]) for k, v in inputs["helpers"].items()}))


def empty(machine):
    before = machine.inventory()
    networks = machine.docker("network", "ls", "--format", "{{.Name}}").decode().splitlines()
    require(before["containers"] == before["volumes"] == fingerprint([])
            and sorted(networks) == ["bridge", "host", "none"]
            and not machine.docker("image", "ls", "-aq", "--no-trunc").strip(), "nonempty-private-engine")
    return before


def import_helpers(ctx, facts, machine, inputs):
    for role in materials.HELPERS:
        item = inputs["helpers"][role]
        path = ctx.intake / role / "helper.oci"
        with public_inputs.private_file(path) as stream:
            maximum = ctx.base["limits"]["images"][role]["packed"]
            require(public_inputs.stream_identity(stream, maximum) == item["archive"], "changed-helper-archive")
            stream.seek(0)
            require(time.time() < ctx.policy["expires_at"], "expired-private-grant")
            facts.reserve(["import-helper", role])
            facts.save("import-" + role, dict(archive=item["archive"], source=item["source"], config=item["config"],
                                               engine=ctx.base["engine"], request=facts.key))
            machine.docker("image", "load", "--quiet", data=stream, timeout=600)
        facts.save("loaded-" + role, machine.inspect_helper(role))


def image_pairs(ctx, candidate=None):
    pairs = [(v["source"], v["config"]) for v in ctx.base["helpers"].values()]
    if candidate is not None:
        for proof, child in ((ctx.originals["previous"], ctx.baseline["image"]), (candidate, ctx.scope["image"])):
            require(proof["artifact"]["images"][ctx.base["platform"]] == child, "wrong-isolated-local-image")
            pairs.append((child, proof["config"]))
    return pairs


def verify_images(record, expected):
    """Reconcile the actual untagged IDs with the separately observed platform descriptors."""
    fields(record, "rows descriptors")
    descriptors = record["descriptors"]
    pairs = {digest(child): digest(config) for child, config in expected}
    require(len(descriptors) == len(pairs) == len(expected)
            and sorted(record["rows"]) == sorted(digest(k) + " <none> <none>" for k in descriptors),
            "foreign-private-image")
    for local, descriptor in descriptors.items():
        child = digest(descriptor["digest"])
        require(child in pairs and local in (child, pairs[child]) and descriptor["mediaType"] in colima.MANIFESTS,
                "wrong-isolated-local-image")
        del pairs[child]
    return record


def check_images(machine, expected):
    """Deleting a profile must never discard an unknown image or an unexpected tag."""
    bindings = [machine.inspect_image(child, config) for child, config in expected]
    rows = machine.docker("image", "ls", "-a", "--no-trunc", "--format",
                          "{{.ID}} {{.Repository}} {{.Tag}}").decode().splitlines()
    return verify_images(dict(rows=rows, descriptors={item["Id"]: item["Descriptor"] for item in bindings}), expected)


def retire(ctx, facts, machine, inventory, candidate):
    # Re-inspect after removing the last owned container. Never retire on a cached descriptor.
    machine.images.clear()
    images = check_images(machine, image_pairs(ctx, candidate))
    facts.save("owned-images", dict(images=images, engine=ctx.base["engine"]))
    require(machine.inventory() == inventory and inventory["containers"] == inventory["volumes"] == fingerprint([]),
            "changed-local-inventory")
    machine.profile.retire(ctx, facts, ctx.base["managed"]["profile"], inventory)


def provision(ctx, facts, prior):
    inputs = materials.reopen(ctx, prior, verify=True)
    report = recheck(ctx, prior)
    facts.save("host-before-create", report)
    record = instance(ctx).create(ctx, facts, inputs, report["vacant"])
    bindings(ctx, record, inputs, facts.get("negative-control"))
    machine = colima.Colima(ctx.subject("previous"), ctx.job.root, backing=ctx.paths)
    facts.reserve(["docker-client"])
    facts.save("client-intent", dict(profile=fingerprint(record), request=facts.key))
    _, client = machine.client(create=True)
    _, (engine, native) = machine.resolve()
    require(native == ctx.base["platform"] == "linux/arm64", "native-vz-required")
    ctx.base["engine"] = machine.s["engine"] = engine
    facts.save("machine", dict(profile=record, engine=engine, client=client, materials=prior.index["materials"]))
    sample = machine.facilities()
    capacity.resources(ctx.base["limits"], sample, ctx.site["capacity"])
    facts.save("before-import", dict(capacity=sample, inventory=empty(machine), plugins=machine.plugins))
    import_helpers(ctx, facts, machine, inputs)
    facts.save("helper-images", dict(images=check_images(machine, image_pairs(ctx))))
    require(machine.inventory() == facts.get("before-import")["inventory"], "changed-local-inventory")


def resume(ctx, facts, *, verify=False):
    """Bind a new FieldJob to the original engine, never reconstruct one if a result is missing."""
    early = ctx.action == "preflight"
    prior = facts if early else facts.prior(["preflight"])
    inputs = materials.reopen(ctx, prior, verify=early and verify)
    if early:
        if verify:
            recheck(ctx, prior)
        return
    owner = facts if ctx.action == "provision" else facts.prior(["provision"])
    data = fields(owner.get("machine"), "profile engine client materials")
    record = data["profile"]
    require(owner.get("profile-settings") == profile.settings_record(record["settings"]),
            "changed-private-profile-settings")
    require(record == owner.get("profile-created") and record["request"] == owner.key
            and data["materials"] == prior.index["materials"]
            and owner.owner(ctx.scope["anchor"], ["new-profile"]) == owner.key
            and owner.owner(ctx.scope["anchor"], ["docker-client"]) == owner.key
            and owner.owner(ctx.scope["anchor"], ["fence-guest"]) == owner.key, "wrong-private-profile-owner")
    require(owner.owner(ctx.scope["anchor"], ["guest-negative-control"]) == owner.key
            and owner.get("negative-intent")["profile"] == fingerprint(record)
            and owner.get("negative-intent")["script"] == owner.get("negative-control")["policy"],
            "unconfirmed-guest-egress")
    bindings(ctx, record, inputs, owner.get("negative-control"))
    ctx.base["engine"] = digest(data["engine"])
    policy.check_target(policy.target(ctx.base))
    pre = owner.get("preflight")
    require(data["client"] == pre["client"]["configuration"]
            and pre["inventory"] == owner.get("before-import")["inventory"]
            and pre["client"]["plugins"] == owner.get("before-import")["plugins"], "changed-local-inventory")
    if ctx.action == "provision":
        verify_images(owner.get("helper-images")["images"], image_pairs(ctx))
        capacity.resources(ctx.base["limits"], pre["capacity"], ctx.site["capacity"])
        for role in materials.HELPERS:
            require(owner.owner(ctx.scope["anchor"], ["import-helper", role]) == owner.key
                    and owner.get("import-" + role)["archive"] == inputs["helpers"][role]["archive"],
                    "wrong-input-owner")
            colima.helper_image(role, owner.get("loaded-" + role), ctx.base)
        if verify:
            machine = colima.Colima(ctx.subject("previous"), ctx.job.root, backing=ctx.paths)
            require(machine.client()[1] == data["client"], "changed-docker-config")
            capacity.resources(ctx.base["limits"], machine.preflight(), ctx.site["capacity"])


def closed(ctx, facts, candidate):
    owner = facts if ctx.action == "close" else facts.prior(["close"])
    record = ctx.base["managed"]["profile"]
    stop = owner.get("profile-stop-intent")
    owned = fields(owner.get("owned-images"), "engine images")
    verify_images(owned["images"], image_pairs(ctx, candidate))
    require(owned["engine"] == ctx.base["engine"]
            and owner.get("profile-stopped")["name"] == instance(ctx).name
            and owner.get("profile-stopped")["status"] == "Stopped"
            and stop["profile"] == fingerprint(record)
            and owner.owner(ctx.scope["anchor"], ["retire-profile"]) == owner.key
            and owner.get("profile-delete-intent") == dict(profile=fingerprint(record), request=owner.key)
            and owner.get("profile-absent") == instance(ctx).absent(record), "unconfirmed-profile-removal")
    return stop["inventory"]
