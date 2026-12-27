"""Deliberately non-admissible in-memory samples, never imported from ae-intake."""
import time
import sys
from pathlib import Path
from unittest.mock import patch

from delivery import public_order as public
from delivery.billing import WORKFLOW
from delivery.common import Blocked, fingerprint as h, sha256, require
from delivery.flow import directory, frame, raw_file, wire
from delivery.private_order import folder
from intake import continuity, investigation as survey, policy, issuer, keeper, monitor, site_custody
from intake.sources import BOUNDARY, ISSUERS, POLICY

CALLER = "orca_session_id:30000000-0000-4000-8000-000000000000"
BOUND = dict(id="run_example", consumer_generation=3)


def coverage(scope, principal, proof, limits, home, vault):
    return dict(key=proof["key"], scope=scope, mandate=issuer.mandate(proof),
                principal=principal, holder=continuity.holder(limits),
                home=directory(home), archive=directory(vault), at=limits["issued_at"],
                through=limits["through"], coverage=h("offline-coverage"), exclusive=h("offline-fence"),
                append_only=h("offline-archive"), prior=dict(state="unused"))


def catalog(source, *, retain=False):
    """Use P1's own synthetic input family. Never provide a plan, grant or future result."""
    with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "test"), *sys.path]):
        from test_delivery_isolated_intake import sample
        data = sample(source, "c" * 40, retain=retain)["originals"]
    template = frame(data.pop("plan.json"))
    c = template["control"]
    settings = dict(node=template["order"]["node"], paths=["frontend/src/page.ts"],
                    capacity=c["capacity"], field_actors=c["field_actors"],
                    **{k: template[k] for k in ("clients", "limits", "vm", "bounds", "operations")})
    index = settings["bounds"]["previous_index"].encode()
    manifest = settings["bounds"]["manifests"]["previous"].encode()
    recipe = dict(version=1, source=source, settings=settings,
                  references={k: sha256(v) for k, v in data.items()})
    return recipe, {"field-" + sha256(v)[7:]: v for v in (*data.values(), index, manifest)}


def host(query, until):
    profiles = {}
    for role, allowed in policy.RIGHTS.items():
        principal, domain = h([role, "principal"]), h([role, "domain"])
        checks = {cap: dict(scope=h([h(query), role, principal, domain, cap]),
                            outcome="allowed" if cap in allowed else "denied",
                            kernel_event=h([role, cap])) for cap in policy.PROBES}
        profiles[role] = dict(principal=principal, domain=domain, checks=checks)
    observed = {name: h(name) for name in ("coordinator-launch binding-lock confinement deny-after-revoke "
                "fork-exec-guard archive-before-effect blind-before-release registry-lock").split()}
    return dict(scope=h(query), at=int(time.time()), through=until, mechanism="host-enforced-capabilities",
                coordinator=CALLER, dispatch=None, exclusive=True, observed=observed, profiles=profiles)


def receiver_write(at, *, platform):
    label = "notification" if platform else "public-event-record"
    behavior = dict(effective_since=at - 1, configuration=h([label, "config"]), payload="public-pr-metadata",
                    writes=[label], business_writes=[], follow_ups=[], other_events=[])
    fees = dict(account=h(label), tariff=h(["plan", label]), additional_microusd=0, paid_actions=[])
    return dict(mode="platform-notification" if platform else "passive-retention",
                receiver="github.com" if platform else h("existing-receiver"),
                purpose="notify-subscribers" if platform else "public-pr-statistics",
                events=["pull_request.opened", "pull_request.closed-merged"],
                behavior=dict(source="github.com" if platform else "receiver-policy",
                              reference=label + "-configuration", facts=behavior),
                cost=dict(source="billing", reference=label + "-billing", facts=fees))


def independent(subject, inspector, through, *, checked=None):
    if checked is None:
        checked = int(time.time())
    branches = {}
    for k in ("branch", "integration"):
        ref = "refs/heads/" + subject[k]
        reservation = h([ref, "lease"])
        checks = {}
        for kind in survey.RACES:
            scope = h([subject["repository_id"], subject["order"], subject["github_actor"],
                       ref, checked, through, reservation, kind])
            checks[kind] = dict(scope=scope, source="pending-at-reservation" if kind == "inflight"
                                else "managed-ref-lease", conflicts=0, evidence=h([scope, "observed"]))
        branches[subject[k]] = dict(ref=ref, since=checked, through=through, reservation=reservation, checks=checks)
    idle = dict(repository_id=public.REPOSITORY_ID, order=subject["order"],
                actor=subject["github_actor"], branches=branches)
    app = dict(workflows=[dict(path=WORKFLOW, id=15, state="active")], hooks=[], applications=[dict(id=87)],
               organization_hooks=[], receivers={k: {} for k in survey.GROUPS},
               inventory_evidence={k: h(k) for k in survey.GROUPS})
    app["receivers"]["applications"]["87"] = dict(matched=["push"], handling="subscription-read",
        evidence=h("classification"), through=through, actions=[], shared_writes=False, disclosure=False,
        cost_microusd=0, retention=None)
    app["receivers"]["platform"] = dict(notifications=receiver_write(checked, platform=True))
    costs = dict(owner_id=subject["owner_id"], repository_id=public.REPOSITORY_ID, runner="ubuntu-latest",
                 visibility="public", units={k: dict(basis="free", additional_microusd=0,
                 through=through, evidence=h(["cost", k])) for k in survey.COSTS})
    facts = dict(idle=idle, applications=app, billing=costs)
    return dict(scope=h(subject), inspector=inspector, checked_at=checked, through=through,
                records={k: dict(reference="sample-" + k, capture=h([k, "capture"]), at=checked,
                                 facts=v) for k, v in facts.items()})


def workers():
    return {name: dict(worktree=f"example::/sample/worktree-{i}",
                       instance=f"10000000-0000-4000-8000-00000000000{i}",
                       agent="codex", model=f"model-{i}", effort="high")
            for i, name in enumerate(policy.ROLES)}


class Simulated:
    def __init__(self, home, pin, recipe):
        self.proofs, self.calls, self.actions = [], [], []
        self.home, self.root = home, home.parent / "trust"
        self.export_path = home.parent / "source-record"
        self.red_source = None
        self.vault = folder(home.parent / "protected-archive")
        self.authority = folder(home.parent / "protected-policy")
        self.inspector = folder(home.parent / "protected-inspector")
        self.signers = self.root / POLICY
        self.keys = {k: h(["key", k]) for k in ISSUERS}
        self.scope = h("scope")
        self.subjects = dict(self.keys, coordinator=h("synthetic-coordinator"))
        self.storage = dict(home=directory(home), monitor=directory(self.vault))
        self.origin = dict(key=h("synthetic-delegation"), last=(int(time.time()) - 10) * 1000)
        self.revoked = False
        self.now = int(time.time())
        self.permit = dict(origin=self.origin, boundary=BOUNDARY, location=directory(home),
                           pin=pin, coordinator=CALLER, binding=BOUND, owner_id=2, github_actor=3,
                           protection="public-exclusive", repairs=1, models=[
                               dict(agent=row["agent"], model=row["model"], effort=row["effort"])
                               for row in workers().values()],
                           binaries={name: h(name) for name in ("orca", "gh", "git")},
                           recipe=recipe, issued_at=self.now - 1, through=self.now + 3600)
        slot = self.origin["key"][7:]
        self.path = home / "custody" / slot
        self.order = home / "r"
        self.snapshot = None
        self.lose = None
        self.recovered = None
        self.previous = None
        self.inspection = None
        self.certificate = coverage(h("scope"), self.keys["monitor"], self.origin, self.permit, home, self.vault)

    def branches(self, subject):
        assert self.inspection is None
        self.inspection = independent(subject, self.keys["inspector"], self.permit["through"])
        return dict(self.inspection["records"]["idle"], through=self.permit["through"])

    def receivers(self, subject, workflows, hooks):
        assert self.inspection["scope"] == h(subject)
        return dict(self.inspection["records"]["applications"], through=self.permit["through"])

    def billing(self, subject):
        assert self.inspection["scope"] == h(subject)
        return dict(self.inspection["records"]["billing"], through=self.permit["through"])

    def recheck(self, subject, report):
        assert self.inspection["scope"] == h(subject) == report["scope"]
        assert self.inspection["records"] == report["records"]

    def read(self, source):
        return self.origin

    def authorize_local(self, role, *, home=None, archive=None):
        assert (role == "coordinator" and home == self.home or
                role == "monitor" and archive == self.vault and home in (None, self.home))

    def current(self, record):
        require(not self.revoked and record == self.origin, "revoked-or-changed-delegation")

    def current_site(self, permit, site):
        if hasattr(self, "custodian"):
            require(site == h(self.custodian.record), "changed-site-custody")
        else:
            assert site == h("synthetic-registry")

    def verify(self, role, kind, raw, signature):
        require(role == POLICY and kind == "grant" and signature == b"test-only-no-signature",
                "unverified-intake-original")

    def sign_reserved(self, key):
        assert key == self.origin["key"]
        assert frame(raw_file(self.authority / key[7:] / "grant.json"))["method"] == "policy"
        self.actions.append("grant")
        return b"test-only-no-signature"

    def ask(self, verb, query, *, next_at=None):
        self.calls.append((verb, query))
        if verb == "site-precheck":
            if not hasattr(self, "custodian"):  # registry-only unit fixtures have no P1 files
                return dict(site=h("synthetic-registry"))
            return site_custody.precheck(monitor.Monitor(self, None, self.home, self.vault), self.permit)
        if verb == "site-bind":
            saved = keeper.registry(self.vault, query["key"], contents=True)
            service = monitor.Monitor(self, None, self.home, self.vault)
            service.check_window = lambda permit: self.current(permit["origin"])
            return site_custody.evidence(self, self.vault, saved, issuing=service, next_at=next_at)
        if verb == "admit":
            return self.permit
        if verb == "guard":
            return host(query, self.permit["through"])
        if verb == "retain":
            result = keeper.retain(query, vault=self.vault, home=self.home, keys=self.keys, permit=self.permit)
            if self.lose == "retain":
                self.lose = None
                raise Blocked("lost-retain")
            return result
        if verb == "inspect":
            return survey.collect(query, permit=self.permit, archive=self.inspector, observer=self,
                                  inspector=self.keys["inspector"])
        if verb == "lookup":
            if query["kind"] == "site":
                saved = keeper.registry(self.vault, query["key"], contents=True)
                return site_custody.evidence(self, self.vault, saved)
            if query["kind"] == "history":
                return continuity.inspect(self.home, self.vault, self.certificate)
            if query["kind"] == "field":
                key = query["key"]
                saved = keeper.registry(self.vault, key, contents=True)
                target = monitor.Monitor(self, None, self.home, self.vault)
                target.placements = lambda permit, workers: BOUND if workers == self.placements else None
                return target.field(key, saved, self.permit)
            if query["kind"] == "authorization":
                return keeper.authorization(self, self.vault, self.origin["key"])
            if query["kind"] == "registry":
                if self.previous:
                    return dict(head=self.previous)
                return keeper.registry(self.vault, query["key"])
            if query["kind"] == "original":
                if self.lose == "issue":
                    return issuer.original(query, archive=self.authority, ports=self, permit=self.permit)
                return dict(operation=query["operation"], outcome="done" if self.recovered is not None else "unknown",
                            original=self.recovered)
            if query["kind"] == "checkpoint":
                return dict(snapshot=self.snapshot)
            if query["kind"] == "interruption":
                return self.interruption
            if query["kind"] == "preparation":
                facts = dict(key=self.origin["key"], permit=h(self.permit), pid=1000, workers=self.placements)
                return dict(claim=sha256(raw_file(self.path / "claim")), order=directory(self.order),
                            site=self.ask("lookup", dict(key=query["key"], kind="site")),
                            head=keeper.registry(self.vault, self.origin["key"])["head"],
                            checkout=directory(self.home / ("checkout-" + self.origin["key"][7:])),
                            binding=BOUND, workers=self.placements, pid=1000,
                            guard=host(facts, self.permit["through"]), phase="reserved-for-issue")
        if verb == "issue":
            assert query == dict(key=self.origin["key"])
            response = issuer.issue(query, archive=self.authority, ports=self, home=self.home,
                                    permit=self.permit, holder=self)
            if self.lose == verb:
                raise Blocked("lost-issue")
            return response
        raise AssertionError(verb)
