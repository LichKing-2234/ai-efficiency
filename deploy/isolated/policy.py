"""Translate only the controller's authenticated private FieldJob into local inputs."""
import os
import re
from pathlib import Path

from delivery.common import (MAX_AGE, PLATFORMS, canonical, commit, decode, digest, fields,
                             fingerprint, identifier, require, sha256, validate_order)
from delivery.flow import directory, raw_file, wire
from delivery.workflow import platform_tag
from delivery.private_field import ACTIONS
from delivery.private_order import FIELD_SEPARATIONS as INDEPENDENT

from .capacity import peak
from .matrix import READS, directory_contract, program
from .refs import planned

ROOT = Path(__file__).resolve().parent
SLOTS = ("previous", "red", "candidate", "promoted")
HELPERS = ("builder", "postgres", "redis", "probe")
TARGET = "anchor workspace local platform helpers limits engine clients backing adapter executors"
EARLY = ("preflight", "provision")
POST = {"prepare-promotion": "previous_release", "promote": "prepared", "inspect-promotion": "promotion",
        "restore": "validation previous_release", "inspect-restore": "restoration", "close": "restored",
        "inspect-close": "closure"}
POST_GRANT = "same-digest-verify-restore-close"
# This is only a source constraint. A build record is not an image or a business observation.
RED = dict(run=50019814678, job=154194865117, version="v0.1.0-preview.225",
           commit="76a0d060a25c8e0ea2570de3b27f08a4ca49e94f", tree="a192c037f813ae88d33923ce8c8d044b99742c6f",
           record="sha256:a52b463e551666c73b123023a970d1df82d25fee08e4cabd680623de1a36c6c9")
PUBLIC = "public-rehearsal"
BASELINE_ACTIONS = ("provision", "inspect-promotion", "inspect-restore")
WITH_BASELINE = (*BASELINE_ACTIONS, "preflight", "restore")
BASELINE_READS = READS & {"api.open", "api.name", "api.external", "api.path", "api.page", "api.restore",
                          "api.candidates", "api.unmatched", "api.deny", "browser.open", "browser.search",
                          "browser.page", "browser.cold", "browser.deny", "browser.entry"}


def software():
    files = [p for p in sorted(ROOT.iterdir()) if p.suffix in (".py", ".sql")]
    require(all(p.is_file() and not p.is_symlink() for p in files), "wrong-isolated-executor")
    return fingerprint({p.name: sha256(p.read_bytes()) for p in files})


def target(s):
    return {k: s[k] for k in TARGET.split()}


def check_target(s):
    measured = "engine" in s
    fields(s, TARGET if measured else "anchor workspace local platform limits clients adapter executors")
    for key in ("anchor", "workspace", "adapter"):
        digest(s[key])
    for client in fields(s["clients"], "docker colima", "buildx compose limactl").values():
        digest(client)
    require(("buildx" in s["clients"]) == ("compose" in s["clients"]), "missing-docker-plugins")
    name = s["local"]["name"]
    require(re.fullmatch("ae-private-[a-z0-9][a-z0-9-]{7,39}", name)
            and s["local"] == dict(runtime="colima", name=name, volume=name + "-data",
                                   network=name + "-net", data="synthetic"), "wrong-isolated-project")
    for executor in fields(s["executors"], "red candidate promoted").values():
        digest(executor)
    require(s["platform"] in PLATFORMS and s["adapter"] == software(), "wrong-isolated-executor")
    peak(s["limits"])
    if not measured:
        require(s["platform"] == "linux/arm64" and "limactl" in s["clients"] and "compose" in s["clients"],
                "native-vz-required")
        return
    digest(s["engine"])
    digest(s["backing"])
    helpers = fields(s["helpers"], " ".join(HELPERS))
    known = set()
    for image in helpers.values():
        fields(image, "source config")
        known.update(digest(x) for x in image.values())
    require(len(known) == 2 * len(HELPERS), "ambiguous-local-image")


def project(s):
    require(s["slot"] in SLOTS, "wrong-isolated-slot")
    return s["local"]["name"] + ("" if s["slot"] == "previous" else "-" + s["slot"])


def volume_name(s, role):
    require(role in ("postgres", "redis"), "invalid-isolated-volume")
    return project(s) + ("-data" if role == "postgres" else "-cache")


def container_name(s, role):
    # The no-network probe owns the project's named loopback-only network namespace.
    return project(s) + ("-net" if role == "probe" else "-" + role)


def build_spec(s):
    require(s["slot"] in ("candidate", "promoted"), "no-build-for-original")
    return {**{k: s[k] for k in ("anchor", "start", "repo", "refs", "commit", "tree", "platform", "adapter")},
            "builder": s["helpers"]["builder"], "maximum": s["limits"]["images"]["candidate"]["unpacked"],
            "version": "p1-" + s["anchor"][7:] + "-" + s["commit"],
            "repository": "ae-p1.invalid/" + s["local"]["name"]}


def frozen(path, anchor):
    raw = raw_file(path)
    require(sha256(raw) == digest(anchor), "unanchored-field-input")
    return decode(raw)


def issued(job):
    """Only inspect P0's published first-effect fence for this exact request, never its private logs."""
    from delivery.field_port import FieldJob
    from .store import folder, read
    require(type(job) is FieldJob, "wrong-field-job")
    ack = job.accepted
    request = digest(ack["request"])
    home = folder(job.root / "native")
    path = folder(folder(home / "jobs") / request[7:])
    marker = dict(request=request, approval=ack["approval"], operation=ack["operation"],
                  effect="field", location=directory(path))
    require(read(path / "issued.json") == wire(marker), "unissued-field-operation")


def permit(job, flow, policy, now):
    """Repeat the private action, actor, grant and deadline checks at first effect."""
    r = fields(job.request, "action scope arguments v1 previous nonce manual until")
    scope, action, c = r["scope"], r["action"], flow["control"]
    a = fields(job.approval, "request actor issuer method decision issued_at expires_at evidence")
    ack = fields(job.accepted, "request approval actor operation at")
    public = scope.get("lane") == PUBLIC
    require(action in ACTIONS and action in policy["actions"] and r["manual"] is False
            and policy["mode"] == (PUBLIC if public else "private-rehearsal")
            and policy["decision"] == a["decision"] == "authorize"
            and policy["post_merge"] == POST_GRANT and set(POST) <= set(policy["actions"])
            and "independent-site-check" in policy["actions"]
            and policy["method"] == a["method"] == "policy"
            and digest(a["actor"]) == c["field_actors"][action] == ack["actor"]
            and digest(a["issuer"]) == flow["authority"] == policy["issuer"] != a["actor"]
            and policy["order"] == scope["anchor"] and policy["target"] == flow["intent"]["target"]
            and policy["local"] == c["local"] and digest(a["evidence"]) and digest(ack["operation"])
            and type(policy["issued_at"]) is type(policy["expires_at"]) is int
            and 0 < policy["issued_at"] < policy["expires_at"] <= policy["issued_at"] + 86400
            and ack["request"] == a["request"] == fingerprint(r)
            and ack["approval"] == sha256(wire(a)), "wrong-isolated-approval")
    for k in ("nonce", "previous"):
        digest(r[k])
    require(type(a["issued_at"]) is type(a["expires_at"]) is type(ack["at"]) is type(now) is int
            and policy["issued_at"] <= a["issued_at"] <= ack["at"] <= now < a["expires_at"]
            <= min(policy["expires_at"], a["issued_at"] + MAX_AGE)
            and (type(r["until"]) is int and now < r["until"] if action in ("provision", "promote")
                 else r["until"] is None), "expired-isolated-approval")


def validate_scope(job, flow, policy):
    r, scope = job.request, job.request["scope"]
    action, args, control, intent = r["action"], r["arguments"], flow["control"], flow["intent"]
    public = flow["lane"] == PUBLIC
    require(flow["before"] is None and flow["lane"] == scope["lane"] and flow["lane"] in ("private", PUBLIC)
            and all(scope[k] == flow[k] for k in ("version", "source", "id", "node", "scm",
                                                 "authority", "release", "main"))
            and scope["control"] == fingerprint(control) and scope["target"] == intent["target"]
            and scope["base"] == intent["base"] and type(scope["attempt"]) is int
            and 0 <= scope["attempt"] <= control["repairs"], "wrong-isolated-scope")
    for k in ("scm", "main", "source"):
        require(policy[k] == flow[k], "wrong-isolated-grant")
    for k in ("repository_id", "owner_id", "github_actor", "default", "branch", "integration", "protection"):
        require(policy[k] == control[k], "wrong-isolated-grant")
    site = {key: control[key] for key in ("local", "field", "capacity")}
    if action in EARLY:
        expected = dict(local=control["local"], target=intent["target"], previous_release=intent["previous_release"],
                        required=site["capacity"])
        if action == "provision":
            expected.update(preflight=digest(args["preflight"]))
        if public:
            expected.update(baseline=args["baseline"])
        require(r["v1"] is None and "start" not in scope and scope["attempt"] == 0
                and canonical(args) == canonical(expected), "wrong-isolated-preflight")
        return
    digest(r["v1"])
    for k in ("start", "provision", "round", "suite", "environment", "fixture"):
        digest(scope[k])
    require(scope["site"] == site and scope["round"] == policy["rounds"][scope["attempt"]]
            and scope["environment"] != scope["fixture"], "wrong-isolated-round")
    commit(scope["candidate"])
    commit(scope["tree"])
    if action == "build":
        fields(args, "implementation repository")
        require(digest(args["implementation"]) and args["repository"] == scope["target"]["repository"],
                "wrong-isolated-build")
        return
    if action == "inspect-artifact":
        digest(fields(args, "build")["build"])
        return
    keys = ("order", "image", "artifact", "build", "index", "build_id")
    require(len({digest(scope[k]) for k in keys}) == len(keys), "ambiguous-isolated-build")
    if action == "observe":
        require(args == {"challenge": scope["start"]}, "wrong-field-challenge")
        return
    if action == "verify-local":
        fields(args, "plan site after")
        require(digest(args["plan"]) and args["site"] == fingerprint(site)
                and type(args["after"]) is int and 0 < args["after"] <= job.accepted["at"], "wrong-field-plan")
        return
    digest(scope["local_verification"])
    if action in POST:
        from delivery.promotion import subject
        fields(args, "subject " + POST[action] + (" baseline" if public and action in WITH_BASELINE else ""))
        refs = ("application", "pr", "pr_ci", "merge", "main_receipt", "main_ci")
        require(canonical(args["subject"]) == canonical(subject(scope))
                and commit(scope["integrated"]) != scope["candidate"]
                and type(scope["number"]) is int and scope["number"] > 0
                and len({digest(scope[k]) for k in (*keys, *refs)}) == len(keys) + len(refs),
                "wrong-promotion-subject")
        for key in POST[action].split():
            if key == "previous_release":
                require(args[key] == intent[key], "wrong-rollback-release")
            else:
                digest(args[key])
        return
    extra = {"assign": "", "measure": " instance token executor assignment", "resume-read": " stopped"}[action]
    fields(args, "case step mode" + extra)
    require(identifier(args["case"]) and identifier(args["step"]) and args["mode"] in ("read", "write"),
            "wrong-isolated-claim")


def executor(adapter, slot, bindings):
    probes = program(bindings)
    require(slot == "candidate" or all(name in READS and params.get("abort") is None
                                       for name, params in probes.values()), "read-only-isolated-slot")
    return fingerprint(dict(adapter=adapter, slot=slot, bindings=bindings))


def baseline_read(name, args, prepared):
    if prepared:
        return name == "browser.entry" and args.get("number") == 2
    return name in BASELINE_READS and name != "browser.entry" and not args


def baseline_plan(config, actors, old, platform):
    """Only the single frozen candidate step can also run in each comparison phase."""
    inputs = config["inputs"]
    if "reproduce" not in inputs["previous"]:
        require(old["commit"] != RED["commit"] and old["tag"] != RED["version"], "missing-baseline-authority")
        return None
    require(set(inputs) == {"previous"} and old["tag"] == RED["version"]
            and old["commit"] == RED["commit"] and platform == "linux/arm64", "wrong-red-predecessor")
    plan = fields(inputs["previous"]["reproduce"], "origin storage")
    require(plan["origin"] == RED and plan["storage"] in ("local-daemon", "local-oci"),
            "wrong-red-origin")
    bindings = config["bindings"]["red"]
    frozen = executor(config["adapter"], "candidate", config["bindings"]["candidate"])
    require(len(bindings) == 1 and bindings[0] in config["bindings"]["candidate"]
            and all(baseline_read(name, args, "prepare" in config) for name, args in program(bindings).values()),
            "unsupported-baseline-read")
    return dict(plan, **{a: dict(actor=digest(actors[a]), executor=frozen) for a in BASELINE_ACTIONS})


def validated(config, site, actors, root):
    """Read-only validation. P0 authenticates the external identities and the original grant."""
    base = validate_inputs(config, site, actors, root)
    require(canonical(frozen(root / "field.json", site["field"])) == canonical(config), "wrong-isolated-field")
    return base


def promoted_reads(bindings):
    """Only the existing non-mutating directory programs without controlled faults."""
    probes = program(bindings)
    require(all(name in READS and args.get("number") in (1, 2, 5, 6, 7, 8, 9, 10, 11, 21, 22, 24, 25, 26, 27, 28, 29)
                and args.get("abort") is None for name, args in probes.values()), "unsupported-promoted-read")
    return probes


def validate_inputs(config, site, actors, root, *, readback=False):
    """Structural checks shared by the in-memory compiler and the issued field path."""
    from delivery.local_acceptance import capacity, local_target
    fields(site, "local field capacity")
    local_target(site["local"])
    capacity(site["capacity"], site["capacity"])
    roles = fields(actors, " ".join(ACTIONS))
    for role in roles.values():
        digest(role)
    for a, b in INDEPENDENT:
        require(roles[a] != roles[b], "isolated-role-conflict")
    fields(config, "version adapter clients limits inputs bindings custody "
           + ("prepare" if "prepare" in config else "engine backing helpers"))
    require(type(config["version"]) is int and config["version"] == 2, "wrong-isolated-field")
    custody = fields(config["custody"], "root location actors")
    # Only the independent recompiler of an existing installation is read-only.
    # Initial compilation, issued validation and every FieldJob still require write access.
    access = os.R_OK | os.X_OK if readback else os.R_OK | os.X_OK | os.W_OK
    require(root == Path(custody["root"]) and root.is_absolute() and root.resolve(strict=True) == root
            and not root.is_relative_to(ROOT.parent.parent) and directory(root) == custody["location"]
            and os.access(root, access) and custody["actors"] == fingerprint(actors),
            "wrong-isolated-custody")
    bindings = fields(config["bindings"], "red candidate promoted")
    executors = {k: executor(config["adapter"], k, v) for k, v in bindings.items()}
    fields(config["inputs"], "previous", "red")
    if "prepare" in config:
        from .preparation import validate_plan
        promoted_reads(bindings["promoted"])
        validate_plan(config, site["capacity"])
        if "egress" in config["prepare"]:
            from .egress import validate
            validate(config["prepare"]["egress"], roles["preflight"])
        directory_contract(bindings["candidate"])
        return dict(workspace=sha256(os.fsencode(root)), local=site["local"], clients=config["clients"],
                    limits=config["limits"], adapter=config["adapter"], executors=executors)
    require(all("number" not in args for plans in bindings.values() for _, args in program(plans).values()),
            "dedicated-profile-required")
    if "reproduce" in config["inputs"]["previous"]:
        require(set(config["clients"]) == {"docker", "colima", "compose", "buildx"}, "missing-docker-plugins")
        directory_contract(bindings["candidate"])
    backing = fields(config["backing"], "root data identity")
    return dict(workspace=sha256(os.fsencode(root)), local=site["local"], engine=config["engine"],
                clients=config["clients"], backing=backing["identity"], helpers=config["helpers"],
                limits=config["limits"], adapter=config["adapter"], executors=executors)


def check_lane(flow, config):
    # Older orders stay on their original tool. A new public call cannot select a pre-existing daemon.
    require((flow["lane"] == PUBLIC) == ("prepare" in config), "dedicated-profile-required")


def originals(root, flow, config, platform):
    from .artifact import pinned_original
    from .resources import previous_configuration
    from .store import folder, read
    previous = flow["intent"]["previous_release"]
    old = fields(frozen(root / "previous.json", previous["evidence"]),
                 "version target commit image revision tag configuration")
    require(type(old["version"]) is int and old["version"] == 1
            and platform_tag(old["tag"]) and old["tag"] != flow["release"] and identifier(old["revision"])
            and digest(old["configuration"]) and all(old[k] == previous[k] for k in ("commit", "target", "image"))
            and RED["commit"] != flow["main"], "wrong-isolated-predecessor")
    inputs = config["inputs"]
    plan = baseline_plan(config, flow["control"]["field_actors"], old, platform)
    require(bool(plan) == (flow["lane"] == PUBLIC), "wrong-baseline-lane")
    if "prepare" in config:
        from .preparation import recovery
        from .intake import verify_freeze
        verify_freeze(config["prepare"], flow)
        image = inputs["previous"]
        require(plan and plan["storage"] == "local-oci" and image["child"] == previous["image"]
                and sha256(recovery(config, flow["control"]["local"])) == old["configuration"],
                "wrong-recovery-configuration")
        # Only issuer-pinned identifiers exist before preflight. Config and executable are measured later.
        artifact = dict(commit=RED["commit"], index=image["index"], images={platform: image["child"]})
        return dict(previous=dict(artifact=artifact, version=RED["version"], reproduce=plan,
                                  origin=dict(previous=previous["evidence"], preview=RED),
                                  configuration=old["configuration"]))
    result, used = {}, {RED["record"], previous["evidence"], old["configuration"]}
    for slot, image in inputs.items():
        fields(image, "index child config binary source" + (" origin" if slot == "red" else ""),
               "reproduce" if slot == "previous" else "")
        if slot == "red":
            require(image["origin"] == RED, "wrong-red-origin")
            version, oid = RED["version"], RED["commit"]
        else:
            require(image["child"] == previous["image"], "wrong-previous-image")
            version, oid = old["tag"], previous["commit"]
        pins = {digest(image[k]) for k in ("source", "index", "child", "config", "binary")}
        require(len(pins) == 5 and used.isdisjoint(pins), "ambiguous-original-image")
        used.update(pins)
        artifact = dict(commit=oid, index=image["index"], images={platform: image["child"]})
        origin = RED if slot == "red" else previous["evidence"]
        if plan:
            origin = dict(previous=previous["evidence"], preview=RED)
        result[slot] = dict(artifact=artifact, version=version, binary=image["binary"],
                            config=image["config"], source=image["source"], origin=origin)
        if plan:
            result[slot]["reproduce"] = plan
            result[slot]["configuration"] = old["configuration"]
            supplied = read(folder(root / "field-inputs") / "previous.configuration")
            require(sha256(supplied) == old["configuration"]
                    and supplied == wire(previous_configuration(config, flow["control"]["local"], result[slot])),
                    "wrong-recovery-configuration")
        result[slot]["media"] = pinned_original(root, slot, result[slot], platform,
                                                config["limits"]["images"][slot]["packed"])
    return result


def public_baseline(flow, config, original):
    """Project only the frozen identifiers. Never consult the expected value or a private review."""
    if flow["lane"] != PUBLIC:
        return None
    red = flow["control"]["red"]
    item, = config["bindings"]["red"]
    artifact = original["artifact"]
    require(red["index"] == artifact["index"] and all(red[k] == item[k] for k in ("case", "step")),
            "wrong-red-comparison")
    return dict(run=RED["run"], job=RED["job"], tag=RED["version"], commit=RED["commit"],
                platform="linux/arm64", image=artifact["images"]["linux/arm64"], index=red["index"],
                executor=original["reproduce"]["provision"]["executor"], case=red["case"], step=red["step"],
                configuration=original["configuration"])


class Scope:
    """P0 owns the authenticated caller, queued request, dispatch log and GitHub identity."""

    def __init__(self, job):
        from delivery.private_order import verify_grant
        self.job = job
        root = job.root
        directory(root)
        require(root.is_absolute() and root.resolve(strict=True) == root
                and not root.is_relative_to(job.repo.resolve(strict=True)), "wrong-isolated-private-root")
        self.scope = scope = job.request["scope"]
        self.flow = flow = frozen(root / "flow.json", scope["anchor"])
        self.policy = policy = frozen(root / "grant.json", scope["grant"])
        self.action, self.args = job.request["action"], job.request["arguments"]
        permit(job, flow, policy, job.accepted["at"])
        verify_grant(policy, flow, scope["anchor"])
        validate_scope(job, flow, policy)
        c, intent = flow["control"], validate_order(flow["intent"], starting=True)
        self.site = {key: c[key] for key in ("local", "field", "capacity")}
        self.config = config = job.config
        check_lane(flow, config)
        base = validated(config, self.site, c["field_actors"], root)
        name, t = c["local"]["name"], intent["target"]
        require(t == dict(context=name, namespace=name, workload="ae", container="app",
                          repository="ae-p1.invalid/" + name, platform=t["platform"])
                and flow["workspace"] == base["workspace"], "wrong-isolated-target")
        self.bindings = config["bindings"]
        self.plan = config.get("prepare")
        if self.plan:
            require(self.action != "resume-read", "non-replayable")
            from .preparation import recovery
            self.intake = root / "field" / ("public-" + scope["anchor"][7:])
            self.recovery = recovery(config, c["local"])
            self.paths = None
        else:
            self.paths = {k: config["backing"][k] for k in ("root", "data")}
        self.base = dict(base, anchor=scope["anchor"], platform=t["platform"])
        check_target(self.base)
        self.refs = planned(flow)
        self.originals = originals(root, flow, config, t["platform"])
        self.baseline = public_baseline(flow, config, self.originals["previous"])
        if self.baseline is not None:
            if self.action in WITH_BASELINE:
                require(canonical(self.args["baseline"]) == canonical(self.baseline), "wrong-red-comparison")
            # Do not pass the controller's defect predicate to the measurement code.
            self.flow = dict(flow, control={k: v for k, v in c.items() if k != "red"})
        issued(job)

    def subject(self, slot):
        require(slot in SLOTS, "wrong-isolated-slot")
        s = dict(self.base, slot=slot, refs=self.refs, repo=digest(self.scope["repo"]), red=RED["commit"])
        if slot in ("previous", "red"):
            require(slot in self.originals, "missing-original-image")
            proof = self.originals[slot]
            return dict(s, commit=proof["artifact"]["commit"], version=proof["version"])
        return dict(s, start=self.scope["start"], commit=self.scope["candidate"], tree=self.scope["tree"])
