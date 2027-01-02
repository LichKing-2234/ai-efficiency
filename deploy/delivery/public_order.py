"""One explicitly authorized public rehearsal. Only already public code may leave the host."""
import os
import re
import stat
import subprocess

from . import public_workflows
from .assurance import assurance_files, git
from .billing import RUNNER, WORKFLOW, workflow_limits
from .common import ROOT, Blocked, canonical, commit, decode, digest, fields, fingerprint, require, sha256, tool_version
from .flow import raw_file
from .public_workflows import RED, RED_TREE, REPOSITORY, REPOSITORY_ID
from .workflow import revision

LANE = "public-rehearsal"
TITLE = "Rehearse the reviewed change"
BASE_MESSAGE = "chore(deploy): pin reviewed rehearsal controls"
CHANGE_MESSAGE = "fix(rehearsal): apply the reviewed change"
IDENTITY = "AE Rehearsal <ae-rehearsal@example.org>"
# The only overlays on the red tree are the approved CI, command, modules
# and their actual offline tests. Never overlay the approved tool's whole tree.
CONTROLS = (WORKFLOW, "deploy/ae-delivery", "deploy/delivery", "deploy/isolated")
EVENTS = ["create", "push", "pull_request", "pull_request_target", "workflow_run",
          "workflow_job", "check_suite", "check_run", "status"]
PUBLIC_PR_EVENTS = ["pull_request.opened", "pull_request.closed-merged"]
# A green job alone does not prove that the actual checks ran. Post-action
# cache housekeeping, on the other hand, may be absent in the public lane.
CHECKS = {
    "backend": ("Test backend", "Race test Relay Planning delivery safety"),
    "ae-cli": ("Test ae-cli", "E2E ae-cli discover"),
    "frontend": ("Install frontend dependencies", "Test frontend", "Build frontend"),
    "deploy-static": ("Validate documentation path policy", "Validate release workflow contracts",
                      "Test AE delivery gates and complete local flow offline",
                      "Verify frozen AE delivery controls and targeted mutations offline",
                      "Validate PowerShell installer", "Validate deploy shell script", "Validate compose configs",
                      "Test docker bootstrap script", "Test Dockerfile multi-arch build contract"),
}


def verify_checks(job):
    for name in CHECKS[job["name"]]:
        steps = [step for step in job["steps"] if step["name"] == name]
        require(len(steps) == 1 and steps[0]["status"] == "completed" and steps[0]["conclusion"] == "success",
                "missing-ci-step")


def public(ctx):
    return ctx.order.get("lane") == LANE


def validate_paths(paths):
    require(type(paths) is list and paths and all(type(p) is str for p in paths)
            and len(set(paths)) == len(paths), "invalid-path-allowlist")
    for path in paths:
        require(re.fullmatch(r"(?:frontend/src/(?:[\w@-]+/)*[\w.-]+\.(?:ts|vue)"
                             r"|backend/internal/(?:[\w-]+/)*[\w.-]+\.go)", path, re.ASCII)
                and not path.endswith(".d.ts") and not path.split("/")[-1].startswith("."),
                "unapproved-public-path")


def validate_target(control, scm):
    require(scm == REPOSITORY and control["repository_id"] == REPOSITORY_ID
            and control["default"]["ref"] == "main" and control["version"] == 2
            and control["protection"] in ("public-exclusive", "server")
            and re.fullmatch(r"ae-rehearsal/[a-z0-9][a-z0-9-]{15,39}/candidate", control["branch"]),
            "wrong-public-target")
    validate_paths(control["paths"])
    budget = fields(control["budget"], "workflow workflow_id runner additional_microusd")
    require(digest(budget["workflow"]) and type(budget["workflow_id"]) is int and budget["workflow_id"] > 0
            and budget["runner"] == RUNNER and type(budget["additional_microusd"]) is int
            and budget["additional_microusd"] == 0, "unapproved-public-cost")


def verify_signature(ctx):
    """The trusted public signer file comes from the caller, never from order data."""
    path = ctx.signers
    require(path.is_absolute() and path.resolve(strict=True) == path and
            not any(path.is_relative_to(root) for root in (ctx.root, ctx.repo, ROOT.parent.parent)),
            "unsafe-public-signer")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022 and info.st_size <= 512,
            "unsafe-public-signer")
    key = path.read_bytes()
    require(sha256(key) == ctx.order["authority"] == ctx.policy["issuer"]
            and re.fullmatch(rb"ae-rehearsal ssh-ed25519 [a-zA-Z0-9+/]{68}\n", key), "wrong-public-signer")
    body = raw_file(ctx.root / "grant.json")
    signature = ctx.root / "grant.sig"
    require(sha256(body) == ctx.grant and sha256(raw_file(signature)) == ctx.inputs["grant.sig"],
            "unanchored-original")
    # Fixed binary and namespace. No private key, SSH agent, network or signing operation.
    result = subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", path, "-I", "ae-rehearsal",
                             "-n", "ae-public-rehearsal-v1", "-s", signature],
                            cwd=ctx.root, input=body, env={"LC_ALL": "C", "HOME": os.devnull},
                            capture_output=True, timeout=10)
    require(result.returncode == 0 and path.read_bytes() == key
            and sha256(raw_file(signature)) == ctx.inputs["grant.sig"], "unverified-public-grant")


def verify_investigation(kind, data, index):
    if kind == "idle":
        fields(data, "refs exclusive_actor through competing_writers competing_runs retargeters")
        require(data["refs"] == [index["branch"], index["integration"]]
                and data["exclusive_actor"] == index["github_actor"]
                and type(data["through"]) is int and data["through"] >= index["expires_at"]
                and data["competing_writers"] == data["competing_runs"] == data["retargeters"] == [],
                "unverified-branch-exclusivity")
    elif kind == "applications":
        fields(data, "workflows hooks external_apps reviewed_events shared_writes paid_reviews")
        writes = data["shared_writes"]
        require(digest(data["workflows"]) and digest(data["hooks"]) and digest(data["external_apps"])
                and data["reviewed_events"] == EVENTS and data["paid_reviews"] is False
                and type(writes) is list and "platform/notifications" in writes
                and all(type(key) is str for key in writes) and writes == sorted(set(writes)),
                "unverified-external-effects")
    else:
        fields(data, "repository_id visibility runner storage_microusd compute_microusd other_microusd")
        require(kind == "billing" and data["visibility"] == "public" and data["runner"] == RUNNER
                and data["repository_id"] == index["repository_id"] == REPOSITORY_ID
                and all(type(data[k]) is int and data[k] == 0 for k in
                        ("storage_microusd", "compute_microusd", "other_microusd")), "unapproved-public-cost")


def receiver_effect(inventory, group, ref, effect, read, references):
    """A notification or an existing passive record is a write, with an independent cost source."""
    fields(effect, "mode receiver purpose events behavior cost")
    platform = group == "platform"
    if platform:
        require(ref == "notifications" and effect["mode"] == "platform-notification"
                and effect["receiver"] == "github.com" and effect["purpose"] == "notify-subscribers",
                "unverified-external-effects")
    else:
        require(group in ("hooks", "applications", "organization_hooks") and digest(effect["receiver"])
                and effect["mode"] == "passive-retention" and effect["purpose"] == "public-pr-statistics",
                "unverified-external-effects")
        if group == "hooks":
            matched = [row for row in inventory[group] if str(row["id"]) == ref]
            require(len(matched) == 1 and matched[0]["active"] is True
                    and set(matched[0]["events"]).intersection(("pull_request", "*")),
                    "unverified-external-effects")
    events = effect["events"]
    require(type(events) is list and events and events == [e for e in PUBLIC_PR_EVENTS if e in events],
            "unverified-external-effects")
    subject = {k: inventory[k] for k in ("scope", "inspector", "at", "through")}
    subject.update(group=group, id=ref, **{k: effect[k] for k in ("mode", "receiver", "purpose", "events")})
    for kind in ("behavior", "cost"):
        # group and ID are closed domains. No caller-supplied path or URL is opened.
        raw = read(f"isolation-{group}-{ref}-{kind}.evidence", digest(effect[kind]))
        record = fields(decode(raw), "scope inspector at through group id mode receiver purpose events "
                        "source reference facts")
        reference = record["reference"]
        require(canonical({k: record[k] for k in subject}) == canonical(subject)
                and type(reference) is str and re.fullmatch("[a-zA-Z0-9_-]{8,128}", reference)
                and reference not in references, "wrong-isolation-source")
        references.add(reference)
        facts = record["facts"]
        if kind == "behavior":
            fields(facts, "effective_since configuration payload writes business_writes follow_ups other_events")
            require(record["source"] == ("github.com" if platform else "receiver-policy")
                    and type(facts["effective_since"]) is int and 0 < facts["effective_since"] < record["at"]
                    and digest(facts["configuration"]) and facts["payload"] == "public-pr-metadata"
                    and facts["writes"] == ["notification" if platform else "public-event-record"]
                    and facts["business_writes"] == facts["follow_ups"] == facts["other_events"] == [],
                    "unverified-external-effects")
        else:
            fields(facts, "account tariff additional_microusd paid_actions")
            require(record["source"] == "billing" and digest(facts["account"]) and digest(facts["tariff"])
                    and type(facts["additional_microusd"]) is int and facts["additional_microusd"] == 0
                    and facts["paid_actions"] == [], "unapproved-public-cost")


def verify_sources(investigations, index, read):
    """Match every projection to its scoped source, including non-CI effects.

    GitHub exposes repository metadata, not what a receiver does with an
    event. The independent inspector must inspect those sources separately.
    """
    for kind, record in investigations.items():
        capture = decode(read("isolation-" + kind + ".evidence", record["original"]))
        expected = {k: record[k] for k in ("scope", "inspector", "kind", "reference", "at")}
        require(canonical(capture) == canonical(dict(expected, facts=record["data"])),
                "wrong-isolation-source")
    record = investigations["applications"]
    data = record["data"]
    inventory = decode(read("isolation-external-apps.evidence", data["external_apps"]))
    fields(inventory, "scope inspector at through workflows hooks effects")
    require(all(inventory[k] == record[k] for k in ("scope", "inspector", "at"))
            and type(inventory["through"]) is int and inventory["through"] >= index["expires_at"]
            and all(type(inventory[k]) is list and fingerprint(inventory[k]) == data[k]
                    for k in ("workflows", "hooks")), "unverified-external-effects")
    # Every known workflow other than the approved CI, every repository
    # hook, and all additional effective integrations need a disposition.
    effects = fields(inventory["effects"], "workflows hooks applications organization_hooks platform")
    fields(effects["platform"], "notifications")
    references = {r["reference"] for r in investigations.values()}
    writes = []
    for key, entries in effects.items():
        require(type(entries) is dict, "unverified-external-effects")
        if key in ("workflows", "hooks"):
            require(set(entries) == {str(item["id"]) for item in inventory[key]
                    if key == "hooks" or item["id"] != index["budget"]["workflow_id"]},
                    "unverified-external-effects")
        for ref, result in entries.items():
            if key != "platform":
                require(re.fullmatch(r"[1-9][0-9]{0,19}", ref), "unverified-external-effects")
                if result in ("not-applicable", "read-only"):
                    continue
            receiver_effect(inventory, key, ref, result, read, references)
            writes.append(key + "/" + ref)
    require(sorted(writes) == data["shared_writes"], "unverified-external-effects")


def check_commit(repo, oid, parent, message):
    """Reject hidden parents, prior failed commits, custom headers, identities and private messages."""
    tree, parents = revision(repo, oid)
    require(parents == [parent], "wrong-public-parent")
    raw = git(repo, "cat-file", "commit", oid)
    pattern = (rb"tree " + tree.encode() + rb"\nparent " + parent.encode()
               + rb"\nauthor " + re.escape(IDENTITY.encode()) + rb" ([1-9][0-9]{9}) \+0000"
               + rb"\ncommitter " + re.escape(IDENTITY.encode()) + rb" \1 \+0000\n\n"
               + re.escape(message.encode()) + rb"\n")
    require(re.fullmatch(pattern, raw), "private-commit-metadata")
    return tree


def changed(repo, base, head):
    raw = git(repo, "diff-tree", "--no-commit-id", "--no-renames", "-r", "--name-only", "-z", base, head, "--")
    return sorted(p.decode() for p in raw.split(b"\0") if p)


def check_disclosure(ctx, content):
    c, order = ctx.config, ctx.order
    identifiers = [ctx.root, ctx.repo, order["id"], order["node"], order["release"], c["run"], c["coordinator"],
                   *[c["local"][k] for k in ("name", "volume", "network")],
                   *[s["instance"] for s in c["workers"].values()]]
    private = rb"(?i)(?:/Users/|/private/|/home/|orca_session_id|task_[0-9a-f]{8}|ctx_[0-9a-f]{8}|" \
              rb"sha256:|ghcr\.io|-----BEGIN |(?:github_pat_|gh[pousr]_)[a-z0-9_]{12}|" \
              rb"[a-z0-9_.+-]+@[a-z0-9.-]+\.[a-z]+|[a-f0-9]{40,}|https?://|process\.env|os\.Getenv|" \
              rb"(?:fix(?:es|ed)?|resolv(?:es|ed)|clos(?:es|ed))\s+#\d+)"
    require(b"\0" not in content and not re.search(private, content)
            and all(os.fsencode(p) not in content for p in identifiers), "private-publication-content")


def _scope_files(repo, oid):
    raw = git(repo, "ls-tree", "-rz", commit(oid), "--", *public_workflows.SCOPES, *public_workflows.INPUTS)
    try:
        return public_workflows.listing(raw)
    except ValueError:
        raise Blocked("unexpected-public-control") from None


def _controls(rows):
    # The full snapshot is also needed for all of deploy/test, including non-overlay files.
    return {name: entry for name, entry in rows.items()
            if name in CONTROLS or name.startswith(("deploy/delivery/", "deploy/isolated/"))
            or re.fullmatch(r"deploy/test/(?:delivery_support|test_delivery[a-z0-9_]*)\.py", name)}


def validate_baseline(ctx):
    order, repo = ctx.order, ctx.repo
    intent, seed = order["intent"], commit(order["main"])
    source = order["source"]
    previous = intent["previous_release"]["commit"]
    require(public(ctx) and ctx.config["default"]["ref"] == "main", "wrong-public-target")
    require(previous == RED and intent["base"] == seed
            and source["commit"] == ctx.config["default"]["commit"] and seed != source["commit"]
            and revision(ROOT.parent.parent, source["commit"])[0] == source["tree"], "wrong-public-start")
    previous_tree = revision(repo, previous)[0]
    require(previous_tree == RED_TREE, "wrong-public-start")
    disclosed = "\n".join([ctx.config["branch"], ctx.config["integration"], *ctx.config["paths"]])
    check_disclosure(ctx, disclosed.encode())
    check_commit(repo, seed, RED, BASE_MESSAGE)
    approved = _scope_files(ROOT.parent.parent, source["commit"])
    target = _scope_files(repo, seed)
    overlay = _controls(approved)
    listed = {str(path.relative_to(ROOT.parent.parent)) for path in assurance_files(ROOT)}
    require(set(overlay) == listed | {WORKFLOW} and tool_version(ROOT) == source["tool"]
            and overlay == _controls(target) and changed(repo, RED, seed) == sorted(overlay),
            "unapproved-public-overlay")
    raw = git(repo, "show", seed + ":" + WORKFLOW)
    verify_workflow(raw, source, ctx.config["budget"]["workflow"])
    require(public_workflows.matches(approved, _scope_files(repo, previous), target,
                                     repository=order["scm"], repository_id=ctx.config["repository_id"],
                                     red_commit=previous, red_tree=previous_tree) is True, "wrong-ci-workflow")


def verify_workflow(raw, source, expected):
    """Bind the reviewed workflow, including cache controls, checkout, runners and triggers."""
    require(sha256(raw) == expected and workflow_limits(raw), "wrong-ci-workflow")
    for name, field in (("AE_TOOL", "tool"), ("AE_CRITERIA", "criteria")):
        literal = (name + ": '" + digest(source[field]) + "'").encode()
        require(raw.count(literal) == 1, "wrong-ci-workflow")
        raw = raw.replace(literal, name.encode())
    # Exclude only the two checked pins above to avoid a self-referential tool hash.
    require(sha256(raw) == "sha256:43fdad3d253b512d8a792a9ebf8f271b33e75201a6319b34cf68bca23ed8a3c7", "wrong-ci-workflow")


def publication(ctx, head, tree):
    """Only the final independently reviewed single-parent diff may be published."""
    repo, seed = ctx.repo, ctx.order["main"]
    require(check_commit(repo, head, seed, CHANGE_MESSAGE) == tree, "wrong-public-tree")
    paths = changed(repo, seed, head)
    require(paths and set(paths) <= set(ctx.config["paths"]), "unapproved-public-path")
    for name in paths:
        entry = git(repo, "ls-tree", "-z", head, "--", name)
        require(entry.startswith(b"100644 blob ") and entry.endswith(b"\t" + name.encode() + b"\0"),
                "invalid-source-mode")
    # Defense in depth. An independent publication review is still mandatory.
    delta = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color",
                "--unified=0", seed, head, "--")
    added = b"\n".join(line[1:] for line in delta.splitlines() if line.startswith(b"+"))
    require(added and b"Binary files" not in delta, "private-publication-content")
    check_disclosure(ctx, added)
    return dict(commit=head, tree=tree, base=seed, paths=paths, diff=sha256(delta))


def verify_publication(op):
    """Reopen the signed policy, approved overlay and independently admitted publication review."""
    ctx, scope = op.ctx, op.scope
    verify_signature(ctx)
    validate_baseline(ctx)
    judge = op.previous("adjudicate")
    report = decode(judge.read("judge.report.json"))
    require(all(judge.scope[k] == scope[k] for k in ("candidate", "tree", "round", "attempt", "suite", "order"))
            and report["request"] == judge.key and report["decision"]["verdict"] == "accept"
            and report["publication"] == publication(ctx, scope["candidate"], scope["tree"])
            and digest(scope["application"]), "unapproved-publication")
