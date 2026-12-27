"""One append-only executor queue. Every outbound effect has its own durable fence."""
import time
from contextlib import ExitStack, contextmanager, nullcontext

from . import site_control, site_window
from .assurance import check_source
from .common import MAX_AGE, Blocked, canonical, decode, digest, fields, fingerprint, require, sha256
from .field_port import FIELD_ACTIONS, POST_ACTIONS, FieldJob, field_adapter, field_result
from .flow import check_receipt, directory, raw_file, wire
from .journal import locked, nonce
from .private_order import SCM, WORKERS, folder, put


EFFECTS = {**dict.fromkeys(FIELD_ACTIONS, "field"), **dict.fromkeys(WORKERS, "dispatch"),
           "freeze": "freeze", "share-reviews": "share",
           "seed-integration": "seed", "push-branch": "push", "open-pr": "open",
           "integrate": "merge",
           "pr-ci": "observe", "main-ci": "observe", "read-main": "read"}


def header(ctx):
    data = dict(order=ctx.anchor, grant=ctx.grant, repo=ctx.checkout,
                home=directory(ctx.home), location=ctx.location)
    if getattr(ctx, "site_required", False):
        data["site"] = True
    return data


@contextmanager
def ledger(ctx, name, *, create=False):
    with ExitStack() as stack:
        # The lock may outlive this check. Do not carry a read scope across
        # yield into an effect, a fork or another member's lookup.
        with site_control.bound_reading(ctx):
            log = stack.enter_context(locked(ctx.home / name, create=create))
        if create:
            log.append("open", header(ctx))
        with site_control.bound_reading(ctx):
            require(log.events[0]["action"] == "open" and log.events[0]["data"] == header(ctx)
                    and all(a["at"] <= b["at"] for a, b in zip(log.events, log.events[1:])),
                    "native-history-conflict")
        yield log


def validate_permit(ctx, request, approval, at):
    key = ctx.check(request)
    fields(approval, "request actor issuer method decision issued_at expires_at evidence")
    require(approval["request"] == key and approval["actor"] == ctx.actor(request["action"])
            and approval["issuer"] == ctx.policy["issuer"] and approval["method"] == "policy"
            and approval["decision"] == "authorize" and digest(approval["evidence"])
            and type(approval["issued_at"]) is type(approval["expires_at"]) is int
            and ctx.policy["issued_at"] <= approval["issued_at"] <= at < approval["expires_at"]
            <= min(approval["issued_at"] + 300, ctx.policy["expires_at"])
            and (request["until"] is None or at < request["until"]), "expired-or-unapproved-effect")


def original_deadline(completed):
    """A later successful read must satisfy the same clock as a missing one."""
    now = int(time.time())
    require(type(completed) is int and completed <= now <= completed + MAX_AGE, "stale-flow-receipt")
    return completed + MAX_AGE


def pending_original(completed):
    """Only a known completion can open a bounded wait for a missing corroborating read."""
    raise Blocked("native-evidence-pending", until=original_deadline(completed))


def seal_record(terminal, at):
    """Project a worker's first receipt into a review source only at independent seal time."""
    seal = dict(request=terminal["request"], anchor=sha256(wire(terminal)))
    if "worker" in terminal:
        from .peers import check_source_record, session
        source = dict(check_source_record(terminal["data"]["source"], intake=True))
        received = source.pop("received_at")
        require(session(source["session"]) == session(terminal["worker"])
                and source["opened_at"] == terminal["started_at"] and type(received) is int
                and terminal["at"] <= received <= at <= terminal["at"] + MAX_AGE, "worker-out-of-order")
        seal["source"] = dict(source, sealed_at=at)
    return seal


def sealed_source(ctx, terminal, *, authority=None, through=None):
    from .controller import approved
    with (nullcontext(authority) if authority is not None else ledger(ctx, "authority")) as log:
        key = terminal["request"]
        permit = approved(log, key, terminal["approval"])
        events = [e for e in log.events if e["action"] == "sealed" and e["data"]["request"] == key]
        require(len(events) == 1 and permit["actor"] == terminal["actor"], "missing-independent-seal")
        event = events[0]
        expected = seal_record(terminal, event["at"])
        require(canonical(event["data"]) == canonical(expected)
                and event["at"] <= (int(time.time()) if through is None else through),
                "missing-independent-seal")
        return expected["source"]


class Operation:
    def __init__(self, queue, row):
        self.queue, self.ctx = queue, queue.ctx
        fields(row, "request approval accepted")
        self.request, self.approval, self.ack = row["request"], row["approval"], row["accepted"]
        self.action, self.scope, self.args = (self.request[k] for k in ("action", "scope", "arguments"))
        self.key, self.permit = fingerprint(self.request), sha256(wire(self.approval))
        self.operation = digest(self.ack["operation"])
        require(self.ack == dict(request=self.key, approval=self.permit, actor=self.approval["actor"],
                                 operation=self.operation, at=self.ack["at"])
                and type(self.ack["at"]) is int, "wrong-native-acceptance")
        validate_permit(self.ctx, self.request, self.approval, self.ack["at"])
        self.path = self.ctx.home / "jobs" / self.key[7:]
        with site_control.bound_reading(self.ctx):
            directory(self.path)
        self.issued, self.items, self.events, self.retained_at = {}, {}, {}, {}
        self.terminal = self.finished = self.failure = None
        self.activity_until = self.site_seen = None

    def check_failure(self):
        if self.failure:
            raise Blocked(self.failure)

    def activity_wait(self):
        """Only a missing merge activity constrains a separate read to the merge window."""
        require(self.action == "read-main" and "read" in self.issued, "native-history-conflict")
        merge = self.prior(self.args["integration"], {"integrate"})
        return dict(request=self.key, operation=self.operation, approval=self.permit,
                    integration=self.args["integration"], until=merge.terminal["at"] + MAX_AGE)

    def check_activity_deadline(self, at):
        require(self.activity_until is None or at <= self.activity_until, "stale-flow-receipt")

    def fence(self):
        with site_control.bound_reading(self.ctx):
            location = directory(self.path)
        return wire(dict(request=self.key, operation=self.operation, approval=self.permit,
                         effect=EFFECTS[self.action], location=location))

    def _original(self, name):
        # Rebuilding and comparing a retained digest both reopen the actual bytes.
        with site_control.bound_reading(self.ctx):
            return raw_file(self.path / name)

    def apply(self, name, value, at):
        require(self.terminal is None and self.failure is None and at >= self.ack["at"],
                "native-history-conflict")
        if name == "issued":
            validate_permit(self.ctx, self.request, self.approval, at)
            require(value == EFFECTS[self.action] and not self.issued, "duplicate-native-effect")
            require(self._original("issued.json") == self.fence(), "native-history-conflict")
            self.issued[value] = at
        elif name == "retained":
            key, anchor = value["name"], digest(value["anchor"])
            if (key == "validator.done.json" and self.action == "independent-site-check"
                    and getattr(self.ctx, "site_required", False)):
                fields(value, "name anchor seen")
                require(type(value["seen"]) is int and "dispatch" in self.issued
                        and self.issued["dispatch"] <= value["seen"] // 1000 <= at, "native-original-conflict")
                self.site_seen = value["seen"]
            else:
                fields(value, "name anchor")
            require(key not in self.items and "/" not in key and key not in (".", "..")
                    and sha256(self._original(key)) == anchor, "native-original-conflict")
            self.items[key] = anchor
            self.retained_at[key] = at
        elif name == "activity-wait":
            require(self.activity_until is None and canonical(value) == canonical(self.activity_wait()),
                    "native-history-conflict")
            self.activity_until = value["until"]
        elif name == "event":
            # A hint never changes a request, a target or a terminal result.
            fields(value, "source id observed")
            identity = (value["source"], value["id"])
            require(identity not in self.events, "duplicate-native-event")
            self.events[identity] = digest(value["observed"])
        elif name == "terminal":
            check_receipt(value, self.key, self.permit, self.ack["actor"], worker=self.action in WORKERS)
            require(self.issued and value["outcome"] in ("done", "failed", "unknown")
                    and type(value["data"]) is dict and digest(value["evidence"])
                    and type(value["started_at"]) is type(value["at"]) is int
                    and min(self.issued.values()) <= value["started_at"] <= value["at"] <= at,
                    "wrong-native-receipt")
            if self.action == "read-main":
                self.check_activity_deadline(at)
            require(at <= value["at"] + MAX_AGE, "stale-flow-receipt")
            if self.action in ("pr-ci", "main-ci") and "completed.json" in self.items:
                require(at <= value["data"]["completed_at"] + MAX_AGE, "stale-flow-receipt")
            validate_permit(self.ctx, self.request, self.approval, value["started_at"])
            if self.action in WORKERS:
                require(wire(value["data"]["source"]) == self.read("source.json")
                        and value["data"]["source"]["received_at"] ==
                        self.retained_at[WORKERS[self.action] + ".done.json"] <= at, "native-original-conflict")
                if self.action == "independent-site-check" and getattr(self.ctx, "site_required", False):
                    from .peers import worker_time
                    source = value["data"]["source"]
                    dispatch = decode(self.read("validator.mapping.json"))["dispatch"]
                    require(dispatch["taskId"] == source["taskId"] and dispatch["id"] == source["dispatchId"]
                            and source["mapping"] == self.items["validator.mapping.json"]
                            and dispatch["status"] == "completed" and self.site_seen is not None
                            and worker_time(dispatch["completedAt"], completion=True)[0] == value["at"],
                            "native-original-conflict")
            if self.scope.get("lane") == "public-rehearsal" and self.action in FIELD_ACTIONS:
                from .public_baseline import ACTIONS
                if self.action in ACTIONS or (getattr(self.ctx, "site_required", False)
                                              and self.action in {"close", "inspect-close"}):
                    job = FieldJob(self.ctx.root, self.ctx.repo, self.request, self.approval, self.ack, self.ctx.field)
                    receipt = decode(self.read("field-receipt.json"))
                    with site_control.bound_reading(self.ctx):
                        observed = field_result(job, receipt)
                    require(observed and canonical(observed) == canonical(
                        {k: value[k] for k in ("outcome", "started_at", "at", "evidence", "data")}),
                        "wrong-field-original")
            site_window.check()
            self.finished = at
            self.terminal = value
        elif name == "blocked":
            require(type(value) is str and value, "native-history-conflict")
            self.failure = value
        else:
            raise Blocked("native-history-conflict")

    def write(self, name, value):
        require(not self.queue.read_only and self is self.queue.last, "native-read-only")
        at = int(time.time())
        if name == "terminal":
            # A provider read can cross the order boundary. Keep its evidence
            # and issuance fence, but do not journal a late terminal.
            self.ctx.active(at)
        self.apply(name, value, at)
        self.queue.log.append(name, dict(request=self.key, operation=self.operation, value=value), at)

    def issue(self, effect):
        """True exactly once. A crash even one instruction later permits lookup only."""
        self.check_failure()
        if effect in self.issued:
            return False
        require(not self.queue.read_only, "native-read-only")
        require(effect == EFFECTS[self.action] and not self.issued, "duplicate-native-effect")
        self.ctx.guard()
        check_source(self.ctx.order["source"])
        self.ctx.runner()
        if self.action in {"seed-integration", "push-branch", "open-pr", "integrate"}:
            self.ctx.check_app(self.scope["candidate"])
            from .public_order import public, verify_publication
            if public(self.ctx):
                verify_publication(self)
                if self.action == "integrate":
                    from .github import Github
                    Github(self).public_merge_guard()
        if self.action == "promote":
            from .github import confirm_landing
            confirm_landing(self)
        # An incomplete journal append or a restored log prefix cannot
        # silently turn an old effect into a fresh write.
        validate_permit(self.ctx, self.request, self.approval, int(time.time()))
        if effect in ("dispatch", "share"):
            require(self.seal_floor() < int(time.time()), "worker-out-of-order")
        if getattr(self.ctx, "site_required", False):
            from .site_control import guard
            from .site_validation import before
            before(self.ctx, self.request, queue=self.queue)
            guard(self.ctx)
        put(self.path / "issued.json", self.fence(), exclusive=True)
        self.write("issued", effect)
        if getattr(self.ctx, "site_required", False):
            guard(self.ctx)
        validate_permit(self.ctx, self.request, self.approval, int(time.time()))
        return True

    def seal_floor(self):
        """Require the authority's actual independent seal of every preceding operation.

        The worker's own source projection predates independent verification. It
        cannot establish when a later dispatch or disclosure became permissible.
        """
        from .controller import approved
        prior = list(self.queue.jobs.values())[:-1]
        require(self is self.queue.last and prior, "missing-native-dependency")
        # During independent re-read the authority already holds this lock.
        log = self.queue.authority
        with (nullcontext(log) if log is not None else ledger(self.ctx, "authority")) as auth:
            seals = [e for e in auth.events if e["action"] == "sealed"]
            require(len(seals) == len(prior) and auth.events[-1]["action"] == "approved"
                    and auth.events[-1]["data"]["request"] == self.key
                    and approved(auth, self.key, self.permit) == self.approval,
                    "missing-independent-seal")
            for job, event in zip(prior, seals):
                require(job.terminal and job.terminal["outcome"] == "done" and job.finished <= event["at"]
                        and canonical(event["data"]) == canonical(seal_record(job.terminal, event["at"])),
                        "missing-independent-seal")
            return seals[-1]["at"]

    def sealed_source(self):
        require(self.action in WORKERS and self.terminal, "missing-independent-seal")
        return sealed_source(self.ctx, self.terminal, authority=self.queue.authority)

    def event(self, source, identity, observed):
        encoded = fingerprint(observed)
        key = (source, identity)
        if key in self.events:
            require(encoded == self.events[key], "native-event-conflict")
            return
        self.write("event", dict(source=source, id=identity, observed=encoded))

    def retain(self, name, raw):
        require(name and "/" not in name and name not in (".", ".."), "unsafe-flow-input")
        anchor = sha256(raw)
        if name in self.items:
            require(self.items[name] == anchor and self._original(name) == raw,
                    "native-original-conflict")
        else:
            require(not self.queue.read_only, "native-read-only")
            value = dict(name=name, anchor=anchor)
            if (name == "validator.done.json" and self.action == "independent-site-check"
                    and getattr(self.ctx, "site_required", False)):
                value["seen"] = time.time_ns() // 1_000_000
            put(self.path / name, raw)
            self.write("retained", value)
        return anchor

    def read(self, name):
        raw = self._original(name)
        require(sha256(raw) == self.items[name], "native-original-conflict")
        return raw

    def proof(self, name, record):
        return self.retain(name + ".json", wire(record))

    def result(self, data, evidence, *, completed_at, started_at=None, worker=None, outcome="done"):
        # Never move the provider's clock forward on discovery, restart or
        # verification. CI can finish before we start observing the run.
        fence, now = min(self.issued.values()), int(time.time())
        started = fence if started_at is None else started_at
        require(type(started) is int and fence <= started and (worker is None or started_at is not None),
                "wrong-native-receipt")
        require(type(completed_at) is int and completed_at <= now
                and (completed_at >= started or self.action in ("pr-ci", "main-ci"))
                and (self.terminal or now <= completed_at + MAX_AGE), "stale-flow-receipt")
        at = max(started, completed_at)
        require(not self.terminal or (at == self.terminal["at"] and started == self.terminal["started_at"]),
                "native-original-conflict")
        answer = dict(started_at=started, at=at, outcome=outcome,
                      data=data, evidence=evidence)
        if worker is not None:
            answer["worker"] = worker
        return answer

    def prior(self, anchor, actions):
        matches = [op for op in self.queue.jobs.values() if op is not self and op.action in actions
                   and op.terminal and sha256(wire(op.terminal)) == anchor]
        require(len(matches) == 1 and matches[0].terminal["outcome"] == "done", "missing-native-dependency")
        return matches[0]

    def previous(self, action):
        for op in reversed(list(self.queue.jobs.values())):
            if op is not self and op.action == action and op.terminal and op.terminal["outcome"] == "done":
                return op
        raise Blocked("missing-native-dependency")

    def obtain(self, *, verify=False):
        """No arbitrary command, entry point, URL or user-supplied event stream."""
        self.check_failure()
        self.ctx.guard()
        if self.action in FIELD_ACTIONS:
            if self.action in POST_ACTIONS:
                from .promotion import check_handoff
                check_handoff(self)
            field = field_adapter()
            job = FieldJob(self.ctx.root, self.ctx.repo, self.request, self.approval, self.ack, self.ctx.field)
            if verify:
                result = field.verify(job)
            elif self.issue("field"):
                result = field.perform(job)
            else:
                result = field.original(job)
            if result is not None:
                self.proof("field-receipt", result)
            with site_control.bound_reading(self.ctx):
                result = field_result(job, result)
        elif self.action in SCM:
            from .github import Github
            result = Github(self).observe(verify=verify)
        else:
            from .orca import Orca
            require(self.action in WORKERS or self.action in ("freeze", "share-reviews"), "unsupported-native-action")
            result = Orca(self).observe(verify=verify)
        if result is None:
            return None
        return dict(result, request=self.key, approval=self.permit, actor=self.approval["actor"])

    def wait(self, seconds):
        self.check_failure()
        if self.action in FIELD_ACTIONS:
            job = FieldJob(self.ctx.root, self.ctx.repo, self.request, self.approval, self.ack, self.ctx.field)
            field_adapter().wait(job, seconds)
        elif self.action in ("pr-ci", "main-ci"):
            from .github import Github
            Github(self).wait(seconds)
        elif self.action in WORKERS:
            from .orca import Orca
            Orca(self).wait(seconds)
        else:
            raise Blocked("unconfirmed-effect")


class Queue:
    def __init__(self, ctx, log, *, read_only=False, authority=None):
        self.ctx, self.log, self.read_only = ctx, log, read_only
        self.authority = authority
        self.jobs, self.last = {}, None
        unique = set()
        for event in log.events[1:]:
            name, data, at = event["action"], event["data"], event["at"]
            if name == "accepted":
                job = Operation(self, data)
                require(job.key not in self.jobs and job.operation not in unique and at == job.ack["at"]
                        and (not self.last or self.last.terminal and self.last.terminal["outcome"] == "done"),
                        "duplicate-native-effect")
                self.last = self.jobs[job.key] = job
                unique.add(job.operation)
            else:
                fields(data, "request operation value")
                require(self.last and self.last.key == data["request"]
                        and self.last.operation == data["operation"], "native-history-conflict")
                self.last.apply(name, data["value"], at)

    def enqueue(self, request, approval):
        key = self.ctx.check(request)
        if key in self.jobs:
            job = self.jobs[key]
            require(canonical(job.approval) == canonical(approval), "wrong-flow-approval")
            job.check_failure()
            return job.ack
        require(not self.read_only and (not self.last or self.last.terminal
                and self.last.terminal["outcome"] == "done"), "native-operation-pending")
        now = int(time.time())
        validate_permit(self.ctx, request, approval, now)
        ack = dict(request=key, approval=sha256(wire(approval)), actor=approval["actor"],
                   operation=nonce(), at=now)
        row = dict(request=request, approval=approval, accepted=ack)
        site_window.check()
        folder(self.ctx.home / "jobs" / key[7:])
        job = Operation(self, row)
        site_window.check()
        self.last = self.jobs[key] = job
        self.log.append("accepted", row, now)
        return ack

    def lookup(self, key, permit):
        if key not in self.jobs:
            return {"waiting": key}
        job = self.jobs[key]
        require(job.permit == permit, "wrong-flow-approval")
        job.check_failure()
        return job.terminal or job.ack
