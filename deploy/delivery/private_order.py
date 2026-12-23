"""The native lane has no fixture, file reply or user-selected adapter mode."""
import os
import re
from pathlib import Path

from .assurance import checkout_gitdir, git, validate_oracle
from .common import (ROOT, canonical, commit, decode, digest, fields, fingerprint, identifier,
                     require, sha256)
from .field_port import FIELD_ACTIONS
from .flow import directory, raw_file
from .native_process import program
from .peers import UUID, session
from .provenance import checkout_identity
from .workflow import manifest

WORKERS = {"implement": "implementation", "repair": "implementation", "review-first": "first",
           "review-second": "second", "independent-check": "validator", "adjudicate": "judge"}
SCM = frozenset({"seed-integration", "push-branch", "open-pr", "pr-ci", "integrate", "read-main", "main-ci"})
ACTIONS = FIELD_ACTIONS | SCM | WORKERS.keys() | {"freeze"}
# Upper bounds for the private jobs in the pinned CI workflow, in hosted minutes.
CI_MINUTES = {"backend": 60, "ae-cli": 20, "frontend": 30, "deploy-static": 90}
JOBS = frozenset(CI_MINUTES)
WORKFLOW = ".github/workflows/ci.yml"
BRANCH_SCOPE = ("repository_id", "owner_id", "github_actor", "default", "integration", "branch", "protection")
ISOLATION_SCOPE = (*BRANCH_SCOPE, "scm", "main", "source", "order", "target", "local")
INVESTIGATIONS = ("idle", "applications", "billing")
REVIEWERS = ("first", "second", "validator")


def prefix_of(branch):
    match = re.fullmatch(r"(ae-private/[a-z0-9][a-z0-9-]{7,62})/(candidate|integration)", identifier(branch))
    require(match, "unapproved-ref")
    return match[1]


def put(path, raw, *, exclusive=False):
    """Create once, including the directory entry. Reconciliation may only compare."""
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        sync(path.parent)
    except FileExistsError:
        require(not exclusive, "unconfirmed-effect")
        require(raw_file(path) == raw, "native-original-conflict")


def sync(parent):
    fd = os.open(parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def folder(path):
    try:
        path.mkdir(mode=0o700)
        sync(path.parent)
    except FileExistsError:
        pass
    directory(path)
    return path


def anchored(path, anchor):
    raw = raw_file(path)
    require(sha256(raw) == digest(anchor), "unanchored-original")
    return decode(raw)


def natural(value):
    require(type(value) is int and value > 0, "invalid-native-id")
    return value


def validate_control(control, scm):
    fields(control, "version repository_id owner_id github_actor branch integration default protection "
                    "paths repairs run generation coordinator "
                    "workers binaries requirement field field_actors local", "proxy")
    if "proxy" in control:
        digest(control["proxy"])
    local = fields(control["local"], "runtime name volume network data")
    name = identifier(local["name"])
    require(re.fullmatch("ae-private-[a-z0-9][a-z0-9-]{7,39}", name)
            and local == dict(runtime="colima", name=name, volume=name + "-data",
                              network=name + "-net", data="synthetic"), "unapproved-local-target")
    require(natural(control["version"]) == 1 and
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", scm)
            and not scm.endswith((".", ".git")), "wrong-native-repository")
    for key in ("repository_id", "owner_id", "github_actor", "generation"):
        natural(control[key])
    for key in ("requirement", "field"):
        digest(control[key])
    default = fields(control["default"], "ref commit")
    ref, prefix = identifier(default["ref"]), prefix_of(control["branch"])
    require(re.fullmatch("[A-Za-z0-9_][A-Za-z0-9_./-]*", ref) and commit(default["commit"])
            and ".." not in ref and "//" not in ref and not ref.endswith(("/", "."))
            and not ref.casefold().startswith("ae-private/")
            and control["branch"] == prefix + "/candidate" and control["integration"] == prefix + "/integration"
            and control["protection"] in ("server", "private-policy"), "unapproved-ref")
    require(re.fullmatch(r"run_[a-z0-9_-]+", identifier(control["run"]))
            and control["coordinator"] == "orca_session_id:" + session(control["coordinator"])
            and type(control["repairs"]) is int and 0 <= control["repairs"] <= 2, "invalid-private-scope")
    paths = control["paths"]
    require(type(paths) is list and paths and len(paths) == len(set(paths)), "invalid-path-allowlist")
    for name in paths:
        parts = identifier(name).split("/")
        require(parts[0] in ("frontend", "backend", "ae-cli", "docs") and len(parts) > 1
                and all(p and not p.startswith(".") and p not in ("AGENTS.md", "CLAUDE.md")
                        and re.fullmatch(r"[a-zA-Z0-9_@.+ -]+", p) for p in parts), "invalid-path-allowlist")
    require(type(control["field_actors"]) is dict and control["field_actors"].keys() == FIELD_ACTIONS,
            "invalid-field-roles")
    for actor in control["field_actors"].values():
        digest(actor)
    for value in fields(control["binaries"], "orca git gh").values():
        digest(value)
    workers = fields(control["workers"], "implementation first second validator judge")
    for spec in workers.values():
        fields(spec, "worktree instance agent model effort")
        require(re.fullmatch(UUID, identifier(spec["instance"]))
                and re.fullmatch(r"[A-Za-z0-9_-]+::/[^\n]+", identifier(spec["worktree"]))
                and spec["agent"] in ("codex", "claude")
                and all(re.fullmatch("[a-z0-9][a-z0-9._-]*", identifier(spec[k]))
                        and spec[k] not in ("default", "unknown", "auto") for k in ("model", "effort")),
                "unresolved-native-worker")
    require(len({workers[role]["model"] for role in REVIEWERS}) == len(REVIEWERS)
            and all(len({spec[k] for spec in workers.values()}) == len(workers)
                    for k in ("worktree", "instance")), "non-independent-worker")


def verify_grant(grant, order, anchor):
    """An independent, byte-anchored capability, never inferred from an issue or a session."""
    fields(grant, "version mode method issuer decision order scm repository_id owner_id github_actor "
                  "branch integration default "
                  "protection isolation main target source issued_at expires_at actions rounds local")
    c = order["control"]
    require(natural(grant["version"]) == 1 and grant["mode"] == "private-rehearsal"
            and grant["method"] == "policy" and grant["issuer"] == order["authority"]
            and grant["decision"] == "authorize" and grant["order"] == anchor
            and all(canonical(grant[k]) == canonical(order[k]) for k in ("scm", "main", "source"))
            and all(canonical(grant[k]) == canonical(c[k]) for k in (*BRANCH_SCOPE, "local"))
            and digest(grant["isolation"])
            and canonical(grant["target"]) == canonical(order["intent"]["target"]), "wrong-private-grant")
    actions, rounds = grant["actions"], grant["rounds"]
    mandatory = ACTIONS - ({"resume-read"} if c["repairs"] else {"repair", "resume-read"})
    require(type(actions) is list and actions and len(actions) == len(set(actions))
            and mandatory <= set(actions) <= ACTIONS and type(rounds) is list
            and len(rounds) == len({digest(r) for r in rounds}) == c["repairs"] + 1
            and natural(grant["issued_at"]) < natural(grant["expires_at"]) <= grant["issued_at"] + 86400,
            "invalid-private-grant")


def verify_isolation(record, policy):
    fields(record, "version inspector checked_at expires_at originals " + " ".join(ISOLATION_SCOPE))
    originals = fields(record["originals"], " ".join(INVESTIGATIONS))
    require(natural(record["version"]) == 1 and digest(record["inspector"]) != policy["issuer"]
            and all(canonical(record[k]) == canonical(policy[k]) for k in ISOLATION_SCOPE)
            and len({digest(v) for v in originals.values()}) == len(INVESTIGATIONS)
            and natural(record["checked_at"]) <= policy["issued_at"] < policy["expires_at"]
            <= natural(record["expires_at"]) <= record["checked_at"] + 86400, "unverified-isolation")


def verify_investigation(record, kind, index):
    """Independent, redacted source projections. Never follow a locator or fetch a supplied URL."""
    fields(record, "version source kind scope inspector at reference original data")
    scope = {k: index[k] for k in ISOLATION_SCOPE}
    require(natural(record["version"]) == 1 and record["source"] == "github.com"
            and record["kind"] == kind and record["inspector"] == index["inspector"]
            and record["scope"] == fingerprint(scope) and digest(record["original"])
            and re.fullmatch("[a-zA-Z0-9_-]{8,128}", identifier(record["reference"]))
            and index["expires_at"] - 86400 <= natural(record["at"]) <= index["checked_at"],
            "wrong-isolation-source")
    data = record["data"]
    if kind == "idle":
        fields(data, "default active_writers active_runs exclusive_actor through")
        require(data["default"] == index["default"] and data["active_writers"] == data["active_runs"] == []
                and natural(data["exclusive_actor"]) == index["github_actor"]
                and natural(data["through"]) >= index["expires_at"], "repository-not-idle")
    elif kind == "applications":
        fields(data, "complete events effective_apps repository_hooks organization_hooks other_workflows")
        require(data["complete"] is True and data["events"] == "all"
                and data["effective_apps"] == data["repository_hooks"] == data["organization_hooks"]
                == data["other_workflows"] == [], "unverified-external-effects")
    else:
        require(kind == "billing", "wrong-isolation-source")
        fields(data, "owner_id period_start period_end runner included used reserved by_job paid_overage extra_cost")
        jobs = fields(data["by_job"], " ".join(sorted(JOBS)))
        require(all(natural(jobs[k]) >= minutes for k, minutes in CI_MINUTES.items()), "understated-ci-budget")
        needed = 2 * sum(jobs.values())
        require(natural(data["owner_id"]) == index["owner_id"] and data["runner"] == "ubuntu-latest"
                and natural(data["period_start"]) <= record["at"] and natural(data["period_end"]) >= index["expires_at"]
                and data["paid_overage"] is False and type(data["extra_cost"]) is int and data["extra_cost"] == 0
                and all(type(data[k]) is int and data[k] >= 0 for k in ("included", "used", "reserved"))
                and data["included"] - data["used"] - data["reserved"] >= needed, "unverified-free-allowance")


def suite_for(requirement, start, candidate, tree):
    return dict(requirement["oracle"], version=1, start=start, commit=candidate, tree=tree)


class PrivateOrder:
    def __init__(self, args):
        path = Path(args.order).absolute()
        root, repo = path.parent, Path(args.repo).resolve(strict=True)
        require(path == root / "flow.json" and root.resolve() == root
                and Path(args.state).absolute() == root / "state"
                and not any(root.is_relative_to(r) for r in (repo, ROOT.parent.parent)),
                "unsafe-flow-directory")
        self.root, self.repo, self.home = root, repo, root / "native"
        self.location = directory(root)
        self.anchor, self.grant = digest(args.anchor), digest(args.grant)
        incoming = anchored(path, self.anchor)
        self.config = c = incoming["control"]
        validate_control(c, incoming["scm"])
        program(self, "git")
        self.order = order = manifest(incoming, repo, private=True)
        require(order["before"] is None, "unapproved-local-target")
        require(order["workspace"] == sha256(os.fsencode(root)), "flow-moved")
        self.checkout = checkout_identity(repo, checkout_gitdir(repo))
        self.policy = anchored(root / "grant.json", self.grant)
        verify_grant(self.policy, order, self.anchor)
        self.isolation = anchored(root / "isolation.json", self.policy["isolation"])
        verify_isolation(self.isolation, self.policy)
        self.inputs = {"flow.json": self.anchor, "grant.json": self.grant,
                       "isolation.json": self.policy["isolation"],
                       "requirement.json": c["requirement"], "field.json": c["field"],
                       "previous.json": order["intent"]["previous_release"]["evidence"]}
        self.investigations = {}
        for kind in INVESTIGATIONS:
            name = "isolation-" + kind + ".json"
            self.inputs[name] = self.isolation["originals"][kind]
            record = anchored(root / name, self.inputs[name])
            verify_investigation(record, kind, self.isolation)
            self.investigations[kind] = record
        require(all(len({r[k] for r in self.investigations.values()}) == len(INVESTIGATIONS)
                    for k in ("reference", "original"))
                and not set(self.inputs.values()).intersection(r["original"] for r in self.investigations.values()),
                "reused-evidence")
        self.requirement = fields(anchored(root / "requirement.json", c["requirement"]), "description oracle")
        text = self.requirement["description"]
        require(type(text) is str and 0 < len(text.strip()) <= 32768, "invalid-private-requirement")
        fields(self.requirement["oracle"], "executor requirements cases")
        validate_oracle(self.requirement["oracle"])
        self.field = anchored(root / "field.json", c["field"])
        require(type(self.field) is dict and self.field, "missing-field-configuration")
        require(len(set(self.inputs.values())) == len(self.inputs), "reused-evidence")
        self.guard()

    def guard(self):
        program(self, "git")
        require(directory(self.root) == self.location and
                self.checkout == checkout_identity(self.repo, checkout_gitdir(self.repo)), "flow-moved")
        for name, anchor in self.inputs.items():
            require(sha256(raw_file(self.root / name)) == anchor, "unanchored-original")

    def active(self, now):
        require(self.policy["issued_at"] <= now < self.policy["expires_at"], "expired-private-grant")

    def runner(self):
        from .orca import binding
        binding(self)

    def actor(self, action):
        c = self.config
        if action in FIELD_ACTIONS:
            return c["field_actors"][action]
        if action in WORKERS:
            # Orca assigns the actual process only after authorization.
            return fingerprint([c["run"], c["generation"], c["workers"][WORKERS[action]]])
        if action in ("seed-integration", "push-branch", "open-pr", "integrate"):
            return fingerprint(["github.com", c["github_actor"]])
        if action in ("pr-ci", "main-ci"):
            return fingerprint(["github.com", "actions", 15368])
        require(action in ("read-main", "freeze"), "unsupported-native-action")
        return fingerprint([action, self.anchor])

    def check(self, request):
        fields(request, "action scope arguments v1 previous nonce manual until")
        scope, action = request["scope"], request["action"]
        require(action in self.policy["actions"] and scope["lane"] == "private"
                and request["manual"] is False
                and scope["anchor"] == self.anchor and scope["grant"] == self.grant
                and scope["control"] == fingerprint(self.config)
                and scope["repo"] == self.checkout and scope["target"] == self.policy["target"]
                and scope["base"] == self.order["intent"]["base"]
                and all(scope[k] == self.order[k] for k in ("version", "source", "id", "node", "scm",
                                                           "authority", "release", "main"))
                and type(scope["attempt"]) is int and 0 <= scope["attempt"] <= self.config["repairs"]
                and (type(request["until"]) is int if action == "provision"
                     else request["until"] is None), "unapproved-native-request")
        for key in ("previous", "nonce"):
            digest(request[key])
        if action in ("preflight", "provision"):
            require(self.order["before"] is None and request["v1"] is None and "start" not in scope
                    and request["arguments"]["local"] == self.config["local"]
                    and request["arguments"]["target"] == self.policy["target"], "unapproved-local-target")
        else:
            digest(request["v1"])
            digest(scope["start"])
        require(self.actor(action) not in (self.order["authority"], self.isolation["inspector"]),
                "non-independent-actor")
        return fingerprint(request)

    def candidate(self, scope, head, tree):
        """Only a linear, exactly allowlisted application change can reach GitHub."""
        from .workflow import revision
        base = scope.get("candidate", scope["base"])
        require(revision(self.repo, head) == (tree, [base]), "wrong-native-candidate")
        changed = git(self.repo, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                      "--name-only", "-z", scope["base"], head, "--").decode().rstrip("\0").split("\0")
        require(changed and set(changed) <= set(self.config["paths"]), "unapproved-candidate-path")
        # A symlink is never an admitted application source.
        for item in git(self.repo, "ls-tree", "-z", head, "--", *changed).split(b"\0"):
            require(not item or item.startswith((b"100644 blob ", b"100755 blob ")), "invalid-source-mode")
        return changed

    def check_app(self, head):
        require(git(self.repo, "rev-parse", "HEAD").decode().strip() == head
                and not git(self.repo, "status", "--porcelain", "--untracked-files=all"),
                "dirty-or-wrong-candidate")
