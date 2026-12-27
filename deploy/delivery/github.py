"""Scoped GitHub effects and independent readback of naturally triggered CI."""
import os
import re
import shlex
import subprocess
import tempfile
import time
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import quote, urlencode

from .assurance import git
from .billing import RUNNER
from .common import ROOT, Blocked, canonical, commit, decode, fingerprint, require, sha256
from .flow import wire
from .native_process import github_status, invoke, program, temporary_github_read, watch_id
from .operations import original_deadline, pending_original, validate_permit
from .private_order import JOBS, WORKFLOW, natural, prefix_of
from .public_order import RED, RED_TREE, REPOSITORY, REPOSITORY_ID, TITLE, public, validate_baseline, verify_checks
from .workflow import revision
from . import public_baseline


def timestamp(value):
    require(type(value) is str and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value),
            "wrong-github-clock")
    return int(datetime.fromisoformat(value[:-1] + "+00:00").timestamp())


def activity_record(row):
    return dict(id=natural(row["id"]), ref=row["ref"], before=row["before"], after=row["after"],
                type=row["activity_type"], actor=natural(row["actor"]["id"]), at=row["timestamp"])


def github_command(ctx, name, args, *, issue=None, **options):
    """Enforce access stops before any endpoint-specific fallback or retry."""
    if issue is not None:
        options["issue"] = issue
    result = invoke(ctx, name, args, **options)
    watch = watch_id(name, args)
    return result, github_status(name, result, watch=watch) if result.returncode or name == "gh" else set()


def check_read(result, codes, *, watch=None):
    if result.returncode:
        require(temporary_github_read(result, codes, watch=watch), "github-read-failed")
        raise Blocked("native-read-unavailable")


def api(ctx, endpoint, *, method="GET", data=None, issue=None):
    args = ["api", "--hostname", "github.com", "--method", method, endpoint]
    if endpoint == "repos/" + REPOSITORY + "/hooks?per_page=100":
        # Never bring hook URLs or configuration into the controller.
        args += ["--jq", "[.[]|{id,updated_at,active,events:(.events|sort)}]|sort_by(.id)"]
    if data is not None:
        args += ["--input", "-"]
    result, codes = github_command(ctx, "gh", args, data=wire(data) if data is not None else None, issue=issue)
    if method == "GET" or endpoint == "graphql":  # fixed branch protection query
        check_read(result, codes)
    elif result.returncode:
        if any(code.startswith(b"4") for code in codes):
            raise Blocked("github-write-denied")
        raise Blocked("native-read-unavailable")
    return decode(result.stdout)


def repo_api(ctx, path="", **kw):
    return api(ctx, "repos/" + ctx.order["scm"] + path, **kw)


def verify_red_build(ctx):
    """Read the original public build. A mutable version label is never an image identity."""
    run = repo_api(ctx, "/actions/runs/" + str(public_baseline.RUN))
    path = "/actions/jobs/" + str(public_baseline.JOB)
    job = repo_api(ctx, path)
    require(run["repository"]["id"] == run["head_repository"]["id"] == REPOSITORY_ID
            and run["event"] == "push" and run["path"] == ".github/workflows/release.yml"
            and run["id"] == job["run_id"] == public_baseline.RUN and job["id"] == public_baseline.JOB
            and run["head_branch"] == job["head_branch"] == public_baseline.TAG
            and run["head_sha"] == job["head_sha"] == RED
            and natural(run["run_attempt"]) == natural(job["run_attempt"]) == 1
            and run["status"] == job["status"] == "completed" and run["conclusion"] == job["conclusion"] == "success"
            and job["name"] == "release / GHCR image"
            and [(s["status"], s["conclusion"]) for s in job["steps"] if s["name"] == "Build and push GHCR image"]
            == [("completed", "success")], "missing-red-build")
    # The job log contains terminal escapes. Capture in a private pipe only
    # and extract a single digest group. No log streaming, echo or storage.
    record, codes = github_command(ctx, "gh", ["api", "--hostname", "github.com", "--allow-escape-sequences",
                                               "repos/" + REPOSITORY + path + "/logs"])
    check_read(record, codes)
    require(public_baseline.build_index(record.stdout) == ctx.baseline["index"], "wrong-red-digest")


def protection(ctx, expected):
    name = ctx.config["integration"]
    path = "/branches/" + quote(name, safe="")
    branch = repo_api(ctx, path)
    require(branch["name"] == name and branch["commit"]["sha"] == expected, "github-base-drift")
    # Never bypass or change a server rule. The two policy-only modes are
    # distinct and require an independently attested single writer.
    if ctx.config["protection"] == ("public-exclusive" if public(ctx) else "private-policy"):
        require(branch["protected"] is False, "github-protection-drift")
        return
    require(branch["protected"] is True and ctx.config["protection"] == "server", "unprotected-integration")
    rules = repo_api(ctx, path + "/protection")
    checks = rules["required_status_checks"]
    pinned = {job["context"] for job in checks["checks"] if job.get("app_id") == 15368}
    require(rules["enforce_admins"]["enabled"] is True and checks["strict"] is True
            and JOBS <= pinned and not rules.get("allow_force_pushes", {}).get("enabled")
            and not rules.get("allow_deletions", {}).get("enabled"), "unprotected-integration")


def public_inventory(ctx):
    """Compare current GitHub metadata with the independently inspected surface.

    Metadata can detect later changes. It cannot attest to a webhook receiver's
    behavior or grant exclusive use of a ref. Those need separate originals.
    """
    c = ctx.config
    approved = ctx.investigations["applications"]["data"]
    page = repo_api(ctx, "/actions/workflows?per_page=100")
    rows = sorted(({k: row[k] for k in ("id", "path", "state")} for row in page["workflows"]),
                  key=lambda row: row["id"])
    hooks = repo_api(ctx, "/hooks?per_page=100")
    require(len(rows) == page["total_count"] < 100 and type(hooks) is list and len(hooks) < 100
            and fingerprint(rows) == approved["workflows"] and fingerprint(hooks) == approved["hooks"]
            and [row for row in rows if row["path"] == WORKFLOW] ==
            [dict(id=c["budget"]["workflow_id"], path=WORKFLOW, state="active")],
            "unverified-external-effects")
    # Rulesets apply even before the branch exists. Classic rules are listed
    # separately. Do not assume a protected default also protects a new ref.
    query = ('query { repository(owner:"LichKing-2234",name:"ai-efficiency") { databaseId '
             'branchProtectionRules(first:100) { totalCount nodes { pattern isAdminEnforced '
             'allowsForcePushes allowsDeletions requiresStatusChecks requiresStrictStatusChecks '
             'requiredStatusChecks { context app { databaseId } } } } } }')
    response = api(ctx, "graphql", method="POST", data=dict(query=query))
    require(not response.get("errors"), "github-protection-drift")
    repo = response["data"]["repository"]
    rules = repo["branchProtectionRules"]
    patterns = [row["pattern"] for row in rules["nodes"]]
    require(repo["databaseId"] == REPOSITORY_ID and len(patterns) == rules["totalCount"]
            and "main" in patterns, "github-protection-drift")
    for name in (c["branch"], c["integration"]):
        # fnmatchcase deliberately overmatches '*' across slashes. Do not
        # guess the precedence of overlapping patterns or unknown rulesets.
        require(not any("[" in p or "\\" in p for p in patterns)
                and repo_api(ctx, "/rules/branches/" + quote(name, safe="")) == [], "github-protection-drift")
        matching = [row for row in rules["nodes"] if fnmatchcase(name, row["pattern"])]
        if name == c["integration"] and c["protection"] == "server":
            require(len(matching) == 1 and matching[0]["pattern"] == name, "unprotected-integration")
            rule = matching[0]
            require(rule["isAdminEnforced"] is rule["requiresStatusChecks"] is rule["requiresStrictStatusChecks"] is True
                    and rule["allowsForcePushes"] is rule["allowsDeletions"] is False
                    and JOBS <= {r["context"] for r in rule["requiredStatusChecks"]
                                 if (r["app"] or {}).get("databaseId") == 15368}, "unprotected-integration")
        else:
            require(not matching, "github-protection-drift")


def identity(ctx):
    repo = repo_api(ctx)
    default = ctx.config["default"]
    exposed = public(ctx)
    if exposed:
        require(ctx.order["scm"] == REPOSITORY and ctx.config["repository_id"] == REPOSITORY_ID
                and default["ref"] == "main" and repo["allow_auto_merge"] is False, "wrong-public-target")
    require(repo["full_name"] == ctx.order["scm"] and natural(repo["id"]) == ctx.config["repository_id"]
            and repo["private"] is (not exposed) and natural(repo["owner"]["id"]) == ctx.config["owner_id"]
            and repo["visibility"] == ("public" if exposed else "private")
            and repo["archived"] is False and repo["disabled"] is False and repo["delete_branch_on_merge"] is False
            and repo["default_branch"] == default["ref"] and repo["allow_squash_merge"] is True,
            "wrong-private-repository")
    branch = repo_api(ctx, "/branches/" + quote(default["ref"], safe=""))
    require(branch["name"] == default["ref"] and branch["commit"]["sha"] == default["commit"],
            "github-default-drift")
    require(natural(api(ctx, "user")["id"]) == ctx.config["github_actor"], "wrong-github-principal")
    if exposed:
        rules = repo_api(ctx, "/branches/main/protection")
        checks = rules["required_status_checks"]["checks"]
        require(branch["protected"] is True and rules["enforce_admins"]["enabled"] is True
                and not rules["allow_force_pushes"]["enabled"] and not rules["allow_deletions"]["enabled"]
                and JOBS <= {r["context"] for r in checks if r["app_id"] == 15368}, "github-protection-drift")


def vacant(ctx):
    base = prefix_of(ctx.config["branch"])
    require(repo_api(ctx, "/git/matching-refs/heads/" + base) == [], "existing-github-branch")
    for name in (ctx.config["branch"], ctx.config["integration"]):
        query = urlencode(dict(ref="refs/heads/" + name, per_page=1))
        require(repo_api(ctx, "/activity?" + query) == [], "previous-branch-activity")
        if public(ctx):
            require(empty_runs(ctx, name), "previous-branch-activity")
    related_pulls(lambda path: repo_api(ctx, path), ctx)


def empty_runs(ctx, ref):
    page = repo_api(ctx, "/actions/runs?" + urlencode(dict(branch=ref, per_page=1)))
    return page["total_count"] == 0 and page["workflow_runs"] == []


def related_pulls(get, ctx, number=None, *, created=None):
    """Check both roles of both refs, including closed PRs and older heads."""
    owner = ctx.order["scm"].split("/")[0]
    missing = False
    for ref in (ctx.config["branch"], ctx.config["integration"]):
        for key, value in (("head", owner + ":" + ref), ("base", ref)):
            query = urlencode(dict(state="all", per_page=2, **{key: value}))
            rows = get("/pulls?" + query)
            ours = number and (key == "head") == (ref == ctx.config["branch"])
            expected = [number] if ours else []
            if ours and created is not None and rows == []:
                missing = True
                continue
            require(type(rows) is list and [row["number"] for row in rows] == expected, "existing-github-pr")
    if missing:
        pending_original(created)


def creation_guard(hooks, head, branch):
    """Check the actual receive-pack advertisement inside the non-forced push."""
    commit(head)
    prefix_of(branch)
    path = hooks / "pre-push"
    # Both substitutions have already been restricted to literal Git identifiers.
    path.write_text(f"""#!/bin/sh
deny() {{ echo ae-private-push-conflict >&2; exit 1; }}
read -r local_ref local_id remote_ref remote_id || deny
test "$local_id" = '{head}' || deny
test "$remote_ref" = 'refs/heads/{branch}' || deny
test "$remote_id" = '{"0" * 40}' || deny
if read -r more; then deny; fi
exit 0
""")
    path.chmod(0o700)


def transfer(ctx, oid, *, branch=None, inspect=False, issue=None):
    """Ignore repository-local transports, helpers, push defaults and refspecs."""
    commit(oid)
    url = "https://github.com/" + ctx.order["scm"] + ".git"
    objects = Path(os.fsdecode(git(ctx.repo, "rev-parse", "--path-format=absolute",
                                   "--git-path", "objects").rstrip(b"\n"))).resolve(strict=True)
    helper = shlex.quote(program(ctx, "gh"))
    with tempfile.TemporaryDirectory(dir=ctx.root if inspect else ctx.home) as temp:
        home = Path(temp)
        hooks = home / "hooks"
        hooks.mkdir()
        fixed = ["--no-lazy-fetch", "--no-replace-objects", "-c", "core.hooksPath=" + str(hooks),
                 "-c", "credential.helper=", "-c", "credential.helper=!" + helper + " auth git-credential",
                 "-c", "http.followRedirects=false", "-c", "core.fsmonitor=false"]
        init, _ = github_command(ctx, "git", [*fixed, "init", "--bare", "--template=", "-q"], cwd=home)
        require(not init.returncode, "native-transport-unavailable")
        if inspect:
            require(branch is None and oid == ctx.config["default"]["commit"], "unapproved-ref")
            default = "refs/heads/" + ctx.config["default"]["ref"]
            names = [default, "refs/heads/" + ctx.config["branch"], "refs/heads/" + ctx.config["integration"]]
            result, _ = github_command(ctx, "git", [*fixed, "ls-remote", "--refs", "--exit-code", url, *names],
                                       cwd=home, transport=objects)
            require(result.returncode == 0 and result.stdout == (oid + "\t" + default + "\n").encode(),
                    "native-transport-unavailable")
            return
        if branch is not None:
            require(branch in (ctx.config["branch"], ctx.config["integration"])
                    and branch != ctx.config["default"]["ref"]
                    and (branch != ctx.config["integration"] or oid == ctx.order["main"]), "unapproved-ref")
            creation_guard(hooks, oid, branch)
            args = ["push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no",
                    url, oid + ":refs/heads/" + branch]
        else:
            args = ["fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance",
                    "--no-recurse-submodules", url, oid]
        r, _ = github_command(ctx, "git", [*fixed, *args], cwd=home, transport=objects, timeout=120, issue=issue)
        require(b"ae-private-push-conflict" not in r.stderr, "existing-github-branch")
        require(r.returncode == 0, "native-read-unavailable")
        if branch is not None:
            require(any(line.startswith(b"*\t") and b"[new branch]" in line
                        for line in r.stdout.splitlines()), "unexpected-github-push")


def check_revision(ctx, oid, tree, parents):
    obj = repo_api(ctx, "/git/commits/" + commit(oid))
    require(obj["sha"] == oid and obj["tree"]["sha"] == tree
            and [p["sha"] for p in obj["parents"]] == parents, "wrong-github-tree")
    try:
        local = revision(ctx.repo, oid)
    except subprocess.CalledProcessError:
        transfer(ctx, oid)
        local = revision(ctx.repo, oid)
    require(local == (tree, parents), "wrong-github-tree")
    return obj


def stamp(job, trigger):
    steps = [s for s in job["steps"] if s["name"].startswith("AE checkout ")]
    require(len(steps) == 1 and steps[0]["conclusion"] == "success"
            and steps[0]["status"] == "completed", "missing-checkout-proof")
    parts = steps[0]["name"].split(" ")
    pr = trigger["event"] == "pull_request"
    require(len(parts) == 7 and parts[3:] == [trigger["event"], str(trigger["number"] if pr else 0),
             trigger["base" if pr else "before"], trigger["head" if pr else "after"]],
            "wrong-ci-trigger")
    return commit(parts[2])


def validate_run(ctx, trigger, run, workflow_id, since):
    pr = trigger["event"] == "pull_request"
    branch = ctx.config["branch"] if pr else ctx.config["integration"]
    oid = trigger["head" if pr else "after"]
    require(type(run) is dict and type(run.get("pull_requests")) is list
            and trigger["repository"] == ctx.order["scm"] and trigger["event"] in ("push", "pull_request")
            and trigger["base" if pr else "before"] == ctx.order["main"]
            and ((pr and trigger["base_ref"] == ctx.config["integration"] and trigger["head_ref"] == branch)
                 or (not pr and trigger["ref"] == "refs/heads/" + branch))
            and run["event"] == trigger["event"] and natural(run["workflow_id"]) == workflow_id
            and run["path"] == WORKFLOW and run["head_branch"] == branch and run["head_sha"] == oid
            and natural(run["repository"]["id"]) == natural(run["head_repository"]["id"]) == ctx.config["repository_id"]
            and natural(run["actor"]["id"]) == natural(run["triggering_actor"]["id"]) == ctx.config["github_actor"]
            and natural(run["run_attempt"]) == 1
            and since <= timestamp(run["created_at"]) <= int(time.time()), "wrong-ci-run")
    if public(ctx):
        require(workflow_id == ctx.config["budget"]["workflow_id"] and oid != ctx.order["main"]
                and (not pr or run["pull_requests"]), "wrong-ci-run")
    if run["pull_requests"]:
        refs = run["pull_requests"]
        require(pr and len(refs) == 1 and refs[0]["number"] == trigger["number"]
                and refs[0]["base"]["ref"] == ctx.config["integration"] and refs[0]["head"]["ref"] == branch
                and refs[0]["base"]["sha"] == trigger["base"] and refs[0]["head"]["sha"] == oid,
                "wrong-ci-trigger")
    return natural(run["id"])


def job_record(job):
    return {k: job.get(k) for k in ("id", "name", "run_id", "run_attempt", "head_sha", "head_branch",
                                    "started_at", "completed_at", "conclusion", "status", "steps",
                                    "labels", "runner_group_name")}


def observed_jobs(op):
    return [decode(op.read("job-" + name + ".json")) for name in JOBS
            if "job-" + name + ".json" in op.items]


def ci_completion(op):
    # A completed run can appear before the job index. All four validated
    # clocks take precedence even after interruption before terminal append.
    if op.terminal:
        return op.terminal["data"]["completed_at"]
    known = observed_jobs(op)
    if len(known) == len(JOBS):
        return max(timestamp(j["completed_at"]) for j in known)
    return timestamp(decode(op.read("completed.json"))["updated_at"])


def pending_ci(op):
    pending_original(ci_completion(op))


def ci_data(op, run, jobs, trigger, *, partial=False, known=()):
    require(run["status"] == "completed" and run["conclusion"] == "success"
            and (partial or len(jobs) == 4) and {item["name"] for item in jobs} <= JOBS
            and len({item["name"] for item in jobs}) == len({natural(item["id"]) for item in jobs}) == len(jobs),
            "ci-not-green")
    start, end = timestamp(run["run_started_at"]), timestamp(run["updated_at"])
    require(timestamp(run["created_at"]) <= start <= end <= int(time.time()), "wrong-github-clock")
    if not jobs:
        pending_ci(op)
    # A partial index may omit every previous row. A job ID cannot change
    # roles across pages and every checkout must name the same revision.
    names = {job["id"]: job["name"] for job in known}
    require(all(names.get(j["id"], j["name"]) == j["name"] for j in jobs), "reused-ci-job")
    tested = {stamp(job, trigger) for job in (*known, *jobs)}
    require(len(tested) == 1, "wrong-ci-revision")
    oid = tested.pop()
    if trigger["event"] == "push":
        require(oid == trigger["after"], "wrong-ci-revision")
        parents = [trigger["before"]]
    else:
        parents = [trigger["base"], trigger["head"]]
    name = str(run["id"])
    result = {}
    for job in jobs:
        if public(op.ctx):
            verify_checks(job)
        require(job["status"] == "completed" and job["conclusion"] == "success"
                and natural(job["run_id"]) == run["id"] and natural(job["run_attempt"]) == 1
                and job["labels"] == [RUNNER] and job["runner_group_name"] == "GitHub Actions"
                and job["head_sha"] == run["head_sha"] and job["head_branch"] == run["head_branch"]
                and start <= timestamp(job["started_at"]) <= timestamp(job["completed_at"]) <= end,
                "ci-not-green")
        proof = op.proof("job-" + job["name"], job_record(job))
        result[job["name"]] = dict(run=name, tested=oid, conclusion="success", evidence=proof)
    # Pin every visible row before the next provider read can be interrupted.
    check_revision(op.ctx, oid, trigger["tree"], parents)
    if len(jobs) < 4:
        pending_ci(op)
    return dict(trigger=trigger, workflow=WORKFLOW, run=name, tested=oid, started_at=start,
                completed_at=max(timestamp(job["completed_at"]) for job in jobs), jobs=result)


def confirm_landing(op):
    """Immediately before promotion, re-read the integrated ref, PR and push jobs."""
    identity(op.ctx)
    if public(op.ctx):
        public_inventory(op.ctx)
    read = op.prior(op.scope["main_receipt"], {"read-main"})
    push = op.prior(op.scope["main_ci"], {"main-ci"})
    require(read.terminal["data"]["commit"] == op.scope["integrated"]
            and push.args["main"] == op.scope["main_receipt"]
            and push.terminal["data"]["tested"] == op.scope["integrated"], "wrong-integration")
    for original in (read, push):
        actual = Github(original).observe(verify=True)
        require(canonical(actual) == canonical({key: value for key, value in original.terminal.items()
                                                if key not in ("request", "actor", "approval")}), "ci-drift")


class Github:
    def __init__(self, job):
        self.op, self.ctx = job, job.ctx
        self.scm, self.main = job.scope["scm"], job.scope["main"]
        self.branch, self.config = job.ctx.config["branch"], job.ctx.config
        self.integration = self.config["integration"]
        self.head, self.tree = job.scope["candidate"], job.scope["tree"]
        self.change = dict(repository=self.scm, head=self.head, base=self.main, tree=self.tree,
                           base_ref=self.integration, head_ref=self.branch)

    @staticmethod
    def preflight(ctx):
        identity(ctx)
        exposed = public(ctx)
        if exposed:
            public_inventory(ctx)
            validate_baseline(ctx)
            verify_red_build(ctx)
            red = repo_api(ctx, "/git/commits/" + RED)
            require(red["sha"] == RED and red["tree"]["sha"] == RED_TREE, "wrong-public-start")
            source = ctx.order["source"]
            approved = repo_api(ctx, "/git/commits/" + source["commit"])
            require(approved["sha"] == source["commit"] and approved["tree"]["sha"] == source["tree"],
                    "wrong-ci-workflow")
        vacant(ctx)
        transfer(ctx, ctx.config["default"]["commit"], inspect=True)
        require(sha256(git(ctx.repo, "show", ctx.order["main"] + ":" + WORKFLOW))
                == ctx.config["budget"]["workflow"], "wrong-ci-workflow")
        if exposed:
            # validate_baseline already compared all five public scopes, including release inputs.
            return
        # The private lane still requires byte-for-byte equality of every listing.
        for path in (".github/workflows", "deploy/ae-delivery", "deploy/delivery", "deploy/isolated", "deploy/test"):
            pinned = git(ROOT.parent.parent, "ls-tree", "-rz", ctx.order["source"]["commit"], "--", path)
            require((pinned or path == "deploy/isolated")
                    and git(ctx.repo, "ls-tree", "-rz", ctx.order["main"], "--", path) == pinned,
                    "wrong-ci-workflow")

    def get(self, path):
        return repo_api(self.ctx, path)

    def refs(self, *, seed=False):
        branch, head = (self.integration, self.main) if seed else (self.branch, self.head)
        rows = self.get("/git/matching-refs/heads/" + branch)
        if not rows:
            return False
        require(len(rows) == 1 and rows[0]["ref"] == "refs/heads/" + branch
                and rows[0]["object"] == dict(type="commit", sha=head,
                                              url="https://api.github.com/repos/" + self.scm
                                                  + "/git/commits/" + head), "github-head-drift")
        return True

    def pulls(self):
        query = urlencode(dict(state="all", head=self.scm.split("/")[0] + ":" + self.branch, per_page=100))
        return self.get("/pulls?" + query)

    def activity(self, kind, ref, before, after, since):
        # Check the complete new ref history. A later return to the same
        # object must not mask an external push, deletion or recreation.
        query = urlencode(dict(ref=ref, per_page=100))
        rows = self.get("/activity?" + query)
        require(type(rows) is list and len(rows) <= 2, "wrong-github-activity")
        rows = [activity_record(r) for r in rows]
        if kind == "pr_merge":
            require(self.op.action in ("integrate", "read-main"), "wrong-github-activity")
            initial = decode(self.op.previous("seed-integration").read("seed.json"))
            if rows:
                require(initial == dict(id=initial["id"], ref=ref, type="branch_creation", before="0"*40,
                                        after=before, actor=self.config["github_actor"], at=initial["at"])
                        and rows.count(initial) == 1, "wrong-github-activity")
                rows.remove(initial)
            if not rows:
                # A separate read can start much later with complete history.
                # Once it needs the missing merge index, keep the original
                # merge cutoff even if the next process sees a complete list.
                if self.op.action == "read-main" and not self.op.terminal and self.op.activity_until is None:
                    self.op.write("activity-wait", self.op.activity_wait())
                pending_original(since)
            require(rows[0]["id"] != initial["id"], "wrong-github-activity")
        require(rows, "native-read-unavailable")
        require(len(rows) == 1, "wrong-github-activity")
        row = rows[0]
        require(row["ref"] == ref and row["type"] == kind
                and row["before"] == before and row["after"] == after
                and row["actor"] == self.config["github_actor"]
                and since <= timestamp(row["at"]) <= int(time.time()), "wrong-github-activity")
        return row

    def pull(self, number, *, merged=False, original=None):
        pr = self.get("/pulls/" + str(natural(number))) if original is None else original
        opened = self.op if self.op.action == "open-pr" else self.op.previous("open-pr")
        require(pr["number"] == number and pr["head"]["sha"] == self.head
                and pr["body"] == self.body(opened)
                and opened.issued["open"] <= timestamp(pr["created_at"]) <= int(time.time())
                and pr["base"]["ref"] == self.integration and pr["head"]["ref"] == self.branch
                and all(pr[side]["repo"]["id"] == self.config["repository_id"] for side in ("head", "base"))
                and pr["user"]["id"] == self.config["github_actor"] and pr["draft"] is False
                and pr["state"] == ("closed" if merged else "open") and pr["merged"] is merged
                and (merged or pr["base"]["sha"] == self.main), "wrong-flow-pr")
        natural(pr["id"])
        if "pull.json" in opened.items:
            original_pr = decode(opened.read("pull.json"))
            require(all(original_pr[k] == pr[k] for k in ("number", "id", "created_at")), "wrong-flow-pr")
        if public(self.ctx):
            require(pr["title"] == TITLE and pr["auto_merge"] is None and pr["number"] not in (348, 608),
                    "wrong-flow-pr")
        return pr

    def body(self, opened):
        source = self.ctx.order["source"]
        if public(self.ctx):
            return "\n".join(("Isolated public rehearsal.", "", "Candidate " + self.head, "Tree " + self.tree,
                              "Integration base " + self.main, "Tool commit " + source["commit"],
                              "Tool tree " + source["tree"], "AE_TOOL=" + source["tool"],
                              "AE_CRITERIA=" + source["criteria"]))
        return "\n".join(("AE private change " + opened.key[7:], "",
                          "Candidate commit " + self.head, "Candidate tree " + self.tree,
                          "Base commit " + self.main, "Application suite " + opened.scope["suite"], "",
                          "Tool commit " + source["commit"], "Tool tree " + source["tree"],
                          "AE_TOOL=" + source["tool"], "AE_CRITERIA=" + source["criteria"]))

    def seed(self):
        op = self.op
        tree, parents = revision(self.ctx.repo, self.main)
        proposed = dict(repository=self.scm, branch=self.integration, base=self.main,
                        tree=tree, protection=self.config["protection"])
        require(op.args == proposed, "unapproved-ref")
        if "seed" not in op.issued:
            self.preflight(self.ctx)
            transfer(self.ctx, self.main, branch=self.integration, issue=lambda: self.issue_write("seed"))
        require(self.refs(seed=True), "unconfirmed-effect")
        activity = self.activity("branch_creation", "refs/heads/" + self.integration, "0" * 40,
                                 self.main, op.issued["seed"])
        check_revision(self.ctx, self.main, tree, parents)
        protection(self.ctx, self.main)
        return self.write_receipt(proposed, op.proof("seed", activity), activity["at"])

    def issue_write(self, effect):
        # Called only for the final write command, after transport and binary
        # preparation. issue() rechecks after the guards and the durable fence.
        op = self.op
        validate_permit(self.ctx, op.request, op.approval, int(time.time()))
        require(op.issue(effect), "duplicate-native-effect")

    def write_receipt(self, data, proof, clock):
        # Both lanes start the operation at the authorized issue event.
        # Only a matching provider original establishes its completion.
        return self.op.result(data, proof, completed_at=timestamp(clock))

    def before_push(self, seeded):
        # A creation followed by a deletion can be invisible in matching-refs.
        # Recheck all observable history *before* consuming the write fence.
        identity(self.ctx)
        protection(self.ctx, self.main)
        require(self.refs(seed=True) and not self.refs(), "existing-github-branch")
        rows = self.get("/git/matching-refs/heads/" + prefix_of(self.branch))
        require(len(rows) == 1 and rows[0]["ref"] == "refs/heads/" + self.integration
                and rows[0]["object"]["sha"] == self.main, "github-base-drift")
        related_pulls(self.get, self.ctx)
        original = self.activity("branch_creation", "refs/heads/" + self.integration,
                                 "0" * 40, self.main, seeded.issued["seed"])
        require(wire(original) == seeded.read("seed.json"), "wrong-github-activity")
        query = urlencode(dict(ref="refs/heads/" + self.branch, per_page=1))
        require(self.get("/activity?" + query) == [], "previous-branch-activity")
        if public(self.ctx):
            public_inventory(self.ctx)
            require(empty_runs(self.ctx, self.branch), "previous-branch-activity")

    def push(self):
        op = self.op
        proposed = dict(self.change, branch=self.branch)
        seeded = op.prior(op.scope["seed"], {"seed-integration"})
        require(op.args == proposed and seeded.terminal["data"]["branch"] == self.integration
                and seeded.terminal["data"]["base"] == self.main, "unapproved-ref")
        if "push" not in op.issued:
            self.before_push(seeded)
            transfer(self.ctx, self.head, branch=self.branch, issue=lambda: self.issue_write("push"))
        protection(self.ctx, self.main)
        require(self.refs(), "unconfirmed-effect")
        # An equal ref alone cannot attribute a lost push to this request.
        activity = self.activity("branch_creation", "refs/heads/" + self.branch, "0" * 40, self.head,
                                 op.issued["push"])
        proof = op.proof("push", activity)
        self.check_head()
        return self.write_receipt(proposed, proof, activity["at"])

    def open(self):
        op = self.op
        pushed = op.prior(op.scope["push"], {"push-branch"})
        require(op.args == self.change and pushed.terminal["data"] == dict(self.change, branch=self.branch),
                "wrong-flow-pr")
        marker = self.body(op)
        if "open" not in op.issued:
            identity(self.ctx)
            if public(self.ctx):
                public_inventory(self.ctx)
                require(empty_runs(self.ctx, self.branch), "previous-branch-activity")
            self.check_head()
            protection(self.ctx, self.main)
            related_pulls(self.get, self.ctx)
            title = TITLE if public(self.ctx) else "Apply the reviewed change"
            reply = repo_api(self.ctx, "/pulls", method="POST", issue=lambda: self.issue_write("open"),
                             data=dict(title=title, body=marker, head=self.branch, base=self.integration,
                                       draft=False, maintainer_can_modify=False))
            self.pull(natural(reply["number"]), original=reply)
            op.proof("open-response", {k: reply[k] for k in ("id", "number", "created_at")})
        matches = self.pulls()
        if matches == []:
            for name in ("open-response.json", "pull.json"):
                if name in op.items:
                    pending_original(timestamp(decode(op.read(name))["created_at"]))
        require(matches, "unconfirmed-effect")
        require(len(matches) == 1, "ambiguous-github-pr")
        pr = self.pull(matches[0]["number"])
        if "open-response.json" in op.items:
            op.proof("open-response", {k: pr[k] for k in ("id", "number", "created_at")})
        data = dict(self.change, number=pr["number"])
        proof = op.proof("pull", dict(data, id=natural(pr["id"]), created_at=pr["created_at"],
                                      author=pr["user"]["id"], body=pr["body"]))
        related_pulls(self.get, self.ctx, pr["number"], created=timestamp(pr["created_at"]))
        protection(self.ctx, self.main)
        self.check_head()
        return self.write_receipt(data, proof, pr["created_at"])

    def check_head(self):
        require(self.refs() and self.refs(seed=True), "github-head-drift")
        if public(self.ctx):
            self.public_candidate()
        revision_tree, parents = revision(self.ctx.repo, self.head)
        require(revision_tree == self.tree, "wrong-application-tree")
        check_revision(self.ctx, self.head, self.tree, parents)
        for op, effect, branch, head in (
                (self.op.previous("seed-integration"), "seed", self.integration, self.main),
                (self.op if self.op.action == "push-branch" else self.op.previous("push-branch"),
                 "push", self.branch, self.head)):
            original = self.activity("branch_creation", "refs/heads/" + branch, "0" * 40, head, op.issued[effect])
            require(wire(original) == op.read(effect + ".json"), "wrong-github-activity")

    def public_candidate(self, number=None):
        candidate = self.get("/branches/" + quote(self.branch, safe=""))
        require(candidate["protected"] is False and candidate["name"] == self.branch
                and candidate["commit"]["sha"] == self.head, "github-head-drift")
        if number is not None:
            # After the squash only the integration ref may have moved.
            pushed = self.op.previous("push-branch")
            original = self.activity("branch_creation", "refs/heads/" + self.branch,
                                     "0" * 40, self.head, pushed.issued["push"])
            require(wire(original) == pushed.read("push.json"), "wrong-github-activity")
            related_pulls(self.get, self.ctx, number)

    def ci_read(self, path):
        # Narrowly scoped to the natural run index, its exact detail and its
        # job index. No other read, provider failure or write is reclassified.
        try:
            return self.get(path)
        except ValueError:
            raise Blocked("invalid-ci-response") from None
        except Blocked as error:
            if error.reason == "native-read-unavailable" and "completed.json" in self.op.items:
                pending_ci(self.op)
            raise

    def retain_run(self, run):
        """Pin immutable identity and the first verified completion before the next GET."""
        op = self.op
        projection = {k: run[k] for k in ("id", "event", "head_sha", "head_branch", "workflow_id",
                                        "path", "created_at", "run_attempt", "check_suite_id")}
        projection.update(repository=run["repository"]["id"], source=run["head_repository"]["id"],
                          actor=run["actor"]["id"], triggering_actor=run["triggering_actor"]["id"])
        natural(projection["check_suite_id"])
        if op.action == "main-ci":
            before = decode(op.previous("pr-ci").read("run.json"))
            require(projection["workflow_id"] == before["workflow_id"]
                    and projection["id"] != before["id"] and projection["check_suite_id"] != before["check_suite_id"],
                    "wrong-ci-run")
        if "run.json" in op.items:
            require(wire(projection) == op.read("run.json"), "ci-drift")
        evidence = None
        if run["status"] == "completed":
            require(run["conclusion"] == "success", "ci-not-green")
            require(timestamp(run["created_at"]) <= timestamp(run["run_started_at"])
                    <= timestamp(run["updated_at"]) <= int(time.time()), "wrong-github-clock")
            # This single record includes identity and clocks. A completed
            # list row never suffices for a receipt without detail and jobs.
            summary = dict(projection, status=run["status"], conclusion=run["conclusion"],
                           run_started_at=run["run_started_at"], updated_at=run["updated_at"])
            evidence = op.proof("completed", summary)
        else:
            require("completed.json" not in op.items, "ci-drift")
            require(run["status"] in ("requested", "pending", "waiting", "queued", "in_progress")
                    and run.get("conclusion") is None, "wrong-ci-run")
        op.proof("run", projection)
        return evidence

    def detail(self, trigger, since, number, workflow_id):
        run = self.ci_read("/actions/runs/" + str(number))
        require(validate_run(self.ctx, trigger, run, workflow_id, since) == number, "wrong-ci-run")
        return run

    def run(self, trigger, since):
        event = trigger["event"]
        query = urlencode(dict(event=event, head_sha=trigger["head" if event == "pull_request" else "after"],
                               branch=self.branch if event == "pull_request" else self.integration, per_page=10))
        listed = self.ci_read("/actions/runs?" + query)
        require(type(listed) is dict and type(listed.get("total_count")) is int
                and type(listed.get("workflow_runs")) is list, "invalid-ci-response")
        rows = listed["workflow_runs"]
        if not rows and listed["total_count"] == 0:
            return None
        require(listed["total_count"] == len(rows) == 1 and type(rows[0]) is dict, "ambiguous-ci-run")
        workflow_id = natural(rows[0]["workflow_id"])
        number = validate_run(self.ctx, trigger, rows[0], workflow_id, since)
        self.retain_run(rows[0])
        return self.detail(trigger, since, number, workflow_id)

    def ci(self):
        op, args = self.op, self.op.args
        pr = op.action == "pr-ci"
        trigger = args["trigger"]
        if pr:
            parent = op.prior(args["pr"], {"open-pr"})
            self.pull(trigger["number"])
            self.check_head()
            protection(self.ctx, self.main)
        else:
            parent = op.previous("integrate")
            landed = op.prior(args["main"], {"read-main"})
            require(landed.terminal["data"]["commit"] == trigger["after"], "wrong-ci-revision")
            if public(self.ctx):
                number = natural(parent.args["number"])
                require(self.pull(number, merged=True)["merge_commit_sha"] == trigger["after"], "wrong-integration")
                self.public_candidate(number)
            protection(self.ctx, trigger["after"])
        op.issue("observe")
        run = self.run(trigger, parent.terminal["at"])
        if run is None:
            if "completed.json" in op.items:
                pending_ci(op)
            require("run.json" not in op.items, "missing-ci-run")
            return None
        evidence = self.retain_run(run)
        if evidence is None:
            return None
        jobs = self.ci_read("/actions/runs/" + str(run["id"]) + "/jobs?filter=all&per_page=100")
        require(type(jobs) is dict and type(jobs.get("jobs")) is list and type(jobs.get("total_count")) is int
                and all(type(j) is dict for j in jobs["jobs"]), "invalid-ci-response")
        # An incomplete index is not the final original. Keep its visible
        # rows under separate anchors and check each one before waiting.
        snapshot = dict(total=jobs["total_count"], jobs=[job_record(j) for j in jobs["jobs"]])
        partial = len(snapshot["jobs"]) < 4
        if not partial or "jobs.json" not in op.items:
            op.proof("partial-" + fingerprint(snapshot)[7:] if partial else "jobs", snapshot)
        require(len(snapshot["jobs"]) <= snapshot["total"] <= 4, "incomplete-ci-jobs")
        if not pr:
            previous = decode(op.previous("pr-ci").read("jobs.json"))
            require({j["id"] for j in previous["jobs"]}.isdisjoint(j["id"] for j in jobs["jobs"]),
                    "reused-ci-job")
        data = ci_data(op, run, jobs["jobs"], trigger, partial=partial, known=observed_jobs(op))
        return op.result(data, evidence, completed_at=data["completed_at"])

    def wait(self, seconds):
        op = self.op
        if "run.json" not in op.items:
            # Actions may not yet have indexed the natural trigger.
            time.sleep(min(15, seconds))
            return
        pinned = decode(op.read("run.json"))
        number = natural(pinned["id"])
        try:
            # Keep the workflow conclusion separate from a CLI failure. A
            # completed red run wakes us too. Only its exact detail decides.
            r, codes = github_command(self.ctx, "gh", ["run", "watch", str(number), "--repo", self.scm,
                                                      "--interval", "45", "--compact", "--exit-status=false"],
                                      timeout=seconds)
        except Blocked as exc:
            if exc.reason == "native-read-unavailable":
                return  # bounded watch ended, reconcile before reattaching
            raise
        check_read(r, codes, watch=str(number))
        run = self.detail(op.args["trigger"], timestamp(pinned["created_at"]), number, pinned["workflow_id"])
        require(self.retain_run(run), "native-event-unavailable")
        # Exit is a wake-up, not success. Read all four jobs and the commit again.
        op.event("github-actions", str(number), dict(run=number, exit=r.returncode))

    def integrated(self, number, operation):
        self.ctx.active(int(time.time()))
        pr = self.get("/pulls/" + str(number))
        if pr["merged"] is False:
            self.pull(number, original=pr)
            require("merge.json" not in operation.items, "wrong-integration")
            raise Blocked("unconfirmed-effect")
        pr = self.pull(number, merged=True, original=pr)
        landed = commit(pr["merge_commit_sha"])
        merged = timestamp(pr["merged_at"])
        require(natural(pr["merged_by"]["id"]) == self.config["github_actor"]
                and operation.issued["merge"] <= merged <= int(time.time()),
                "wrong-integration")
        if "merge-response.json" in operation.items:
            require(decode(operation.read("merge-response.json")) == dict(sha=landed, merged=True),
                    "wrong-integration")
        # Preserve the authoritative PR before consulting eventually indexed
        # activity. Reopening this operation must reproduce these exact bytes.
        operation.proof("merge", dict(number=number, id=pr["id"], merged_at=pr["merged_at"],
                                      actor=pr["merged_by"]["id"], sha=landed))
        # Keep a fact already observed even if the read crossed the deadline.
        # A later read-main has its own clock for complete history.
        self.ctx.active(int(time.time()))
        if self.op is operation and not operation.terminal:
            original_deadline(merged)
        protection(self.ctx, landed)
        obj = check_revision(self.ctx, landed, self.tree, [self.main])
        if public(self.ctx):
            self.public_candidate(number)
            require(obj["message"].rstrip("\n") == TITLE + "\n\n" + self.merge_message(operation),
                    "wrong-integration")
        else:
            require(obj["message"].splitlines()[-1] == self.merge_message(operation), "wrong-integration")
        activity = self.activity("pr_merge", "refs/heads/" + self.integration, self.main, landed, merged)
        if self.op is not operation:
            require(wire(activity) == operation.read("main-activity.json"), "wrong-github-activity")
        self.op.proof("main-activity", activity)
        return dict(change=dict(self.change, number=number), commit=landed, method="squash"), pr

    def merge_message(self, op):
        if public(self.ctx):
            return "Rehearsal PR " + str(natural(op.args["number"])) + "\nCandidate " + self.head
        return "AE integration " + op.key[7:]

    def public_merge_guard(self):
        """Last read before the fence. GitHub's merge API only locks the PR head."""
        number = natural(self.op.args["number"])
        ci = self.op.prior(self.op.args["ci"], {"pr-ci"})
        verified = ci.terminal["data"]
        original = Github(ci)
        run = original.detail(verified["trigger"], self.op.previous("open-pr").terminal["at"],
                              int(verified["run"]), self.config["budget"]["workflow_id"])
        require(original.retain_run(run) == ci.terminal["evidence"], "ci-drift")
        require(self.refs() and self.refs(seed=True), "github-head-drift")
        pr = self.pull(number)
        require(pr["mergeable"] is True and pr["mergeable_state"] == "clean"
                and pr["merge_commit_sha"] == verified["tested"], "github-merge-blocked")

    def integrate(self):
        op = self.op
        number = natural(op.args["number"])
        if "merge" not in op.issued:
            pr = self.pull(number)
            require(pr["mergeable"] is True and pr["mergeable_state"] == "clean", "github-merge-blocked")
            ci = op.prior(op.args["ci"], {"pr-ci"})
            change = op.prior(op.args["pr"], {"open-pr"})
            require(change.terminal["data"] == dict(self.change, number=number)
                    and ci.args["pr"] == op.args["pr"], "wrong-flow-pr")
            # Re-read the original run, including attempt, immediately before merging.
            require(canonical(Github(ci).ci()) == canonical({k: v for k, v in ci.terminal.items()
                    if k not in ("request", "actor", "approval")}), "ci-drift")
            identity(self.ctx)
            if public(self.ctx):
                public_inventory(self.ctx)
            self.check_head()
            protection(self.ctx, self.main)
            pr = self.pull(number)
            require(pr["mergeable"] is True and pr["mergeable_state"] == "clean", "github-merge-blocked")
            related_pulls(self.get, self.ctx, number)
            if public(self.ctx):
                require(pr["merge_commit_sha"] == ci.terminal["data"]["tested"], "wrong-ci-revision")
            reply = repo_api(self.ctx, "/pulls/" + str(number) + "/merge", method="PUT",
                             issue=lambda: self.issue_write("merge"),
                             data=dict(sha=self.head, merge_method="squash",
                                       commit_title=TITLE if public(self.ctx) else "Apply the reviewed change",
                                       commit_message=self.merge_message(op)))
            require(reply["merged"] is True, "github-merge-blocked")
            op.proof("merge-response", dict(sha=commit(reply["sha"]), merged=True))
        data, pr = self.integrated(number, op)
        return self.write_receipt(data, op.items["merge.json"], pr["merged_at"])

    def observe(self, *, verify):
        # Reopening an unfinished operation cannot reset a known deadline.
        # A later promotion compares already sealed originals without signing again.
        op = self.op
        if not op.terminal:
            if op.action == "read-main":
                op.check_activity_deadline(int(time.time()))
                if "main-activity.json" in op.items:
                    original_deadline(op.retained_at["main-activity.json"])
            elif op.action == "integrate" and "merge.json" in op.items:
                original_deadline(timestamp(decode(op.read("merge.json"))["merged_at"]))
            elif op.action in ("pr-ci", "main-ci") and "completed.json" in op.items:
                original_deadline(ci_completion(op))
        identity(self.ctx)
        if self.op.action == "seed-integration":
            return self.seed()
        if self.op.action == "push-branch":
            return self.push()
        if self.op.action == "open-pr":
            return self.open()
        if self.op.action in ("main-ci", "pr-ci"):
            return self.ci()
        if self.op.action == "integrate":
            return self.integrate()
        require(self.op.action == "read-main", "unsupported-native-action")
        self.op.issue("read")
        operation = self.op.prior(self.op.args["integration"], {"integrate"})
        data, _ = self.integrated(natural(self.op.args["number"]), operation)
        if not self.op.terminal:
            self.op.check_activity_deadline(int(time.time()))
        # The first full independent version check is complete when the
        # matching activity is retained. A crash before ref.json cannot redate it.
        observed = self.op.retained_at["main-activity.json"]
        proof = self.op.proof("ref", dict(ref="refs/heads/" + self.integration, head=data["commit"], tree=self.tree,
                                           repository=self.scm, parents=[self.main], at=observed))
        return self.op.result(data, proof, completed_at=observed)
