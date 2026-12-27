"""One-order OpenSSH holder and independent enrollment. No arbitrary message-signing port.

The monitor only sees a public key and a possession proof. The policy is already independently
qualified before this protocol starts. It reserves every attempt *before* invoking OpenSSH.
"""
import base64
import os
import pwd
import stat
import subprocess
import time
from pathlib import Path

from delivery.common import Blocked, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.journal import nonce
from delivery.private_order import natural, put, sync
from . import continuity, goal_link, product, seed, site_custody, site_link
from .sources import POLICY, Sources, outside, public_bytes

HOLDER = "policy-holder-unavailable"
BINDING = "unconfirmed-policy-enrollment"
POSSESSION = "ae-intake-possession-v1"
GRANT = "ae-public-rehearsal-v1"


def inbox():
    # Never take a signing path from the environment, the order or an RPC. Never create a
    # credential store. Only an already authorized, independently confined holder gets here.
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/agent-infra/private/inbox"


def credential(comm, key):
    comm.local_role(POLICY)
    root = inbox()
    outside(seed.CONTROL, comm.root, *(comm.paths[name] for name in comm.visible), root)
    require(all(not root.is_relative_to(p) and not p.is_relative_to(root) for p in comm.paths.values()), HOLDER)
    directory(root)
    require(stat.S_IMODE(root.lstat().st_mode) == 0o700, HOLDER)
    return root / ("ae-rehearsal-" + digest(key)[7:])


def material(path):
    """The private key is never read in Python. Its only reader is the fixed OpenSSH program."""
    directory(path)
    secret = path / "identity"
    info = secret.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size > 0, HOLDER)
    public = raw_file(path / "identity.pub")
    require(public.endswith(b" ae-rehearsal\n"), HOLDER)
    original = b"ae-rehearsal " + public.removesuffix(b" ae-rehearsal\n") + b"\n"
    return public_bytes(original, POLICY)[0], fingerprint([directory(path), info.st_dev, info.st_ino])


def keygen(path, namespace=None, *, data=None):
    """Only the policy domain calls this. No login agent, prompt, network or inherited descriptors."""
    require(namespace in (None, POSSESSION, GRANT), HOLDER)
    if namespace is None:
        args = ["-q", "-t", "ed25519", "-C", POLICY, "-N", "", "-f", "identity"]
    else:
        args = ["-Y", "sign", "-f", "identity", "-n", namespace]
    result = subprocess.run(["/usr/bin/ssh-keygen", *args], input=data,
                            stdin=subprocess.DEVNULL if data is None else None, capture_output=True,
                            close_fds=True, timeout=15, cwd=path, env={"HOME": os.devnull, "LC_ALL": "C"})
    require(result.returncode == 0 and (not result.stdout if namespace is None else
                                      0 < len(result.stdout) <= 4096), HOLDER)
    return result.stdout


def body(comm, identity, registration, at, challenge):
    """Everything except the key and the monitor's nonce is independently known or pinned."""
    require(identity["role"] == POLICY and identity["subject"] == comm.subjects[POLICY]
            and identity["scope"] == comm.scope and identity["through"] == comm.policy["through"]
            and identity["dispatch"] is None and natural(identity["pid"]) and digest(identity["launch"])
            and comm.policy["issued_at"] <= natural(at) < comm.policy["through"]
            and comm.policy["issued_at"] <= natural(registration["at"]) <= at, BINDING)
    return dict(version=1, key=comm.key, order=fingerprint(registration), role=POLICY,
                principal=identity["subject"], authority=comm.authority, scope=comm.scope,
                mandate=comm.policy["owner_decision"], holder=fingerprint(identity),
                program=comm.policy["version"], binding=comm.policy["binding"],
                through=comm.policy["through"], custodian=comm.subjects["monitor"],
                at=at, challenge=digest(challenge))


def challenge_for(comm, member, *, site):
    reg = product.registration()
    reg["site"] = digest(site)
    return dict(registration=reg, member=member, challenge=body(comm, member, reg, int(time.time()), nonce()))


def validate(comm, request):
    fields(request, "registration member challenge")
    value = request["challenge"]
    require(value == body(comm, request["member"], request["registration"], value["at"], value["challenge"])
            and value["at"] <= int(time.time()) < comm.policy["through"], BINDING)
    return value


def start_slot(root, key, *, next_at=None):
    directory(root)
    slot = root / ("enroll-" + digest(key)[7:])
    goal_link.check_deadline(next_at)
    try:
        slot.mkdir(mode=0o700)
    except FileExistsError:
        raise Blocked(BINDING) from None
    sync(root)
    return slot


def enrollment(comm, request, *, original, next_at=None):
    """Policy-only half of the ceremony. Even a lost challenge response is read-only on reentry."""
    comm.local_role(POLICY)
    comm.recheck()
    value = validate(comm, request)
    root = comm.paths[POLICY]
    if original:
        slot = root / ("enroll-" + comm.key[7:])
        directory(slot)
        require(raw_file(slot / "intent") == wire(request), BINDING)
        return frame(raw_file(slot / "proof"))
    require(request["member"] == comm.members[POLICY] and int(time.time()) < value["at"] + 60
            and not os.path.lexists(root / comm.key[7:]), BINDING)
    site_link.challenge(comm, request["registration"])
    folder = credential(comm, comm.key)
    require(not os.path.lexists(folder), BINDING)
    slot = start_slot(root, comm.key, next_at=next_at)
    put(slot / "intent", wire(request), exclusive=True)
    goal_link.check_deadline(next_at)
    folder.mkdir(mode=0o700)
    sync(folder.parent)
    with goal_link.commands(goal_link.earliest(next_at, (value["at"] + 60) * 1000)):
        keygen(folder)
    public, instance = material(folder)
    put(slot / "credential", wire(dict(instance=instance, signer=sha256(public))), exclusive=True)
    comm.recheck()
    require(int(time.time()) < value["at"] + 60, BINDING)
    data = wire(dict(value, signer=sha256(public)))
    with goal_link.commands(goal_link.earliest(next_at, (value["at"] + 60) * 1000)):
        proof = keygen(folder, POSSESSION, data=data)
    response = dict(public=public.decode("ascii"), proof=base64.b64encode(proof).decode("ascii"))
    put(slot / "proof", wire(response), exclusive=True)
    return response


class PublicRoot(Sources):
    """Verify a monitor-published, read-only-to-execution anchor under the original location."""
    def public_anchor(self, role):
        require(role == POLICY and directory(self.signers.parent) == self.storage["exchange"],
                "changed-intake-trust")
        return self.signers, public_bytes(raw_file(self.signers), role)[0]


def verify_proof(comm, request, result, path):
    challenge = validate(comm, request)
    fields(result, "public proof")
    public = public_bytes(result["public"].encode("ascii"), POLICY)[0]
    verifier = object.__new__(PublicRoot)
    verifier.keys = {POLICY: sha256(public)}
    verifier.signers, verifier.storage = path, dict(exchange=directory(path.parent))
    require(verifier.public_anchor(POLICY)[1] == public, BINDING)
    verifier.verify(POLICY, "possession", wire(dict(challenge, signer=sha256(public))),
                    base64.b64decode(result["proof"], validate=True))
    return public


def provision(comm, mode, invoke, *, next_at=None):
    """Custodian only. Reserve the single original before the policy may create any material."""
    comm.local_role("monitor")
    comm.recheck()
    history = continuity.foreground(comm)
    root, public = comm.paths["monitor"], comm.paths["exchange"] / POLICY
    slot = root / ("enroll-" + comm.key[7:])
    old = os.path.lexists(slot)
    require(old == bool(history["enrollment"]), BINDING)
    if not old:
        require(mode in ("accept", "prepare") and not os.path.lexists(root / comm.key[7:])
                and not os.path.lexists(public), BINDING)
        # A single inventory check can launch several source and adapter reads.
        # Guard each launch, without gating a later lookup of an existing intent.
        with goal_link.commands(next_at):
            require(product.recipe(comm.root, comm.pin["source"]).digest == comm.policy["recipe"], product.DRIFT)
            site = site_custody.enroll(comm, next_at=next_at)
            comm.recheck()
        slot = start_slot(root, comm.key, next_at=next_at)
        request = challenge_for(comm, comm.members[POLICY], site=site)
        put(slot / "intent", wire(request), exclusive=True)
    directory(slot)
    request = frame(raw_file(slot / "intent"))
    validate(comm, request)
    if old and mode != "status":
        require(request["registration"].get("site") == site_custody.enroll(comm, next_at=next_at), BINDING)
    complete = os.path.lexists(slot / "receipt")
    if complete:
        result = frame(raw_file(slot / "receipt"))
    else:
        require(mode != "status" and not os.path.lexists(public), BINDING)
        # If the process died after reserving, query the same proof. Do not mint a new key.
        if not old:
            goal_link.check_deadline(next_at)
        result = invoke(request, original=old)
    staged = slot / POLICY
    if not complete:
        put(staged, public_bytes(result["public"].encode("ascii"), POLICY)[0])
    anchor = verify_proof(comm, request, result, staged)
    comm.recheck()
    if not complete:
        put(slot / "receipt", wire(result), exclusive=True)
    if not os.path.lexists(public):
        require(not complete and mode != "status", BINDING)
        put(public, anchor, exclusive=True)
    require(raw_file(public) == anchor, BINDING)
    goal_link.check_deadline(next_at)
    return dict(request=request, result=result)


def sign_grant(ports, key, slot, raw, *, next_at=None):
    """No unreserved signature. Re-read only the bound slot and the verified live public key."""
    comm = ports.commission
    comm.local_role(POLICY)
    require(key == comm.key and slot == comm.paths[POLICY] / key[7:] and raw == raw_file(slot / "grant.json")
            and not os.path.lexists(slot / "grant.sig"), BINDING)
    directory(slot)
    enrollment_slot = comm.paths[POLICY] / ("enroll-" + key[7:])
    directory(enrollment_slot)
    request = frame(raw_file(enrollment_slot / "intent"))
    require(request["registration"] == ports.registration and validate(comm, request)["key"] == key, BINDING)
    folder = credential(comm, key)
    public, instance = material(folder)
    registered = frame(raw_file(enrollment_slot / "credential"))
    require(registered == dict(instance=instance, signer=sha256(public)) and public == ports.public_anchor(POLICY)[1]
            and sha256(public) == ports.keys[POLICY] == frame(raw)["issuer"], "changed-intake-trust")
    goal_link.check_deadline(next_at)
    put(slot / "signing", wire(dict(input=sha256(raw), holder=instance)), exclusive=True)
    comm.recheck()
    require(frame(raw)["issued_at"] <= int(time.time()) < frame(raw)["expires_at"], "expired-private-grant")
    with goal_link.commands(goal_link.earliest(next_at, frame(raw)["expires_at"] * 1000)):
        return keygen(folder, GRANT, data=raw)


def retire(ports, key):
    """Only after verifying and durably retaining the signature. Never touch any other credential."""
    comm = ports.commission
    path = credential(comm, key)
    slot = comm.paths[POLICY] / key[7:]
    directory(slot)
    record = frame(raw_file(slot / "signing"))
    require(raw_file(slot / "grant.sig") and record["holder"] == material(path)[1], BINDING)
    (path / "identity").unlink()
    sync(path)
