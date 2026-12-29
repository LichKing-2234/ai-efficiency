"""Keep the mandate and its evidence with the original, independently enrolled coordinator."""
import os
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path

from delivery import goal, goal_facts
from delivery.common import digest, fields, fingerprint, require, sha256
from delivery.flow import frame
from delivery.native_process import invoke
from . import batch_clock, handoff, origin, policy, seed, sighting, sources

WRONG = "wrong-intake-goal"
MISSING = "missing-goal-admission"
UNAVAILABLE = "goal-supervision-unavailable"
STALE = "stale-goal-checkpoint"
EVENTS = tuple(event for event in goal.EVENTS if event != "admitted")


def check_deadline(next_at):
    """Use the original half-open millisecond window, independent of the IPC envelope."""
    if next_at is not None:
        require(type(next_at) is int, WRONG)
        now = goal.now_ms()
        sighting.checked(next_at, now)
        require(now < next_at, STALE)
        batch_clock.sample(now)


def earliest(*limits):
    """A later observation can shorten an ongoing action, never extend it."""
    return min((limit for limit in limits if limit is not None), default=None)


_command_limit = ContextVar("intake_command_limit", default=None)
_association_limit = ContextVar("intake_association_limit", default=None)


def command_limit():
    """A nested foreground read cannot start another outbound call past the enclosing deadline."""
    return _command_limit.get()


def association_limit():
    """Only a live first read inherits this limit. Ordinary archive checks do not."""
    return _association_limit.get()


def check_read():
    check_deadline(association_limit())


@cache
def _watch_commands():
    # One interpreter-local hook for CLI and direct calls alike. Install
    # only for bounded work. Unrelated contexts have no active limit.
    installed = False

    def before_spawn(event, args):
        nonlocal installed
        if event == "subprocess.Popen":
            check_deadline(_command_limit.get())
        elif event == "open" and _association_limit.get() is not None:
            # Includes nested reads in guard(), the registry and the pinned adapter.
            # Do not apply a general command deadline to archival or recovery I/O.
            check_read()
        elif event == "ae_intake.command_guard":
            installed = True

    sys.addaudithook(before_spawn)
    # An existing audit policy can decline a new hook without raising here.
    sys.audit("ae_intake.command_guard")
    require(installed, UNAVAILABLE)


@contextmanager
def commands(next_at):
    """Bound live work. Leave archival lookups and receipt retention outside."""
    until = earliest(_command_limit.get(), next_at)
    if until is None:
        yield
        return
    _watch_commands()
    check_deadline(until)
    token = _command_limit.set(until)
    try:
        yield
    finally:
        _command_limit.reset(token)


@contextmanager
def association_reads(until):
    """Recheck each local open and command, then the completed result, without renewing."""
    require(type(until) is int and until > 0, WRONG)
    with commands(until):
        token = _association_limit.set(command_limit())
        try:
            yield
            check_read()
        finally:
            _association_limit.reset(token)


class NativeReads:
    """Lend the original working directory to each native read until the cutoff.

    The pinned native_process.invoke resolves the default cwd from ctx.root
    *after* validating the binary, at subprocess.run. This covers nested calls
    in the shared read helpers without replacing their transport or validators.
    Use only for reads that do not override cwd. Never wrap the archival path.
    """
    def __init__(self, ctx, next_at):
        self._ctx, self._next_at = ctx, next_at
        check_deadline(next_at)

    def __getattr__(self, name):
        return getattr(self._ctx, name)

    @property
    def root(self):
        cwd = self._ctx.root
        check_deadline(self._next_at)
        return cwd


def settled(state):
    """Occupying a key cannot discharge this check's unresolved original."""
    require(state.get("unresolved") == [], "unresolved-goal-write")


def current(state):
    # A legacy, uncovered foreground can exhaust its prompts. Only a
    # terminal result may authorize a return without a future deadline.
    closed = state["closed"]
    require(type(state["can_return"]) is bool, WRONG)
    if closed is None:
        require(not state["can_return"] or state["next_at"] is not None, WRONG)
    else:
        require(type(closed) is str and closed in goal_facts.CLOSED and state["can_return"]
                and state["next_at"] is None and not state.get("available", False), WRONG)
    check_deadline(state["next_at"])


class Foreground(goal.Goal):
    """Deliver only to this foreground owner. Leave any other route to the original supervisor."""
    def owner_history(self):
        # A delegated read must use the monitor's own enrollment, prefix and
        # custody checks, without enrolling again or speaking for the observer.
        require("handover" in self.config, "goal-handover-required")
        self.existing()
        return super().journal(role="owner", readonly=True)

    def existing(self):
        # Legacy continuation only. A new, empty check can itself generate an overdue prompt.
        require((self.root / "enrolled").is_file() and (self.root / "continuity").is_dir(),
                "goal-first-batch-required")

    @contextmanager
    def journal(self):
        self.existing()
        with super().journal() as log:
            require(any(goal.history(log, "facts")), "goal-first-batch-required")
            require(all(a["key"] in goal.accounted(log) for a in goal.history(log, "issue")),
                    "unresolved-goal-write")
            # No independent lookup here. Goal.resolve performs the original
            # coordinator's rechecks and returns unresolved even for occupied keys.
            if "supervision" not in self.config and any(
                    row.get("via") == "inbox" for row in goal.history(log, "receipt")):
                from . import batch
                batch.checked_attempts(self, log.events)
            yield log

    def issue(self, log, state, action, checked):
        settled(state)
        recipient = self.config["origin" if action[0] == "origin" else "owner"]
        require(recipient == self.config["coordinator"], "goal-handoff-required")
        return super().issue(log, state, action, checked)


def _received_at(config, delivered):
    """Use the handover header's conversion only for an enrolled handover."""
    if "handover" in config:
        return goal.native.milliseconds(delivered)
    return handoff.timestamp(delivered) // 1_000_000


class Link:
    """The original mandate and its custody link. This alone grants no live observation."""
    def __init__(self, trust, subject, *, expected, paths=(), until=None):
        self.trust, self.link = trust, digest(expected)
        self.view = None
        self.read_until = until
        self.initial = source = self.source()
        request = fields(source["request"], "handoff run generation sender")
        handoff.selectors(request)
        self.key = fingerprint(["ae-orca-owner-handoff-v1", request["handoff"]])
        root = Path(source["root"])
        sources.outside(root, trust, seed.CONTROL)
        require(all(not root.is_relative_to(path) and not path.is_relative_to(root) for path in paths), WRONG)
        self.watch = Foreground(root, source["anchor"])
        c = self.watch.config
        self.stage = source["stage"]
        require(digest(source["subject"]) == subject and self.stage in c["stages"]
                and digest(source["target"]) == c["target"], WRONG)
        if "directive" in source:
            require("handover" in c and request["run"] != c["run"] and request["sender"] == c["origin"]
                    and fingerprint(self.holder()) == source.get("holder") == c["handover"]["holder"], WRONG)
        else:
            require(request["run"] == c["run"] and request["generation"] == c["generation"], WRONG)
        self.step = self.stage + "/" + c["stages"][self.stage]["next"]

    def holder(self):
        """Commit the original sources before computing the first mandate anchor, never the reverse."""
        grant = self.watch.config["supervision"]
        seat = grant["seats"]["observer"]
        holder = dict(key=self.key, at=grant["at"], until=grant["until"],
                      **{k: seat[k] for k in ("session", "taskId", "dispatchId", "spec", "identity")})
        if "directive" in self.initial:
            holder["directive"] = digest(self.initial["directive"])
        return holder

    def source(self):
        source = fields(sources.fact(self.trust, "goal", WRONG), "root anchor request envelope subject stage target",
                        "holder directive")
        require(fingerprint(source) == self.link, WRONG)
        return source

    def receipt(self, order, *, opening=None):
        receipt = fields(sources.fact(self.trust, "goal-admission", MISSING), "key link ready expected")
        require(receipt["key"] == self.key and receipt["link"] == self.link and digest(receipt["ready"]), WRONG)
        raw = sources.original(self.trust, "goal-admitted", MISSING)
        row = fields(frame(raw), "goal by at proof kind order")
        c = self.watch.config
        require(sha256(raw) == digest(receipt["expected"]) and digest(row["proof"]) and row["kind"] == "admitted"
                and row["by"] == c["owner"] and row["goal"] == c["goal"] and row["order"] == digest(order), WRONG)
        if opening is not None:
            require(opening["order"] == order and receipt["ready"] == opening["ready"]
                    and type(opening["opened_at"]) is int and opening["opened_at"] <= row["at"], WRONG)
        goal.verify_proof(self.watch, row)
        return receipt["expected"], raw


class Watch(Link):
    def __init__(self, trust, subject, *, expected, route=None, paths=(), until=None):
        super().__init__(trust, subject, expected=expected, paths=paths, until=until)
        c, source = self.watch.config, self.initial
        request = source["request"]
        require(c["coordinator"] == policy.own_session(), WRONG)
        if route is not None:
            require(route["session"] == c["coordinator"] and route["orca"] == c["binaries"]["orca"]
                    and ("directive" in route) == ("directive" in source)
                    and all(route["request"].get(k) == v for k, v in request.items()), WRONG)
        if "directive" in source:
            from . import directive
            self.instruction = directive.read(self, route)
            return
        # Available at delivery, before there is a made event, question, answer, policy or order.
        here = dict(request=request, session=c["coordinator"])
        with commands(until):
            instance = origin.identify(self.watch, here["session"], chat=True)
            run = handoff.bound(self.watch, invoke, here)
            self.origin_binding = run, instance
            timeline = []
            with handoff.Reading(trust, here["session"], run) as reading:
                delivery = handoff.inbox(self.watch, invoke, request, timeline=timeline, reading=reading)
                require(digest(source["envelope"]) == delivery["envelope"]
                        and timeline and c["received_at"] == _received_at(c, timeline[0]["delivered"])
                        and handoff.bound(self.watch, invoke, here) == run
                        and origin.identify(self.watch, here["session"], chat=True) == instance, WRONG)
            handoff.checkpoint()

    def legacy(self):
        require("holder" not in self.source(), "goal-handover-required")
        self.watch.existing()

    def observe(self, event, *, wait_ms=0, originals=()):
        delegated = "handover" in self.watch.config
        if delegated:
            from .supervised import checkpoint
            require(wait_ms == 0, "goal-observer-wait-required")
            state = checkpoint(self, event, originals)
        else:
            self.legacy()
            state = self.watch.check(event, wait_ms=wait_ms, originals=originals)
            if state["closed"] is None:
                settled(state)
        self.source()
        view = goal.summary(state)
        view["foreground"] = list(dict.fromkeys((self.view or {}).get("foreground", []) + state["foreground"]))
        self.view = view
        if not delegated and state.get("order") is not None:
            self.original(state["order"])
        current(state)
        return state

    def original(self, order, *, opening=None):
        self.legacy()
        expected, raw = self.receipt(order, opening=opening)
        with self.watch.journal() as log:
            seen = self.watch.ingest(log, ())
            admissions = {anchor for anchor, fact in seen.items() if fact["kind"] == "admitted"}
            require(admissions == {expected} or (not admissions and opening is not None), WRONG)
        return expected, raw

    def admitted(self, ports, order):
        # Only after the custodian has read back the opening. No proof, file, clock or owner from IPC.
        observed = fields(ports.ask("goal-order", dict(key=self.key, link=self.link)), "order ready opened_at")
        if "handover" in self.watch.config:
            return self.receipt(order, opening=observed)
        return self.original(order, opening=observed)

    def answer(self, ports, query):
        event = query["event"]
        fields(query, "key link event order" if event == "admitted" else "key link event")
        require(event in goal.EVENTS and query["key"] == self.key and query["link"] == self.link, WRONG)
        originals = (self.admitted(ports, query["order"]),) if event == "admitted" else ()
        state = self.observe(event, originals=originals)
        c = self.watch.config
        return dict(link=self.link, head=state["head"], order=state.get("order"), closed=state["closed"],
                    session=fingerprint(c["coordinator"]), run=fingerprint(c["run"]), orca=c["binaries"]["orca"],
                    available=self.step in state.get("plan", {}).get("available", []),
                    can_return=state["can_return"], next_at=state["next_at"])

    def gate(self, event, *, starting=False):
        state = self.observe(event)
        require(state["closed"] is None and self.step in state["plan"]["available"], "goal-not-available")
        if starting:
            require(state["order"] is None, "goal-already-admitted")
        return state["next_at"]

    def wait_limit(self, budget):
        due = self.view["next_at"]
        if due is None:
            return budget
        return min(budget, max(0, (due - goal.now_ms()) / 1000))


def respond(peer, route, query, caller, *, trust):
    comm = getattr(peer.ports, "commission", None)
    until = min(peer.identity["through"], caller["through"]) * 1000
    source = origin.resolve(route, seed.CONTROL, trust=trust, until=until, subject=peer.identity.get("subject"))
    require("handoff" in route["request"] and source["key"] == query["key"]
            and fingerprint(route) == peer.ports.scope, WRONG)
    if caller["role"] == sources.POLICY:
        require(query["event"] == "entrusted", WRONG)
    else:
        require(caller["role"] == "coordinator" and caller["session"] != route["session"], WRONG)
    if comm:
        require(comm.proof == source and comm.policy.get("goal") == query["link"], WRONG)
        watch = comm.watch
    else:
        watch = Watch(trust, peer.identity["subject"], expected=query["link"], route=route, until=until)
    return watch.answer(peer.ports, query)


def early(args):
    """No route from a worker or an executor, no dependency on the later item or execution Run."""
    ports = sources.Sources(args.trust, probe_source=True)
    identity = ports.identity(os.getpid(), "origin")
    watch = Watch(args.trust, identity["subject"], expected=ports.scope, until=identity["through"] * 1000)
    state = watch.observe(args.event, wait_ms=args.wait_ms)
    require(ports.identity(os.getpid(), "origin") == identity, WRONG)
    current(state)
    return goal.summary(state)


def allowed(state, *, starting=False, order=None):
    require(state["closed"] is None and state["available"] is True, "goal-not-available")
    if starting:
        require(state["order"] is None, "goal-already-admitted")
    if order is not None:
        require(state["order"] == digest(order), WRONG)


def check(ports, permit, event, *, starting=False, order=None, gate=True):
    query = dict(key=permit["origin"]["key"], event=event, link=digest(permit["goal"]))
    if event == "admitted":
        query["order"] = digest(order)
    state = fields(ports.ask("goal-check", query),
                   "link head order closed available can_return next_at session run orca")
    require(state["link"] == query["link"] and digest(state["head"]) and type(state["available"]) is bool
            and digest(state["session"]) != fingerprint(permit["coordinator"])
            and digest(state["run"]) != fingerprint(permit["binding"]["id"])
            and state["orca"] == permit["binaries"]["orca"]
            and (state["order"] is None or digest(state["order"])), WRONG)
    if gate:
        allowed(state, starting=starting, order=order)
    current(state)
    return state


class Preparation:
    """One execution-side preparation. Only the original domain can supply a new check."""
    def __init__(self, ports, permit, event):
        self.ports, self.permit = ports, permit
        self.subject = fingerprint(permit)
        self.event = event
        self.state = check(ports, permit, event).copy()
        self.heads = {self.state["head"]}
        through = permit["through"] * 1000 if "through" in permit else None
        self.until = earliest(through, self.state["next_at"])

    def deadline(self):
        require(fingerprint(self.permit) == self.subject, WRONG)
        current(self.state)
        check_deadline(self.until)
        return self.until

    def restrict(self, until):
        """An independently checked prerequisite may expire before this goal check."""
        self.until = earliest(self.until, until)
        return self.deadline()

    def confirm(self, event=None):
        # No timeout retry. A new invocation must reopen the original registry.
        self.deadline()
        prior = self.state
        allowed(prior, starting=True)
        event = event or self.event
        state = check(self.ports, self.permit, event, starting=True)
        self.deadline()  # The previous window must cover the round trip too.
        require(all(state[k] == prior[k] for k in ("link", "session", "run", "orca")), WRONG)
        if state["head"] in self.heads:
            # The same head cannot move its clock, change its event or
            # resurrect an older decision.
            require(event == self.event and state == prior, WRONG)
        self.heads.add(state["head"])
        self.event, self.state = event, state.copy()
        return self.restrict(state["next_at"])


@contextmanager
def returning(observe):
    """A secondary observation failure cannot erase the original refusal or trigger another write."""
    try:
        yield
    except BaseException:
        for event in ("blocked", "before-return"):
            try:
                observe(event)
            except goal.READ_ERRORS:
                pass
        raise
    else:
        state = observe("before-return")
        require(state["can_return"] is True, "goal-uncovered")
        current(state)
