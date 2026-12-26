"""Independent adjudication of the original promoted reads. No field effect or P0 approval."""
import os
import re
from functools import wraps
from types import SimpleNamespace

from delivery import assurance, private_order, public_baseline
from delivery.common import ROOT, Blocked, canonical, commit, digest, fields, fingerprint, require, sha256
from delivery.flow import LIMIT, directory, frame, raw_file, wire
from delivery.private_order import suite_for
from delivery.promotion import subject

from . import business, directory as actions, field, formal, intake, matrix, policy, preparation
from . import readback, scenarios, site_effects, store

COLUMNS = ("positive", "negative", "side_effects")
FILES = {"flow.json": "order", "field.json": "field", "requirement.json": "requirement", "previous.json": "previous"}


def _guard(fn):
    """Keep missing/corrupt private inputs at a stop without echoing them outside custody."""
    @wraps(fn)
    def guarded(**args):
        try:
            return fn(**args)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError, OSError):
            raise Blocked("invalid-site-original") from None
    return guarded


def _source(source):
    fields(source, "commit tree tool criteria")
    commit(source["commit"])
    commit(source["tree"])
    assurance.check_source(source)
    require(assurance.tool_version() == source["tool"]
            and sha256(assurance.CRITERIA.read_bytes()) == source["criteria"], "wrong-site-version")


def _frame(raw):
    require(type(raw) is bytes and 0 < len(raw) <= LIMIT, "invalid-site-original")
    return frame(raw)


def _check(*, source, commission, inspector, packet, anchor, reference, bindings, suite, freeze):
    """Apply the same closed domains before and after intake. Never publish the per-point hashes."""
    require(type(packet) is bytes and sha256(packet) == digest(anchor), "wrong-site-packet")
    private = fields(_frame(packet), "version source commission inspector oracle nonce checks")
    require(type(private["version"]) is int and private["version"] == 1 and private["source"] == source
            and private["commission"] == digest(commission) and private["inspector"] == digest(inspector)
            and inspector == freeze["inspector"] and private["oracle"] == digest(reference)
            and type(private["nonce"]) is str and re.fullmatch("[0-9a-f]{64}", private["nonce"])
            and len(set(private["nonce"])) > 1, "unbound-site-packet")
    # Freshness, confidentiality and independent origin of the 32 bytes are
    # custody requirements. Their wire format alone does not establish them.
    matrix.directory_contract(bindings["candidate"])
    require(matrix.WRITES <= {r["probe"] for r in bindings["candidate"]}, "missing-isolated-write-coverage")
    assurance.validate_oracle(suite)
    formal.bind_suite(suite, bindings, policy.executor(policy.software(), "candidate", bindings["candidate"]))
    probes = policy.promoted_reads(bindings["promoted"])
    checks = private["checks"]
    require(type(checks) is dict and checks.keys() == suite["requirements"].keys(), "incomplete-site-packet")
    for case in checks:
        fields(checks[case], " ".join(COLUMNS))
    for row in bindings["promoted"]:
        case, kind = row["case"], row["step"]
        name, params = probes[case, kind]
        definition = business.definition_for(dict(freeze=freeze), name, params)
        plan = fields(checks[case][kind], "action predicates effects")
        require(plan["action"] == fingerprint(row), "wrong-site-action")
        business.expectation(definition=definition, predicates=plan["predicates"])
        scope = freeze["retention"][scenarios.SEQUENCE.index(params["number"])]
        if params["number"] == 2:
            scope = scope["candidate"]
        require(canonical(plan["predicates"]["record_only"]) == canonical(scope), "changed-site-retention")
        site_effects.validate(definition, plan["effects"])
    return dict(version=1, source=private["source"], commission=commission, inspector=inspector,
                oracle=reference, anchor=anchor, promoted=fingerprint(bindings["promoted"]))


@_guard
def precheck(*, source, commission, inspector, oracle, packet, anchor):
    """Custodian only. Before registration there is no flow hash, order number or execution receipt."""
    _source(source)
    doc = fields(_frame(oracle), "version source inspector description requirements cases bindings red directory selection")
    fields(doc["red"], "case step defect")
    require(type(doc["version"]) is int and doc["version"] == 1 and doc["source"] == source
            and type(doc["description"]) is str and 0 < len(doc["description"].strip()) <= 32768
            and doc["inspector"] == inspector, "wrong-site-oracle")
    rows = fields(doc["bindings"], "candidate promoted")
    keys = actions.bind(doc["directory"], rows["candidate"])
    # The same entry is required by baseline_plan after registration.
    # A valid defect fingerprint cannot relocate it to another read.
    require(any(all(doc["red"][k] == row[k] for k in ("case", "step"))
                and policy.baseline_read(row["probe"], row["parameters"], True)
                for row in rows["candidate"]), "wrong-red-comparison")
    suite = dict(executor=policy.executor(policy.software(), "candidate", rows["candidate"]),
                 requirements=doc["requirements"], cases=doc["cases"])
    freeze = dict(inspector=inspector, directory=keys, retention=business.freeze_selection(doc, keys))
    return _check(source=source, commission=commission, inspector=inspector, packet=packet, anchor=anchor,
                  reference=sha256(oracle), bindings=rows, suite=suite, freeze=freeze)


@_guard
def bind(*, files, commission, inspector, packet, anchor):
    """Recheck the four original compiled documents. Custody must match precheck and retain this frame."""
    require(type(files) is dict and files.keys() == FILES.keys(), "missing-site-inputs")
    flow, config, requirement, previous = (_frame(files[k]) for k in FILES)
    pins = {v: sha256(files[k]) for k, v in FILES.items()}
    fields(flow, "version id lane release workspace authority scm node source main intent before control")
    fields(config, "version adapter clients limits inputs bindings custody prepare")
    fields(previous, "version target commit image revision tag configuration")
    control, source = flow["control"], flow["source"]
    _source(source)
    old = flow["intent"]["previous_release"]
    require(all(type(d["version"]) is int and d["version"] == n
                for d, n in ((flow, 1), (config, 2), (previous, 1), (flow["intent"], 1)))
            and flow["lane"] == policy.PUBLIC and flow["before"] is None and flow["intent"]["tool"] == source["tool"]
            and flow["intent"]["target"] == old["target"] and flow["intent"]["base"] == flow["main"]
            and control["default"]["commit"] == source["commit"]
            and config["adapter"] == policy.software() and previous["commit"] == policy.RED["commit"]
            and control["field"] == pins["field"] and control["requirement"] == pins["requirement"]
            and config["inputs"]["previous"]["child"] == previous["image"]
            and config["inputs"]["previous"]["index"] == control["red"]["index"]
            and old["evidence"] == pins["previous"] and all(previous[k] == old[k] for k in ("target", "commit", "image"))
            and previous["configuration"] == sha256(preparation.recovery(config, control["local"])),
            "changed-site-inputs")
    rows = fields(config["bindings"], "red candidate promoted")
    private_order.validate_control(control, flow["scm"], public=True)
    public_baseline.subject(SimpleNamespace(config=control, order=flow, requirement=requirement), previous)
    policy.baseline_plan(config, control["field_actors"], previous, previous["target"]["platform"])
    require(all(rows["red"][0][k] == control["red"][k] for k in ("case", "step")), "wrong-red-comparison")
    intake.verify_freeze(config["prepare"], flow)
    preparation.validate_plan(config, control["capacity"])
    freeze = config["prepare"]["freeze"]
    summary = _check(source=source, commission=commission, inspector=inspector, packet=packet, anchor=anchor,
                     reference=freeze["references"]["oracle.json"], bindings=rows,
                     suite=fields(requirement, "description oracle")["oracle"], freeze=freeze)
    return dict(summary, **pins)


def _original(ctx, terminal, validator_request, inspector, binding, frozen, requirement):
    """Use the issued measurement job. P0 authenticates the other request and its sole done predecessor."""
    job = ctx.job
    policy.issued(job)
    scope = ctx.scope
    suite = suite_for(requirement, scope["start"], scope["candidate"], scope["tree"])
    require(ctx.action == "inspect-promotion" and scope["lane"] == policy.PUBLIC and ctx.plan
            and digest(inspector) == ctx.plan["freeze"]["inspector"]
            and inspector not in ctx.flow["control"]["field_actors"].values()
            and sha256(wire(frozen)) == digest(binding) and scope["anchor"] == frozen["order"]
            and scope["source"] == frozen["source"] and sha256(wire(job.config)) == frozen["field"]
            and sha256(wire(suite)) == scope["suite"], "unbound-site-order")
    facts = store.Facts(job.root, job.accepted["request"])
    require(facts.present(), "unresolved-site-operation")
    original = field.reduce(ctx, facts.load(), verify=False)
    require(original["outcome"] == "done" and facts.terminal(original["data"]) == digest(terminal)
            and len({digest(validator_request), terminal, original["request"], original["evidence"]}) == 4,
            "unbound-site-terminal")
    result = formal.inspected(ctx, field.inspection(ctx, facts))
    field.check_link(ctx, facts.prior(["inspect-artifact"]), scope["artifact"], result)
    require(all(scope[k] == v for k, v in formal.projection(result).items()), "wrong-field-projection")
    launch = facts.prior(["promote"])
    instance = launch.get("instance")
    app = instance["resources"]["app"]
    runtime = facts.get("site")["state"]["runtime"]
    require(instance["origin"] == launch.key and app["config"] == runtime["config"]
            and app["image"] == runtime["image"] == scope["image"]
            and fingerprint(instance) == runtime["instance"]
            and instance != field.created(ctx, facts).get("instance"), "wrong-site-instance")
    acceptance = subject(scope)
    require(original["data"]["subject"] == acceptance, "wrong-site-subject")
    identity = dict(version=1, frozen=frozen, binding=binding, acceptance=acceptance, promotion=ctx.args["promotion"],
                    instance=fingerprint(instance), terminal=terminal, request=facts.key,
                    operation=original["operation"], original=original["evidence"], validator_request=validator_request)
    return facts, identity, original["data"]["checks"]


def _column(ctx, facts, case, kind, row, plan, proof):
    key = readback.read_key(facts.key, "site-read", ctx.action, case, kind)
    prefix = key + "-"
    require(facts.index[prefix+"proof"] == proof, "wrong-site-proof")
    raw = facts.raw(prefix+"events")
    definition = business.definition_for(ctx.plan, row["probe"], row["parameters"])
    predicates = plan["predicates"]
    judged = business.judge(definition=definition, predicates=predicates,
                            frozen=business.expectation(definition=definition, predicates=predicates),
                            raw=raw, key=key, result=facts.get(prefix+"response"), site=ctx.site["local"]["name"])
    require(wire({k: judged[k] for k in facts.get(prefix+"business")}) == facts.raw(prefix+"business"),
            "changed-site-observation")
    effects = site_effects.compare(definition=definition, expected=plan["effects"], facts=facts, prefix=prefix,
                                   raw=raw, values=judged["values"])
    failed = judged["confirmed_differences"] + effects["failed"]
    unknown = judged["unproven"] + effects["unproven"]
    return dict(key=key, action=plan["action"], proof=proof, actual=judged["actual"], effects=effects["observed"],
                confirmed_differences=sorted(failed), unproven=sorted(unknown),
                verdict="failed" if failed else "unknown" if unknown else "passed")


def _record(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding):
    store.folder(custody)
    for root in (job.root, job.repo, ROOT.parent.parent):
        require(not custody.is_relative_to(root) and not root.is_relative_to(custody), "wrong-settlement-location")
    files = {k: raw_file(job.root / k) for k in FILES}
    frozen = bind(files=files, commission=commission, inspector=inspector, packet=packet, anchor=anchor)
    requirement = frame(files["requirement.json"])
    ctx = field.Scope(job)
    facts, identity, proofs = _original(ctx, terminal, validator_request, inspector, binding, frozen, requirement)
    identity["location"] = directory(custody)
    requirements = requirement["oracle"]["requirements"]
    plans = frame(packet)["checks"]
    rows = {(r["case"], r["step"]): r for r in ctx.bindings["promoted"]}
    require(proofs.keys() == requirements.keys() and all(set(p) == set(COLUMNS) for p in proofs.values())
            and len({digest(v) for p in proofs.values() for v in p.values()}) == len(rows),
            "incomplete-site-coverage")
    items, native, checks, summaries = {}, {}, {}, {}
    reasons = set()
    for case, spec in requirements.items():
        columns = {kind: _column(ctx, facts, case, kind, rows[case, kind], plans[case][kind], proofs[case][kind])
                   for kind in COLUMNS}
        item = wire(dict(**identity, ac=case, columns=columns))
        items["item-" + fingerprint(case)[7:] + ".json"] = item
        for col in columns.values():
            if col["confirmed_differences"]:
                reasons.add("business-failure")
            if col["unproven"]:
                reasons.add("unproven")
        summaries[case] = dict(item=sha256(item), columns=columns)
        # The native validator's five fields are the exact input to op.proof.
        # No point commitments or private expected values enter that document.
        native[case] = dict(positive=spec["positive"], negative=spec["negative"], check=sha256(item),
                            observed=canonical({k: proofs[case][k] for k in ("positive", "negative")}).decode(),
                            side_effects=proofs[case]["side_effects"])
        checks[case] = dict(positive=list(spec["positive"]), negative=list(spec["negative"]),
                            evidence=sha256(wire(dict(ac=case, **native[case]))))
    record = dict(**identity, requirements=summaries, must_stop=bool(reasons), reasons=sorted(reasons), replay=False)
    items["receipt.json"] = wire(record)
    require(all(len(data) <= LIMIT for data in items.values()), "oversize-site-record")
    result = dict(receipt=sha256(items["receipt.json"]), record=record,
                  checks={} if reasons else checks, validator_checks={} if reasons else native)
    return custody / ("site-" + facts.key[7:]), items, result


@_guard
def seal(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding):
    """First independent check only. A partial directory is a stop, never a reason to finish it by hand."""
    path, items, result = _record(job=job, terminal=terminal, validator_request=validator_request,
                                  commission=commission, inspector=inspector, custody=custody,
                                  packet=packet, anchor=anchor, binding=binding)
    store.folder(path, create=True, exclusive=True)
    for name, raw in items.items():  # receipt.json last
        store.put(path / name, raw)
    return result


@_guard
def locate(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding):
    """After a lost return, look up only the original independent check. Never create a directory or a file."""
    path, items, result = _record(job=job, terminal=terminal, validator_request=validator_request,
                                  commission=commission, inspector=inspector, custody=custody,
                                  packet=packet, anchor=anchor, binding=binding)
    try:
        store.folder(path)
        require(set(os.listdir(path)) == items.keys() and all(store.read(path / k) == v for k, v in items.items()),
                "changed-site-record")
    except FileNotFoundError:
        raise Blocked("missing-site-record") from None
    return result


@_guard
def reopen(*, job, terminal, validator_request, commission, inspector, custody, packet, anchor, binding, receipt):
    """The external custodian verifies the exact original site receipt, without reacquiring a measurement."""
    result = locate(job=job, terminal=terminal, validator_request=validator_request, commission=commission,
                    inspector=inspector, custody=custody, packet=packet, anchor=anchor, binding=binding)
    require(result["receipt"] == digest(receipt), "changed-site-receipt")
    return result
