"""Foreground adapters for existing independent local principals. No shell, daemon or new identity."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from delivery.common import (Blocked, MAX_AGE, UNAVAILABLE, canonical, digest, fields, fingerprint,
                             identifier, require, response_bytes)
from delivery.flow import LIMIT, directory, frame, raw_file, wire
from delivery.private_order import natural
from . import entry, goal_link, handoff, investigation, issuer, keeper, monitor, observer, origin, policy, seed
from . import site_custody, site_link
from .sources import CHANNELS, EFFECTS, ISSUERS, POLICY, Sources, allowed_failure, fact, outside, peer_pid, protected

CALLERS = {
    "goal-check": {"coordinator", POLICY}, "goal-order": {"origin"},
    "resolve": {"coordinator", POLICY, "monitor", "inspector"},
    "current": {"coordinator", POLICY, "monitor", "inspector"},
    "guard": {"coordinator"}, "retain": {"coordinator"},
    "site-precheck": {"coordinator"}, "site-bind": {"coordinator"},
    "lookup": {"coordinator", POLICY, "inspector"},
    "inspect": {"coordinator", POLICY}, "original-inspection": {"coordinator"},
    "admit": {"coordinator", "monitor"},
    "issue": {"coordinator"}, "original-grant": {"monitor"},
}
KNOWN_FAILURES = (OSError, KeyError, ValueError, TypeError, IndexError, RecursionError, subprocess.SubprocessError)


def launch_limit(next_at, caller, receiver):
    return goal_link.earliest(next_at, min(natural(side["through"]) for side in (caller, receiver)) * 1000)


def check_window(permit, next_at, caller, receiver):
    # A transport deadline can only restrict the independent permit.
    # It is never a claim to the original coordinator's authority.
    if "goal" in permit:
        require(type(next_at) is int and next_at <= permit["through"] * 1000, goal_link.WRONG)
    # The wire value still has to match the original intent. Each side's
    # authenticated launch can end sooner, independently of that value.
    until = min(launch_limit(next_at, caller, receiver), natural(permit["through"]) * 1000)
    goal_link.check_deadline(until)
    return until


def runtime_locator():
    """Compile the source's private, pre-injected selectors. No answer, text, path or command is accepted."""
    def required(name):
        value = os.environ.get("AE_INTAKE_" + name)
        require(value, "missing-native-delegation")
        return identifier(value)

    sources = [v for v in ("REQUEST_EVENT", "REQUEST_MESSAGE", "HANDOFF") if "AE_INTAKE_" + v in os.environ]
    require(len(sources) == 1, "ambiguous-native-decision" if sources else "missing-native-delegation")
    require(sources[0] == "HANDOFF" or "AE_INTAKE_UPDATES" not in os.environ, "missing-native-delegation")
    if sources[0] == "HANDOFF":
        require("AE_INTAKE_MESSAGE_LIMIT" not in os.environ, "ambiguous-native-decision")
        request = dict(handoff=required("HANDOFF"), run=required("ORIGIN_RUN"),
                       generation=natural(int(required("ORIGIN_GENERATION"))), sender=required("ORIGIN_SENDER"))
        if "AE_INTAKE_MADE_LINK" in os.environ:
            request["link"] = required("MADE_LINK")
        if "AE_INTAKE_UPDATES" in os.environ:
            request["updates"] = os.environ["AE_INTAKE_UPDATES"].split(",")
        handoff.selectors(request)
    elif sources[0] == "REQUEST_EVENT":
        require("AE_INTAKE_MESSAGE_LIMIT" not in os.environ, "ambiguous-native-decision")
        request = dict(event=origin.event_id(required("REQUEST_EVENT")))
    else:
        request = dict(message=required("REQUEST_MESSAGE"), limit=natural(int(required("MESSAGE_LIMIT"))))
        require(request["limit"] <= 100, "native-owner-original-unavailable")
    if "AE_INTAKE_DIRECTIVE" in os.environ:
        require(sources[0] == "HANDOFF" and "AE_INTAKE_QUESTION" not in os.environ
                and "updates" not in request and "link" not in request, "ambiguous-native-decision")
        decision = dict(directive=digest(required("DIRECTIVE")))
    else:
        decision = dict(question=origin.event_id(required("QUESTION")))
    return dict(session=policy.own_session(), tenant=required("TENANT"), item=natural(int(required("ITEM"))),
                request=request, orca=digest(required("ORCA_DIGEST")), **decision)


def route(facts, identity=None):
    if facts is None:
        selected = runtime_locator()
        require(identity is not None and identity["role"] == "origin"
                and identity["scope"] == fingerprint(selected) and identity["session"] == selected["session"],
                "origin-context-required")
        return selected
    source = fields(fact(facts, "route", "missing-native-delegation"), "scope route")
    if "handoff" in source["route"]["request"]:
        require(source["scope"] == fingerprint(source["route"]), "origin-context-required")
    if identity is not None:
        require(source["scope"] == identity["scope"] and source["route"]["session"] == identity["session"],
                "origin-context-required")
    return source["route"]


class Peer:
    """All routing and addresses come from the bound launch, never the request."""

    def __init__(self, role, ports, facts, *, home=None, archive=None):
        self.role, self.ports, self.facts = role, ports, facts
        self.home, self.archive = home, archive
        self.identity = ports.identity(os.getpid(), role)
        self.seen = {}
        self.permit = None
        if role == "monitor":
            self.monitor = monitor.Monitor(ports, facts, home, archive)
        if role == "inspector":
            self.observer = observer.Observer(facts, ports.scope)

    def respond(self, raw, caller):
        """The transport supplies a kernel-verified peer. No user-selected client or operation code."""
        request = fields(frame(raw), "version action query nonce at launch scope", "next_at")
        action = request["action"]
        now = int(time.time())
        require(type(request["version"]) is int and request["version"] == 2 and CHANNELS.get(action) == self.role
                and caller["role"] in CALLERS[action] and caller["dispatch"] is None
                and request["scope"] == self.ports.scope == caller["scope"] == self.identity["scope"]
                and request["launch"] == caller["launch"] and caller["launch"] != self.identity["launch"]
                and natural(request["at"]) <= now < request["at"] + 60, "unverified-intake-peer")
        self.seen = {ch: end for ch, end in self.seen.items() if end > now}
        challenge = digest(request["nonce"])
        require(challenge not in self.seen, "replayed-intake-request")
        self.seen[challenge] = request["at"] + 60
        try:
            if "next_at" in request:
                require(action in EFFECTS and type(request["next_at"]) is int, goal_link.WRONG)
                goal_link.check_deadline(request["next_at"])
            result = self.handle(action, request["query"], caller, next_at=request.get("next_at"))
        except Blocked as error:
            result = dict(refused=error.reason if allowed_failure(action, error.reason) else UNAVAILABLE)
        except KNOWN_FAILURES:
            result = dict(refused=UNAVAILABLE)
        finally:
            self.ports.proofs.clear()
        at = int(time.time())
        until = min(at + 60, self.identity["through"], caller["through"])
        require(request["at"] <= at < until and at <= request["at"] + MAX_AGE, "stale-or-misdirected-intake-proof")
        return wire(dict(request=fingerprint(request), at=at, until=until, result=result,
                         launch=self.identity["launch"], scope=self.ports.scope))

    def handle(self, action, query, caller, *, next_at=None):
        if self.role == "origin":
            trust = self.facts if self.facts is not None else self.ports.root
            if action == "goal-check":
                from .goal_link import respond
                return respond(self, route(self.facts, self.identity), query, caller, trust=trust)
            if action == "current" and "until" in query:
                # Only the original custodian's two existing rechecks carry
                # the shorter association deadline. Keep the original query intact.
                fields(query, "key cursor until")
                comm = getattr(self.ports, "commission", None)
                until = natural(query["until"])
                require(comm and caller["role"] == "monitor" and caller == comm.members["monitor"]
                        and until <= launch_limit(None, caller, self.identity), goal_link.WRONG)
                with goal_link.association_reads(until):
                    source = route(self.facts, self.identity)
                    goal_link.check_read()
                    record = origin.resolve(source, seed.CONTROL, trust=trust, subject=self.identity.get("subject"))
                    require(query["key"] == record["key"] and query["cursor"] == record["cursor"],
                            "revoked-or-changed-delegation")
                    return record
            fields(query, "" if action == "resolve" else "key cursor")
            record = origin.resolve(route(self.facts, self.identity), seed.CONTROL, trust=trust,
                                    subject=self.identity.get("subject"),
                                    until=launch_limit(None, caller, self.identity))
            if action == "current":
                require(query == dict(key=record["key"], cursor=record["cursor"]),
                        "revoked-or-changed-delegation")
            return record
        key = digest(query["key"])
        if self.role == POLICY:
            return self.policy(action, query, key, caller, next_at=next_at)
        if self.role == "inspector":
            fields(query, "key subject")
            original = self.ports.ask("lookup", dict(key=key, kind="subject"))
            require(canonical(original["subject"]) == canonical(query["subject"]), "wrong-inspection-subject")
            permit = original["permit"]
            read_only = action == "original-inspection" or caller["role"] == POLICY
            if not read_only:
                if "goal" in permit:
                    require(original.get("inspection_until") == next_at, goal_link.WRONG)
                next_at = check_window(permit, next_at, caller, self.identity)
            self.ports.current(permit["origin"])
            if caller["role"] == "coordinator":
                require(permit["coordinator"] == caller["session"], "not-exclusive-coordinator")
            goal_link.check_deadline(next_at)
            return investigation.collect(query, permit=permit, inspector=self.ports.keys["inspector"],
                                         archive=self.archive, observer=self.observer, original=read_only,
                                         next_at=next_at)
        require(self.role == "monitor", "unverified-intake-peer")
        if action == "goal-order":
            # No callback to the waiting origin or the live holder.
            return self.monitor.opening(query)
        if action == "lookup" and caller["role"] in (POLICY, "inspector"):
            # Never call back into a waiting issuer. Only the authenticated, already-consumed
            # registration is eligible for the independent preparation and inspection queries.
            require(query["kind"] == ("preparation" if caller["role"] == POLICY else "subject")
                    and self.ports.read(None)["key"] == key, "wrong-custody-subject")
            return self.monitor.lookup(query, caller)
        if action == "lookup" and query["kind"] == "association":
            # This is a query on the original live monitor. Never resolve a new permit for it.
            return self.monitor.read_association(query, self.permit, caller)
        if self.permit is None:
            self.permit = self.ports.ask("admit", dict(key=key))
        permit = self.permit
        require(permit["origin"]["key"] == key and permit["coordinator"] == caller["session"]
                and directory(self.home) == permit["location"] and int(time.time()) < permit["through"],
                "not-exclusive-coordinator")
        if action == "guard":
            return self.monitor.guard(query, permit, caller)
        if action in ("site-precheck", "site-bind"):
            fields(query, "key")
            self.monitor.check_window(permit)
            if action == "site-precheck":
                # Preflight may precede the first goal check. It can only read a held packet.
                until = min(launch_limit(next_at, caller, self.identity), permit["through"] * 1000)
                with goal_link.commands(until):
                    return site_custody.precheck(self.monitor, permit, next_at=until)
            saved, original = self.monitor.enrolled(key)
            require(canonical(original) == canonical(permit)
                    and saved["requester"] == dict(pid=caller["pid"], launch=caller["launch"])
                    and saved["rows"]["intent-site"]["inputs"]["next_at"] == next_at, site_link.PENDING)
            until = check_window(permit, next_at, caller, self.identity)
            with goal_link.commands(until):
                return site_custody.evidence(self.ports, self.archive, saved, issuing=self.monitor, next_at=until)
        if action == "lookup":
            if query["kind"] == "history":
                fields(query, "key kind")
                return self.monitor.history(permit)
            require(query["kind"] in ("registry", "field", "site", "authorization", "original",
                                      "checkpoint", "interruption"),
                    "wrong-custody-subject")
            return self.monitor.lookup(query, caller)
        self.monitor.check_window(permit)
        if query["previous"] is None:
            reg = frame(raw_file(self.home / "custody" / key[7:] / "claim"))["registration"]
            require(getattr(self.monitor, "site_stamp", None) ==
                    fingerprint(site_link.held(self.ports, permit, reg)), site_link.CHANGED)
        return keeper.retain(query, vault=self.archive, home=self.home, keys=self.ports.keys,
                             permit=permit, requester=caller, registration=getattr(self.ports, "registration", None),
                             monitor_seen=getattr(self.ports, "monitor_seen", None))

    def policy(self, action, query, key, caller, *, next_at=None):
        if action != "original-grant":
            fields(query, "key")
        # Resolving the permit itself checks the local tool tree. Only issue
        # starts new work. The independent permit can still shorten this limit.
        limit = launch_limit(next_at, caller, self.identity) if action == "issue" else None
        with goal_link.commands(limit):
            permit = issuer.resolve(dict(key=key), ports=self.ports, home=self.home, facts=self.facts)
        if caller["role"] == "coordinator":
            require(permit["coordinator"] == caller["session"], "not-exclusive-coordinator")
        if action == "admit":
            return permit
        if action == "original-grant":
            return issuer.original(query, archive=self.archive, ports=self.ports, permit=permit)
        next_at = check_window(permit, next_at, caller, self.identity)
        holder = issuer.Holder(self.ports, self.facts, self.home, self.archive, permit)
        return issuer.issue(query, archive=self.archive, ports=self.ports, home=self.home, permit=permit,
                            holder=holder, next_at=next_at)

    def connection(self, conn):
        conn.settimeout(30)
        caller = self.ports.identity(peer_pid(conn))
        require(self.ports.identity(os.getpid(), self.role) == self.identity, "unverified-intake-peer")
        with conn.makefile("rb") as stream:
            raw = stream.read(LIMIT + 1)
        require(0 < len(raw) <= LIMIT and self.ports.identity(peer_pid(conn)) == caller,
                "invalid-intake-request")
        reply = self.respond(raw, caller)
        require(len(reply) <= LIMIT and self.ports.identity(peer_pid(conn)) == caller, "invalid-intake-response")
        conn.sendall(reply)

    def serve(self):
        """One pre-enrolled delegation, foreground only. Do not replace or unlink anyone else's endpoint."""
        path = self.ports.endpoint(self.identity)
        require(path.parent.is_dir() and path.parent.resolve(strict=True) == path.parent
                and not os.path.lexists(path), "independent-port-unavailable")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            owned = path.lstat()
            try:
                server.listen(4)
                while (remaining := self.identity["through"] - time.time()) > 0:
                    server.settimeout(remaining)
                    try:
                        conn, _ = server.accept()
                    except socket.timeout:
                        break
                    with conn:
                        try:
                            self.connection(conn)
                        except (Blocked, *KNOWN_FAILURES):
                            # Invalid peers and interrupted calls receive no fallback or error details.
                            continue
            finally:
                if os.path.lexists(path) and os.path.samestat(owned, path.lstat()):
                    path.unlink()
        return dict(result="peer-window-ended", admitted=False)


def parse(args):
    flags = [v.partition("=")[0] for v in args if v.startswith("--")]
    require(len(flags) == len(set(flags)), "usage")
    parser = entry.Arguments(description=__doc__, allow_abbrev=False)
    verbs = parser.add_subparsers(dest="role", required=True, parser_class=entry.Arguments)
    for role in ["locate-origin", "verify-origin", "reconcile", "inspect-root", "inspect-runtime", "probe-once",
                 "probe-coordinator", "once", "role-input", "role-report", *sorted(ISSUERS)]:
        sub = verbs.add_parser(role, allow_abbrev=False)
        if role in ("locate-origin", "inspect-runtime"):
            continue
        if role in ("role-input", "role-report"):
            sub.add_argument("--request", required=True, help="this role's assigned request fingerprint")
            continue
        if role in ("probe-once", "probe-coordinator", "once"):
            sub.add_argument("--trust", required=True, type=Path, help="protected one-order authority and observations")
            sub.add_argument("--red-source", type=Path, help="designated complete local RED repository")
            if role == "once":
                sub.add_argument("--mode", default="accept", choices=("prepare", "accept", "status", "resume"))
            continue
        if role == "reconcile":
            sub.add_argument("--trust", required=True, type=Path)
            continue
        if role == "inspect-root":
            sub.add_argument("--root", required=True, type=Path, help="private directory to identify, read only")
            continue
        if role in ("origin", "verify-origin"):
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument("--facts", type=Path, help="existing protected route")
            group.add_argument("--native", action="store_true", help="use the enrolled current-session selectors")
        else:
            sub.add_argument("--facts", required=True, type=Path, help="independent role-specific read-only source")
        if role == "verify-origin":
            sub.add_argument("--trust", type=Path, help="required for native runtime selectors")
            continue
        sub.add_argument("--trust", required=True, type=Path, help="protected local subjects and public signer")
        if role != "origin":
            sub.add_argument("--archive", required=True, type=Path, help="this principal's dedicated private vault")
        if role in ("monitor", POLICY):
            sub.add_argument("--home", required=True, type=Path, help="protected original intake home")
        if role == POLICY:
            sub.add_argument("--red-source", type=Path, help="designated complete local RED repository")
    return parser.parse_args(args)


def run(args):
    if args.role == "reconcile":
        from .continuity import reconcile
        return reconcile(args.trust)
    if args.role == "inspect-runtime":
        from .commission import executable
        image, anchor = executable()
        return dict(result="foreground-runtime", admitted=False, python=anchor,
                    split=image != Path(sys.executable).resolve(strict=True))
    if args.role in ("role-input", "role-report"):
        from .role_io import client
        return client(args)
    if args.role == "probe-coordinator":
        from .oneshot import probe_coordinator
        return probe_coordinator(args)
    if args.role in ("once", "probe-once"):
        from .oneshot import sponsor
        return sponsor(args)
    if args.role == "locate-origin":
        return dict(result="native-locator", admitted=False, scope=fingerprint(runtime_locator()))
    if args.role == "inspect-root":
        outside(seed.CONTROL, args.root)
        return dict(result="private-directory-identity", admitted=False, location=directory(args.root))
    roots = [value for name, value in vars(args).items()
             if name not in ("facts", "trust") and isinstance(value, Path)]
    if args.facts is not None:
        outside(seed.CONTROL, args.facts, *roots)
        protected(args.facts)
    if args.role == "verify-origin":
        # A private, non-authorizing diagnostic. Never print the question, answer, session or item.
        require(bool(args.trust) == args.native, "usage")
        identity = None
        if args.native:
            outside(seed.CONTROL, args.trust)
            identity = Sources(args.trust, probe_source=True).identity(os.getpid(), "origin")
        proof = origin.resolve(route(args.facts, identity), seed.CONTROL, trust=args.trust or args.facts,
                               subject=identity.get("subject") if identity else None,
                               until=identity["through"] * 1000 if identity else None)
        result = dict(result="verified-native-context", admitted=False, mandate=issuer.mandate(proof))
        if args.native:
            result.update(key=proof["key"], scope=identity["scope"])
        return result
    require(seed.contract(), "unsupported-public-contract")
    outside(seed.CONTROL, args.trust, *roots)
    ports = Sources(args.trust)
    ports.red_source = getattr(args, "red_source", None)
    archive = getattr(args, "archive", None)
    home = getattr(args, "home", None)
    ports.authorize_local(args.role, home=home, archive=archive)
    return Peer(args.role, ports, args.facts, home=home, archive=archive).serve()


def main():
    os.umask(0o077)
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    try:
        if sys.argv[1:2] == ["_peer"]:
            from .oneshot import child
            result, code = child(sys.argv[2:]), 0
        else:
            result, code = run(parse(sys.argv[1:])), 0
    except Blocked as error:
        result, code = dict(reason=error.reason), 2 if error.reason == "usage" else 1
        if hasattr(error, "intake_goal"):
            result["goal"] = error.intake_goal
    except KNOWN_FAILURES:
        result, code = dict(reason=UNAVAILABLE), 1
    sys.stdout.buffer.write(response_bytes(result, code == 0))
    return code
