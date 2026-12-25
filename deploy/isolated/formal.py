"""Derive the private Colima observations from scoped original bytes only."""
from delivery.assurance import frozen_suite
from delivery.common import canonical, digest, fields, fingerprint, require, validate_order
from delivery.flow import directory, raw_file

from .actions import fixture, validate_health, validate_network
from .capacity import resources
from .matrix import READS, program
from .policy import build_spec, project
from .probe import Catalog, Directory


def observed(facts, record):
    at = record["observed_at"]
    require(record["request"] == facts.key and type(at) is int
            and facts.intent["started_at"] <= at <= facts.seal["at"], "wrong-field-observation")
    return at


def preflight(ctx, facts):
    if getattr(ctx, "plan", None):
        from .preparation import projection
        return projection(ctx, facts, observed(facts, facts.get("preflight")))
    raw = fields(facts.get("preflight"), "request observed_at capacity images inventory", "client")
    at = observed(facts, raw)
    available = resources(ctx.base["limits"], raw["capacity"], ctx.site["capacity"])
    for slot, proof in ctx.originals.items():
        image = raw["images"][slot]
        child = proof["artifact"]["images"][ctx.base["platform"]]
        require(image["image"] == child and image["config"] == proof["config"]
                and image["source"] in (child, proof["artifact"]["index"]), "wrong-original-image")
        if proof.get("reproduce", {}).get("storage") == "local-oci":
            require(image["binary"] == proof["binary"], "wrong-original-executable")
    data = dict(local=ctx.base["local"], target=ctx.scope["target"], observed_at=at,
                available=available, isolated=True, vacant=True)
    if ctx.baseline is not None:
        client = fields(raw["client"], "configuration plugins")
        require(digest(client["configuration"]) and all(digest(item) for item in
                fields(client["plugins"], "compose buildx").values())
                and facts.owner(ctx.scope["anchor"], ["docker-client"]) == facts.key, "missing-docker-client")
        require(facts.index["previous-index.oci"] == ctx.baseline["index"]
                and facts.index["previous-manifest.oci"] == ctx.baseline["image"]
                and facts.index["previous-configuration"] == ctx.baseline["configuration"], "wrong-red-digest")
        data["baseline"] = ctx.baseline
    return data


def live(ctx, facts, instance, *, starting):
    proof = ctx.originals["previous"]
    sample = fields(facts.get("live"), "request observed_at runtime")
    raw, at = sample["runtime"], observed(facts, sample)
    app = instance["resources"]["app"]
    image = proof["artifact"]["images"][ctx.base["platform"]]
    require(raw["instance"] == fingerprint(instance) and raw["image"] == image == app["image"]
            and raw["config"] == app["config"] == proof["config"]
            and raw["binary"] == proof["binary"] and raw["source"] == "colima-isolated"
            and raw["platform"] == ctx.base["platform"], "wrong-field-runtime")
    validate_health(raw["health"], dict(version=proof["version"], commit=proof["artifact"]["commit"]))
    validate_network(raw["network"])
    managed = dict(commit=proof["artifact"]["commit"], image=image)
    replica = dict(id=app["id"], commit=raw["health"]["ready"]["version"]["commit"], image=raw["image"])
    data = dict(target=ctx.scope["target"], observed_at=at, challenge="initial" if starting else ctx.scope["start"],
                evidence=facts.index["live"], managed=managed, replicas=1, running=[replica])
    if not starting:
        data.update(build=dict(commit=ctx.scope["candidate"], image=ctx.scope["image"]))
    return data


def seed(facts):
    data = facts.get("seed")
    site, db = data["site"], data["database"]
    if "sources" in db:
        sources, people = db["sources"], db["people"]
        require(type(sources) is type(people) is list and len(sources) == len(set(sources)) == 2
                and len(people) == len(set(people)) == 5 and all(type(x) is int and x > 0 for x in sources + people)
                and canonical(data) == canonical(dict(site=site, script=fixture(site, prepared=True), count=1000,
                    roles=["admin", "user"], database=Directory(site).expected(sources, people))),
                "wrong-isolated-fixture")
        return data
    person = db["rows"][0][2]
    require(all(type(x) is int and x > 0 for x in (person, db["source"]))
            and data == dict(site=site, script=fixture(site), count=1000, roles=["admin", "user"],
                             database=dict(source=db["source"], name="Synthetic Directory",
                                           rows=[Catalog(site).row(1, person)]))
            and db["rows"][0][3] is True, "wrong-isolated-fixture")
    return data


def identity(ctx, facts):
    instance = facts.get("instance")
    initialized = seed(facts)
    require(instance["origin"] == facts.key and instance["id"] == project(ctx.subject("previous"))
            and initialized["site"] == ctx.site["local"]["name"],
            "wrong-isolated-instance")
    environment = fingerprint(dict(anchor=ctx.base["anchor"], site=ctx.site, engine=ctx.base["engine"],
                                   origin=facts.key, instance=instance))
    return dict(environment=environment, fixture=fingerprint(dict(environment=environment, initialized=initialized)))


def comparison(facts):
    return dict(actual=facts.get("probe.json")["actual"],
                **{key: facts.index[key + ".json"] for key in ("runtime", "probe", "saves")})


def provision(ctx, facts):
    before = live(ctx, facts, facts.get("instance"), starting=True)
    data = dict(local=ctx.base["local"], target=ctx.scope["target"], observed_at=before["observed_at"],
                before=before, **identity(ctx, facts))
    if ctx.baseline is not None:
        data["comparison"] = comparison(facts)
    return data


def observations(ctx, facts, old):
    sample = facts.get("capacity")
    available = resources(ctx.base["limits"], sample["capacity"], ctx.site["capacity"])
    export = dict(source="colima-capacity", target=ctx.scope["target"], challenge=ctx.args["challenge"],
                  local=ctx.site["local"], environment=ctx.scope["environment"], available=available,
                  evidence=facts.index["capacity"], observed_at=observed(facts, sample))
    return dict(live=live(ctx, facts, old, starting=False), export=export)


def bind_suite(suite, plans, executor):
    """Match every step and both read-only and mutating modes before accepting an executor."""
    expected = [(case["id"], step["id"], step["mode"]) for case in suite["cases"] for step in case["steps"]]
    bindings = program(plans["candidate"])
    actual = [(case, step, "read" if name in READS else "write")
              for (case, step), (name, _) in bindings.items()]
    require(suite["executor"] == executor and expected == actual, "wrong-application-suite")
    for case in suite["cases"]:
        for step in case["steps"]:
            if "number" in bindings[case["id"], step["id"]][1]:
                digest(step["expect"])
    promoted = program(plans["promoted"])
    require(set(promoted) == {(key, sign) for key in suite["requirements"]
                             for sign in ("positive", "negative", "side_effects")}, "incomplete-site-coverage")


def inspected(ctx, proof):
    """Only the inspector loads the frozen suite. Nothing hands its oracle to a measurement."""
    scope = ctx.scope
    review = ctx.job.root / ("reviews-" + digest(scope["round"])[7:])
    directory(review)
    raw = raw_file(review / "suite.json")
    suite = frozen_suite(raw, scope["suite"], scope["source"], start=scope["start"],
                         candidate=scope["candidate"], tree=scope["tree"])
    subject = ctx.subject("candidate")
    bind_suite(suite, ctx.bindings, subject["executors"]["candidate"])
    spec = build_spec(subject)
    artifact = proof["artifact"]
    require(all(artifact[k] == spec[k] for k in ("commit", "tree", "repository"))
            and artifact["build"] == fingerprint(spec)
            and set(artifact["images"]) == {subject["platform"]}, "wrong-application-suite")
    image = artifact["images"][subject["platform"]]
    order = dict(version=1, tool=scope["source"]["tool"], target=scope["target"],
                 previous_release=ctx.flow["intent"]["previous_release"],
                 candidate=scope["candidate"], start=scope["start"], image=image, suite=scope["suite"],
                 environment=scope["environment"], fixture=scope["fixture"], cases=suite["cases"], colima=ctx.site)
    validate_order(order, colima=True)
    return dict(order=order, artifact=artifact)


def projection(result):
    order = result["order"]
    return dict(order=fingerprint(order), **{k: order[k] for k in ("suite", "image", "environment", "fixture")})


def local(ctx, facts):
    raw = facts.get("runtime")
    at = observed(facts, raw)
    data = raw["runtime"]
    spec = build_spec(ctx.subject("candidate"))
    validate_health(data["health"], spec)
    validate_network(data["network"])
    require(at > raw["after"] and data["source"] == "colima-isolated" and data["image"] == ctx.scope["image"]
            and data["instance"] == fingerprint(facts.get("instance"))
            and data["platform"] == ctx.base["platform"] and data["commit"] == spec["commit"],
            "wrong-local-runtime")
    return dict(source="colima-inspect", plan=digest(raw["plan"]), order=ctx.scope["order"], local=ctx.site["local"],
                environment=ctx.scope["environment"], fixture=ctx.scope["fixture"], image=data["image"],
                platform=data["platform"], running=True, isolated=True, observed_at=at, evidence=facts.index["runtime"])


def assigned(ctx, created):
    instance = created.get("instance")
    require(instance["id"] == project(ctx.subject("candidate")) and instance["origin"] == created.key,
            "wrong-isolated-instance")
    return dict(instance=dict(id=instance["id"], order=ctx.scope["order"], suite=ctx.scope["suite"],
                              environment=ctx.scope["environment"], fixture=ctx.scope["fixture"],
                              image=ctx.scope["image"], evidence=created.index["instance"]))
