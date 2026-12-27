"""One anonymous, non-inheritable observation channel for the public controller on C."""
import os
import socket
import subprocess
import tempfile
import time
import weakref
from functools import cache

from delivery import goal
from delivery.common import Blocked, MAX_AGE, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import raw_file, wire
from delivery.journal import nonce
from delivery.private_order import PrivateOrder, natural
from . import goal_link, oneshot, product, sighting, site_link, sources

FAIL = goal_link.UNAVAILABLE
LATER = ("task-exit", "native", "timeout", "before-return")
_observers = weakref.WeakSet()


@cache
def _fence_fork():
    # connected() forks without exec. FD_CLOEXEC alone would expose the observer to both children.
    def end_read():
        for observer in _observers:
            observer.first = None

    def detach():
        for observer in list(_observers):
            observer.close()

    os.register_at_fork(before=end_read, after_in_child=detach)


class Observer:
    def __init__(self, fd, order):
        self.order = digest(order)
        self.channel = socket.socket(fileno=fd)
        self.channel.settimeout(MAX_AGE)
        self.last = self.first = None
        self._seen = None
        self.pid = os.getpid()
        _fence_fork()
        _observers.add(self)

    def close(self):
        self.first = None
        if self.pid != os.getpid():
            self._seen = None
        _observers.discard(self)
        self.channel.close()

    @property
    def association_seen(self):
        """A passive snapshot for the original driver, including after a refused or partial read."""
        return wire(self._seen) if self._seen is not None and self.pid == os.getpid() else None

    def attach(self, ctx):
        require(self.last is None and ctx.anchor == self.order and sources.peer_pid(self.channel) == os.getppid(), FAIL)
        self.boundary("admitted")
        ctx.goal = self
        self.first = ctx

    wait_limit = goal.Goal.wait_limit
    sleep_limit = goal.Goal.sleep_limit

    def boundary(self, event):
        self.first = None
        try:
            request = dict(event=event, order=self.order)
            oneshot.send(self.channel, request)
            reply = fields(oneshot.receive(self.channel), "request next_at")
            require(reply["request"] == fingerprint(request), FAIL)
            goal_link.check_deadline(reply["next_at"])
            self.last = reply
        except goal.READ_ERRORS:
            self.last = dict(next_at=None, can_return=False)
            if event != "before-return":
                raise Blocked(FAIL) from None


def _driver_window(wake, expires, inherited, *, linked):
    """The driver supplies its original intent limit, never a new lease."""
    if wake is not None:
        natural(wake)
    if linked:
        natural(inherited)
    else:
        require(inherited is None, FAIL)
    return goal_link.earliest(wake, natural(expires) * 1000, inherited)


def _request_window(request, maximum, *, linked):
    """Select the schema from the original enrollment, never from the received fields."""
    fields(request, "read order challenge until" if linked else "read order challenge")
    maximum = natural(maximum)
    return min(maximum, natural(request["until"])) if linked else maximum


def association(ctx):
    """Original driver only, immediately after attach and before its first fork. Never retry a lost read."""
    try:
        observer = getattr(ctx, "goal", None)
        require(type(ctx) is PrivateOrder and type(observer) is Observer and observer.first is ctx
                and observer.pid == os.getpid() and ctx.anchor == observer.order, FAIL)
        observer.first = None
        # Read the enclosing P0 limit before installing our own. An absent
        # member deadline on a site order cannot fall back to the legacy frame.
        linked = getattr(ctx, "site_required", False)
        require(linked is True or (linked is False and "lane" not in ctx.order), FAIL)
        until = _driver_window(observer.last["next_at"], ctx.policy["expires_at"],
                               goal_link.command_limit(), linked=linked)
        observer._seen = dict(side="driver", order=observer.order, until=until, stage="guard")
        with sighting.observe(observer._seen):
            ctx.active(int(time.time()))
            with goal_link.association_reads(until):
                ctx.guard()
                require(sources.peer_pid(observer.channel) == os.getppid(), FAIL)
                request = dict(read="association", order=ctx.anchor, challenge=nonce())
                if linked:
                    request["until"] = until
                observer._seen.update(stage="request", request=fingerprint(request))
                try:
                    oneshot.send(observer.channel, request, next_at=until)
                    observer._seen["stage"] = "receive"
                    reply = fields(oneshot.receive(observer.channel), "request association")
                except goal.READ_ERRORS:
                    # An unread or partial frame must not become the reply to the next wake.
                    observer.close()
                    raise
                # Only a digest from the decoded reply. It is not authenticated until checked below.
                observer._seen["reply_to"] = digest(reply["request"])
                goal_link.check_read()
                observer._seen["stage"] = "verify"
                require(reply["request"] == fingerprint([request, ctx.grant]), FAIL)
                value = reply["association"]
                header = site_link.readback(value, ctx.anchor, ctx.order["source"])
                files = {name: raw_file(ctx.root / name) for name in product.FILES}
                require(all(sha256(raw) == ctx.inputs[name] for name, raw in files.items())
                        and canonical(site_link.projection(header, files)) ==
                        canonical({k: v for k, v in value.items() if k != "binding"}), FAIL)
                goal_link.check_read()
                ctx.guard()
            observer._seen["stage"] = "return"
            require(sources.peer_pid(observer.channel) == os.getppid(), FAIL)
            ctx.active(int(time.time()))
            goal_link.check_deadline(until)
            return value
    except goal.READ_ERRORS:
        raise Blocked(FAIL) from None


def forward(ports, permit, order, request, admitted):
    fields(request, "event order")
    event = request["event"]
    require(request["order"] == order and event in (LATER if admitted else ("admitted",)), FAIL)
    state = goal_link.check(ports, permit, event, order=order, gate=event != "before-return")
    return dict(request=fingerprint(request), next_at=state["next_at"])


def _read(ports, permit, order, request, until):
    comm = getattr(ports, "commission", None)
    require(comm and comm.action == "accept" and canonical(comm.proof) == canonical(permit["origin"])
            and comm.key == permit["origin"]["key"] and permit["goal"] == digest(comm.policy["goal"]), FAIL)
    # The authenticated foreground policy always includes owner_decision.
    # Losing the site stamp cannot turn it into an earlier, unlinked ticket.
    linked = "owner_decision" in comm.policy or "site" in ports.registration
    if linked:
        digest(ports.registration.get("site"))
    until = _request_window(request, until, linked=linked)
    require(request["read"] == "association" and request["order"] == order and digest(request["challenge"]), FAIL)
    with goal_link.association_reads(min(until, natural(permit["through"]) * 1000)):
        comm.local_role("coordinator")
        comm.recheck()
        goal_link.check_read()
        # During goal-order the origin is still waiting for this custodian.
        query = dict(key=comm.key, kind="association", until=goal_link.association_limit())
        answer = fields(ports.ask("lookup", query), "grant association")
        goal_link.check_read()
        value = answer["association"]
        header = site_link.readback(value, order, permit["pin"]["source"])
        goal_link.check_read()
        require(canonical(header) == canonical(site_link.held(ports, permit, ports.registration)["projection"]), FAIL)
        comm.recheck()
        return dict(request=fingerprint([request, digest(answer["grant"])]), association=value)


def exchange(channel, ports, permit, order, *, expires=None):
    """Only the child can wake the parent. No private originals, paths or other endpoints cross this FD."""
    admitted = False
    first = None
    while True:
        channel.settimeout(None)
        if not channel.recv(1, socket.MSG_PEEK):
            raise Blocked(FAIL)
        channel.settimeout(MAX_AGE)
        seen = dict(side="coordinator", order=order, until=first) if first is not None else None
        try:
            with sighting.observe(seen):
                request = oneshot.receive(channel)
        except goal.READ_ERRORS:
            # The bytes alone cannot distinguish a read from the next ordinary wake.
            if seen and "received" in seen:
                ports.coordinator_seen = seen
            raise
        if "read" in request:
            require(first is not None, FAIL)
            until, first = first, None
            seen.update(decoded_at=goal.now_ms(), request=fingerprint(request))
            ports.coordinator_seen = seen
            with sighting.observe(seen):
                answer = _read(ports, permit, order, request, until)
                # _read has validated the exact request shape. Keep the same
                # bound through final encoding, including a shorter driver limit.
                seen["reply_to"] = answer["request"]
                oneshot.send(channel, answer, next_at=goal_link.earliest(until, request.get("until"),
                                                                         goal_link.command_limit()))
            continue
        reply = forward(ports, permit, order, request, admitted)
        first = None
        if not admitted and expires is not None:
            first = goal_link.earliest(reply["next_at"], natural(expires) * 1000, permit["through"] * 1000)
        oneshot.send(channel, reply)
        if request["event"] == "before-return":
            return
        admitted = True


def run(ctx, argv, options, order):
    """Keep all issuer/custodian sockets in the parent. Never restart a failed child."""
    parent, child = socket.socketpair()
    with parent, child:
        with tempfile.TemporaryFile() as output:
            fd = child.fileno()
            argv = [*argv, "--intake-watch-fd", str(fd)]
            with goal_link.commands(getattr(ctx, "launch_until", None)):
                process = subprocess.Popen(argv, pass_fds=(fd,), stdout=output,
                                           stderr=subprocess.DEVNULL, **options)
            with process:
                child.close()
                failure = None
                try:
                    exchange(parent, ctx.ports, ctx.supervised, order, expires=getattr(ctx, "grant_expires", None))
                except goal.READ_ERRORS as error:
                    failure = error.reason if isinstance(error, Blocked) else FAIL
                finally:
                    parent.close()
                code = process.wait()
                output.seek(0)
                return subprocess.CompletedProcess(argv, code, output.read()), failure
