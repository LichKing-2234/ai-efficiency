"""Read-only public intake. External custody, approval and all measurements stay outside this compiler."""
import os
from pathlib import Path
from types import SimpleNamespace

from delivery import private_order, public_baseline, public_order, workflow
from delivery.assurance import git, validate_oracle
from delivery.common import ROOT, commit, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import LIMIT, directory, frame, raw_file, wire

from . import directory as directory_plan
from . import business, formal, matrix, policy, preparation, profile, public_inputs, refs

RELEASES = frozenset({public_inputs.PROBE_INDEX, *public_inputs.PYPI.values()})
INPUTS = RELEASES | {"plan.json", "oracle.json", "previous-source.json"}
DERIVED = {"version", "repository_id", "default", "field", "red", "requirement"}
PLATFORM = "linux/arm64"


def check_refs(references):
    require(type(references) is dict and references.keys() == INPUTS
            and len({digest(pin) for pin in references.values()}) == len(INPUTS), "wrong-intake-references")


def inputs(source, references, originals):
    check_refs(references)
    require(type(originals) is dict and originals.keys() == INPUTS
            and all(type(raw) is bytes and 0 < len(raw) <= LIMIT and sha256(raw) == references[name]
                    for name, raw in originals.items()), "unanchored-intake-original")

    plan = record(source, originals["plan.json"], "seed order control clients limits vm bounds operations", "egress")
    fields(plan["order"], "id node authority release")
    require(type(plan["control"]) is dict and DERIVED.isdisjoint(plan["control"]), "derived-intake-field")
    require(plan["order"]["release"] != policy.RED["version"], "wrong-red-predecessor")
    previous, oracle = originals_for_suite(source, originals)
    return plan, previous, oracle


def record(source, raw, required, optional=""):
    data = fields(frame(raw), "version source " + required, optional)
    require(type(data["version"]) is int and data["version"] == 1 and data["source"] == source,
            "mixed-intake-version")
    return data


def originals_for_suite(source, originals):
    previous = record(source, originals["previous-source.json"], "origin platform index child revision")
    require(previous["origin"] == policy.RED and previous["platform"] == PLATFORM
            and identifier(previous["revision"]) and digest(previous["index"]) != digest(previous["child"]),
            "wrong-red-predecessor")
    oracle = record(source, originals["oracle.json"],
                    "inspector description requirements cases bindings red directory selection")
    fields(oracle["bindings"], "candidate promoted")
    fields(oracle["red"], "case step defect")
    text = oracle["description"]
    require(type(text) is str and 0 < len(text.strip()) <= 32768, "invalid-private-requirement")
    return previous, oracle


def binding(flow, retention):
    # Exclude both hashes which depend on this binding (field and previous.configuration).
    control = {k: v for k, v in flow["control"].items() if k != "field"}
    return fingerprint(dict(control=control, retention=fingerprint(retention), **{k: flow[k] for k in (
        "version", "id", "node", "authority", "release", "source", "main", "workspace", "lane", "scm")}))


def check_freeze(prepare):
    require("freeze" in prepare, "missing-intake-freeze")
    freeze = fields(prepare["freeze"], "references inspector binding directory bounds operations retention")
    require(digest(freeze["bounds"]) == fingerprint(prepare["bounds"]), "wrong-volume-freeze")
    directory_plan.operations(freeze)
    check_refs(freeze["references"])
    digest(freeze["inspector"])
    digest(freeze["binding"])
    return freeze


def verify_freeze(prepare, flow):
    freeze = check_freeze(prepare)
    require(digest(freeze["binding"]) == binding(flow, freeze["retention"]), "wrong-intake-binding")
    control = flow["control"]
    identity = SimpleNamespace(config=control)
    conflicts = {private_order.PrivateOrder.actor(identity, "implement"), *control["field_actors"].values()}
    require(digest(freeze["inspector"]) not in conflicts and digest(flow["authority"]) not in conflicts,
            "non-independent-actor")
    if "egress" in prepare and "proxy" in control:
        require(control["proxy"] == prepare["egress"]["endpoint"], "conflicting-public-egress")


def checkout(root, repo, seed):
    require(all(isinstance(p, Path) and p.is_absolute() and p.resolve(strict=True) == p and p.is_dir()
                for p in (root, repo)) and not root.is_relative_to(repo) and not repo.is_relative_to(root)
            and not root.is_relative_to(ROOT.parent.parent) and not repo.is_relative_to(ROOT.parent.parent)
            and not any(os.path.lexists(root / k) for k in ("state", "native", "field", "grant.json")),
            "wrong-intake-location")
    location = directory(root)
    require(git(repo, "rev-parse", "--show-toplevel") == os.fsencode(repo) + b"\n"
            and git(repo, "rev-parse", "--symbolic-full-name", "HEAD") == b"HEAD\n"
            and git(repo, "rev-parse", "HEAD") == commit(seed).encode() + b"\n"
            and not git(repo, "status", "--porcelain=v1", "--ignored", "--untracked-files=all")
            and all(row.startswith(b"H ") for row in git(repo, "ls-files", "-vz").split(b"\0") if row),
            "unclean-intake-seed")
    return location


def frozen_suite(oracle, adapter):
    rows = oracle["bindings"]
    count = matrix.directory_contract(rows["candidate"])
    require(matrix.WRITES <= {r["probe"] for r in rows["candidate"]}, "missing-isolated-write-coverage")
    executor = policy.executor(adapter, "candidate", rows["candidate"])
    suite = dict(executor=executor, cases=oracle["cases"], requirements=oracle["requirements"])
    validate_oracle(suite)
    formal.bind_suite(suite, rows, executor)
    directory_keys = directory_plan.bind(oracle["directory"], rows["candidate"])
    red = oracle["red"]
    digest(red["defect"])
    baseline = [r for r in rows["candidate"] if all(r[k] == red[k] for k in ("case", "step"))]
    require(len(baseline) == 1, "wrong-red-comparison")
    retention = business.freeze_selection(oracle, directory_keys)
    return suite, count, directory_keys, baseline, retention


def predecessor(previous):
    return dict(index=previous["index"], child=previous["child"],
                reproduce=dict(origin=policy.RED, storage="local-oci"))


def check_materials(source, adapter, originals, settings):
    """Read just the nine existing originals. No order, plan reference, root or worktree yet."""
    require(type(originals) is dict and originals.keys() == INPUTS - {"plan.json"}
            and all(type(raw) is bytes and 0 < len(raw) <= LIMIT for raw in originals.values()),
            "wrong-intake-references")
    previous, oracle = originals_for_suite(source, originals)
    _, _, directory_keys, baseline, _ = frozen_suite(oracle, adapter)
    policy.executor(adapter, "promoted", oracle["bindings"]["promoted"])
    policy.promoted_reads(oracle["bindings"]["promoted"])
    public_baseline.validate(dict(oracle["red"], index=previous["index"]))
    require(policy.baseline_read(baseline[0]["probe"], baseline[0]["parameters"], True),
            "unsupported-baseline-read")
    directory_plan.operations(dict(directory=directory_keys, operations=settings["operations"]))
    actors = settings["field_actors"]
    require(digest(oracle["inspector"]) not in actors.values(), "non-independent-actor")
    if "egress" in settings:
        from .egress import validate
        validate(settings["egress"], actors["preflight"])
    resources = dict(vm=settings["vm"], bounds=settings["bounds"],
                     sources=public_inputs.release_sources({k: originals[k] for k in RELEASES}))
    preparation.validate_resources(resources, settings["capacity"], clients=settings["clients"],
                                   limits=settings["limits"], previous=predecessor(previous),
                                   probe_index=sha256(originals[public_inputs.PROBE_INDEX]))


def compile_inputs(root, repo, source, adapter, references, originals, *, readback=False):
    plan, previous, oracle = inputs(source, references, originals)
    seed = plan["seed"]
    location = checkout(root, repo, seed)
    rows = oracle["bindings"]
    suite, count, directory_keys, baseline, retention = frozen_suite(oracle, adapter)
    requirement = dict(description=oracle["description"], oracle=suite)
    red = dict(oracle["red"], index=previous["index"])
    control = dict(plan["control"], version=2, repository_id=public_order.REPOSITORY_ID,
                   default=dict(ref="main", commit=source["commit"]), red=red,
                   requirement=sha256(wire(requirement)))
    flow = dict(plan["order"], version=1, lane=public_order.LANE, scm=public_order.REPOSITORY,
                main=seed, source=source, control=control, workspace=sha256(os.fsencode(root)), before=None)
    prepare = dict(version=1, authority=preparation.AUTHORITY, vm=plan["vm"], bounds=plan["bounds"],
                   sources=public_inputs.release_sources({k: originals[k] for k in RELEASES}),
                   freeze=dict(references=references, inspector=oracle["inspector"], retention=retention,
                               binding=binding(flow, retention),
                               directory=directory_keys, bounds=fingerprint(plan["bounds"]),
                               operations=plan["operations"]))
    if "egress" in plan:
        prepare["egress"] = plan["egress"]
    actors, local = control["field_actors"], control["local"]
    config = dict(version=2, adapter=adapter, clients=plan["clients"], limits=plan["limits"], prepare=prepare,
                  inputs=dict(previous=predecessor(previous)), bindings=dict(rows, red=baseline),
                  custody=dict(root=str(root), location=location, actors=fingerprint(actors)))
    control["field"] = sha256(wire(config))
    private_order.validate_control(control, public_order.REPOSITORY, public=True)
    verify_freeze(prepare, flow)
    site = {k: control[k] for k in ("local", "field", "capacity")}
    base = policy.validate_inputs(config, site, actors, root, readback=readback)
    recovery = preparation.recovery(config, local)
    name = local["name"]
    target = dict(context=name, namespace=name, repository="ae-p1.invalid/" + name, workload="ae",
                  container="app", platform=PLATFORM)
    record = dict(version=1, target=target, commit=policy.RED["commit"], tag=policy.RED["version"],
                  revision=previous["revision"], image=previous["child"], configuration=sha256(recovery))
    prior = dict(target=target, commit=record["commit"], image=record["image"], evidence=sha256(wire(record)))
    flow["intent"] = dict(version=1, tool=source["tool"], target=target, base=seed, previous_release=prior)
    workflow.manifest(flow, repo, private=True)
    ctx = SimpleNamespace(root=root, repo=repo, config=control, order=flow, requirement=requirement)
    public_order.validate_baseline(ctx)
    public_baseline.subject(ctx, record)
    refs.planned(flow)
    policy.baseline_plan(config, actors, record, PLATFORM)
    files = {"flow.json": wire(flow), "requirement.json": wire(requirement), "field.json": wire(config),
             "previous.json": wire(record)}
    require(all(len(raw) <= LIMIT for raw in files.values()), "flow-input-too-large")
    if readback:
        require(all(raw_file(root / name) == body for name, body in files.items()), "changed-intake-input")
    anchors = {k: sha256(raw) for k, raw in files.items()}
    policy.check_target(dict(base, anchor=anchors["flow.json"], platform=PLATFORM))
    profile.Profile(root, anchors["flow.json"], config["clients"])  # path length, no VM access
    require(checkout(root, repo, seed) == location, "wrong-intake-location")
    return dict(files=files, anchors=anchors, recovery=recovery, matrix=count,
                budget=preparation.validate_plan(config, site["capacity"]), deployment_authorized=False)
