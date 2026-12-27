"""Single-writer delivery driver. Only the pinned v1 CLI and two local data channels."""
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import NamedTuple

from . import site_window
from .assurance import assurance_files, checkout_gitdir, git
from .common import (MAX_AGE, ROOT, UNAVAILABLE, Blocked, canonical, decode, digest, fields,
                     fingerprint, proof_rows, record_digests, require, response_bytes, sha256)
from .experiments import ResponseIndex
from .journal import locked, nonce, private
from .provenance import checkout_identity
from .flow_checks import verify_resources, verify_v1

LIMIT = 4 * 1024 * 1024
CLI = ROOT.parent / "ae-delivery"
COMMANDS = {"start", "assure", "compare", "resources", "plan", "admission", "status",
            "claim", "finish", "resume", "merge", "gate"}
STALE_GATE = {"expired-challenge", "stale-or-future-evidence"}


def raw_file(path):
    site_window.check()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        site_window.check()
        require(private(f.fileno(), stat.S_ISREG).st_size <= LIMIT, "flow-input-too-large")
        with site_window.part():
            raw = f.read(LIMIT + 1)
        require(len(raw) <= LIMIT, "flow-input-too-large")
        return raw


def directory(path):
    with site_window.part():
        info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, "unsafe-flow-directory")
    with site_window.part():
        location = path.resolve()
    return fingerprint([str(location), info.st_dev, info.st_ino])


def inventory():
    # check_source validated the Git blobs, modes and file set at entry. Preserve
    # those bytes across each handoff without spawning two ls-tree processes per guard.
    result = {}
    for path in assurance_files():
        mode = path.lstat().st_mode
        require(stat.S_ISREG(mode), "changed-assurance-source")
        result[path] = (mode, sha256(path.read_bytes()))
    return result


def wire(data):
    return canonical(data) + b"\n"


def frame(raw):
    data = decode(raw)
    require(type(data) is dict and wire(data) == raw, "invalid-flow-frame")
    return data


def check_receipt(record, key, permit, actor, *, worker=False):
    # Bind the envelope only. A failed or unknown result still belongs to this action.
    fields(record, "request approval actor started_at at evidence outcome data" + (" worker" if worker else ""))
    require(record["request"] == key and record["approval"] == permit
            and record["actor"] == actor, "wrong-flow-receipt")


def clock_refusal(stops, head):
    """A definite expiry belongs to the stopped prefix, even after a clock rollback."""
    for entry in reversed(stops.events):
        if entry["action"] != "reply" or entry["data"]["head"] != head:
            break
        reason = entry["data"]["reason"]
        if reason in ("stale-flow-receipt", "expired-private-grant"):
            return reason
    return None


def check_idle(sock):
    """An unsolicited byte or a known EOF is not a reply to the next request."""
    sock.setblocking(False)
    try:
        queued = sock.recv(1, socket.MSG_PEEK)
    except BlockingIOError:
        return
    raise Blocked("invalid-flow-frame" if queued else "channel-closed")


def expire(_signal, _frame):
    raise Blocked("flow-time-limit")


def channels(args, stack):
    pair = (args.authority_fd, args.adapter_fd)
    manual = args.record is not None
    require(manual == (args.seal is not None) and 1 <= args.max_steps <= 256
            and 1 <= args.timeout <= 900, "usage")
    if pair == (None, None):
        require(not (args.status and manual), "usage")
        return None, None
    require(not (manual or args.status) and all(n is not None and 2 < n < 2**31 for n in pair)
            and pair[0] != pair[1], "usage")
    sockets = []
    for fd in pair:
        sock = stack.enter_context(socket.socket(fileno=os.dup(fd)))
        require(sock.family == socket.AF_UNIX and sock.type == socket.SOCK_STREAM,
                "local-channel-required")
        sock.getpeername()
        sockets.append(sock)
    require(not os.path.samestat(*(os.fstat(fd) for fd in pair)), "distinct-channels-required")
    return sockets


class Receipt(NamedTuple):
    data: dict
    actor: str
    anchor: str
    sent: int
    at: int


def initial_scope(order, anchor, checkout, native):
    scope = {k: order[k] for k in ("version", "lane", "id", "source", "release", "main",
                                    "authority", "scm", "node")}
    scope.update(anchor=anchor, target=order["intent"]["target"], base=order["intent"]["base"], repo=checkout)
    if native:
        scope.update(control=fingerprint(order["control"]), grant=native.grant, attempt=0)
    return scope


class Flow:
    """Walk the same dependency sequence on restart. Never run a recorded action again."""

    native = None

    def __init__(self, args, journal, stops, root, repo, order, deadline, sockets):
        self.args, self.journal, self.root, self.repo = args, journal, root, repo
        self.order, self.deadline = order, deadline
        self.native = getattr(args, "native", None)
        self.authority, self.adapter = sockets
        self.source = order["source"]
        self.state = root / "state"
        self.v1 = self.state / "v1"
        self.location = directory(self.state)
        self.gitdir = checkout_gitdir(repo)
        self.checkout = checkout_identity(repo, self.gitdir)
        self.link = (repo / ".git").lstat()
        self.inventory = inventory()
        self.scope = initial_scope(order, args.anchor, self.checkout, self.native)
        self.files = {root / "flow.json": args.anchor}
        self.cursor = self.steps = self.v1_count = 0
        self.mapping_source = None
        self.head = self.request = self.pending = None
        self.stage = "open"
        self.record = None
        self.responses = ResponseIndex(self.source["tool"])
        self.review_rounds = {}
        self.review_dispatches = {}
        self.spent, self.facts = set(), set()
        self.tool_facts, self.application_facts = set(), set()
        empty = sha256(b"")
        self.fact(args.anchor, sha256(args.anchor.encode()), order["authority"], order["workspace"],
                  self.checkout, self.location, empty, order["id"], order["node"], self.scope["target"]["context"])
        self.bind(order, self.source, self.scope)
        if self.native:
            self.fact(self.native.grant, self.native.policy["isolation"], self.native.isolation["inspector"],
                      self.scope["control"], *self.native.config["binaries"].values(),
                      self.native.config["requirement"], self.native.config["field"], *self.native.internal)
            self.fact(*(anchor for name, anchor in self.native.inputs.items()
                        if name.startswith(("approved-ci", "billing-")) or name == "grant.sig"
                        or (name.startswith("isolation-") and name.endswith(".evidence"))))
            self.bind(self.native.config, self.native.policy, self.native.requirement, self.native.field,
                      self.native.isolation, self.native.config["default"])
            for kind, record in self.native.investigations.items():
                self.fact(record["original"], self.native.isolation["originals"][kind])
                self.bind(record, record["data"])
            self.bind_rows(self.native.config["workers"])
            self.bind(self.native.config["local"], self.native.config["field_actors"],
                      self.native.config["binaries"], self.native.requirement["oracle"])
            self.native_sessions = set()
        # Neither the tool's own wire records nor its source bytes are approvals.
        self.fact(self.source["tool"], self.source["criteria"], *self.responses.fixed,
                  *(anchor for _, anchor in self.inventory.values() if anchor != empty),
                  origin=self.tool_facts)
        self.references = {}
        # Pausing must not move the request head or occupy a receipt slot.
        # Bind the private reply journal to this opening under the flow lock.
        self.stops, self.stop_cursor = stops, 1
        if not journal.events:
            stops.append("open", args.anchor)
        opening = stops.events[0]
        require(opening["action"] == "open" and opening["data"] == args.anchor, "flow-history-conflict")
        self.fact(opening["previous"])
        self.bind(opening)
        data = dict(scope=self.scope.copy(), location=self.location, stops=fingerprint(opening))
        # Pin presence at open. A later arrival is recorded separately so
        # replay checks it against exactly the evidence accepted by that point.
        self.previous_at_open = ("previous" in journal.events[0]["data"] if journal.events
                                 else os.path.lexists(root / "previous.json"))
        if self.previous_at_open:
            data["previous"] = order["intent"]["previous_release"]["evidence"]
        if not journal.events:
            journal.append("open", data)
        self.consume("open", data)
        self.opened = journal.events[0]["at"]

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        require(remaining > 0, "flow-time-limit")
        return remaining

    def exchange(self, sock, obj):
        request = wire(obj)
        require(len(request) <= LIMIT, "flow-input-too-large")
        direct = obj["op"] == "perform"
        if not direct:
            check_idle(sock)
        sock.settimeout(self.remaining())
        if direct:
            # A durable sent fence survives even if syncing it took the
            # remaining window. Never send a late perform or retry that fence.
            now = int(time.time())
            until, approval = obj["request"]["until"], obj["approval"]
            require(until is None or now < until, "expired-challenge")
            require(approval["issued_at"] <= now < approval["expires_at"], "expired-flow-approval")
        sock.sendall(request)
        if direct:
            # Distinguish zero bytes from an interrupted read. Do not consume
            # even the first byte until a crash would leave a durable stop.
            sock.settimeout(self.remaining())
            require(sock.recv(1, socket.MSG_PEEK), "channel-closed")
            key = fingerprint(obj["request"])
            self.append("receiving", key)
            self.consume("receiving", key)
        raw = bytearray()
        try:
            while len(raw) <= LIMIT:
                sock.settimeout(self.remaining())
                chunk = sock.recv(min(65536, LIMIT + 1 - len(raw)))
                require(chunk, "channel-closed")
                raw.extend(chunk)
                if b"\n" in chunk:
                    # One request at a time. Already queued bytes after a
                    # receive boundary cannot be a reply to a later request.
                    if raw.endswith(b"\n") and len(raw) <= LIMIT:
                        sock.setblocking(False)
                        try:
                            raw.extend(sock.recv(min(65536, LIMIT + 1 - len(raw))))
                        except BlockingIOError:
                            pass
                    break
        finally:
            if direct and raw:
                self.append("seen", sha256(raw))
        require(len(raw) <= LIMIT and raw.endswith(b"\n") and raw.count(b"\n") == 1,
                "invalid-flow-frame")
        if self.native:
            answer = frame(bytes(raw))
            if set(answer) == {"refused"}:
                raise Blocked(answer["refused"])
        return bytes(raw)

    def track(self, path, anchor):
        require(path.parent == self.root or path.parent.parent == self.root, "unsafe-flow-input")
        directory(path.parent)
        raw = raw_file(path)
        require(sha256(raw) == digest(anchor) == self.files.setdefault(path, anchor),
                "unanchored-original")
        return raw

    def receive_previous(self):
        """Acquire only the pinned, fixed-name original, at its actual position on replay."""
        from .workflow import previous_release
        path = self.root / "previous.json"
        pending = self.peek()
        replay = pending == "previous"
        if path in self.files or (not replay and (pending is not None or self.args.status)):
            return
        previous = self.order["intent"]["previous_release"]
        anchor = previous["evidence"]
        try:
            raw = self.track(path, anchor)
        except FileNotFoundError:
            if replay:
                raise
            return
        # Record anchored arrival before checking against already spent evidence.
        # A missing file on the next run must not erase an observed conflict.
        if not replay:
            self.append("previous", anchor)
        self.consume("previous", anchor)
        previous_release(self, previous, received=raw)
        if self.request is not None:
            self.bind_status()

    def v1_facts(self, events):
        # Replay only through this command's actual head. The mapping must
        # have been admitted before a consume can cite its source, even on
        # rejection. A later round cannot establish that ownership for us.
        while self.v1_count < len(events) and events[self.v1_count]["previous"] != self.head:
            event = events[self.v1_count]
            data = event["data"]
            require(type(data) is dict, "unexpected-v1-event")
            self.bind(event, data)
            self.fact(event["previous"], *data.get("facts", ()))
            for name in ("facts", "sources"):
                if data.get(name):
                    # Bind the journal's list, not the originals it cites.
                    self.bind(data[name])
            if event["action"] == "consume":
                require(all(ref == self.mapping_source and ref in self.spent for ref in data["sources"]),
                        "unexpected-v1-event")
            if event["action"] in ("start", "plan"):
                self.fact(data["run"])
                source = data if event["action"] == "start" else data["baseline"]
                require(type(source["comparison"]) is dict, "unexpected-v1-event")
                self.fact(*source["comparison"].values())
            if event["action"] == "rejected":
                self.fact(data["snapshot"])
            self.v1_count += 1
        require(self.v1_count and fingerprint(events[self.v1_count - 1]) == self.head, "v1-head-changed")
        self.v1_tail = events[max(0, self.v1_count - 2):self.v1_count]

    def guard(self):
        if self.native:
            self.native.guard()
        require(directory(self.state) == self.location, "flow-moved")
        require(raw_file(self.root / "opened") == self.args.anchor.encode(), "missing-flow-state")
        require(self.checkout == checkout_identity(self.repo, self.gitdir)
                and os.path.samestat(self.link, (self.repo / ".git").lstat())
                and (not stat.S_ISREG(self.link.st_mode) or checkout_gitdir(self.repo) == self.gitdir),
                "wrong-application-repo")
        require(git(ROOT.parent.parent, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines()
                == [self.source["commit"], self.source["tree"]] and inventory() == self.inventory,
                "changed-assurance-source")
        for path, anchor in self.files.items():
            self.track(path, anchor)
        if self.head is None:
            require(not os.path.lexists(self.v1), "unexpected-v1-state")
        else:
            with locked(self.v1) as log:
                require(log.events[-1]["action"] != "conflict", "receipt-conflict")
                require(log.head == self.head, "v1-head-changed")
                self.v1_facts(log.events)
        self.remaining()

    def input(self):
        """An authenticated contradiction must survive this and all later calls."""
        events = self.journal.events
        require(events[-1]["action"] != "conflict", "receipt-conflict")
        if self.args.record is None:
            return
        path = Path(self.args.record).absolute()
        require(path.parent == self.root, "unsafe-flow-input")
        raw = raw_file(path)
        require(sha256(raw) == digest(self.args.seal), "unanchored-original")
        record = frame(raw)
        if "approval" in record:
            for event in events:
                old = event["data"]
                if event["action"] != "received" or record.get("request") != old["request"]:
                    continue
                check_receipt(record, old["request"], old["approval"], old["actor"])
                require(wire(old) != raw, "duplicate-receipt")
                self.journal.append("conflict", dict(request=old["request"], anchor=sha256(raw)))
                raise Blocked("receipt-conflict")
        # A late static original doesn't settle or replace the pending action.
        tail = events[-2] if events[-1]["action"] == "previous" else events[-1]
        require(tail["action"] in ("request", "sent", "seen"), "unexpected-flow-input")
        self.record = record

    def peek(self):
        if self.cursor < len(self.journal.events):
            return self.journal.events[self.cursor]["action"]
        return None

    def consume(self, action, expected=None):
        require(self.peek() == action, "flow-history-conflict")
        event = self.journal.events[self.cursor]
        data = event["data"]
        require(expected is None or canonical(expected) == canonical(data), "flow-history-conflict")
        require(self.cursor == 0 or event["at"] >= self.journal.events[self.cursor - 1]["at"],
                "flow-clock-regressed")
        self.fact(event["previous"])
        self.bind(event, data)
        self.cursor += 1
        # A stop describes the head it returned. Replay only actual replies,
        # at that prefix, before taking any dependent input or action.
        while self.stop_cursor < len(self.stops.events):
            entry = self.stops.events[self.stop_cursor]
            reply = entry["data"]
            if reply["head"] != self.current_head():
                break
            require(entry["action"] == "reply" and reply["ok"] is False
                    and reply["deployment_authorized"] is False, "flow-history-conflict")
            self.fact(entry["previous"])
            self.bind(entry, reply)
            self.stop_cursor += 1
        require(self.peek() or self.stop_cursor == len(self.stops.events), "flow-history-conflict")
        return data, event["at"]

    def append(self, action, data, *, at=None, validate=None):
        require(self.peek() is None and not self.args.status, "flow-history-conflict")
        self.journal.append(action, data, at=at, validate=validate)

    def current_head(self):
        return self.journal.events[self.cursor]["previous"] if self.peek() else self.journal.head

    def blocked(self, reason):
        summary = self.summary()
        if not self.args.status and reason != clock_refusal(self.stops, self.journal.head):
            # Persist before stdout. Repeated identical waits add no records.
            reply = decode(response_bytes(dict(summary, reason=reason), False))
            if not any(row["data"] == reply for row in reversed(self.stops.events)):
                self.stops.append("reply", reply)
        return Blocked(reason, **summary)

    def bind_status(self):
        """Reconstruct the read-only response at this cursor, even on a later replay."""
        status = decode(response_bytes(dict(self.summary(), head=self.current_head(), steps=0), True))
        self.bind(status)
        # A late prior release may have moved the head between a step limit
        # and the next request. The pre-request status also existed before it.
        last = self.journal.events[self.cursor - 1]
        if self.request is None and last["action"] == "previous":
            self.bind(dict(status, head=last["previous"]))

    def ready(self):
        self.guard()
        require(not self.args.status, "flow-paused")
        refusal = clock_refusal(self.stops, self.journal.head)
        if refusal:
            raise Blocked(refusal)
        if self.native:
            self.native.active(int(time.time()))
        require(self.steps < self.args.max_steps, "flow-step-limit")
        self.steps += 1

    def check_intent(self, event):
        if self.native:
            require(event["at"] >= self.journal.events[-1]["at"], "flow-clock-regressed")
            self.native.active(event["at"])

    def fact(self, *values, origin=None):
        require(self.spent.isdisjoint(values), "reused-evidence")
        self.facts.update(values)
        # Facts may corroborate one another within a domain. Never let a
        # later trial or a later business observation cross that boundary.
        if origin is not None:
            origin.update(values)
            require(self.tool_facts.isdisjoint(self.application_facts), "tool-observation-in-application")

    def bind(self, *records, origin=None):
        """Neither canonical JSON nor its LF-terminated frame is new evidence."""
        aliases = set()
        for value in records:
            body = canonical(value)
            if value and type(value) in (dict, list):
                self.responses.record(body, aliases)
            else:
                self.fact(*record_digests(body), origin=origin)
        self.fact(*aliases, origin=origin)
        # Only aliases referenced by the application could change a review.
        if not aliases.isdisjoint(self.application_facts):
            self.recheck_reviews()

    def recheck_reviews(self):
        # A later record may identify two earlier digests as one. Preserve
        # every round, including adjudication, across renewals and replay.
        for evidence in self.review_rounds.values():
            evidence.verify(partial="second" not in evidence.bodies)

    def bind_rows(self, rows):
        """A named set of proofs and each complete record are already known."""
        self.bind(*proof_rows(rows))

    def original(self, value):
        require(digest(value) not in self.spent and value not in self.facts, "reused-evidence")
        self.spent.add(value)

    def manual(self):
        require(self.record is not None,
                "approval-required" if self.pending == "approval" else "original-required")
        record, self.record = self.record, None
        return record

    def authorize(self, approval, request, requested, human, at):
        fields(approval, "request actor issuer method decision issued_at expires_at evidence")
        methods = {"fixture"} if self.order["lane"] == "test" else (
            {"human"} if human else {"policy", "human"})
        if self.native:
            # The private policy is never represented as a human approval.
            methods = {"policy"}
            require(self.native.check(self.request) == request
                    and self.native.actor(self.stage) == approval["actor"]
                    and self.native.policy["issued_at"] <= approval["issued_at"]
                    and approval["expires_at"] <= self.native.policy["expires_at"], "wrong-private-grant")
        require(approval["request"] == request and approval["decision"] == "authorize"
                and approval["method"] in methods
                and digest(approval["actor"]) != approval["issuer"] == self.scope["authority"],
                "wrong-flow-approval")
        start, end = approval["issued_at"], approval["expires_at"]
        require(type(start) is type(end) is int and requested <= start <= at < end <= start + MAX_AGE,
                "expired-flow-approval")
        self.fact(approval["actor"])
        return approval

    def expired(self, key, until):
        # Only an *unissued* handoff can expire. Never replace a sent action,
        # even if the operator comes back after the challenge window.
        if until is None:
            return False
        if self.peek() is None and (at := int(time.time())) >= until:
            self.append("expired", key, at=at)
            self.record = None  # Only an input for this newly expired request.
        if self.peek() != "expired":
            return False
        _, at = self.consume("expired", key)
        require(at >= until, "flow-history-conflict")
        self.request = self.pending = None
        return True

    def intake(self, dispatch, perform, lookup, sent):
        """Native perform returns *only* a durable queue receipt. No effect runs in flow."""
        key, permit = lookup["request"], lookup["approval"]
        approval = perform["approval"]
        if self.peek() == "receiving":
            self.consume("receiving", key)
            if self.peek() != "seen":
                self.pending = "uncertain"
                raise Blocked("incomplete-flow-reply")
        seen = self.consume("seen")[0] if self.peek() == "seen" else None
        fresh = self.peek() is None
        if fresh:
            if dispatch:
                raw = self.exchange(self.adapter, perform)
            else:
                self.ready()
                raw = self.exchange(self.adapter, lookup)
                require(raw != wire({"waiting": key}), "original-required")
                if seen is None:
                    self.append("seen", sha256(raw))
            if seen is None:
                seen, _ = self.consume("seen")
            require(sha256(raw) == seen, "receipt-conflict")
            self.append("accepted", frame(raw))
        ack, at = self.consume("accepted")
        fields(ack, "request approval actor operation at")
        until = perform["request"]["until"]
        require(sha256(wire(ack)) == seen and ack["request"] == key and ack["approval"] == permit
                and ack["actor"] == approval["actor"] and type(ack["at"]) is int
                and sent <= ack["at"] <= at and ack["at"] < approval["expires_at"]
                and (until is None or ack["at"] < until), "wrong-native-acceptance")
        self.fact(digest(ack["operation"]))
        self.bind_status()
        if fresh:
            raise Blocked("operation-accepted")
        return ack

    def external(self, action, arguments, *, human=False, independent=(), until=None):
        self.stage, self.pending, self.request = action, "approval", None
        body = {"action": action, "scope": self.scope.copy(), "v1": self.head,
                "arguments": arguments, "manual": human and not self.native, "until": until}
        self.bind_status()  # A step limit can stop before the request.
        fresh = not self.peek()
        if fresh:
            self.ready()
            self.append("request", dict(body, nonce=nonce(), previous=self.journal.head), validate=self.check_intent)
        request, requested = self.consume("request")
        expected = dict(body, nonce=digest(request["nonce"]),
                        previous=self.journal.events[self.cursor - 1]["previous"])
        require(canonical(request) == canonical(expected), "flow-history-conflict")
        self.request = request
        self.bind_status()
        key = fingerprint(request)
        authorize = {"op": "authorize", "request": request}
        self.fact(request["nonce"])
        self.bind(request["scope"], arguments, authorize, {"waiting": key})
        # Structured request arguments (e.g. the CI trigger) precede approval.
        self.bind(*(value for value in arguments.values() if type(value) is dict and value))
        self.receive_previous()
        if self.peek() == "expired" and self.expired(key, until):
            return None
        dispatch = self.peek() is None
        if dispatch:
            if not fresh:
                self.ready()
            if self.expired(key, until):
                return None
            if self.authority:
                approval = frame(self.exchange(self.authority, authorize))
                require(approval != {"waiting": key}, "approval-required")
            else:
                approval = self.manual()
            self.guard()
            self.receive_previous()
            if self.expired(key, until):
                return None
            # Approval can take time. Check both channels at the last point
            # where we can still stop without creating an issued action.
            if self.adapter:
                check_idle(self.authority)
                check_idle(self.adapter)

            def prepare_issue(event):
                # Journal has assigned the event time but has not hashed or
                # written anything yet. Only one transition can be committed.
                at = event["at"]
                require(at >= self.journal.events[-1]["at"], "flow-clock-regressed")
                if until is not None and at >= until:
                    event.update(action="expired", data=key)
                    return
                self.authorize(approval, key, requested, human, at)
                require(approval["actor"] not in independent, "non-independent-actor")
                require(digest(approval["evidence"]) not in self.spent | self.facts, "reused-evidence")

            self.append("sent", approval, validate=prepare_issue)
            if self.expired(key, until):
                return None
        approval, sent = self.consume("sent")
        require(until is None or sent < until, "expired-challenge")
        self.authorize(approval, key, requested, human, sent)
        require(approval["actor"] not in independent, "non-independent-actor")
        self.original(approval["evidence"])
        permit = sha256(wire(approval))
        perform = {"op": "perform", "request": request, "approval": approval}
        lookup = {"op": "original", "request": key, "approval": permit}
        sealing = dict(lookup, op="seal")
        self.bind(perform, lookup, sealing)
        self.pending = "original"
        self.bind_status()
        worker = False
        if self.native:
            from .private_order import WORKERS
            worker = action in WORKERS
            ack = self.intake(dispatch, perform, lookup, sent)
            dispatch = False  # terminal bytes can now come only from original

        def check_times(record, received):
            # The permit bounds the start, not a long-running operation's
            # completion. Replay uses the original receipt second, never now.
            started, at = record["started_at"], record["at"]
            earliest = ack["at"] if self.native else sent
            require(type(started) is type(at) is int and earliest <= started <= at <= received <= at + MAX_AGE
                    and started < approval["expires_at"] and (until is None or started < until),
                    "stale-flow-receipt")
            if self.native:
                self.native.active(received)
                if action in ("pr-ci", "main-ci") and record["outcome"] == "done":
                    completed = record["data"]["completed_at"]
                    require(type(completed) is int and completed <= received <= completed + MAX_AGE,
                            "stale-flow-receipt")

        if not dispatch:
            self.receive_previous()
        if self.peek() == "receiving":
            self.consume("receiving", key)
            if self.peek() != "seen":
                self.pending = "uncertain"
                raise Blocked("incomplete-flow-reply")
        if self.peek() == "seen":
            anchor, _ = self.consume("seen")
            self.bind_status()
            self.receive_previous()
        else:
            anchor = None
        if self.peek() is None:
            if dispatch:
                require(self.adapter, "original-required")
                # Fence the executor's direct reply even if it cannot be decoded.
                raw = self.exchange(self.adapter, perform)
            else:
                self.ready()
                if self.adapter:
                    record = frame(self.exchange(self.adapter, lookup))
                    require(record != {"waiting": key}, "original-required")
                    if self.native and record == ack:
                        raise Blocked("operation-accepted")
                else:
                    record = self.manual()
                # A misdirected file or lookup must not occupy this action's slot.
                check_receipt(record, key, permit, approval["actor"], worker=worker)
                raw = wire(record)
            if anchor is None:
                if not dispatch:
                    self.append("seen", sha256(raw))
                anchor, _ = self.consume("seen")
                self.bind_status()
            require(sha256(raw) == anchor, "receipt-conflict")
            if dispatch:
                record = frame(raw)
                check_receipt(record, key, permit, approval["actor"])
            if self.authority:
                # Never offer the alleged digest to the independent custodian.
                seal = frame(self.exchange(self.authority, sealing))
                require(seal == {"request": key, "anchor": anchor}, "unanchored-original")
            if self.native:
                from .controller import sealed_window
                sealed, deadline = sealed_window(self.native, action, record)

            def check_window(event):
                received = event["at"]
                require(received >= self.journal.events[-1]["at"], "flow-clock-regressed")
                check_times(record, received)
                if self.native:
                    require(sealed <= received <= deadline, "stale-flow-receipt")

            self.append("received", record, validate=check_window)
        record, received = self.consume("received")
        require(sha256(wire(record)) == anchor, "receipt-conflict")
        check_receipt(record, key, permit, approval["actor"], worker=worker)
        check_times(record, received)
        started, at = record["started_at"], record["at"]
        self.bind(record["data"], {"request": key, "anchor": anchor})
        self.original(record["evidence"])
        self.pending = self.request = None
        require(record["outcome"] == "done" and type(record["data"]) is dict,
                "unknown-action-result" if record["outcome"] == "unknown" else "action-failed")
        actor, data = record["actor"], record["data"]
        if worker:
            from .operations import sealed_source
            from .peers import session
            # Keep the exact executor bytes under the original anchor.
            # Downstream review records use the independent seal projection.
            source = sealed_source(self.native, record, through=received)
            data = dict(data)
            self.bind(data.pop("source"), source)
            if action in ("review-first", "review-second", "independent-check"):
                data["source"] = source
            actor = fingerprint(session(record["worker"]))
            require(actor not in independent and actor not in self.native_sessions
                    and actor != self.native.isolation["inspector"]
                    and actor not in self.native.config["field_actors"].values()
                    and actor not in (self.scope["authority"], fingerprint(session(
                        self.native.config["coordinator"]))), "non-independent-actor")
            self.native_sessions.add(actor)
            self.fact(actor)
        self.references[action] = anchor
        self.receive_previous()
        return Receipt(data, actor, anchor, started, at)

    def invoke(self, command, files, options):
        require(command in COMMANDS, "invalid-flow-command")
        with tempfile.TemporaryDirectory(dir=self.state) as workspace:
            argv = [sys.executable, "-IBS", str(CLI), command]
            for name, value in files.items():
                path = Path(workspace) / name
                path.write_bytes(wire(value))
                argv.extend(("--" + name, str(path)))
            for name, value in options.items():
                argv.append("--" + name if value is True else "--" + name + "=" + str(value))
            env = {"HOME": workspace, "TMPDIR": workspace, "PATH": os.environ["PATH"],
                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1",
                   "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
            if self.native:
                # Syncing the intent and staging its inputs can cross expiry.
                self.native.active(int(time.time()))
            with subprocess.Popen(argv, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  start_new_session=True) as child:
                try:
                    out, err = child.communicate(timeout=self.remaining())
                except BaseException:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.communicate()
                    raise
        return child.returncode, out, err

    def cli(self, command, *, files=None, options=None):
        self.stage, self.pending, self.request = command, "local", None
        files, options = files or {}, dict(options or {})
        if self.native and "order" in files and command != "start":
            require(command in ("plan", "admission", "status", "claim", "finish", "resume", "assure"),
                    "unsupported-native-action")
            options["private-colima"] = True
        if command in ("start", "plan", "compare", "gate"):
            options["repo"] = str(self.repo)
        stateful = command not in ("resources", "compare", "assure")
        if stateful:
            options["state"] = str(self.v1)
        spec = dict(command=command, inputs=fingerprint([files, options]), before=self.head)
        self.bind([files, options])
        self.bind_rows(files)
        if options:
            self.bind(options)
        self.bind_status()
        invoking = self.peek() is None
        if invoking:
            self.ready()
            self.append("invoke", spec, validate=self.check_intent)
            self.consume("invoke", spec)
            self.pending = "uncertain"
            code, out, err = self.invoke(command, files, options)
            try:
                body = decode(out)
            except (ValueError, Blocked, RecursionError):
                body = None
            self.append("returned", dict(code=code, stdout=sha256(out), stderr=sha256(err),
                                         response=body))
        else:
            self.consume("invoke", spec)
        self.pending = "uncertain"
        require(self.peek() == "returned", "uncertain-command")
        record, self.at = self.consume("returned")
        response, code = record["response"], record["code"]
        require(type(code) is int and code in (0, 1) and type(response) is dict
                and response.get("ok") is (code == 0) and response.get("deployment_authorized") is False
                and record["stdout"] == sha256(wire(response)) and record["stderr"] == sha256(b""),
                "invalid-flow-response")
        self.pending = None
        self.bind(response)
        # Retain the named CLI results on replay as well, omitting counters.
        for key in ("comparison", "stopped", "admission", "acceptance", "reviews", "application_receipt"):
            if type(response.get(key)) is dict and response[key]:
                self.bind(response[key])
        for key in ("baseline", "observations"):
            if key in response:
                report = response[key]
                self.bind(report, report["comparison"], report["resources"])
        if "coverage" in response:
            self.fact(response["coverage"])
        if code and not ((command == "finish" and response.get("reason") == "step-stopped")
                         or (command == "gate" and response.get("reason") in STALE_GATE)):
            if "head" in response:
                self.head = digest(response["head"])
            raise Blocked(response["reason"])
        if stateful:
            self.head = digest(response["head"])
            self.fact(self.head)
        if command == "resources":
            verify_resources(self, files, response, replay=not invoking)
        if invoking:
            if command not in ("assure", "resources"):
                verify_v1(self, command, files, response, spec["before"])
            self.guard()
            self.append("checked", record["stdout"])
        require(self.peek() == "checked", "uncertain-command")
        self.consume("checked", record["stdout"])
        if not invoking and stateful:
            if command == "start":
                with locked(self.v1) as log:
                    self.v1_history = log.events
            self.v1_facts(self.v1_history)
        self.references[command] = record["stdout"]
        self.receive_previous()
        return response

    def summary(self):
        info = dict(stage=self.stage, pending=self.pending, head=self.journal.head, v1_head=self.head,
                    steps=self.steps, lane=self.scope["lane"], start=self.scope.get("start"),
                    order=self.scope.get("order"), issuer_authenticated=False)
        if self.request and self.pending in ("approval", "original"):
            info.update(request=self.request, request_hash=fingerprint(self.request))
        return info


def advance(args):
    from .workflow import deliver, manifest
    with ExitStack() as stack:
        sockets = channels(args, stack)
        deadline = time.monotonic() + args.timeout
        previous = signal.signal(signal.SIGALRM, expire)
        stack.callback(signal.signal, signal.SIGALRM, previous)
        signal.setitimer(signal.ITIMER_REAL, args.timeout)
        stack.callback(signal.setitimer, signal.ITIMER_REAL, 0)
        path = Path(args.order).absolute()
        root = path.parent
        repo = Path(args.repo).resolve(strict=True)
        state = root / "state"
        require(path.name == "flow.json" and root.resolve() == root and Path(args.state).absolute() == state
                and not any(root.is_relative_to(r) for r in (repo, ROOT.parent.parent)),
                "unsafe-flow-directory")
        directory(root)
        raw = raw_file(path)
        require(sha256(raw) == digest(args.anchor), "unanchored-order")
        order = manifest(decode(raw), repo, private=getattr(args, "native", None) is not None)
        require(order["workspace"] == sha256(os.fsencode(root)), "flow-moved")
        create = not os.path.lexists(state)
        if create:
            require(not args.status and args.head is None and args.record is None, "missing-flow-state")
            # A lost state directory must not turn the original invocation into
            # permission to open the same order a second time.
            require(not os.path.lexists(root / "opened"), "missing-flow-state")
            with (root / "opened").open("xb") as marker:
                marker.write(args.anchor.encode())
                marker.flush()
                os.fsync(marker.fileno())
            state.mkdir(mode=0o700)
            parent = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        directory(state)
        require(raw_file(root / "opened") == args.anchor.encode(), "unanchored-order")
        try:
            journal = stack.enter_context(locked(state / "flow", create=create))
        except BlockingIOError:
            raise Blocked("flow-busy") from None
        require(create or (args.status and args.head is None) or journal.head == args.head,
                "wrong-flow-head")
        stops = stack.enter_context(locked(state / "stops", create=create))
        run = Flow(args, journal, stops, root, repo, order, deadline, sockets)
        try:
            try:
                run.input()
                outcome = deliver(run)
                require(run.peek() is None and run.record is None, "flow-history-conflict")
                run.guard()
                return dict(run.summary(), **outcome)
            finally:
                # A socket timeout can win the race with SIGALRM. Stop the
                # work timer before persisting or returning the same reply.
                signal.setitimer(signal.ITIMER_REAL, 0)
        except (Blocked, OSError, ValueError, KeyError, TypeError, RecursionError,
                subprocess.SubprocessError) as error:
            reason = error.reason if isinstance(error, Blocked) else UNAVAILABLE
            if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
                reason = "flow-time-limit"
            if args.status and reason == "flow-paused":
                return run.summary()
            raise run.blocked(reason) from None
