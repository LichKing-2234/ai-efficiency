"""Local, peer-authenticated data ports. Only an independent policy can sign the public order."""
import base64
import os
import re
import socket
import stat
import struct
import sys
import subprocess
import tempfile
import time
from pathlib import Path

from delivery import public_order as public
from delivery.common import Blocked, MAX_AGE, decode, digest, fields, fingerprint, require, sha256
from delivery.flow import LIMIT, directory, frame, raw_file, wire
from delivery.journal import nonce
from delivery.private_order import natural
from . import batch_clock
from . import origin as native_origin
from . import sighting

POLICY = "ae-rehearsal"
ISSUERS = {"origin", "monitor", "inspector", POLICY}
CHANNELS = {"resolve": "origin", "original-grant": POLICY, "current": "origin",
            "goal-check": "origin", "goal-order": "monitor",
            "guard": "monitor", "lookup": "monitor", "retain": "monitor",
            "site-precheck": "monitor", "site-bind": "monitor",
            "inspect": "inspector", "original-inspection": "inspector", "admit": POLICY, "issue": POLICY}
EFFECTS = {"inspect", "issue", "site-precheck", "site-bind"}
ORIGIN_FAILURES = {"origin-context-required", "native-item-unavailable", "native-owner-original-unavailable",
                   "revoked-or-changed-delegation", "not-original-owner", "missing-native-decision",
                   "ambiguous-native-decision", "ambiguous-origin-instance", "changed-or-empty-item-page",
                   "truncated-item-history", "invalid-item-cursor", "unordered-or-reused-item-event",
                   "unbound-owner-question", "native-program-drift", "wrong-origin-run",
                   "unverified-owner-handoff", "truncated-native-handoff", "unlinked-native-item",
                   "conflicting-native-handoff", "wrong-native-item"}
REFUSALS = {
    "goal-check": {"wrong-intake-goal", "goal-handoff-required", "goal-supervision-unavailable",
                   "missing-goal-admission", "missing-goal-proof", "goal-busy", "missing-goal-history",
                   "wrong-goal-original", "wrong-goal-order", "wrong-goal-history"},
    "goal-order": {"unconfirmed-controller-launch", "unanchored-controller-history"},
    "resolve": ORIGIN_FAILURES,
    "original-grant": {"unknown-intake-effect"},
    "current": ORIGIN_FAILURES,
    "guard": {"not-exclusive-coordinator", "host-confinement-unproven", "unsafe-effective-capability",
              "stale-host-evidence", "shared-host-domain", "reused-host-probe", "wrong-orca-run",
              "wrong-orca-placement", "missing-native-binding", "wrong-orca-repository"},
    "lookup": {"missing-intake-original", "unconfirmed-interruption", "unknown-intake-effect",
               "unverified-custody-history", "legacy-intake-registration", "changed-registration",
               "unanchored-intake-history", "unconfirmed-controller-launch", "changed-intake-input",
               "unanchored-controller-history", "unanchored-policy-grant", "changed-signed-policy",
               "unconfirmed-policy-reservation", "lost-intake-registry"},
    "retain": {"unanchored-intake-history", "already-consumed-delegation"},
    "original-inspection": {"unknown-intake-effect"},
    "inspect": {"unverified-branch-exclusivity", "unknown-or-paid-usage", "unknown-receiver",
                "incomplete-recipient-inventory", "forbidden-receiver-effect", "unverified-external-effects",
                "unapproved-public-cost", "expired-or-changed-investigation", "unexamined-recipient",
                "stale-or-reused-inspection", "wrong-inspection-window", "wrong-inspection-subject"},
    "admit": {"unapproved-intake-or-version", "expired-preparation", "missing-native-delegation",
              "missing-policy-decision", "missing-source-objects", "native-program-drift", "changed-intake",
              "unsafe-red-object-source", "incomplete-or-rewritten-history", "unapproved-intake-limits"},
    "issue": {"unconfirmed-policy-reservation", "unapproved-order-original", "revoked-or-changed-delegation",
              "expired-investigation", "private-field-unavailable", "missing-field-intake", "field-recipe-drift",
              "policy-holder-unavailable", "wrong-signing-domain", "unverified-intake-original",
              "non-independent-actor"},
}
# Only static, non-identifying refusal codes can propagate through a nested read.
FAILURES = set().union(*REFUSALS.values(), {"native-read-unavailable", "github-auth", "github-quota",
                                          "github-default-drift", "github-protection-drift",
                                          "unverified-intake-peer", "independent-port-unavailable"})
# No private identifier, answer text, release name or command is a policy input here.
BOUNDARY = dict(repository=public.REPOSITORY, repository_id=public.REPOSITORY_ID, red=public.RED,
                lane=public.LANE, count=1, refs=["candidate", "integration"], pull_requests=1,
                merge="integration-only", checks=["pull_request", "push"], site="local-synthetic",
                post_merge="same-digest-verify-restore-close", additional_microusd=0,
                publication="reviewed-code-only", default="read-only",
                forbidden=["new-repository", "issue-writes", "tag-or-release", "existing-instance",
                           "production", "user-data", "settings", "protection-changes", "new-automation"])


def allowed_failure(action, reason):
    from .site_link import REFUSALS as SITE_ERRORS
    return reason in FAILURES or reason in SITE_ERRORS or (action in EFFECTS and reason == "stale-goal-checkpoint")


class Unsent(Blocked):
    """Local expiry before sendall. This distinction never comes from an RPC reply."""


class Refused(Blocked):
    """The authenticated peer replied, but its refusal is not proof of non-execution."""


def before_send(next_at):
    if next_at is not None:
        from . import goal_link
        try:
            goal_link.check_deadline(next_at)
        except Blocked as exc:
            if exc.reason == goal_link.STALE:
                raise Unsent(exc.reason) from None
            raise


def outside(*roots):
    for i, root in enumerate(roots):
        require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir()
                and all(not root.is_relative_to(other) and not other.is_relative_to(root)
                        for other in roots[:i]), "overlapping-or-unsafe-roots")


def pin_file(path, role):
    require(role in ISSUERS and path.is_absolute() and path.resolve(strict=True) == path,
            "unsafe-intake-trust")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size <= 512 and not info.st_mode & 0o022
            and not os.access(path, os.W_OK) and info.st_uid != os.geteuid()
            and info.st_nlink == 1, "unsafe-intake-trust")
    return public_bytes(path.read_bytes(), role)


def public_bytes(raw, role):
    require(role in ISSUERS, "wrong-intake-trust")
    match = re.fullmatch(role.encode() + rb" ssh-ed25519 ([A-Za-z0-9+/]{68})\n", raw)
    require(match, "wrong-intake-trust")
    key = base64.b64decode(match.group(1), validate=True)
    require(key.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"), "wrong-intake-trust")
    return raw, key


def protected(root):
    """Check custody of a public anchor. This alone says nothing about kernel confinement."""
    require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir(), "unsafe-intake-trust")
    for parent in (root, *root.parents):
        require(not os.access(parent, os.W_OK) and parent.lstat().st_uid != os.geteuid(), "writable-intake-trust")


def original(root, name, failure):
    """Only fixed filenames under the authority's immutable mount. Preserve exact bytes."""
    require(re.fullmatch(r"[a-z][a-z0-9-]*", name), "unsafe-intake-trust")
    try:
        protected(root)
        path = root / name
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid != os.geteuid() and info.st_nlink == 1
                    and not info.st_mode & 0o022 and not os.access(path, os.W_OK) and 0 < info.st_size <= LIMIT,
                    "unsafe-intake-trust")
            buf = stream.read(LIMIT + 1)
            require(len(buf) == info.st_size and os.path.samestat(info, path.lstat()), failure)
        return buf
    except OSError:
        raise Blocked(failure) from None


def fact(root, name, failure):
    return decode(original(root, name, failure))


def peer_pid(connection):
    """Kernel identity of the opposite end of a connected Unix stream, never a body parameter."""
    require(connection.family == socket.AF_UNIX and connection.type == socket.SOCK_STREAM,
            "unverified-intake-peer")
    if sys.platform == "darwin":
        # Darwin sys/un.h SOL_LOCAL / LOCAL_PEERPID. Python may omit those two constants.
        return natural(connection.getsockopt(getattr(socket, "SOL_LOCAL", 0), getattr(socket, "LOCAL_PEERPID", 2)))
    if sys.platform.startswith("linux") and hasattr(socket, "SO_PEERCRED"):
        pid, _, _ = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return natural(pid)
    raise Blocked("unverified-intake-peer")


class Sources:
    """A fixed, local, authenticated data port. Never accepts a URL, executable or signing request."""
    def __init__(self, trust, *, origin_only=False, probe_source=False, probe_monitor=False):
        self.root = trust
        protected(trust)
        self.proofs = []
        self.red_source = None
        self.signers = trust / POLICY
        if origin_only:
            self.keys = {"origin": sha256(pin_file(trust / "origin", "origin")[0])}
            return
        # Authorization is by a protected, independently maintained subject and process registry.
        # No per-bot signing key, detached owner export or caller-selected route is needed.
        roster = fields(fact(trust, "roles", "missing-independent-trust"), "scope subjects",
                        "storage paths python" if probe_source or probe_monitor else "storage")
        self.scope = digest(roster["scope"])
        if probe_source or probe_monitor:
            role = "monitor" if probe_monitor else "origin"
            self.subjects = {role: digest(roster["subjects"][role])}
            return
        require("storage" in roster, "missing-independent-trust")
        self.storage = fields(roster["storage"], "home monitor inspector " + POLICY)
        require(len({digest(record) for record in self.storage.values()}) == len(self.storage),
                "overlapping-or-unsafe-roots")
        self.subjects = fields(roster["subjects"], " ".join(ISSUERS | {"coordinator"}))
        require(len({digest(s) for s in self.subjects.values()}) == len(self.subjects), "non-independent-trust")
        self.keys = {k: self.subjects[k] for k in ISSUERS}
        self.keys[POLICY] = sha256(pin_file(self.signers, POLICY)[0])
        require(len(set(self.keys.values())) == len(ISSUERS), "non-independent-trust")

    def authorize_local(self, role, *, home=None, archive=None):
        """A different home or a fresh vault must never reset first-use consumption."""
        self.identity(os.getpid(), role)
        if home is not None:
            require(directory(home) == self.storage["home"], "changed-registration")
        if archive is not None:
            require(directory(archive) == self.storage[role], "wrong-custody-subject")

    def endpoint(self, identity):
        role = identity["role"]
        require(role in ISSUERS and identity["scope"] == self.scope, "unverified-intake-peer")
        token = digest(identity["launch"])[7:19]
        path = self.root / "ports" / f"{role}-{natural(identity['pid'])}-{token}.sock"
        require(len(os.fsencode(path)) < 104, "intake-socket-path-too-long")
        return path

    def locate(self, role):
        """Ignore abandoned generations, never unlink a stale socket or select between live owners."""
        ports = self.root / "ports"
        require(role in ISSUERS and ports.is_dir() and ports.resolve(strict=True) == ports,
                "independent-port-unavailable")
        found = []
        for path in ports.glob(role + "-*.sock"):
            match = re.fullmatch(re.escape(role) + r"-([1-9][0-9]{0,9})-[a-f0-9]{12}\.sock", path.name)
            if not match or not stat.S_ISSOCK(path.lstat().st_mode):
                continue
            try:
                identity = self.identity(int(match[1]), role)
            except Blocked as error:
                if error.reason == "unverified-intake-peer":
                    continue
                raise
            if path == self.endpoint(identity):
                found.append((path, identity))
        require(len(found) == 1, "independent-port-unavailable")
        return found[0]

    def identity(self, pid, role=None):
        """Bind a live OS peer to its external launch and role. PID or uid alone is insufficient."""
        row = fields(fact(self.root, "launch-" + str(natural(pid)), "unverified-intake-peer"),
                     "pid role subject scope launch at through dispatch session")
        now = batch_clock.sample(int(time.time()), unit=batch_clock.SECOND)
        require(natural(row["pid"]) == pid and row["scope"] == self.scope and digest(row["launch"])
                and row["role"] in self.subjects and row["subject"] == self.subjects[row["role"]]
                and (role is None or row["role"] == role) and row["dispatch"] is None
                and natural(row["at"]) <= now < natural(row["through"]), "unverified-intake-peer")
        if row["role"] in ("coordinator", "origin"):
            from delivery.peers import session
            require(row["session"] == "orca_session_id:" + session(row["session"]),
                    "unverified-intake-peer")
            if pid == os.getpid():
                require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(row["session"]),
                        "unverified-intake-peer")
        return row

    def public_anchor(self, role):
        path = self.root / role
        return path, pin_file(path, role)[0]

    def verify(self, role, kind, raw, signature):
        path, public_key = self.public_anchor(role)
        require(sha256(public_key) == self.keys[role]
                and 0 < len(signature) <= 4096, "changed-intake-trust")
        # Only the detached public signature is staged in a private temporary file.
        namespace = "ae-public-rehearsal-v1" if kind == "grant" else "ae-intake-" + kind + "-v1"
        with tempfile.TemporaryDirectory() as temp:
            sig = Path(temp) / "proof"
            with os.fdopen(os.open(sig, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(signature)
            result = subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", path, "-I", role,
                                     "-n", namespace, "-s", sig], input=raw, cwd=temp, capture_output=True,
                                    timeout=10, env={"LC_ALL": "C", "HOME": os.devnull})
        require(result.returncode == 0 and self.public_anchor(role) == (path, public_key),
                "unverified-intake-original")

    def read(self, source):
        if source is None:
            return native_origin.binding(self.ask("resolve", {}))
        # Legacy offline import is diagnostic only. No production verb accepts a source file.
        directory(source)
        self.export_path = source
        raw = raw_file(source / "native.json")
        signature = raw_file(source / "native.sig")
        self.verify("origin", "native", raw, signature)
        self.proofs.extend([raw, signature])
        value = fields(frame(raw), "source proof")
        self.source = value["source"]
        return native_origin.verify(self.source, value["proof"])

    def ask(self, action, query, *, next_at=None):
        """Only read originals, archive an exact append or request a decision by key.

        The policy receives only the original consumption key at issue. Interrupted calls use lookup only.
        """
        issuer = CHANNELS[action]
        if next_at is not None:
            require(action in EFFECTS, "invalid-intake-request")
            before_send(next_at)
        if action == "issue":
            fields(query, "key")
            digest(query["key"])
        if action == "retain":
            fields(query, "key previous head")
            digest(query["key"])
            digest(query["head"])
            if query["previous"] is not None:
                digest(query["previous"])
        sent = int(time.time())
        caller = self.identity(os.getpid())
        request = dict(version=2, action=action, query=query, nonce=nonce(), at=sent,
                       scope=self.scope, launch=caller["launch"])
        if next_at is not None:
            request["next_at"] = next_at
            before_send(next_at)
        with sighting.inquiry(request) as seen:
            raw, peer = self.exchange(request, issuer)
            result = self.check(request, raw, peer)
            original = wire(request)
            self.proofs.extend([original, raw])
            sighting.verified(seen, original, raw, result)
            if "refused" in result:
                reason = fields(result, "refused")["refused"]
                refusal = Refused if action in EFFECTS else Blocked
                raise refusal(reason if allowed_failure(action, reason) else "independent-" + action + "-unavailable")
            if action in ("lookup", "current") and "until" in query:
                from . import goal_link
                # Keep the original proof pair even if the reply spent the last millisecond.
                goal_link.check_read()
            return result

    def exchange(self, request, issuer):
        action = request["action"]
        path, expected = self.locate(issuer)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                # An independent inspection or policy reconstruction may include full Git history
                # and multiple source reads. The response must still be newly issued.
                connection.settimeout(MAX_AGE)
                connection.connect(str(path))
                peer = self.identity(peer_pid(connection), issuer)
                require(peer == expected, "unverified-intake-peer")
                raw = wire(request)
                if action in EFFECTS:
                    # Do not rewrite the original intent in the envelope. Both
                    # launch identities can expire during encoding or connect.
                    caller = self.identity(os.getpid())
                    require(caller["launch"] == request["launch"], "unverified-intake-peer")
                    limit = min(caller["through"], peer["through"]) * 1000
                    before_send(min(request.get("next_at", limit), limit))
                connection.sendall(raw)
                connection.shutdown(socket.SHUT_WR)
                with connection.makefile("rb") as stream:
                    raw = stream.read(LIMIT + 1)
                require(self.identity(peer_pid(connection), issuer) == peer, "unverified-intake-peer")
        except OSError:
            raise Blocked("independent-" + action + "-unavailable") from None
        require(0 < len(raw) <= LIMIT, "invalid-intake-response")
        return raw, peer

    def check(self, request, raw, peer):
        event = fields(frame(raw), "request at until result launch scope")
        require(peer["role"] == CHANNELS[request["action"]] and event["launch"] == peer["launch"]
                and event["scope"] == request["scope"] == self.scope, "wrong-intake-issuer")
        now = int(time.time())
        require(event["request"] == fingerprint(request) and request["at"] <= natural(event["at"])
                <= now < natural(event["until"]) <= event["at"] + 60 and now <= request["at"] + MAX_AGE
                and type(event["result"]) is dict,
                "stale-or-misdirected-intake-proof")
        return event["result"]

    def current(self, origin):
        from . import goal_link
        query = dict(key=origin["key"], cursor=origin["cursor"])
        until = goal_link.association_limit()
        if until is not None:
            comm = getattr(self, "commission", None)
            require(comm and comm.role == "monitor", "unverified-intake-peer")
            query["until"] = until
            goal_link.check_read()
        result = self.ask("current", query)
        goal_link.check_read()
        require(native_origin.binding(result) == origin, "revoked-or-changed-delegation")

    def current_site(self, permit, site):
        """Do not consume a stale precheck after a slow history or goal read."""
        from . import site_link
        require(fingerprint(site_link.held(self, permit)) == site, site_link.CHANGED)
