"""Assemble the native plan after registration. Only the pinned P1 compiles order bytes."""
import os
import secrets
import time
from types import SimpleNamespace

from delivery import field_port, public_baseline as baseline, public_order as public
from delivery.common import (Blocked, canonical, commit, digest, fields, fingerprint, identifier, require, sha256)
from delivery.flow import LIMIT, frame, wire
from delivery.local_acceptance import capacity
from delivery.private_order import FIELD_SEPARATIONS, validate_control
from . import sources
from .sources import POLICY

FILES = {"flow.json", "requirement.json", "field.json", "previous.json"}
MISSING = "missing-frozen-field-input"
DRIFT = "field-recipe-drift"


def registration():
    # Draw the public prefix independently, never truncate a private identifier for publication.
    token = secrets.token_hex(16)
    local = "ae-private-" + secrets.token_hex(12)
    return dict(id=token, release="v0.0.0-rehearsal." + token, at=int(time.time()),
                prefix="ae-rehearsal/" + secrets.token_hex(12),
                local=dict(runtime="colima", name=local, volume=local + "-data",
                           network=local + "-net", data="synthetic"))


def recipe(root, source):
    """Read nine independently pinned originals plus approved settings. No future task IDs or HEADs."""
    module = field_port.field_adapter()
    releases, red = module.intake_inventory(source)
    recipe = fields(sources.fact(root, "field", MISSING), "version source references settings")
    require(type(recipe["version"]) is int and recipe["version"] == 1
            and canonical(recipe["source"]) == canonical(source), "mixed-intake-version")
    settings = fields(recipe["settings"], "node paths capacity field_actors clients limits vm bounds operations",
                      "egress")
    identifier(settings["node"])
    public.validate_paths(settings["paths"])
    capacity(settings["capacity"], settings["capacity"])
    actors = fields(settings["field_actors"], " ".join(field_port.FIELD_ACTIONS))
    for actor in actors.values():
        digest(actor)
    require(all(actors[a] != actors[b] for a, b in FIELD_SEPARATIONS), "non-independent-actor")
    refs = recipe["references"]
    require(type(refs) is dict and refs.keys() == releases | {"oracle.json", "previous-source.json"}
            and len({digest(x) for x in refs.values()}) == len(refs), "wrong-intake-references")

    def read(anchor):
        raw = sources.original(root, "field-" + digest(anchor)[7:], MISSING)
        require(type(raw) is bytes and 0 < len(raw) <= LIMIT and sha256(raw) == anchor, "unanchored-intake-original")
        return raw

    originals = {name: read(anchor) for name, anchor in refs.items()}
    prior = fields(frame(originals["previous-source.json"]), "version source origin platform index child revision")
    oracle = fields(frame(originals["oracle.json"]),
                    "version source inspector description requirements cases bindings red directory selection")
    require(all(type(row["version"]) is int and row["version"] == 1 and canonical(row["source"]) == canonical(source)
                for row in (prior, oracle)), "mixed-intake-version")
    require(canonical(prior["origin"]) == canonical(red) and prior["platform"] == "linux/arm64"
            and prior["index"] != prior["child"] and identifier(prior["revision"]), "wrong-red-predecessor")
    manifests = (read(prior["index"]), read(prior["child"]))
    try:
        baseline.verify_manifest_bytes(*manifests, dict(index=prior["index"], image=prior["child"],
                                                       platform=prior["platform"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Blocked("wrong-red-manifest") from None
    comparison = dict(fields(oracle["red"], "case step defect"), index=prior["index"])
    baseline.validate(comparison)
    module.check_intake_materials(source=source, originals=originals, settings=settings)
    return SimpleNamespace(digest=fingerprint(recipe), settings=settings, references=refs, originals=originals,
                           prior=prior, red=comparison, manifests=manifests, source=source, adapter=module)


def plan(site, permit, reg, seed, binding, workers, budget, authority):
    """Computed independently by the keeper, coordinator and policy from the same registration."""
    require(site.digest == permit["recipe"] and site.source == permit["pin"]["source"]
            and budget["workflow"] == permit["pin"]["workflow"]
            and (permit["binding"] is None or binding == permit["binding"]), DRIFT)
    fixed = site.settings
    control = dict(local=reg["local"], capacity=fixed["capacity"], field_actors=fixed["field_actors"],
                   branch=reg["prefix"] + "/candidate", integration=reg["prefix"] + "/integration",
                   paths=fixed["paths"], run=binding["id"], generation=binding["consumer_generation"],
                   workers=workers, budget=budget, **{k: permit[k] for k in
                   ("owner_id", "github_actor", "protection", "repairs", "coordinator", "binaries")})
    if "proxy" in permit:
        control["proxy"] = permit["proxy"]
    public.validate_target(dict(control, version=2, repository_id=public.REPOSITORY_ID,
                                default=dict(ref="main")), public.REPOSITORY)
    order = dict(id=reg["id"], node=fixed["node"], release=reg["release"], authority=digest(authority))
    data = dict(version=1, source=site.source, seed=commit(seed), order=order, control=control,
                clients=fixed["clients"], limits=fixed["limits"], vm=fixed["vm"],
                bounds=fixed["bounds"], operations=fixed["operations"])
    if "egress" in fixed:
        data["egress"] = fixed["egress"]
    return wire(data)


def freeze(ctx, site, permit, book, layout):
    """The monitor names no paths and accepts no bytes. It derives the tenth reference itself."""
    from .custody import lookup
    anchors = fields(lookup(ctx.ports, book.key, "field"), "references")["references"]
    raw = plan(site, permit, book.reg, book.get("seed")["oid"], layout["binding"], layout["workers"],
               layout["budget"], ctx.ports.keys[POLICY])
    require(anchors == {**site.references, "plan.json": sha256(raw)}, "unanchored-intake-original")
    if "field-freeze" not in book.rows:
        for item in (*site.originals.values(), *site.manifests, raw):
            book.retain(item)
    book.save("field-freeze", dict(references=anchors, recipe=site.digest))
    book.check()
    return anchors


def assemble(ctx, permit, site, reg, seed, binding, workers, budget, references, *, readback=False):
    """Do not construct a parallel field config. P1 is authoritative for all four initial files."""
    raw = plan(site, permit, reg, seed, binding, workers, budget, ctx.ports.keys[POLICY])
    originals = {**site.originals, "plan.json": raw}
    require(references == {k: sha256(v) for k, v in originals.items()}, "unanchored-intake-original")
    kwargs = dict(root=ctx.root, repo=ctx.repo, source=ctx.pin["source"], references=references, originals=originals)
    if readback:
        compiled = site.adapter.verify_intake(**kwargs)
    else:
        compiled = site.adapter.read_intake(**kwargs)
    fields(compiled, "files anchors recovery matrix budget deployment_authorized")
    files = compiled["files"]
    require(compiled["deployment_authorized"] is False and type(files) is dict and files.keys() == FILES
            and compiled["anchors"] == {k: sha256(v) for k, v in files.items()}, DRIFT)
    order, previous = frame(files["flow.json"]), frame(files["previous.json"])
    requirement, field = frame(files["requirement.json"]), frame(files["field.json"])
    c, proposed = order["control"], frame(raw)
    require(order["source"] == site.source and order["authority"] == ctx.ports.keys[POLICY]
            and order["main"] == order["intent"]["base"] == seed
            and order["workspace"] == sha256(os.fsencode(ctx.root)) and order["before"] is None
            and order["lane"] == public.LANE and order["scm"] == public.REPOSITORY
            and c["default"] == dict(ref="main", commit=site.source["commit"])
            and all(canonical(c[k]) == canonical(v) for k, v in proposed["control"].items())
            and all(order[k] == v for k, v in proposed["order"].items())
            and c["red"] == site.red and c["field"] == sha256(files["field.json"])
            and c["requirement"] == sha256(files["requirement.json"])
            and field["prepare"]["freeze"]["references"] == references
            and previous["image"] == site.prior["child"] and previous["revision"] == site.prior["revision"]
            and type(compiled["recovery"]) is bytes and 0 < len(compiled["recovery"]) <= LIMIT
            and previous["configuration"] == sha256(compiled["recovery"]), DRIFT)
    validate_control(c, public.REPOSITORY, public=True)
    ctx.config, ctx.order, ctx.requirement = c, order, requirement
    ctx.baseline, _ = baseline.subject(ctx, previous)
    ctx.compilation = dict(recovery=previous["configuration"], matrix=compiled["matrix"], budget=compiled["budget"])
    return files, compiled["recovery"]
