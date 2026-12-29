"""One foreground rendezvous of the original and the dedicated native coordinators.

The authenticated origin launches exactly three pinned helper processes. Only those children get
the internal peer descriptors. All public work stays in the dedicated coordinator's controller.
No command, launch environment, credential, PID or executable is supplied by a client message.
"""
import fcntl
import os
import select
import socket
import stat
import struct
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

from delivery.common import Blocked, MAX_AGE, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import LIMIT, frame, wire
from delivery.journal import nonce
from delivery.native_process import environment, invoke
from delivery.private_order import natural
from . import custody, goal_link, handoff, origin, peer, policy, role_io, seed, sighting, transient
from .commission import COORDINATOR, HOST, MONITOR, ROLES, Commission
from .sources import EFFECTS, ISSUERS, POLICY, before_send, fact, outside, peer_pid

CHILDREN = (MONITOR, "inspector", POLICY)
MODES = {"prepare", "accept", "resume", "status"}
CLOSED = "independent-port-unavailable"
INVALID = "unverified-intake-peer"


def _packet(data, next_at):
    raw = wire(data)
    require(0 < len(raw) <= LIMIT, "invalid-intake-request")
    packet = struct.pack("!I", len(raw)) + raw
    sighting.encoded(packet)
    # Check after encoding. A live association reply is limited explicitly,
    # never by a field supplied in the result.
    before_send(goal_link.earliest(data.get("next_at"), next_at) if "action" in data else next_at)
    return packet


def send(sock, data, *, next_at=None):
    sock.sendall(_packet(data, next_at))
    sighting.handed()


def _reply_limit(request, reply):
    """Only a successful live read is time-limited. Keep refusals and archive replies."""
    if "refused" in reply["result"]:
        fields(reply["result"], "refused")
        return None
    action, query = request["action"], request["query"]
    if ((action == "lookup" and query.get("kind") == "association")
            or (action == "current" and "until" in query)):
        return natural(query["until"])
    return None


def receive(sock):
    prefix = sighting.Prefix()

    def exact(length, *, body=False):
        parts = bytearray()
        while len(parts) < length:
            chunk = sock.recv(length - len(parts))
            require(chunk, CLOSED)
            prefix.add(chunk, complete=body and len(parts) + len(chunk) == length)
            parts.extend(chunk)
        return bytes(parts)
    size, = struct.unpack("!I", exact(4))
    require(0 < size <= LIMIT, "invalid-intake-response")
    return frame(exact(size, body=True))


def transmit(sock, channels, *, next_at=None):
    handles = [connection.fileno() for _, connection in sorted(channels.items())]
    goal_link.check_deadline(next_at)
    require(socket.send_fds(sock, [b"F"], handles) == 1, CLOSED)


def channels_for(sock, role, stack):
    """Transfer one connected channel per role. Descriptors are never inherited on exec."""
    require(role in ROLES, INVALID)
    peers = sorted(ROLES - {role})
    tag, descriptors, flags, _ = socket.recv_fds(sock, 1, len(peers))
    pending = set(descriptors)
    channels = {}
    try:
        require(tag == b"F" and len(descriptors) == len(pending) == len(peers)
                and not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC), INVALID)
        for name, fd in zip(peers, descriptors):
            os.set_inheritable(fd, False)
            require(stat.S_ISSOCK(os.fstat(fd).st_mode), INVALID)
            conn = stack.enter_context(socket.socket(fileno=fd))
            pending.remove(fd)
            require(conn.family == socket.AF_UNIX and conn.type == socket.SOCK_STREAM, INVALID)
            conn.getpeername()  # reject a detached endpoint or a listening socket
            conn.settimeout(MAX_AGE)
            channels[name] = conn
        return channels
    finally:
        for fd in pending:
            os.close(fd)


def member(comm, role, pid, *, session=None):
    return dict(pid=pid, role=role, subject=comm.subjects[role], scope=comm.scope, launch=nonce(),
                at=int(time.time()), through=comm.policy["through"], dispatch=None, session=session)


class Bound(transient.PublicRoot):
    """Use the authenticated foreground endpoints instead of a per-PID registry service."""
    def __init__(self, comm, channels, ticket):
        self.commission, self.channels = comm, channels
        self.scope, self.subjects, self.storage = comm.scope, comm.subjects, comm.storage
        self.root, self.red_source = comm.root, comm.red_source
        self.signers = comm.paths["exchange"] / POLICY
        fields(ticket, "request result")
        public = transient.verify_proof(comm, ticket["request"], ticket["result"], self.signers)
        self.keys = {name: comm.subjects[name] for name in ISSUERS}
        self.keys[POLICY] = sha256(public)
        require(self.keys[POLICY] not in comm.subjects.values(), "non-independent-trust")
        self.registration = ticket["request"]["registration"]
        self.proofs = []

    def identity(self, pid, role=None):
        comm = self.commission
        rows = [row for row in comm.members.values() if row["pid"] == pid]
        require(len(rows) == 1 and (role is None or rows[0]["role"] == role)
                and int(time.time()) < rows[0]["through"], INVALID)
        if pid == os.getpid():
            comm.local_role(rows[0]["role"])
            if role == "origin":
                return dict(rows[0], session=policy.own_session())
        return rows[0]

    def exchange(self, request, issuer):
        comm = self.commission
        require(issuer in self.channels and comm.role in peer.CALLERS[request["action"]], INVALID)
        comm.recheck()
        target = self.channels[issuer]
        before_send(request.get("next_at"))
        limit = comm.policy["through"] * 1000 if request["action"] in EFFECTS else None
        if request["action"] == "lookup" and request["query"].get("kind") == "association":
            # The original policy read and the encoding can both spend the admitted window.
            limit = min(request["query"]["until"], comm.policy["through"] * 1000)
        if request["action"] == "current" and comm.role == MONITOR:
            limit = goal_link.command_limit()
        if goal_link.association_limit() is not None:
            require(natural(request["query"].get("until")) == goal_link.association_limit() == limit, INVALID)
        send(target, request, next_at=limit)
        answer = receive(target)
        # Sources.ask retains the verified exchange before allowing live use.
        return wire(answer), self.identity(comm.members[issuer]["pid"], issuer)

    def serve(self):
        with ExitStack() as stack:
            self._serve(stack)

    def _serve(self, stack):
        comm = self.commission
        archive = comm.paths.get(comm.role)
        home = comm.paths["home"] if comm.role in (MONITOR, POLICY) else None
        actor = peer.Peer(comm.role, self, None if comm.role == "origin" else comm.root, home=home, archive=archive)
        connections = {conn: comm.members[name] for name, conn in self.channels.items()}
        workers = {}
        if comm.role == MONITOR and comm.action in ("accept", "resume"):
            workers = {stack.enter_context(role_io.listen(comm, role)): role for role in policy.ROLES}
        while (remaining := comm.policy["through"] - time.time()) > 0:
            watch = getattr(comm, "watch", None) if comm.role == "origin" else None
            budget = watch.wait_limit(remaining) if watch else remaining
            ready, _, _ = select.select([*connections, *workers], [], [], budget)
            if watch and watch.wait_limit(remaining) == 0:
                comm.recheck()
                watch.observe("timeout")
                if not ready:
                    continue
            if not ready:
                break
            for sock in ready:
                if sock in workers:
                    link, _ = sock.accept()
                    with link:
                        try:
                            role_io.serve(actor.monitor, workers[sock], link)
                        except (Blocked, *peer.KNOWN_FAILURES):
                            # No input or diagnostic details cross a refused role capability.
                            continue
                    continue
                if not sock.recv(1, socket.MSG_PEEK):
                    return
                comm.recheck()
                # Caller identity is fixed by the endpoint transferred by the supervisor,
                # never by a pid, role, session or --from supplied in an RPC.
                opening = actor.monitor.first_opening if comm.role == MONITOR else None
                seen = None
                if opening and connections[sock]["role"] == COORDINATOR:
                    key, head, order, _, _, expires = opening
                    seen = dict(side="monitor", key=key, head=head, order=order, until=expires)
                # A truncated request here cannot be attributed to the lookup.
                with sighting.observe(seen):
                    request = receive(sock)
                query = request.get("query")
                if (seen and request.get("action") == "lookup" and type(query) is dict
                        and query.get("kind") == "association" and query.get("key") == comm.key):
                    seen.update(decoded_at=goal_link.goal.now_ms(), request=fingerprint(request))
                    # Even an early refusal can precede the first clock check.
                    # Record the narrower observed limit, never grant it.
                    if type(query.get("until")) is int and query["until"] > 0:
                        seen["until"] = min(seen["until"], query["until"])
                    self.monitor_seen = seen
                else:
                    seen = None
                with sighting.observe(seen):
                    answer = frame(actor.respond(wire(request), connections[sock]))
                    if seen is not None and "refused" in answer["result"]:
                        seen["refused_at"] = goal_link.goal.now_ms()
                    send(sock, answer, next_at=_reply_limit(request, answer))


def cage(comm, role, argv):
    """Additional inherited macOS restrictions. They cannot grant access or prove isolation.

    The enrolled host must already restrict the parent, siblings, other workers, Orca sessions,
    native channels, unlisted resources and revocation. No profile or command comes from an order.
    """
    require(sys.platform == "darwin" and role in (*CHILDREN, COORDINATOR), HOST)
    roots = dict(comm.paths, control=seed.CONTROL, originals=comm.root, credentials=transient.inbox())
    profile, params = ["(version 1)", "(allow default)"], []
    writable = {MONITOR: {MONITOR, "exchange"}, "inspector": {"inspector"},
                POLICY: {POLICY, "credentials"}, COORDINATOR: {"home"}}[role]
    visible = writable | {"control", "originals", "exchange"}
    if role in (POLICY, MONITOR):
        visible.add("home")
    for index, (name, root) in enumerate(sorted(roots.items())):
        if name in writable:
            continue
        label = "P" + str(index)
        params.extend(["-D", label + "=" + str(root)])
        deny = "file-write*" if name in visible else "file-read* file-write*"
        profile.append(f'(deny {deny} (subpath (param "{label}")))')
    return ["/usr/bin/sandbox-exec", *params, "-p", "\n".join(profile), *argv]


@contextmanager
def spawn(comm, role):
    require(role in CHILDREN and comm.role == "origin", INVALID)
    # Fresh interpreter; never inherit the original Bot's mailbox, signing agent or any credential fd.
    with ExitStack() as handles:
        parent, child = socket.socketpair()
        handles.enter_context(parent)
        handles.enter_context(child)
        parent.settimeout(MAX_AGE)
        args = [str(comm.launcher), "-IBS", str(seed.ENTRY.with_name("ae-intake-peer")),
                "_peer", role, str(child.fileno()), str(comm.root)]
        if comm.red_source:
            args.append(str(comm.red_source))
        env = environment("git")
        # Commission re-hashes the CLI in each child. Pass only its locator,
        # never the origin's Orca identity, terminal or user data directory.
        if "ORCA_CLI_COMMAND" in os.environ:
            env["ORCA_CLI_COMMAND"] = os.environ["ORCA_CLI_COMMAND"]
        if "proxy" in comm.policy:
            env["AE_DELIVERY_HTTPS_PROXY"] = os.environ.get("AE_DELIVERY_HTTPS_PROXY", "")
        process = subprocess.Popen(cage(comm, role, args), cwd=seed.CONTROL, env=env,
                                   pass_fds=(child.fileno(),), close_fds=True, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child.close()
        try:
            require(receive(parent) == dict(ready=role, authority=comm.authority), INVALID)
            comm.authenticate(process.pid)
            yield process.pid, parent
        finally:
            parent.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)


def socket_name(comm):
    path = comm.paths["exchange"] / ("a-" + nonce()[7:23] + ".sock")
    require(len(os.fsencode(path)) < 104, "intake-socket-path-too-long")
    return path


def check_paths(paths):
    """Check the longest real socket names before binding, key enrollment or any reservation."""
    custody.order_root(paths["home"])
    for name in ["a-" + "0" * 16, *(role + "-" + "0" * 12 for role in policy.ROLES)]:
        require(len(os.fsencode(paths["exchange"] / (name + ".sock"))) < 104, "intake-socket-path-too-long")


def foreground(args):
    """Same invocation on both native sides. No supplied role, home, session, Run or child command."""
    from . import entry
    outside(seed.CONTROL, args.trust, *([args.red_source] if args.red_source else []))
    actor = policy.own_session()
    approved = fact(args.trust, "policy", "missing-policy-decision")
    strict = getattr(args, "require_goal", False)
    require(not strict or "goal" in approved, "wrong-intake-goal")
    if actor != approved["coordinator"]:
        return sponsor(SimpleNamespace(role="once", **vars(args)))
    roles = fact(args.trust, "roles", "missing-independent-trust")
    home = Path(roles["paths"]["home"])
    selection = SimpleNamespace(action=args.mode, trust=args.trust, red_source=args.red_source,
                                once=True, home=home, require_goal=strict)
    with connect(selection) as ports:
        return entry.operate(selection, ports)


def rendezvous(comm, stack):
    """Bound the initial start-order race. Never rejoin after connection or replace a stale socket."""
    deadline = time.monotonic() + MAX_AGE
    delay = 0.05
    while True:
        comm.recheck()
        found = []
        for path in comm.paths["exchange"].glob("a-????????????????.sock"):
            try:
                if not stat.S_ISSOCK(path.lstat().st_mode):
                    continue
            except FileNotFoundError:
                continue
            link = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            link.settimeout(MAX_AGE)
            try:
                link.connect(str(path))
            except (ConnectionRefusedError, FileNotFoundError):
                link.close()
                continue
            found.append(link)
        if found:
            require(len(found) == 1, CLOSED)
            return found[0]
        remaining = min(deadline - time.monotonic(), comm.policy["through"] - time.time())
        require(remaining > 0, CLOSED)
        time.sleep(min(remaining, delay))
        delay = min(2, delay * 2)


def coordinator(comm):
    """Read *only this caller's* live, already designated dedicated Run. No creation or rebinding."""
    caller = policy.own_session()
    require(caller == comm.policy["coordinator"], "not-exclusive-coordinator")
    ctx = SimpleNamespace(config=comm.policy, root=seed.CONTROL)
    instance = origin.identify(ctx, caller, chat=True)
    run = handoff.current(ctx, invoke, caller, comm.binding["id"], comm.binding["consumer_generation"],
                          "wrong-orca-run")
    return fingerprint([instance, run])


def probe_coordinator(args):
    """Read-only half of the dedicated launch. No other mailbox, listener, or enrollment."""
    comm = Commission(args.trust, COORDINATOR, red_source=args.red_source)
    coordinator(comm)
    comm.recheck()
    return dict(result="verified-coordinator-binding", admitted=False)


def confirm(comm, hello):
    """Correlate this single conversation. A nonce or an acknowledgement cannot grant rights."""
    return dict(ready=COORDINATOR, window=fingerprint([comm.authority, comm.evidence, hello]))


def join(comm, link, run):
    """The dedicated caller checks its own binding again *before* the monitor can enroll."""
    pid = peer_pid(link)
    comm.authenticate(pid)
    require(receive(link) == dict(authority=comm.authority), INVALID)
    challenge = nonce()
    send(link, dict(action=comm.action, authority=comm.authority, binding=comm.binding, challenge=challenge))
    hello = fields(receive(link), "members proof action challenge")
    require(hello["challenge"] == challenge and hello["members"]["origin"]["pid"] == pid
            and hello["action"] == comm.action, INVALID)
    comm.attach(hello["members"])
    comm.enroll(hello["proof"])
    require(coordinator(comm) == run and peer_pid(link) == pid, "wrong-orca-run")
    comm.recheck()
    send(link, confirm(comm, hello))


@contextmanager
def connect(args):
    """The dedicated, independently confined coordinator's half of the one-use rendezvous."""
    comm = Commission(args.trust, COORDINATOR, home=args.home, red_source=args.red_source)
    require(not getattr(args, "require_goal", False) or "goal" in comm.policy, "wrong-intake-goal")
    comm.action = args.action
    check_paths(comm.paths)
    run = coordinator(comm)
    with ExitStack() as stack:
        link = rendezvous(comm, stack)
        join(comm, link, run)
        channels = channels_for(link, COORDINATOR, stack)
        ticket = receive(link)
        ports = Bound(comm, channels, ticket)
        require(coordinator(comm) == run, "wrong-orca-run")
        comm.recheck()
        yield ports


def enroll_child(comm, channels, mode, control, *, next_at=None):
    """The policy and custodian have a private, non-routable enrollment exchange before ready."""
    if comm.role == MONITOR:
        target = channels[POLICY]

        def enroll(request, *, original):
            send(target, dict(action="original" if original else "enroll", request=request),
                 next_at=None if original else next_at)
            return receive(target)

        ticket = transient.provision(comm, mode, enroll, next_at=next_at)
        send(target, dict(action="closed"))
        send(control, ticket)
    elif comm.role == POLICY:
        sender = channels[MONITOR]
        request = receive(sender)
        if request != dict(action="closed"):
            fields(request, "action request")
            require(request["action"] in ("original", "enroll"), INVALID)
            send(sender, transient.enrollment(comm, request["request"], original=request["action"] == "original",
                                              next_at=next_at))
            require(receive(sender) == dict(action="closed"), INVALID)


def child(args):
    require(len(args) in (3, 4) and args[0] in CHILDREN, INVALID)
    comm = Commission(Path(args[2]), args[0], red_source=Path(args[3]) if len(args) == 4 else None)
    with ExitStack() as stack:
        fd = int(args[1])
        require(fd > 2, INVALID)
        os.set_inheritable(fd, False)
        link = stack.enter_context(socket.socket(fileno=fd))
        link.settimeout(MAX_AGE)
        parent = peer_pid(link)
        require(parent == os.getppid(), INVALID)
        comm.authenticate(parent)
        send(link, dict(ready=comm.role, authority=comm.authority))
        hello = fields(receive(link), "members proof action", "next_at")
        require(hello["members"]["origin"]["pid"] == parent and hello["action"] in MODES, INVALID)
        comm.action = hello["action"]
        comm.attach(hello["members"])
        comm.enroll(hello["proof"])
        channels = channels_for(link, comm.role, stack)
        # This limit only narrows the original authenticated foreground window.
        # The coordinator cannot choose or renew it in a request.
        limited = "goal" in comm.policy and comm.action != "status" and comm.role in (MONITOR, POLICY)
        require(("next_at" in hello) == limited, INVALID)
        if limited:
            require(type(hello["next_at"]) is int and hello["next_at"] <= comm.policy["through"] * 1000, INVALID)
            goal_link.check_deadline(hello["next_at"])
        enroll_child(comm, channels, hello["action"], link, next_at=hello.get("next_at"))
        ports = Bound(comm, channels, receive(link))
        send(link, dict(ready=comm.role, anchor=ports.keys[POLICY]))
        ports.serve()
    return dict(admitted=False, result="foreground-peer-closed")


def _owner(comm, route, until=None):
    return origin.resolve(route, seed.CONTROL, trust=comm.root,
                          subject=comm.subjects["origin"] if "directive" in route else None,
                          until=goal_link.earliest(comm.policy["through"] * 1000, until))


def supervise(comm, link, route):
    pid = peer_pid(link)
    comm.authenticate(pid)
    send(link, dict(authority=comm.authority))
    selection = fields(receive(link), "action authority binding challenge")
    require(selection["authority"] == comm.authority and selection["action"] in MODES
            and selection["action"] == comm.action and digest(selection["challenge"])
            and canonical(selection["binding"]) == canonical(comm.binding), INVALID)
    with ExitStack() as stack:
        peers = {role: stack.enter_context(spawn(comm, role)) for role in CHILDREN}
        peers[COORDINATOR] = (pid, link)
        members = {role: member(comm, role, p, session=comm.policy["coordinator"] if role == COORDINATOR else None)
                   for role, (p, _) in peers.items()}
        members["origin"] = member(comm, "origin", os.getpid(), session=fingerprint(route["session"]))
        comm.attach(members)
        require(_owner(comm, route) == comm.proof, "revoked-or-changed-delegation")
        hello = dict(members=members, proof=comm.proof, action=selection["action"])
        offer = dict(hello, challenge=selection["challenge"])
        send(link, offer)
        require(receive(link) == confirm(comm, offer) and peer_pid(link) == pid, INVALID)
        comm.authenticate(pid)
        require(_owner(comm, route) == comm.proof, "revoked-or-changed-delegation")
        comm.recheck()
        # No enrollment message or peer descriptor reaches a child until both native
        # contexts have rechecked their own live Run and the same pre-authorized window.
        watch = getattr(comm, "watch", None)
        require((watch is not None) == ("goal" in comm.policy and comm.action != "status"), INVALID)
        until = None
        if watch is not None:
            due = watch.gate("resume")
            # Legacy foreground goals can exhaust their prompts. Even then
            # enrollment is capped by the independently fixed delegation.
            until = comm.policy["through"] * 1000
            if due is not None:
                until = min(until, due)
        graph = {name: {} for name in ROLES}
        for first, second in combinations(sorted(ROLES), 2):
            left, right = socket.socketpair()
            for src, dst, channel in ((first, second, left), (second, first, right)):
                stack.enter_context(channel)
                channel.settimeout(MAX_AGE)
                graph[src][dst] = channel
        for role, (_, control) in peers.items():
            if role != COORDINATOR:
                goal_link.check_deadline(until)
                limited = watch is not None and role in (MONITOR, POLICY)
                send(control, dict(hello, next_at=until) if limited else hello)
            transmit(control, graph[role], next_at=until)
            for channel in graph[role].values():
                channel.close()
        ticket = receive(peers[MONITOR][1])
        ports = Bound(comm, graph["origin"], ticket)
        for role in CHILDREN:
            control = peers[role][1]
            send(control, ticket)
            require(receive(control) == dict(ready=role, anchor=ports.keys[POLICY]), INVALID)
        require(_owner(comm, route, until) == comm.proof, "revoked-or-changed-delegation")
        send(link, ticket, next_at=until)
        ports.serve()


def sponsor(args):
    """No daemon. One authorized origin, one authenticated coordinator, one finite window."""
    comm = Commission(args.trust, "origin", red_source=args.red_source)
    require(not getattr(args, "require_goal", False) or "goal" in comm.policy, "wrong-intake-goal")
    comm.action = getattr(args, "mode", "accept")
    check_paths(comm.paths)
    route = peer.runtime_locator()
    require("handoff" in route["request"] and fingerprint(route) == comm.scope
            and route["session"] != comm.policy["coordinator"] and route["request"]["run"] != comm.binding["id"]
            and route["orca"] == comm.policy["binaries"]["orca"], "origin-context-required")
    if args.role == "probe-once":
        comm.enroll(_owner(comm, route))
        comm.recheck()
        return dict(result="verified-commission", admitted=False)
    if "goal" in comm.policy and comm.action != "status":
        from .goal_link import Watch, returning
        comm.watch = Watch(comm.root, comm.subjects["origin"], expected=comm.policy["goal"],
                           route=route, paths=comm.paths.values(), until=comm.policy["through"] * 1000)
        try:
            with returning(comm.watch.observe):
                until = comm.watch.gate("resume" if comm.action == "resume" else "entrusted")
                comm.enroll(_owner(comm, route, until))
                require(comm.key == comm.watch.key, "wrong-intake-goal")
                result = serve_origin(comm, route)
        except Blocked as error:
            if comm.watch.view:
                error.intake_goal = dict(comm.watch.view, can_return=False)
            raise
        return dict(result, goal=comm.watch.view)
    comm.enroll(_owner(comm, route))
    return serve_origin(comm, route)


def serve_origin(comm, route):
    # Scoped directory lock serializes the rendezvous only. The monitor's persistent registry,
    # not this lock or the absence of this socket, prevents another consumption.
    fd = os.open(comm.paths["exchange"], os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = socket_name(comm)
        require(not os.path.lexists(path), "intake-busy")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            owned = path.lstat()
            try:
                server.listen(1)
                budget = min(MAX_AGE, max(1, comm.policy["through"] - time.time()))
                watch = getattr(comm, "watch", None)
                if watch:
                    stop = time.monotonic() + budget
                    while (budget := stop - time.monotonic()) > 0:
                        if select.select([server], [], [], watch.wait_limit(budget))[0]:
                            break
                        comm.recheck()
                        watch.observe("timeout")
                    require(budget > 0, CLOSED)
                server.settimeout(budget)
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(MAX_AGE)
                    server.close()
                    supervise(comm, conn, route)
            finally:
                if os.path.lexists(path) and os.path.samestat(path.lstat(), owned):
                    path.unlink()
    finally:
        os.close(fd)
    return dict(result="foreground-window-ended", admitted=False)
