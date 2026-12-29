"""Independent checks on preparation, host confinement and policy originals."""
import base64
import os
import re
import time
from types import SimpleNamespace

from delivery import private_order, public_order as public
from delivery.common import canonical, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import wire
from delivery.peers import session
from delivery.private_order import natural
from .sources import BOUNDARY, POLICY

ROLES = (*private_order.REVIEWERS, "judge")
# Effective per-principal rights in the order, not Unix file permission bits or a model prompt.
# Each role's output is a *different* write-once report. Capabilities never include shell commands.
RIGHTS = {
    "implementation": {"input", "source", "change", "report"},
    "first": {"input", "source", "report"},
    "second": {"input", "source", "report"},
    "validator": {"input", "source", "measurements", "report"},
    "judge": {"input", "source", "sealed-reviews", "validation", "report"},
    "coordinator": {"prepare", "own-binding", "launch-controller"},
    "controller": {"order", "journals", "authorized-request"},
    "executor": {"operation", "own-original"},
    "authority": {"policy", "verify-original", "seal"},
    "custodian": {"archive", "origin", "register"},
}
PROBES = set().union(*RIGHTS.values(), {"other-report", "sign", "user-data", "settings", "unscoped-write"})


def own_session():
    return "orca_session_id:" + session(os.environ.get("ORCA_AGENT_SESSION_ID"))


def admission(ports, origin, location):
    """The authority resolves the exact answer(s), limits and accepted tool from its own records."""
    from . import native, seed
    value = ports.ask("admit", dict(key=origin["key"]))
    require(value["coordinator"] == own_session(), "coordinator-only")
    # Verify the approved program before the first repository read on this path.
    native.program(SimpleNamespace(config=value), "git")
    return verify_admission(value, origin, location, seed.inspect_source(red_source=ports.red_source))


def verify_admission(value, origin, location, pin):
    """Also callable independently by the policy. It must not run as the coordinator."""
    fields(value, "origin boundary location pin coordinator binding binaries github_actor owner_id "
                  "protection repairs models recipe issued_at through", "proxy goal")
    require(canonical(value["origin"]) == canonical(origin) and canonical(value["boundary"]) == canonical(BOUNDARY)
            and value["location"] == location and canonical(value["pin"]) == canonical(pin),
            "unapproved-intake-or-version")
    require(value["coordinator"] == "orca_session_id:" + session(value["coordinator"]), "coordinator-only")
    if "proxy" in value:
        digest(value["proxy"])
    if "goal" in value:
        digest(value["goal"])
        require(value["binding"] is not None, "missing-native-binding")
    if value["binding"] is not None:
        binding(value["binding"])
    if "directive" in origin:
        from .origin import binding as checked_origin
        reserved = checked_origin(origin)["reserved"]
        require(value.get("goal") == origin["goal"] and value["binaries"]["orca"] == origin["orca"]
                and fingerprint(value["coordinator"]) not in reserved
                and fingerprint(value["binding"]["id"]) not in reserved, "unapproved-intake-or-version")
    for key in ("github_actor", "owner_id"):
        natural(value[key])
    require(value["protection"] in ("public-exclusive", "server")
            and type(value["repairs"]) is int and 0 <= value["repairs"] <= 2
            and digest(value["recipe"]), "unapproved-intake-limits")
    for expected in fields(value["binaries"], "orca git gh").values():
        digest(expected)
    options = value["models"]
    require(type(options) is list and 4 <= len(options) <= 64, "no-distinct-models")
    for row in options:
        fields(row, "agent model effort")
        require(row["agent"] in ("codex", "claude") and all(
                re.fullmatch("[a-z0-9][a-z0-9._-]*", identifier(row[k]))
                and row[k] not in ("default", "unknown", "auto") for k in ("model", "effort")),
                "invalid-model-selection")
    require(len({row["model"] for row in options}) >= 4, "no-distinct-models")
    require(origin["last"] <= natural(value["issued_at"]) * 1000
            and value["issued_at"] <= int(time.time()) < natural(value["through"]), "expired-preparation")
    return value


def binding(value):
    fields(value, "id consumer_generation")
    require(re.fullmatch(r"run_[a-z0-9_-]+", identifier(value["id"]))
            and natural(value["consumer_generation"]), "wrong-orca-run")
    return value


def guard(ports, permit, *, placements=None):
    """Recheck a scoped authorization and active host probes before exposing a single effect.

    The externally trusted monitor must enforce revocation at each action, including after exec/fork.
    Merely doing this check before starting a long controller would leave an unguarded interval.
    """
    origin = permit["origin"]
    require(own_session() == permit["coordinator"], "coordinator-only")
    ports.current(origin)
    query = dict(key=origin["key"], permit=fingerprint(permit), pid=os.getpid(), workers=placements)
    evidence = ports.ask("guard", query)
    return verify_guard(permit, query, evidence, commission=getattr(ports, "commission", None))


def verify_guard(permit, query, evidence, *, commission=None):
    if commission is not None:
        # Both the coordinator and the independent policy re-read the protected observation.
        require(query["permit"] == fingerprint(permit) and commission.binding == permit["binding"]
                and canonical(commission.guard(query)) == canonical(evidence), "host-confinement-unproven")
        return evidence
    fields(evidence, "scope at through mechanism coordinator dispatch exclusive observed profiles")
    require(evidence["scope"] == fingerprint(query) and evidence["coordinator"] == permit["coordinator"]
            and evidence["dispatch"] is None and evidence["exclusive"] is True, "not-exclusive-coordinator")
    now = int(time.time())
    require(max(permit["issued_at"], now - 60) <= natural(evidence["at"]) <= now < permit["through"]
            <= natural(evidence["through"]), "stale-host-evidence")
    require(evidence["mechanism"] == "host-enforced-capabilities", "host-confinement-unproven")
    observed = fields(evidence["observed"], "coordinator-launch binding-lock confinement deny-after-revoke "
                     "fork-exec-guard archive-before-effect blind-before-release registry-lock")
    retained = {digest(row) for row in observed.values()}
    require(len(retained) == len(observed), "reused-host-probe")
    profiles = fields(evidence["profiles"], " ".join(RIGHTS))
    principals = set()
    for role, allowed in RIGHTS.items():
        profile = fields(profiles[role], "principal domain checks")
        require(digest(profile["principal"]) not in principals and digest(profile["domain"]) not in retained,
                "shared-host-domain")
        principals.add(profile["principal"])
        retained.add(profile["domain"])
        for capability, result in fields(profile["checks"], " ".join(PROBES)).items():
            fields(result, "scope outcome kernel_event")
            expected = [evidence["scope"], role, profile["principal"], profile["domain"], capability]
            require(result["scope"] == fingerprint(expected)
                    and result["outcome"] == ("allowed" if capability in allowed else "denied")
                    and digest(result["kernel_event"]) not in retained, "unsafe-effective-capability")
            retained.add(result["kernel_event"])
    return evidence


def scope(order):
    c = order["control"]
    return dict(order=sha256(wire(order)), scm=order["scm"], source=order["source"],
                target=order["intent"]["target"], main=order["main"], local=c["local"],
                **{k: c[k] for k in private_order.BRANCH_SCOPE})


def decision(permit, order, isolation, issuer, at, rounds):
    """Reconstruct the only signable bytes. The independent policy chooses at and random rounds.

    The signing service calls this on its own independently reconstructed order and investigation.
    The coordinator calls it again to compare the returned bytes. Neither can sign in this module.
    """
    c = order["control"]
    require(canonical(permit["boundary"]) == canonical(BOUNDARY)
            and permit["pin"]["source"] == order["source"]
            and c["default"]["commit"] == order["source"]["commit"]
            and permit.get("proxy") == c.get("proxy")
            and all(canonical(permit[k]) == canonical(c[k]) for k in
                    ("coordinator", "owner_id", "github_actor", "binaries", "protection", "repairs"))
            and all({k: row[k] for k in ("agent", "model", "effort")} in permit["models"]
                    for row in c["workers"].values())
            and (permit["binding"] is None or permit["binding"] ==
                 dict(id=c["run"], consumer_generation=c["generation"]))
            and c["budget"]["workflow"] == permit["pin"]["workflow"]
            and order["authority"] == digest(issuer) and order["lane"] == public.LANE,
            "policy-input-drift")
    private_order.validate_control(c, order["scm"], public=True)
    required = private_order.ACTIONS - ({"resume-read"} if c["repairs"] else {"repair", "resume-read"})
    grant = dict(scope(order), version=2, mode=public.LANE, issuer=issuer, method="policy", decision="authorize",
                 issued_at=natural(at), expires_at=min(permit["through"], isolation["expires_at"]),
                 actions=sorted(required), rounds=rounds, isolation=sha256(wire(isolation)),
                 post_merge=BOUNDARY["post_merge"])
    require(permit["issued_at"] <= at < permit["through"], "expired-preparation")
    private_order.verify_grant(grant, order, grant["order"])
    private_order.verify_isolation(isolation, grant)
    # Apply the controller's separation check before the key holder is asked to sign.
    scope_owner = SimpleNamespace(config=c, anchor=grant["order"])
    principals = {private_order.PrivateOrder.actor(scope_owner, action) for action in required}
    principals.add(fingerprint(session(c["coordinator"])))
    require(principals.isdisjoint((issuer, isolation["inspector"])), "non-independent-actor")
    return grant


def approved(ports, permit, order, isolation, response, *, live):
    fields(response, "grant signature")
    grant = response["grant"]
    raw = wire(grant)
    signature = base64.b64decode(response["signature"], validate=True)
    ports.verify(POLICY, "grant", raw, signature)
    expected = decision(permit, order, isolation, ports.keys[POLICY], grant["issued_at"], grant["rounds"])
    require(raw == wire(expected), "changed-signed-policy")
    if live:
        now = int(time.time())
        require(grant["issued_at"] <= now < grant["expires_at"], "expired-private-grant")
    return {"grant.json": raw, "grant.sig": signature}
