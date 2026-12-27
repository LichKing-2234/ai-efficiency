"""The native lane has no fixture, file reply or user-selected adapter mode."""
import os
import re
from pathlib import Path

from .assurance import checkout_gitdir, git, validate_oracle
from .billing import JOBS, WORKFLOW, projected, validate_budget, verify_sources
from .common import (ROOT, canonical, commit, decode, digest, fields, fingerprint, identifier,
                     require, sha256)
from .field_port import FIELD_ACTIONS, POST_ACTIONS
from .flow import directory, raw_file
from .local_acceptance import capacity, local_target
from .native_process import program
from .peers import UUID, session
from .provenance import checkout_identity
from .workflow import manifest
from . import public_baseline, public_order

WORKERS = {"implement": "implementation", "repair": "implementation", "review-first": "first",
           "review-second": "second", "independent-check": "validator", "adjudicate": "judge",
           "independent-site-check": "validator"}
SCM = frozenset({"seed-integration", "push-branch", "open-pr", "pr-ci", "integrate", "read-main", "main-ci"})
ACTIONS = FIELD_ACTIONS | SCM | WORKERS.keys() | {"freeze", "share-reviews"}
BRANCH_SCOPE = ("repository_id", "owner_id", "github_actor", "default", "integration", "branch",
                "protection", "budget")
ISOLATION_SCOPE = (*BRANCH_SCOPE, "scm", "main", "source", "order", "target", "local")
INVESTIGATIONS = ("idle", "applications", "billing")
REVIEWERS = ("implementation", "first", "second", "validator")
# The artifact inspector opens the suite, including every expected result.
# Intake and every field reopening must keep that actor out of measurement.
FIELD_SEPARATIONS = (
    ("provision", "preflight"), ("build", "inspect-artifact"), ("build", "verify-local"),
    ("inspect-artifact", "measure"), ("assign", "measure"), ("measure", "resume-read"),
    ("promote", "prepare-promotion"), ("promote", "inspect-promotion"), ("build", "inspect-promotion"),
    ("restore", "inspect-restore"), ("close", "inspect-close"),
)


def prefix_of(branch):
    match = re.fullmatch(r"(ae-(?:private|rehearsal)/[a-z0-9][a-z0-9-]{7,62})/(candidate|integration)",
                         identifier(branch))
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


def validate_control(control, scm, *, public=False):
    fields(control, "version repository_id owner_id github_actor branch integration default protection "
                    "paths repairs run generation coordinator "
                    "workers binaries requirement field field_actors local capacity budget" + (" red" if public else ""),
                    "proxy")
    if "proxy" in control:
        digest(control["proxy"])
    local_target(control["local"])
    if not public:
        validate_budget(control["budget"])
    capacity(control["capacity"], control["capacity"])
    require(natural(control["version"]) == (2 if public else 1) and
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
            and control["branch"] == prefix + "/candidate" and control["integration"] == prefix + "/integration",
            "unapproved-ref")
    if not public:
        require(prefix.startswith("ae-private/") and control["protection"] in ("server", "private-policy"),
                "unapproved-ref")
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
    if public:
        public_order.validate_target(control, scm)
        public_baseline.validate(control["red"])
    require(type(control["field_actors"]) is dict and control["field_actors"].keys() == FIELD_ACTIONS,
            "invalid-field-roles")
    for actor in control["field_actors"].values():
        digest(actor)
    actors = control["field_actors"]
    for left, right in FIELD_SEPARATIONS:
        require(actors[left] != actors[right], "non-independent-actor")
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
                  "protection isolation main target source issued_at expires_at actions rounds local post_merge budget")
    c = order["control"]
    public = order.get("lane") == public_order.LANE
    require(natural(grant["version"]) == (2 if public else 1)
            and grant["mode"] == (public_order.LANE if public else "private-rehearsal")
            and grant["method"] == "policy" and grant["issuer"] == order["authority"]
            and grant["post_merge"] == "same-digest-verify-restore-close"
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
    require(natural(record["version"]) == policy["version"] and digest(record["inspector"]) != policy["issuer"]
            and all(canonical(record[k]) == canonical(policy[k]) for k in ISOLATION_SCOPE)
            and len({digest(v) for v in originals.values()}) == len(INVESTIGATIONS)
            and natural(record["checked_at"]) <= policy["issued_at"] < policy["expires_at"]
            <= natural(record["expires_at"]) <= record["checked_at"] + 86400, "unverified-isolation")


def verify_investigation(record, kind, index):
    """Independent, redacted source projections. Never follow a locator or fetch a supplied URL."""
    fields(record, "version source kind scope inspector at reference original data")
    scope = {k: index[k] for k in ISOLATION_SCOPE}
    require(natural(record["version"]) == index["version"] and record["source"] == "github.com"
            and record["kind"] == kind and record["inspector"] == index["inspector"]
            and record["scope"] == fingerprint(scope) and digest(record["original"])
            and re.fullmatch("[a-zA-Z0-9_-]{8,128}", identifier(record["reference"]))
            and index["expires_at"] - 86400 <= natural(record["at"]) <= index["checked_at"],
            "wrong-isolation-source")
    data = record["data"]
    if index["version"] == 2:
        public_order.verify_investigation(kind, data, index)
    elif kind == "idle":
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
        projected(data, index, record["at"])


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
        public = incoming["lane"] == public_order.LANE
        signer = getattr(args, "public_rehearsal", None)
        require((signer is not None) == public, "wrong-rehearsal-mode")
        validate_control(c, incoming["scm"], public=public)
        program(self, "git")
        self.order = order = manifest(incoming, repo, private=True)
        require(order["before"] is None and order["intent"]["target"]["context"] == c["local"]["name"],
                "unapproved-local-target")
        self.site = {key: c[key] for key in ("local", "field", "capacity")}
        require(order["workspace"] == sha256(os.fsencode(root)), "flow-moved")
        self.checkout = checkout_identity(repo, checkout_gitdir(repo))
        self.policy = anchored(root / "grant.json", self.grant)
        verify_grant(self.policy, order, self.anchor)
        self.isolation = anchored(root / "isolation.json", self.policy["isolation"])
        verify_isolation(self.isolation, self.policy)
        if public:
            principals = {self.actor(action) for action in self.policy["actions"]}
            principals.add(fingerprint(session(c["coordinator"])))
            require(principals.isdisjoint((self.policy["issuer"], self.isolation["inspector"])),
                    "non-independent-actor")
        self.inputs = {"flow.json": self.anchor, "grant.json": self.grant,
                       "isolation.json": self.policy["isolation"],
                       "requirement.json": c["requirement"], "field.json": c["field"],
                       "previous.json": order["intent"]["previous_release"]["evidence"]}
        if public:
            self.signers = Path(signer)
            self.inputs["grant.sig"] = sha256(raw_file(root / "grant.sig"))
            public_order.verify_signature(self)
            public_order.validate_baseline(self)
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
        if public:
            public_order.verify_sources(self.investigations, self.isolation, self.billing_source)
        else:
            verify_sources(self.investigations["billing"], self.isolation, self.billing_source)
        self.requirement = fields(anchored(root / "requirement.json", c["requirement"]), "description oracle")
        text = self.requirement["description"]
        require(type(text) is str and 0 < len(text.strip()) <= 32768, "invalid-private-requirement")
        fields(self.requirement["oracle"], "executor requirements cases")
        validate_oracle(self.requirement["oracle"])
        if public:
            prior = anchored(root / "previous.json", self.inputs["previous.json"])
            self.baseline, self.green = public_baseline.subject(self, prior)
        self.field = anchored(root / "field.json", c["field"])
        require(type(self.field) is dict and self.field, "missing-field-configuration")
        require(len(set(self.inputs.values())) == len(self.inputs), "reused-evidence")
        self.guard()

    def billing_source(self, name, anchor):
        require(name not in self.inputs, "reused-evidence")
        raw = raw_file(self.root / name)
        require(sha256(raw) == digest(anchor), "unanchored-original")
        self.inputs[name] = anchor
        return raw

    def guard(self):
        from .site_control import bound_reading
        with bound_reading(self):
            program(self, "git")
        with bound_reading(self):
            location = directory(self.root)
        require(location == self.location, "flow-moved")
        with bound_reading(self):
            gitdir = checkout_gitdir(self.repo)
        with bound_reading(self):
            checkout = checkout_identity(self.repo, gitdir)
        require(self.checkout == checkout, "flow-moved")
        for name, anchor in self.inputs.items():
            with bound_reading(self):
                raw = raw_file(self.root / name)
            require(sha256(raw) == anchor, "unanchored-original")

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
        require(action in ("read-main", "freeze", "share-reviews"), "unsupported-native-action")
        return fingerprint([action, self.anchor])

    def check(self, request):
        fields(request, "action scope arguments v1 previous nonce manual until")
        scope, action = request["scope"], request["action"]
        require(action in self.policy["actions"] and scope["lane"] == self.order.get("lane", "private")
                and request["manual"] is False
                and scope["anchor"] == self.anchor and scope["grant"] == self.grant
                and scope["control"] == fingerprint(self.config)
                and scope["repo"] == self.checkout and scope["target"] == self.policy["target"]
                and scope["base"] == self.order["intent"]["base"]
                and all(scope[k] == self.order[k] for k in ("version", "source", "id", "node", "scm",
                                                           "authority", "release", "main"))
                and type(scope["attempt"]) is int and 0 <= scope["attempt"] <= self.config["repairs"]
                and (type(request["until"]) is int if action in ("provision", "promote")
                     else request["until"] is None), "unapproved-native-request")
        for key in ("previous", "nonce"):
            digest(request[key])
        if action in ("preflight", "provision"):
            require(self.order["before"] is None and request["v1"] is None and "start" not in scope
                    and request["arguments"]["local"] == self.config["local"]
                    and request["arguments"]["required"] == self.site["capacity"]
                    and request["arguments"]["target"] == self.policy["target"], "unapproved-local-target")
        else:
            digest(request["v1"])
            digest(scope["start"])
        if action in ("preflight", "provision", "prepare-promotion", "restore"):
            require(request["arguments"]["previous_release"] == self.order["intent"]["previous_release"],
                    "wrong-rollback-release")
        if public_order.public(self) and action in public_baseline.ACTIONS:
            require(canonical(request["arguments"]["baseline"]) == canonical(self.baseline),
                    "wrong-red-comparison")
        if action in POST_ACTIONS or action == "independent-site-check":
            from .promotion import subject
            requested = "subject" if action in POST_ACTIONS else "acceptance"
            require(self.policy["post_merge"] == "same-digest-verify-restore-close"
                    and scope["site"] == self.site
                    and canonical(request["arguments"][requested]) == canonical(subject(scope))
                    and commit(scope["integrated"]) != scope["candidate"]
                    and all(digest(scope[k]) for k in ("application", "pr_ci", "main_receipt", "main_ci",
                                                       "build", "artifact", "index", "image", "environment")),
                    "unapproved-local-target")
        require(self.actor(action) not in (self.order["authority"], self.isolation["inspector"]),
                "non-independent-actor")
        return fingerprint(request)

    def candidate(self, scope, head, tree):
        """Only a linear, exactly allowlisted application change can reach GitHub."""
        from .workflow import revision
        if public_order.public(self):
            return public_order.publication(self, head, tree)["paths"]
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
