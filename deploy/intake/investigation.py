"""Derive the controller's three redacted investigations from independent source observations."""
import os
import re
import time
from types import SimpleNamespace

from delivery import github, private_order, public_order as public
from delivery.billing import RUNNER, WORKFLOW
from delivery.common import canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.private_order import natural, put
from . import goal_link
from .policy import scope

GROUPS = ("workflows", "hooks", "applications", "organization_hooks")
COSTS = ("actions", "storage", "network", "registry", "models", "external_reviews", "applications")


def budget(ctx):
    row = github.repo_api(ctx, "/actions/workflows/ci.yml")
    require(row["path"] == WORKFLOW and row["state"] == "active", "inactive-public-workflow")
    return dict(workflow=ctx.pin["workflow"], workflow_id=natural(row["id"]),
                runner=RUNNER, additional_microusd=0)


def live(ctx, *, coordinator=True, next_at=None):
    """Only the existing read side. No checkout, transfer, new ref, run, callback or remote write."""
    ctx = goal_link.NativeReads(ctx, next_at)
    if coordinator:
        github.identity(ctx)
    else:
        # An independent reader need not be, and should not impersonate, the authorized writer.
        info = github.repo_api(ctx)
        goal_link.check_deadline(next_at)
        main = github.repo_api(ctx, "/branches/main")
        require(info["full_name"] == public.REPOSITORY and info["id"] == public.REPOSITORY_ID
                and info["owner"]["id"] == ctx.config["owner_id"] and info["visibility"] == "public"
                and info["default_branch"] == main["name"] == "main" and main["protected"] is True
                and main["commit"]["sha"] == ctx.pin["source"]["commit"], "github-default-drift")
    for oid, tree in ((public.RED, public.RED_TREE), (ctx.pin["source"]["commit"], ctx.pin["source"]["tree"])):
        goal_link.check_deadline(next_at)
        result = github.repo_api(ctx, "/git/commits/" + oid)
        require(result["sha"] == oid and result["tree"]["sha"] == tree, "unverified-source-revision")
    goal_link.check_deadline(next_at)
    github.vacant(ctx)
    goal_link.check_deadline(next_at)
    github.verify_red_build(ctx)


def inventory(ctx, next_at, through):
    """The survey evidence can expire before the caller's own window."""
    until = goal_link.earliest(next_at, natural(through) * 1000)
    with goal_link.commands(until):
        github.public_inventory(goal_link.NativeReads(ctx, until))
    return until


def collect(query, *, permit, inspector, archive, observer, original=False, next_at=None):
    """Independent inspector's single-order handler. No account enumeration or remote mutation.

    The protected observer reads native lease records, receiver behavior and cost terms. Each
    source retains the originals behind its capture. There is no input for a path or command.
    Its GitHub context is read-only and separate from the coordinator's authenticated client.
    """
    fields(query, "key subject")
    key, subject = digest(query["key"]), query["subject"]
    fields(subject, " ".join(private_order.ISOLATION_SCOPE))
    pin = permit["pin"]
    require(key == permit["origin"]["key"] and subject["source"] == pin["source"]
            and subject["default"] == dict(ref="main", commit=pin["source"]["commit"])
            and subject["scm"] == public.REPOSITORY and subject["repository_id"] == public.REPOSITORY_ID
            and all(subject[k] == permit[k] for k in ("owner_id", "github_actor", "protection"))
            and private_order.prefix_of(subject["branch"]) + "/integration" == subject["integration"]
            and re.fullmatch(r"ae-rehearsal/[a-z0-9][a-z0-9-]{15,39}/candidate", subject["branch"]),
            "wrong-inspection-subject")
    digest(subject["order"])
    directory(archive)
    path = archive / key[7:]
    # Reuse the immutable investigation on policy re-read, without extending its validity.
    if os.path.lexists(path):
        report = frame(raw_file(path))
        require(report["scope"] == fingerprint(subject) and report["inspector"] == inspector
                and int(time.time()) < report["through"], "expired-or-changed-investigation")
        observer.recheck(subject, report)
        project(permit, subject, inspector, report)
        return report
    # A policy read or a lost response can never turn into a fresh survey.
    # Reserve once across launches, including a crash before the final report.
    started = archive / ("started-" + key[7:])
    require(not original and not os.path.lexists(started), "unknown-intake-effect")
    claim = wire(dict(scope=fingerprint(subject), next_at=next_at))
    next_at = goal_link.earliest(next_at, natural(permit["through"]) * 1000)
    goal_link.check_deadline(next_at)
    put(started, claim, exclusive=True)

    def observe(read, *args):
        with goal_link.commands(next_at):
            return read(*args)

    ctx = SimpleNamespace(root=archive, order=dict(scm=public.REPOSITORY, lane=public.LANE), pin=pin,
                          config=dict(subject, binaries=permit["binaries"]))
    if "proxy" in permit:
        ctx.config["proxy"] = permit["proxy"]
    reads = goal_link.NativeReads(ctx, next_at)
    require(canonical(observe(budget, reads)) == canonical(subject["budget"]), "wrong-billing-subject")
    observe(github.vacant, reads)
    page = observe(github.repo_api, reads, "/actions/workflows?per_page=100")
    workflows = sorted(({k: row[k] for k in ("id", "path", "state")} for row in page["workflows"]),
                       key=lambda row: row["id"])
    hooks = observe(github.repo_api, reads, "/hooks?per_page=100")
    require(len(workflows) == page["total_count"] < 100 and type(hooks) is list and len(hooks) < 100,
            "truncated-github-inventory")
    # A subscription name by itself is never an approval. The observer must supply the source
    # observations for *all* effective receivers, including non-repository integrations.
    facts, through = {}, permit["through"]
    for name, read, args in (("idle", observer.branches, ()), ("applications", observer.receivers, (workflows, hooks)),
                             ("billing", observer.billing, ())):
        row = fields(observe(read, subject, *args), "reference at facts capture through")
        through = min(through, natural(row["through"]), natural(row["at"]) + 86400)
        next_at = goal_link.earliest(next_at, through * 1000)
        facts[name] = {k: v for k, v in row.items() if k != "through"}
    require(facts["applications"]["facts"]["workflows"] == workflows
            and facts["applications"]["facts"]["hooks"] == hooks, "unverified-external-effects")
    report = dict(scope=fingerprint(subject), inspector=digest(inspector), checked_at=int(time.time()),
                  through=through, records=facts)
    _, ctx.investigations, _ = project(permit, subject, inspector, report)
    inventory(ctx, next_at, through)
    # All observations have completed. Preserve the original even on a late return.
    put(path, wire(report), exclusive=True)
    return report


def disposition(row, through):
    """Subscription is not execution. Never infer receiver behavior from a hook's event list."""
    fields(row, "matched handling evidence through actions shared_writes disclosure cost_microusd retention")
    require(digest(row["evidence"]) and natural(row["through"]) >= through
            and type(row["matched"]) is list and len(row["matched"]) == len(set(row["matched"]))
            and set(row["matched"]) <= set(public.EVENTS), "unknown-receiver")
    require(row["actions"] == [] and row["shared_writes"] is False and row["disclosure"] is False
            and type(row["cost_microusd"]) is int and row["cost_microusd"] == 0, "forbidden-receiver-effect")
    handling = row["handling"]
    if handling == "not-applicable":
        require(row["matched"] == [] and row["retention"] is None, "unknown-receiver")
        return handling
    require(row["matched"] and handling == "subscription-read" and row["retention"] is None, "unknown-receiver")
    return "read-only"


def effects(raw, subject, through, *, inspector, at, files):
    """Reconstruct each limited write from its own deployed behavior and billing originals."""
    require(hasattr(public, "receiver_effect"), "unsupported-public-contract")
    inventory = dict(scope=fingerprint(subject), inspector=inspector, at=at, through=through,
                     workflows=raw["workflows"], hooks=raw["hooks"])
    writes, references = [], set()

    def read(name, anchor):
        require(name in files and sha256(files[name]) == anchor, "unanchored-original")
        return files[name]

    def limited_write(group, ref, row):
        fields(row, "mode receiver purpose events behavior cost")
        effect = {k: row[k] for k in ("mode", "receiver", "purpose", "events")}
        anchors = {}
        for kind in ("behavior", "cost"):
            original = fields(row[kind], "source reference facts")
            evidence = dict(scope=inventory["scope"], inspector=inspector, at=at, through=through,
                            group=group, id=ref, **effect, **original)
            raw_evidence = wire(evidence)
            files[f"isolation-{group}-{ref}-{kind}.evidence"] = raw_evidence
            anchors[kind] = sha256(raw_evidence)
        effect.update(anchors)
        public.receiver_effect(inventory, group, ref, effect, read, references)
        writes.append(group + "/" + ref)
        return effect

    fields(raw, "workflows hooks applications organization_hooks receivers inventory_evidence")
    proof = fields(raw["inventory_evidence"], " ".join(GROUPS))
    require(len({digest(item) for item in proof.values()}) == len(GROUPS), "incomplete-recipient-inventory")
    receivers = fields(raw["receivers"], " ".join((*GROUPS, "platform")))
    result, seen = {}, set(proof.values())
    for group in GROUPS:
        rows = raw[group]
        require(type(rows) is list, "incomplete-recipient-inventory")
        ids = []
        for row in rows:
            if group == "workflows":
                fields(row, "id path state")
            elif group == "hooks":
                fields(row, "id updated_at active events")
                require(type(row["active"]) is bool and type(row["events"]) is list
                        and row["events"] == sorted(set(row["events"])), "malformed-hook-inventory")
            else:
                fields(row, "id")
            require(natural(row["id"]) < 10**20, "malformed-receiver-id")
            ids.append(row["id"])
        require(ids == sorted(set(ids)), "incomplete-recipient-inventory")
        if group in ("workflows", "hooks"):
            require(len(ids) < 100, "truncated-github-inventory")
        if group == "workflows":
            ci = subject["budget"]["workflow_id"]
            require([r for r in rows if r["path"] == WORKFLOW] ==
                    [dict(id=ci, path=WORKFLOW, state="active")], "inactive-public-workflow")
            ids.remove(ci)
        checked = receivers[group]
        require(type(checked) is dict and checked.keys() == {str(i) for i in ids}, "unexamined-recipient")
        if group == "hooks":
            for hook in rows:
                events = set(hook["events"])
                matched = set(public.EVENTS) if "*" in events else events.intersection(public.EVENTS)
                receiver = checked[str(hook["id"])]
                if "mode" not in receiver:
                    require(set(receiver["matched"]) == (matched if hook["active"] else set()),
                            "unexamined-recipient")
        result[group] = {}
        for key, row in checked.items():
            if "mode" in row:
                result[group][key] = limited_write(group, key, row)
            else:
                result[group][key] = disposition(row, through)
                require(row["evidence"] not in seen, "reused-receiver-evidence")
                seen.add(row["evidence"])
    notifications = fields(receivers["platform"], "notifications")["notifications"]
    result["platform"] = dict(notifications=limited_write("platform", "notifications", notifications))
    return dict(inventory, effects=result), sorted(writes)


RACES = ("inflight", "ref_writes", "same_account", "retarget", "automation", "runs")


def controlled_refs(raw, subject, through, at):
    """One enforced scope can cover both exact names. No product, per-ref lease or account list.

    A current rule or a point-in-time count alone cannot cover a pending request or retarget.
    The independent source must see *all* effective channels, including the same identity.
    """
    reason = "unverified-branch-exclusivity"
    record = fields(raw, "repository_id order actor controls")
    controls = fields(record["controls"], "refs since through writer scope enforcement drained_at "
                      "pending exclusions source")
    refs = [subject["branch"], subject["integration"]]
    declared = controls["refs"]
    require(natural(record["actor"]) == subject["github_actor"] == natural(controls["writer"])
            and natural(record["repository_id"]) == subject["repository_id"]
            and record["order"] == digest(subject["order"]) and type(declared) is list and len(declared) == 2
            and controls["scope"] == "all-effective-channels"
            and natural(controls["since"]) <= natural(controls["drained_at"]) <= at
            and through <= natural(controls["through"]) and controls["pending"] == []
            and digest(controls["source"]) != digest(controls["enforcement"]), reason)
    for name, selector, suffix in zip(refs, declared, ("candidate", "integration")):
        require(re.fullmatch(r"ae-rehearsal/[a-z0-9][a-z0-9-]{15,39}/" + suffix, name)
                and selector in ("refs/heads/" + name, "refs/heads/ae-rehearsal/*/" + suffix), reason)
    require(refs[0].rsplit("/", 1)[0] == refs[1].rsplit("/", 1)[0], reason)
    for outcome in fields(controls["exclusions"], " ".join(RACES[1:])).values():
        require(outcome == "excluded", reason)
    return dict(refs=refs, exclusive_actor=record["actor"], through=through,
                competing_writers=[], competing_runs=[], retargeters=[])


def exclusive(raw, subject, through, at):
    """Only managed coverage of these exact two refs. Never query or retain collaborator lists."""
    if "controls" in raw:
        return controlled_refs(raw, subject, through, at)
    fields(raw, "repository_id order actor branches")
    refs = [subject["branch"], subject["integration"]]
    require(natural(raw["repository_id"]) == subject["repository_id"] and raw["order"] == subject["order"]
            and natural(raw["actor"]) == subject["github_actor"] and type(raw["branches"]) is dict
            and raw["branches"].keys() == set(refs), "unverified-branch-exclusivity")
    sources = set()
    for name in refs:
        row = fields(raw["branches"][name], "ref since through reservation checks")
        require(row["ref"] == "refs/heads/" + name and natural(row["since"]) <= at
                and natural(row["through"]) >= through and digest(row["reservation"]) not in sources,
                "unverified-branch-exclusivity")
        sources.add(row["reservation"])
        for kind, result in fields(row["checks"], " ".join(RACES)).items():
            fields(result, "scope source conflicts evidence")
            expected = fingerprint([subject["repository_id"], subject["order"], subject["github_actor"],
                                    row["ref"], row["since"], row["through"], row["reservation"], kind])
            require(result["source"] == ("pending-at-reservation" if kind == "inflight" else "managed-ref-lease")
                    and result["scope"] == expected and type(result["conflicts"]) is int
                    and result["conflicts"] == 0 and digest(result["evidence"]) not in sources,
                    "unverified-branch-exclusivity")
            sources.add(result["evidence"])
    return dict(refs=refs, exclusive_actor=subject["github_actor"], through=through,
                competing_writers=[], competing_runs=[], retargeters=[])


def cost(raw, subject, through):
    fields(raw, "owner_id repository_id visibility runner units")
    require(natural(raw["owner_id"]) == subject["owner_id"] and natural(raw["repository_id"]) == public.REPOSITORY_ID
            and raw["visibility"] == "public" and raw["runner"] == RUNNER, "wrong-billing-subject")
    units = fields(raw["units"], " ".join(COSTS))
    sources = set()
    for row in units.values():
        fields(row, "basis additional_microusd through evidence")
        require(row["basis"] in ("included", "free", "not-used")
                and type(row["additional_microusd"]) is int and row["additional_microusd"] == 0
                and natural(row["through"]) >= through and digest(row["evidence"]) not in sources,
                "unknown-or-paid-usage")
        sources.add(row["evidence"])
    require(units["actions"]["basis"] == "free" and all(
            units[key]["basis"] != "not-used" for key in ("models", "network", "registry")),
            "unknown-or-paid-usage")
    return dict(repository_id=public.REPOSITORY_ID, visibility="public", runner=RUNNER,
                storage_microusd=0, compute_microusd=0, other_microusd=0)


def reconstruct(permit, order, inspector, report):
    """Pure reconstruction, shared by the independent policy and the receiving custodian."""
    return project(permit, scope(order), inspector, report)


def project(permit, subject, inspector, report):
    fields(report, "scope inspector checked_at through records")
    checked, through = natural(report["checked_at"]), natural(report["through"])
    require(report["scope"] == fingerprint(subject) and report["inspector"] == inspector
            and permit["issued_at"] <= checked <= int(time.time()) < through
            <= min(permit["through"], checked + 86400), "wrong-inspection-window")
    index = dict(subject, version=2, inspector=inspector, checked_at=checked, expires_at=through, originals={})
    files, records, refs, captures = {}, {}, set(), set()
    raw = fields(report["records"], " ".join(private_order.INVESTIGATIONS))
    for kind, row in raw.items():
        fields(row, "reference at facts capture")
        require(through - 86400 <= natural(row["at"]) <= checked
                and digest(row["capture"]) not in captures and row["reference"] not in refs
                and re.fullmatch("[a-zA-Z0-9_-]{8,128}", row["reference"]), "stale-or-reused-inspection")
        refs.add(row["reference"])
        captures.add(row["capture"])
        common = dict(scope=report["scope"], inspector=inspector, kind=kind, reference=row["reference"], at=row["at"])
        facts = row["facts"]
        if kind == "applications":
            inventory, writes = effects(facts, subject, through, inspector=inspector, at=row["at"], files=files)
            external = files["isolation-external-apps.evidence"] = wire(inventory)
            data = dict(workflows=fingerprint(inventory["workflows"]), hooks=fingerprint(inventory["hooks"]),
                        external_apps=sha256(external), reviewed_events=public.EVENTS,
                        shared_writes=writes, paid_reviews=False)
        else:
            data = exclusive(facts, subject, through, row["at"]) if kind == "idle" else cost(facts, subject, through)
        name = "isolation-" + kind
        captured = files[name + ".evidence"] = wire(dict(common, facts=data))
        record = dict(common, version=2, source="github.com", original=sha256(captured), data=data)
        private_order.verify_investigation(record, kind, index)
        records[kind] = record
        files[name + ".json"] = wire(record)
        index["originals"][kind] = sha256(files[name + ".json"])

    def read(name, anchor):
        require(sha256(files[name]) == anchor, "unanchored-original")
        return files[name]

    public.verify_sources(records, index, read)
    files["isolation.json"] = wire(index)
    return files, records, index
