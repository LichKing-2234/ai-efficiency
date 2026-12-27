"""Independent policy implementation. No executor CLI or general signing operation.

The restricted issuer invokes issue only for the first, independently reserved consumption key.
Its only client argument is that key. The other values are resolved inside its own trust domain.
No private key, generic signing operation, credential, executable or command crosses this API.
"""
import base64
import os
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from delivery.common import Blocked, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.journal import nonce
from delivery.private_order import put, sync
from . import custody, entry, goal_link, investigation, keeper, native, policy, product, seed, site_link
from .sources import BOUNDARY, POLICY, fact, outside, pin_file


def mandate(proof):
    """The original, all owner amendments and the exact, limited interpretation approved by policy."""
    return fingerprint([proof, BOUNDARY])


def rules(ports, facts, home, proof):
    """Project a previously authorized decision. A matching reply ID alone has no approval semantics."""
    values = fact(facts, "policy", "missing-policy-decision")
    if getattr(ports, "commission", None) is not None:
        # Only the custodian can enroll the public key for an existing qualified policy.
        ports.commission.recheck(values)
        require("signer" not in values, "changed-intake-trust")
        values = dict(values, signer=sha256(ports.public_anchor(POLICY)[1]))
    fields(values, "scope owner_decision signer version recipe coordinator binding binaries github_actor "
           "owner_id protection repairs models issued_at through", "proxy goal")
    require(values["scope"] == ports.scope and values["signer"] == ports.keys[POLICY]
            and digest(values["owner_decision"]) == mandate(proof), "revoked-or-changed-delegation")
    approved = {k: v for k, v in values.items() if k not in ("scope", "owner_decision", "signer")}
    return dict(approved, location=directory(home), boundary=BOUNDARY, history=fingerprint(proof))


def resolve(query, *, ports, home, facts):
    proof = ports.read(None)
    approved = rules(ports, facts, home, proof)
    for name in ("git", "gh"):
        native.program(SimpleNamespace(config=approved), name)
    return admit(query, ports=ports, home=home, origin=proof, rules=approved)


def signing_socket(ports, facts):
    # Never follow a coordinator's environment, login agent, file key or a client-provided socket.
    device = fields(fact(facts, "holder", "policy-holder-unavailable"), "scope subject signer agent")
    agent = Path(device["agent"])
    require(device["scope"] == ports.scope and device["subject"] == ports.subjects[POLICY]
            and device["signer"] == ports.keys[POLICY] and agent.is_absolute() and os.path.lexists(agent)
            and stat.S_ISSOCK(agent.lstat().st_mode) and agent.resolve(strict=True) == agent,
            "policy-holder-unavailable")
    return agent


class Holder:
    """Use only the provisioned policy agent and its one out-of-band public key. No key generation."""
    def __init__(self, ports, facts, home, archive, permit):
        self.ports, self.facts, self.home, self.archive, self.permit = ports, facts, home, archive, permit

    def sign_reserved(self, key, *, next_at=None):
        self.ports.identity(os.getpid(), POLICY)
        require(digest(key) == self.permit["origin"]["key"], "wrong-signing-domain")
        slot = self.archive / key[7:]
        directory(slot)
        intent = frame(raw_file(slot / "intent"))
        raw = raw_file(slot / "grant.json")
        grant = frame(raw)
        require(intent == dict(key=key, action="grant", inputs=dict(order=grant["order"],
                                                                    isolation=grant["isolation"]))
                and not os.path.lexists(slot / "grant.sig") and grant["method"] == "policy"
                and grant["issuer"] == self.ports.keys[POLICY], "unconfirmed-policy-reservation")
        root = custody.order_root(self.home)
        directory(root)
        order, index = (frame(raw_file(root / name)) for name in ("flow.json", "isolation.json"))
        require(raw == wire(policy.decision(self.permit, order, index, grant["issuer"], grant["issued_at"],
                                             grant["rounds"])), "unapproved-order-original")
        if getattr(self.ports, "commission", None) is not None:
            from .transient import sign_grant
            return sign_grant(self.ports, key, slot, raw, next_at=self.before_use(grant, next_at=next_at))
        public = pin_file(self.ports.signers, POLICY)[0]
        require(sha256(public) == grant["issuer"], "changed-intake-trust")
        agent = signing_socket(self.ports, self.facts)
        # Only a public key is staged. The dedicated authority must already have access to its
        # constrained signing agent. Neither agent access nor a generic signing RPC reaches intake.
        with tempfile.TemporaryDirectory(dir=slot) as folder:
            path = Path(folder) / "policy.pub"
            put(path, public.split(b" ", 1)[1], exclusive=True)
            command = ["/usr/bin/ssh-keygen", "-Y", "sign", "-U", "-f", str(path),
                       "-n", "ae-public-rehearsal-v1"]
            env = {"HOME": os.devnull, "LC_ALL": "C", "SSH_AUTH_SOCK": str(agent)}
            until = self.before_use(grant, next_at=next_at)
            with goal_link.commands(goal_link.earliest(until, grant["expires_at"] * 1000)):
                signed = subprocess.run(command, input=raw, capture_output=True, timeout=10, cwd=folder, env=env)
        require(signed.returncode == 0 and 0 < len(signed.stdout) <= 4096, "policy-holder-unavailable")
        return signed.stdout

    def before_use(self, grant, *, next_at=None):
        goal_link.check_deadline(next_at)
        self.ports.current(self.permit["origin"])
        approved = rules(self.ports, self.facts, self.home, self.permit["origin"])
        require(approved["version"] == fingerprint(self.permit["pin"])
                and all(approved[k] == v for k, v in self.permit.items() if k not in ("origin", "pin"))
                and grant["issued_at"] <= int(time.time()) < grant["expires_at"], "expired-preparation")
        goal_link.check_deadline(next_at)
        site_link.reserved(self.ports, self.home, self.permit, grant["order"])
        require(int(time.time()) < grant["expires_at"], "expired-preparation")
        if "goal" in self.permit:
            goal_link.check_deadline(next_at)
            current = goal_link.check(self.ports, self.permit, "entrusted", starting=True)["next_at"]
            next_at = goal_link.earliest(next_at, current)
            require(grant["issued_at"] <= int(time.time()) < grant["expires_at"], "expired-preparation")
        goal_link.check_deadline(next_at)
        return next_at


def admit(query, *, ports, home, origin, rules):
    """Prepare a stable admission from prior policy decisions, never from the caller's requested limits.

    The protected enrollment owns the authorization digests, permitted principals, budget,
    pre-existing binding (or explicit permission to create), and approved version and site.
    No time, authority, identity or location is renewed on reentry.
    """
    fields(query, "key")
    fields(rules, "history version location boundary recipe coordinator binding binaries github_actor "
                  "owner_id protection repairs models issued_at through", "proxy goal")
    require(digest(query["key"]) == origin["key"] and rules["history"] == fingerprint(origin)
            and rules["location"] == directory(home), "unapproved-intake-or-version")
    ports.current(origin)
    pin = seed.inspect_source(red_source=ports.red_source)
    require(digest(rules["version"]) == fingerprint(pin), "unapproved-intake-or-version")
    permit = dict({k: v for k, v in rules.items() if k not in ("history", "version")}, origin=origin, pin=pin)
    return policy.verify_admission(permit, origin, directory(home), pin)


def opening(cabinet, key, permit, head):
    # The coordinator holds the single writer lock and waits at the synchronous issue call.
    log = keeper.staged_log(cabinet)
    rows = {e["action"]: e["data"]["value"] for e in log.events}
    require(log.head == digest(head) and len(rows) == len(log.events)
            and log.events[0]["action"] == "open" and log.events[-1]["action"] == "intent-grant"
            and rows.get("accept") == dict(key=key, permit=fingerprint(permit))
            and rows["open"]["anchor"]["permit"] == permit and "launch" not in rows,
            "unconfirmed-policy-reservation")
    return rows


def _signable(key, *, ports, home, permit, next_at=None):
    """Re-read originals independently and return the canonical policy bytes to the external holder."""
    slot = digest(key)[7:]
    require(key == permit["origin"]["key"] and home.resolve(strict=True) == home
            and permit["location"] == directory(home), "wrong-signing-domain")
    ports.current(permit["origin"])
    pin = seed.inspect_source(red_source=ports.red_source)
    policy.verify_admission(permit, permit["origin"], directory(home), pin)
    base, root = home / ("checkout-" + slot), custody.order_root(home)
    cabinet = home / "custody" / slot
    for path in (base, root, cabinet.parent, cabinet):
        directory(path)
    raw = raw_file(cabinet / "claim")
    claim = fields(frame(raw), "registration permit keys")
    require(claim["permit"] == fingerprint(permit) and claim["keys"] == ports.keys, "changed-registration")
    # Never impersonate the coordinator or retrieve placements by listing workspaces. The independent
    # host source resolves only the previously fenced native operations for this key.
    verified = fields(ports.ask("lookup", dict(key=key, kind="preparation")),
                      "claim order checkout binding workers pid guard phase head site")
    require(verified["phase"] == "reserved-for-issue" and verified["claim"] == sha256(raw)
            and verified["order"] == directory(root) and verified["checkout"] == directory(base),
            "unconfirmed-policy-reservation")
    bound, workers = policy.binding(verified["binding"]), verified["workers"]
    query = dict(key=key, permit=fingerprint(permit), pid=policy.natural(verified["pid"]), workers=workers)
    policy.verify_guard(permit, query, verified["guard"], commission=getattr(ports, "commission", None))
    rows = opening(cabinet, key, permit, verified["head"])
    reg = claim["registration"]
    require(rows["open"]["registration"] == reg, "changed-registration")
    site = product.recipe(ports.root, pin["source"])
    oid = seed.verify_seed(base / "store", base / "hooks", pin, reg["at"])
    ctx = entry.context(ports, permit, root)
    ctx.repo = Path(workers["implementation"]["worktree"].split("::", 1)[1])
    require(ctx.repo.is_absolute() and ctx.repo.resolve(strict=True) == ctx.repo
            and seed.git(ctx.repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
            == seed.git(base / "store", "rev-parse", "--path-format=absolute", "--git-common-dir"),
            "wrong-signing-domain")
    entry.check_base(ctx, oid)
    budget = investigation.budget(goal_link.NativeReads(ctx, next_at))
    require(rows["layout"] == dict(app=str(ctx.repo), binding=bound, workers=workers, budget=budget)
            and rows["field-freeze"]["recipe"] == site.digest, "unapproved-order-original")
    refs = rows["field-freeze"]["references"]
    goal_link.check_deadline(next_at)
    files, recovery = product.assemble(ctx, permit, site, reg, oid, bound, workers, budget, refs, readback=True)
    require(rows["receipt-site"] == verified["site"], site_link.CHANGED)
    site_link.check(ports, permit, reg, files, verified["site"])
    require(rows["compilation"] == ctx.compilation
            and raw_file(cabinet / "objects" / sha256(recovery)[7:]) == recovery,
            "unapproved-order-original")
    investigation.live(ctx, coordinator=False, next_at=next_at)
    goal_link.check_deadline(next_at)
    window = {} if next_at is None else dict(next_at=next_at)
    report = ports.ask("inspect", dict(key=key, subject=policy.scope(ctx.order)), **window)
    retained, ctx.investigations, index = investigation.reconstruct(permit, ctx.order, ports.keys["inspector"], report)
    next_at = investigation.inventory(ctx, next_at, index["expires_at"])
    files.update(retained)
    intent = dict(key=key, action="grant", inputs=dict(order=sha256(files["flow.json"]),
                                                        isolation=sha256(files["isolation.json"])))
    require(rows["intent-grant"] == intent and rows["prepared"] == entry.identities(files)
            and rows["order"]["app"] == str(ctx.repo) and {p.name for p in root.iterdir()} == files.keys()
            and all(raw_file(root / name) == body for name, body in files.items()), "unapproved-order-original")
    goal_link.check_deadline(next_at)
    ports.current(permit["origin"])
    # The policy holder must make this a single durable issue. Recovery looks up the original bytes,
    # never calls this function again to regenerate rounds, timestamps or signatures.
    goal_link.check_deadline(next_at)
    rounds = [nonce() for _ in range(permit["repairs"] + 1)]
    grant = policy.decision(permit, ctx.order, index, ports.keys[POLICY], int(time.time()), rounds)
    return intent, wire(grant)


def issue(query, *, archive, ports, home, permit, holder, next_at=None):
    """One protected reservation, even across competing requests or a lost signature response.

    Only the approved holder has sign_reserved(key). It reads its own reservation and signs those
    bytes in the public controller's fixed namespace. Neither a message nor a signer comes from IPC.
    """
    key = digest(fields(query, "key")["key"])
    outside(archive, home)
    directory(archive)
    slot = archive / key[7:]
    require(not os.path.lexists(slot) and key == permit["origin"]["key"], "unconfirmed-policy-reservation")
    with goal_link.commands(next_at):
        intent, raw = _signable(key, ports=ports, home=home, permit=permit, next_at=next_at)
    grant = frame(raw)
    until = next_at
    if "goal" in permit:
        goal_link.check_deadline(next_at)
        current = goal_link.check(ports, permit, "entrusted", starting=True)["next_at"]
        until = goal_link.earliest(next_at, current)
    require(grant["issued_at"] <= int(time.time()) < grant["expires_at"], "expired-investigation")
    goal_link.check_deadline(until)
    try:
        slot.mkdir(mode=0o700)
    except FileExistsError:
        raise Blocked("unconfirmed-policy-reservation") from None
    sync(archive)
    put(slot / "intent", wire(intent), exclusive=True)
    put(slot / "grant.json", raw, exclusive=True)
    ports.current(permit["origin"])
    require(grant["issued_at"] <= int(time.time()) < grant["expires_at"], "expired-investigation")
    goal_link.check_deadline(until)
    signature = holder.sign_reserved(key) if until is None else holder.sign_reserved(key, next_at=until)
    ports.verify(POLICY, "grant", raw, signature)
    put(slot / "grant.sig", signature, exclusive=True)
    if getattr(ports, "commission", None) is not None:
        from .transient import retire
        retire(ports, key)
    return dict(grant=grant, signature=base64.b64encode(signature).decode("ascii"))


def original(query, *, archive, ports, permit):
    """Read only the original signed grant on a lost response. Never finish a partial issuance here."""
    fields(query, "key operation kind")
    key = digest(query["key"])
    require(key == permit["origin"]["key"] and query["kind"] == "original", "unknown-intake-effect")
    directory(archive)
    slot = archive / key[7:]
    directory(slot)
    intent = frame(raw_file(slot / "intent"))
    require(intent["key"] == key and intent["action"] == "grant"
            and digest(query["operation"]) == fingerprint(intent), "unknown-intake-effect")
    raw, signature = raw_file(slot / "grant.json"), raw_file(slot / "grant.sig")
    ports.verify(POLICY, "grant", raw, signature)
    grant = frame(raw)
    require(intent["inputs"] == dict(order=grant["order"], isolation=grant["isolation"]),
            "unknown-intake-effect")
    return dict(operation=query["operation"], outcome="done",
                original=dict(grant=grant, signature=base64.b64encode(signature).decode("ascii")))
