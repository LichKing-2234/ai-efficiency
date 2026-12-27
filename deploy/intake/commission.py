"""A foreground commission is a use of existing authority, never an installation or grant.

A protected effective scope can cover a whole invocation. It need not be a launch daemon or
hundreds of live, synthetic role probes. No unprivileged file, PID or sandbox profile is an
authority. The caller must already be confined by an independently maintained host boundary.
"""
import ctypes
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from delivery.common import canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory
from delivery.native_process import program
from delivery.private_order import natural
from . import issuer, policy, seed
from .sources import ISSUERS, POLICY, fact, outside

COORDINATOR = "coordinator"
MONITOR = "monitor"
ROLES = ISSUERS | {COORDINATOR}
HOST = "host-confinement-unproven"
TRUST = "missing-independent-trust"
# These are *observed enforcements*, not switch names to echo into a manifest.
CONTROLS = ("origin-session coordinator-launch binding-lock confinement deny-after-revoke fork-exec-guard "
            "archive-before-effect blind-before-release registry-lock private-signing-domain "
            "coordinator-channel scoped-native-mail worktree-isolation shared-directory-isolation "
            "append-only-originals")
LIMITS = dict(policy.RIGHTS, origin={"owner-handoff", "own-item"}, inspector={"external-read", "evidence"},
              **{POLICY: {"verify-scope", "enroll", "sign-reserved"}})


def executable():
    """Pin both the interpreter launcher and the image the kernel actually runs on macOS."""
    launcher = Path(sys.executable).resolve(strict=True)
    require(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode, TRUST)
    image = program_of(os.getpid())
    anchor = sha256(launcher.read_bytes())
    if image != launcher:
        anchor = fingerprint(["ae-python-launch-v1", anchor, sha256(image.read_bytes())])
    return image, anchor


def program_of(pid):
    """Query only a connected endpoint, direct parent or own child. A PID is never an identity."""
    require(sys.platform == "darwin", HOST)
    path = ctypes.create_string_buffer(4096)
    proc = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath
    proc.argtypes, proc.restype = (ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32), ctypes.c_int
    require(0 < proc(natural(pid), path, len(path)) < len(path), HOST)
    return Path(os.fsdecode(path.value)).resolve(strict=True)


def check_access(record, authority, subjects, through):
    """Compare the host's *effective*, deny-by-default rights and retained enforcement references.

    There is deliberately no adapter from requested configuration, chmod or agent prompts.
    """
    fields(record, "authority at through controls profiles")
    require(record["authority"] == authority and natural(record["at"]) <= int(time.time()) < through
            <= natural(record["through"]), HOST)
    observations = fields(record["controls"], CONTROLS)
    events = {digest(event) for event in observations.values()}
    require(len(events) == len(observations), "reused-host-probe")
    principals, domains = set(), set()
    for role, profile in fields(record["profiles"], " ".join(LIMITS)).items():
        fields(profile, "principal domain default effective original")
        actor = digest(profile["principal"])
        domain = digest(profile["domain"])
        expected = "monitor" if role == "custodian" else role
        require(actor not in principals and domain not in domains
                and (actor == subjects[expected] if expected in subjects else actor not in subjects.values()),
                "shared-host-domain")
        require(profile["default"] == "deny" and profile["effective"] == sorted(LIMITS[role])
                and digest(profile["original"]) not in events, "unsafe-effective-capability")
        principals.add(actor)
        domains.add(domain)
        events.add(profile["original"])
    return fingerprint(record)


class Commission:
    """Read the same original independently in each domain. No writable alternate enrollment."""
    def __init__(self, root, role, *, home=None, red_source=None):
        require(role in ROLES and seed.contract(), "unsupported-public-contract")
        self.role, self.root, self.red_source = role, root, red_source
        roles = fields(fact(root, "roles", TRUST), "scope subjects storage paths python")
        self.roles = roles
        self.scope = digest(roles["scope"])
        self.subjects = fields(roles["subjects"], " ".join(ROLES))
        require(len({digest(v) for v in self.subjects.values()}) == len(ROLES), "non-independent-trust")
        names = "home exchange monitor inspector " + POLICY
        self.paths = {k: Path(v) for k, v in fields(roles["paths"], names).items()}
        self.storage = fields(roles["storage"], names)
        require(len({digest(v) for v in self.storage.values()}) == len(self.storage), TRUST)
        require(home is None or self.paths["home"] == home, "changed-registration")
        # Do not stat a sibling's private archive from a constrained domain.
        paths = [seed.CONTROL, root, *self.paths.values(), *([red_source] if red_source is not None else [])]
        for n, path in enumerate(paths):
            require(path.is_absolute() and ".." not in path.parts and
                    all(not path.is_relative_to(p) and not p.is_relative_to(path) for p in paths[:n]),
                    "overlapping-or-unsafe-roots")
        self.visible = {"exchange"}
        if role in ("monitor", POLICY, COORDINATOR):
            self.visible.add("home")
        if role in ("monitor", POLICY, "inspector"):
            self.visible.add(role)
        outside(seed.CONTROL, root, *(self.paths[k] for k in self.visible))
        self.launcher = Path(sys.executable).resolve(strict=True)
        self.runtime, self.python = executable()
        require(self.python == digest(roles["python"]), "native-program-drift")
        self.policy = fields(fact(root, "policy", "missing-policy-decision"),
                             "scope owner_decision version recipe coordinator binding binaries github_actor "
                             "owner_id protection repairs models issued_at through", "proxy goal")
        require(self.policy["scope"] == self.scope and digest(self.policy["owner_decision"])
                and natural(self.policy["issued_at"]) <= int(time.time()) < natural(self.policy["through"]),
                "expired-preparation")
        self.binding = policy.binding(self.policy["binding"])
        for name in ("git", "orca", "gh"):
            program(SimpleNamespace(config=self.policy), name)
        self.pin = seed.inspect_source(red_source=red_source)
        require(fingerprint(self.pin) == digest(self.policy["version"]), "unapproved-intake-or-version")
        self.authority = fingerprint(["ae-one-order-v1", roles, self.policy, policy.BOUNDARY])
        self.evidence = self.access()
        self.recheck()

    def access(self):
        return check_access(fact(self.root, "access", HOST), self.authority, self.subjects, self.policy["through"])

    def recheck(self, values=None):
        current = values if values is not None else fact(self.root, "policy", "missing-policy-decision")
        require(canonical(current) == canonical(self.policy)
                and canonical(fact(self.root, "roles", TRUST)) == canonical(self.roles)
                and int(time.time()) < self.policy["through"], "revoked-or-changed-delegation")
        require(self.access() == self.evidence, HOST)
        for role in self.visible:
            require(directory(self.paths[role]) == self.storage[role], "changed-registration")

    def authenticate(self, pid):
        # Existing scoped connection rights and the fixed launch are checked separately.
        require(program_of(pid) == self.runtime and executable() == (self.runtime, self.python),
                "unverified-intake-peer")

    def enroll(self, proof):
        from .origin import binding
        require(issuer.mandate(binding(proof)) == self.policy["owner_decision"], "revoked-or-changed-delegation")
        self.key, self.proof = digest(proof["key"]), proof
        approved = {k: v for k, v in self.policy.items() if k not in ("version", "scope", "owner_decision")}
        policy.verify_admission(dict(approved, location=self.storage["home"], origin=proof, pin=self.pin,
                                     boundary=policy.BOUNDARY), proof, self.storage["home"], self.pin)

    def attach(self, members):
        members = fields(members, " ".join(ROLES))
        pids, launches = set(), set()
        for role, row in members.items():
            fields(row, "pid role subject scope launch at through dispatch session")
            require(row["role"] == role and row["subject"] == self.subjects[role] and row["scope"] == self.scope
                    and natural(row["pid"]) not in pids and digest(row["launch"]) not in launches
                    and self.policy["issued_at"] <= natural(row["at"]) <= int(time.time()) < row["through"]
                    and row["through"] == self.policy["through"] and row["dispatch"] is None, HOST)
            if role == COORDINATOR:
                require(row["session"] == self.policy["coordinator"], "not-exclusive-coordinator")
            elif role == "origin":
                require(digest(row["session"]) != fingerprint(self.policy["coordinator"]), "non-independent-trust")
            else:
                require(row["session"] is None, "unverified-intake-peer")
            self.authenticate(row["pid"])
            pids.add(row["pid"])
            launches.add(row["launch"])
        self.members = members
        self.local_role(self.role)

    def local_role(self, role):
        require(role == self.role and self.members[role]["pid"] == os.getpid(), "unverified-intake-peer")
        if role == "origin":
            # Only a digest of the original Bot's session is sent to the other domains.
            require(self.members[role]["session"] == fingerprint(policy.own_session()), "unverified-intake-peer")
        elif role == COORDINATOR:
            require(self.members[role]["session"] == policy.own_session(), "unverified-intake-peer")
        else:
            require(not os.environ.get("ORCA_AGENT_SESSION_ID"), "unverified-intake-peer")

    def guard(self, query):
        member = self.members[COORDINATOR]
        require(query["pid"] == member["pid"] and query["key"] == self.key, "not-exclusive-coordinator")
        self.recheck()
        self.authenticate(member["pid"])
        return dict(scope=fingerprint(query), authority=self.authority, access=self.evidence,
                    launch=member["launch"], through=self.policy["through"])
