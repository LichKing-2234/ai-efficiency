"""Order-scoped foreground controller. The two peers never wait for a worker or CI in flow."""
import copy
import fcntl
import os
import signal
import socket
import subprocess
import time
from contextlib import ExitStack, contextmanager, nullcontext

from .common import (MAX_AGE, UNAVAILABLE, Blocked, canonical, digest, fields, fingerprint,
                     record_digests, require, sha256)
from .field_port import FIELD_ACTIONS, field_adapter
from .flow import LIMIT, advance, clock_refusal, directory, frame, initial_scope, raw_file, wire
from .journal import Journal, locked
from .operations import Queue, header, ledger, seal_record, validate_permit
from .private_order import PrivateOrder, folder, put
from . import site_control, site_validation, site_window

INVALID_ORIGINAL = (ValueError, KeyError, TypeError, RecursionError)
ERRORS = (OSError, *INVALID_ORIGINAL, subprocess.SubprocessError)
RECONNECT = {"native-read-unavailable", "native-event-unavailable", "channel-closed"}
TRANSIENT = {"native-read-unavailable", "native-event-unavailable", "unconfirmed-effect"}
RECOVERABLE = TRANSIENT | RECONNECT | {"native-evidence-pending"}


def driver_reading(ctx):
    """These calls occur after admission. A missing linked member is never a bootstrap."""
    return site_control.reading(ctx) if getattr(ctx, "site_required", False) else nullcontext()


def flow_tail(ctx):
    """The owning flow is stopped at a synchronous RPC, holding the writer lock."""
    path = ctx.root / "state" / "flow"
    with driver_reading(ctx):
        fd = None
        try:
            with site_window.part():
                fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
            log = Journal(fd, directory(path))
            log.load()
            return log.events[-1]
        finally:
            if fd is not None:
                os.close(fd)


def approved(log, key, permit):
    for e in reversed(log.events):
        if e["action"] == "approved" and e["data"]["request"] == key:
            approval = e["data"]["approval"]
            proof = e["data"]["proof"]
            require(sha256(wire(approval)) == permit and approval["evidence"] == sha256(wire(proof))
                    and proof["request"] == key and proof["previous"] == e["previous"]
                    and proof["at"] == e["at"] == approval["issued_at"]
                    and all(approval[k] == proof[k] for k in ("method", "actor", "issuer")),
                    "wrong-flow-approval")
            return approval
    raise Blocked("missing-private-approval")


def authority_refusal(log):
    """A refusal ends this serial lane, without replacing an approval or a terminal."""
    refused = [e for e in log.events if e["action"] == "refused"]
    if not refused:
        return None
    require(len(refused) == 1 and refused[0] is log.events[-1], "native-history-conflict")
    data = fields(refused[0]["data"], "phase request approval operation reason")
    key = digest(data["request"])
    require(type(data["reason"]) is str and data["reason"] and data["reason"] not in RECOVERABLE
            and data["phase"] in ("authorize", "seal"), "native-history-conflict")
    if data["approval"] is None:
        require(not any(e["action"] == "approved" and e["data"]["request"] == key for e in log.events),
                "native-history-conflict")
    else:
        prior = log.events[-2]
        if prior["action"] == "activity-wait":
            require(data["phase"] == "seal" and all(prior["data"][k] == data[k]
                    for k in ("request", "operation", "approval")), "native-history-conflict")
            prior = log.events[-3]
        require(prior["action"] == "approved" and prior["data"]["request"] == key, "native-history-conflict")
        approved(log, key, digest(data["approval"]))
    if data["phase"] == "seal":
        require(data["approval"] and digest(data["operation"]), "native-history-conflict")
    else:
        require(data["operation"] is None, "native-history-conflict")
    return data


def check_authority(log):
    refusal = authority_refusal(log)
    if refusal:
        raise Blocked(refusal["reason"])


@contextmanager
def reading_original():
    # Once bound, malformed JSON or a structurally invalid provider record
    # is evidence of a bad response. A lost frame or interrupted read is not.
    try:
        yield
    except INVALID_ORIGINAL:
        raise Blocked("invalid-native-original") from None


@contextmanager
def deciding(log, key, permit, job=None):
    # Only enter after the actual request or accepted operation is bound.
    # Commit the decision under the authority lock before replying to the peer.
    try:
        with reading_original():
            yield
    except Blocked as error:
        if error.reason not in RECOVERABLE:
            log.append("refused", dict(phase="seal" if job else "authorize", request=key,
                                       approval=permit, operation=job.operation if job else None,
                                       reason=error.reason))
        raise


def authorize(ctx, log, request):
    check_authority(log)
    site_control.guard(ctx, "authority")
    key = ctx.check(request)
    latest = flow_tail(ctx)
    require(latest["action"] == "request" and latest["previous"] == request["previous"]
            and canonical(latest["data"]) == canonical(request), "out-of-order-native-request")
    prior = [e for e in log.events if e["action"] == "approved" and e["data"]["request"] == key]
    require(not prior or len(prior) == 1 and prior[0] is log.events[-1], "native-history-conflict")
    permit = sha256(wire(prior[0]["data"]["approval"])) if prior else None
    with deciding(log, key, permit):
        ctx.guard()
        ctx.runner()
        site_validation.before(ctx, request, auth=log)
        if request["action"] in FIELD_ACTIONS:
            field_adapter()
        now = int(time.time())
        ctx.active(now)
        if prior:
            approval = approved(log, key, permit)
            validate_permit(ctx, request, approval, now)
            return approval
        actor = ctx.actor(request["action"])
        # Private policy grants are separate originals, never human decisions.
        proof = dict(grant=ctx.grant, issuer=ctx.policy["issuer"], method="policy", action=request["action"],
                     actor=actor, order=ctx.anchor, request=key, at=now, previous=log.head)
        approval = dict(request=key, actor=actor, issuer=proof["issuer"], method="policy", decision="authorize",
                        issued_at=now, expires_at=min(ctx.policy["expires_at"], now + MAX_AGE),
                        evidence=sha256(wire(proof)))
        validate_permit(ctx, request, approval, now)
    site_control.guard(ctx, "authority")
    log.append("approved", dict(request=key, proof=proof, approval=approval), now)
    return approval


def receipt_deadline(job):
    # CI can complete before the observer starts. Neither a late observation
    # nor the provider's subsequent run update extends the last job's window.
    terminal = job.terminal
    completed = terminal["data"]["completed_at"] if job.action in ("pr-ci", "main-ci") else terminal["at"]
    until = completed + MAX_AGE
    if job.action == "read-main":
        if job.activity_until is not None:
            until = min(until, job.activity_until)
        auth = job.queue.authority
        if auth:
            last = auth.events[-1]
            if last["action"] == "sealed":
                last = auth.events[-2]  # the same cutoff still binds flow receipt
            if last["action"] == "activity-wait":
                wait = job.activity_wait()
                require(canonical(last["data"]) == canonical(wait), "native-history-conflict")
                until = min(until, wait["until"])
    return until


def sealed_window(ctx, action, terminal):
    """A lost seal reply cannot reset the deadline for the first flow receipt."""
    with ledger(ctx, "authority") as auth, ledger(ctx, "executor") as exe:
        job = Queue(ctx, exe, read_only=True, authority=auth).last
        seal = auth.events[-1]
        require(job and job.action == action and canonical(job.terminal) == canonical(terminal)
                and seal["action"] == "sealed" and job.finished <= seal["at"]
                and seal["data"] == seal_record(terminal, seal["at"]), "missing-independent-seal")
        if site_validation.linked(job):
            site_validation.verify(job, auth, final=True)
        return seal["at"], receipt_deadline(job)


def seal_original(job):
    """Decide whether a missing original can still be awaited before answering."""
    try:
        with driver_reading(job.ctx):
            original = job.obtain(verify=True)
            require(original is not None, "native-evidence-pending")
            return original
    except Blocked as error:
        if error.reason == "native-evidence-pending":
            if job.action == "read-main":
                # The authority keeps its own cutoff without editing the terminal.
                log = job.queue.authority
                wait = job.activity_wait()
                require(wait["until"] == error.details["until"], "native-history-conflict")
                if log.events[-1]["action"] != "activity-wait":
                    log.append("activity-wait", wait)
            evidence_delay(job.ctx, receipt_deadline(job), 0)
        raise


@contextmanager
def acting(ctx, role):
    """The local peers use this driver's member plus their own execution grant."""
    with driver_reading(ctx):
        site_control.guard(ctx, role)
        yield


def authority(ctx, message):
    with acting(ctx, "authority"), ledger(ctx, "authority") as log:
        if message["op"] == "authorize":
            with ledger(ctx, "executor") as exe:
                if exe.events[-1]["action"] == "blocked":
                    Queue(ctx, exe, read_only=True, authority=log).last.check_failure()
            return authorize(ctx, log, message["request"])
        require(set(message) == {"op", "request", "approval"} and message["op"] == "seal",
                "invalid-native-protocol")
        check_authority(log)
        key, permit = message["request"], message["approval"]
        approval = approved(log, key, permit)
        existing = [e for e in log.events if e["action"] == "sealed" and e["data"]["request"] == key]
        # Do not accept a digest supplied by the caller. Independently read
        # the provider and reconstruct the result before releasing its seal.
        with ledger(ctx, "executor") as exe:
            job = Queue(ctx, exe, read_only=True, authority=log).last
            require(job and job.key == key and job.approval == approval, "missing-native-original")
            job.check_failure()
            require(job.terminal, "missing-native-original")
            if existing:
                if site_validation.linked(job):
                    site_validation.verify(job, log, final=True)
                event = existing[0]
                require(len(existing) == 1 and event is log.events[-1] and job.finished <= event["at"]
                        and canonical(event["data"]) == canonical(seal_record(job.terminal, event["at"])),
                        "missing-independent-seal")
            else:
                with deciding(log, key, permit, job):
                    # Do not contact the provider again after the original
                    # receipt window. A slow read is checked again below.
                    now = int(time.time())
                    ctx.active(now)
                    deadline = receipt_deadline(job)
                    require(now <= deadline, "stale-flow-receipt")
                    # Receipt seconds are inclusive. Member milliseconds are exclusive.
                    site_window.shorten(ctx, (deadline + 1) * 1000, "stale-flow-receipt")
                    original = seal_original(job)
                    require(canonical(original) == canonical(job.terminal), "unanchored-original")
                    # Sample the authority clock only after its own complete provider read.
                    at = int(time.time())
                    ctx.active(at)
                    require(job.finished <= at <= receipt_deadline(job), "stale-flow-receipt")
                    record = seal_record(original, at)
                site_control.guard(ctx, "authority")
                log.append("sealed", record, at)
        return dict(request=key, anchor=sha256(wire(job.terminal)))


def adapter(ctx, message):
    with acting(ctx, "executor"), ledger(ctx, "executor") as log:
        queue = Queue(ctx, log)
        if message["op"] == "perform":
            request, approval = message["request"], message["approval"]
            with ledger(ctx, "authority") as auth:
                check_authority(auth)
                require(approved(auth, fingerprint(request), sha256(wire(approval))) == approval,
                        "wrong-flow-approval")
            latest = flow_tail(ctx)
            require(latest["action"] == "sent" and latest["data"] == approval, "unissued-native-effect")
            site_validation.before(ctx, request, queue=queue)
            site_control.guard(ctx, "executor")
            return queue.enqueue(request, approval)
        require(message["op"] == "original", "invalid-native-protocol")
        return queue.lookup(message["request"], message["approval"])


def serve(ctx, sock, handler):
    with sock.makefile("rb") as incoming:
        while True:
            line = incoming.readline(LIMIT + 1)
            if not line:
                return
            try:
                require(len(line) <= LIMIT, "flow-input-too-large")
                with driver_reading(ctx):
                    reply = wire(handler(ctx, frame(line)))
            except Blocked as error:
                reply = wire(dict(refused=error.reason))
            except ERRORS:
                reply = wire(dict(refused=UNAVAILABLE))
            sock.sendall(reply)


@contextmanager
def connected(ctx):
    # Only this parent creates the local channels. No external descriptor
    # or plugin can opt a test or a regular handoff into native execution.
    sockets = [socket.socketpair(), socket.socketpair()]
    children = []
    try:
        for i, handler in enumerate((authority, adapter)):
            pid = os.fork()
            if pid == 0:
                try:
                    for j, (client, peer) in enumerate(sockets):
                        client.close()
                        if j != i:
                            peer.close()
                    serve(ctx, sockets[i][1], handler)
                    os._exit(0)
                except BaseException:
                    os._exit(1)
            children.append(pid)
        for _, peer in sockets:
            peer.close()
        yield [client.fileno() for client, _ in sockets]
    finally:
        for pair in sockets:
            for sock in pair:
                sock.close()
        # A stalled read-only verifier must not hold the flow open past its
        # alarm. Workers are separate Orca resources and are never signalled.
        until = time.monotonic() + 1
        for pid in children:
            while not os.waitpid(pid, os.WNOHANG)[0]:
                if time.monotonic() >= until:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                    break
                time.sleep(0.01)


def retain_internal(ctx, log):
    """Reserve controller bookkeeping in both encodings without spending provider originals."""
    ctx.internal.add(log.head)
    for event in log.events:
        ctx.internal.add(event["previous"])
        for row in (event, event["data"]):
            ctx.internal.update(record_digests(canonical(row)))
        if event["action"] == "event":
            ctx.internal.add(event["data"]["value"]["observed"])
        elif event["action"] == "approved":
            # Its original LF frame is the policy proof. Reserve the other spelling.
            ctx.internal.add(fingerprint(event["data"]["proof"]))


def checkpoint(ctx, earlier, *, entering=False, status=False):
    """Accept only an extension of the last durable checkpoint after a crash."""
    tips = {}
    linked = getattr(ctx, "site_required", False)
    if linked:
        ctx.site_prefix = None
        latest_second = latest_worker = 0
    refusal = failure = None
    for name in ("authority", "executor", "flow", "stops", "v1"):
        if linked and entering:
            site_control.read_clock(ctx)
        if name in ("authority", "executor"):
            source = ledger(ctx, name)
        else:
            path = ctx.root / "state" / name
            with site_control.bound_reading(ctx):
                exists = os.path.lexists(path)
            if not exists:
                require(name not in earlier, "missing-native-history")
                continue
            source = locked(path)
        with site_control.bound_reading(ctx), source as log:
            if entering and linked:
                # Opening the journal can spend the remaining read window.
                # Rebuilding the executor then opens its retained originals.
                site_control.read_clock(ctx)
            if name == "authority":
                refusal = authority_refusal(log)
                decisions = log
            elif name == "executor":
                queue = Queue(ctx, log, read_only=True)
                job = queue.last
                failure = job.failure if job else None
                if refusal:
                    require(not failure, "native-history-conflict")
                    if refusal["phase"] == "seal":
                        require(job and job.terminal and job.key == refusal["request"]
                                and job.operation == refusal["operation"] and job.permit == refusal["approval"],
                                "native-history-conflict")
                    else:
                        require(refusal["request"] not in queue.jobs, "native-history-conflict")
                for op in queue.jobs.values():
                    if linked:
                        if entering:
                            site_control.read_clock(ctx)
                        bound, _ = site_validation.native_prefix(op)
                        latest_worker = max(latest_worker, bound)
                    if op.issued:
                        ctx.internal.update(record_digests(op.fence()[:-1]))
                    for key in ("spec", "dispatch.json", "launch.json", "field-receipt.json"):
                        if key in op.items:
                            ctx.internal.add(op.items[key])
                if entering and linked:
                    site_control.read_clock(ctx)
                    site_validation.replay(ctx, queue, decisions, status=status)
            elif name == "stops":
                # Flow may have synced its rejection after both peers succeeded
                # but before the driver could record its own stop.
                failure = failure or clock_refusal(log, tips.get("flow"))
            if name in ("authority", "executor"):
                retain_internal(ctx, log)
            tips[name] = log.head
            if linked:
                # Only the ordered originals under these same locks can bound
                # the interruption. A later second need not be the same event.
                latest_second = max(latest_second, max(e["at"] for e in log.events))
            require(name not in earlier or log.head == earlier[name]
                    or any(e["previous"] == earlier[name] for e in log.events), "native-history-conflict")
    if linked:
        if entering:
            site_control.read_clock(ctx)
        ctx.site_prefix = (dict(tips), latest_second, latest_worker)
    return tips, refusal["reason"] if refusal else failure


def summary(output, ctx, log):
    # Native callers do not have to carry requests by hand. Keep the order,
    # worker findings, targets and other request data in the private journal.
    if ctx.order.get("lane") == "public-rehearsal":
        # Order, job, image and evidence identifiers stay in the local journals.
        return {k: output[k] for k in ("result", "stage", "pending", "steps", "lane", "issuer_authenticated",
                                       "protection", "candidate", "integrated") if k in output}
    result = dict(output, controller=log.head, grant=ctx.grant)
    result.pop("request", None)
    return result


def evidence_delay(ctx, until, slept):
    """Bound both wall time across restarts and total sleeps if the clock stalls."""
    deadline = min(until, ctx.policy["expires_at"] - 1)
    remaining = min(MAX_AGE - slept, deadline - int(time.time()))
    require(remaining > 0, "stale-flow-receipt")
    return min(remaining, 30, slept + 2)


def seal_delay(ctx, key, slept):
    """Recheck under the same decision lock after crossing the channel boundary."""
    with ledger(ctx, "authority") as auth, ledger(ctx, "executor") as exe:
        check_authority(auth)
        job = Queue(ctx, exe, read_only=True, authority=auth).last
        last = auth.events[-1]
        require(job and job.key == key and job.terminal and last["action"] in ("approved", "activity-wait")
                and last["data"]["request"] == key and approved(auth, key, job.permit) == job.approval,
                "missing-native-original")
        with deciding(auth, key, job.permit, job):
            return evidence_delay(ctx, receipt_deadline(job), slept)


def supervised_sleep(ctx, delay):
    """Return only the part of the existing backoff actually requested."""
    goal = getattr(ctx, "goal", None)
    if goal is not None:
        before = int(time.time())
        limit = getattr(goal, "sleep_limit", goal.wait_limit)()
        # Servicing an already due goal can itself consume the whole delay.
        delay = min(limit, delay - max(0, int(time.time()) - before))
        if delay <= 0:
            return 0
    time.sleep(delay)
    if goal is not None:
        goal.boundary("native")
    return delay


def worker_boundary(ctx, job, result=None):
    """Only the driver observes the exit, once per entry, including partial results."""
    goal = getattr(ctx, "goal", None)
    if goal is not None and not getattr(job, "exit_checked", False) and (
            getattr(job, "worker_exited", False) or (result is not None and "worker" in result)):
        job.exit_checked = True
        goal.boundary("task-exit")


@contextmanager
def executing(ctx, key):
    """Keep the decision fence around both provider reads and their retry decisions."""
    with ledger(ctx, "executor") as log:
        queue = Queue(ctx, log)
        job = queue.last
        require(job and job.key == key, "wrong-native-acceptance")
        job.check_failure()
        try:
            yield job
        except Blocked as error:
            # An append can finish just as the action expires. The terminal
            # remains the original result. Do not append a second outcome.
            recorded = getattr(ctx, "site_required", False) and job.terminal is not None
            if not recorded and error.reason not in RECOVERABLE:
                job.write("blocked", error.reason)
            raise
        finally:
            worker_boundary(ctx, job)


def settle(ctx, key):
    """Run an accepted job outside the timed flow call. Only events and reads can wake it."""
    with executing(ctx, key) as job:
        retries = 0
        slept = 0
        while not job.terminal:
            try:
                with acting(ctx, "driver"):
                    ctx.active(int(time.time()))
                    # Only an already issued operation can outlive the permit
                    # while waiting for its original. Never resume a fresh effect.
                    if not job.issued:
                        validate_permit(ctx, job.request, job.approval, int(time.time()))
                    with reading_original():
                        result = job.obtain()
                    if result is not None:
                        # Applying a terminal reopens the source and dispatch mapping.
                        site_control.guard(ctx)
                        job.write("terminal", result)
                if result is not None:
                    worker_boundary(ctx, job, result)
                    return
                goal = getattr(ctx, "goal", None)
                limit = goal.wait_limit() if goal is not None else 300
                remaining = ctx.policy["expires_at"] - int(time.time())
                require(remaining > 0, "expired-private-grant")
                with reading_original():
                    job.wait(min(limit, remaining))
                if goal is not None:
                    goal.boundary("native")
                retries = 0
            except Blocked as error:
                if error.reason == "native-evidence-pending":
                    # The original provider clock and policy bound this wait
                    # across restarts. No permission or write is renewed.
                    until = error.details["until"]
                    worker_boundary(ctx, job)
                    if not job.issued:
                        # Merge and promotion first re-read their sealed prerequisites.
                        # Waiting for these reads cannot extend the unspent write permit.
                        require(job.action in ("integrate", "promote"), "wrong-native-acceptance")
                        validate_permit(ctx, job.request, job.approval, int(time.time()))
                        until = min(until, job.approval["expires_at"] - 1)
                    delay = evidence_delay(ctx, until, slept)
                    slept += supervised_sleep(ctx, delay)
                    continue
                if error.reason in TRANSIENT and retries < 3:
                    retries += 1
                    worker_boundary(ctx, job)
                    supervised_sleep(ctx, 2 ** retries)
                    continue
                raise


def driver_expiry(ctx, tips):
    """Anchor the order stop to an actual acceptance, never to caller-supplied data."""
    with ledger(ctx, "authority") as auth, ledger(ctx, "executor") as exe:
        require(auth.head == tips["authority"] and exe.head == tips["executor"], "native-history-conflict")
        job = Queue(ctx, exe, read_only=True, authority=auth).last
        if job is None:
            return None
        require(approved(auth, job.key, job.permit) == job.approval, "wrong-flow-approval")
        return dict(tips=tips, reason="expired-private-grant", last_accepted=job.ack)


def drive(ctx, args, log):
    current = copy.copy(args)
    current.native = ctx
    ctx.internal = set()
    retain_internal(ctx, log)
    previous = log.events[-1]
    linked = getattr(ctx, "site_required", False)
    first = linked and previous["action"] == "site-received"
    prior = {} if first or previous["action"] == "open" else previous["data"]["tips"]
    tips, refused = (checkpoint(ctx, prior, entering=True, status=args.status) if linked else checkpoint(ctx, prior))
    if first:
        with site_control.reading(ctx):
            raw = raw_file(ctx.root / "ready.json")
        ready = frame(raw)
        require(len(log.events) == 4 and not refused and current.head in (None, tips["flow"])
                and tips == {k: ready[k] for k in ("authority", "executor", "flow", "stops")},
                "native-history-conflict")
        if args.status:
            output = summary(dict(result="site-association-received", pending="site-validation",
                                  lane=ctx.order["lane"], issuer_authenticated=False), ctx, log)
            site_control.recheck_read(ctx, log)
            return output
    if previous["action"] == "stop":
        require(prior == tips, "native-history-conflict")
        if "last_accepted" in previous["data"]:
            require(not refused and previous["at"] >= ctx.policy["expires_at"]
                    and canonical(previous["data"]) == canonical(driver_expiry(ctx, tips)),
                    "native-history-conflict")
            refused = previous["data"]["reason"]
    require(current.head is None or current.head == tips.get("flow"), "wrong-flow-head")
    current.head = tips.get("flow")
    # A peer or flow may have synced its decision just before losing the reply or
    # the driver. Never reopen either channel or append a second stop for it.
    if refused and not args.status:
        raise Blocked(refused, **summary(dict(head=current.head), ctx, log))
    if args.status or (previous["action"] == "stop" and previous["data"]["reason"] is None):
        current.status = True
        require(current.head is not None, "missing-flow-state")
        try:
            with site_control.reading(ctx) if linked else nullcontext():
                output = summary(advance(current), ctx, log)
            site_control.recheck_read(ctx, log)
            return output
        except Blocked as error:
            if linked:
                site_control.read_clock(ctx)
            raise Blocked(error.reason, **summary(error.details, ctx, log)) from None
    if linked:
        # Receiving the association granted no execution authority. On both
        # launch and reattachment check this observer and the actual Run again.
        with acting(ctx, "driver"):
            require(ctx.goal.last["request"] == fingerprint(dict(event="admitted", order=ctx.anchor)),
                    "stale-goal-checkpoint")
            ctx.runner()
    reconnects, seal_waits = 0, {}
    while True:
        now = int(time.time())
        if now >= ctx.policy["expires_at"]:
            # Between calls neither peer nor flow has observed this refusal.
            # Preserve their originals and commit our own decision before returning.
            stop = driver_expiry(ctx, tips)
            if stop is not None:
                log.append("stop", stop, now)
                raise Blocked(stop["reason"], **summary(dict(head=current.head), ctx, log))
        ctx.active(now)
        data = dict(tips=tips)
        if linked:
            at = site_control.guard(ctx)
            member = ctx.site_member
            require(at >= site_control.last_writer(log)[2], site_control.CHANGED)
            data["writer"] = dict(pid=member["pid"], endpoint=member["endpoint"], member=fingerprint(member), at=at)
            now = at // 1000
        log.append("advance", data, now)
        retain_internal(ctx, log)
        try:
            site_control.guard(ctx)
            with connected(ctx) as (current.authority_fd, current.adapter_fd):
                # Enter after the fork. Each peer installs its own checked limits.
                with driver_reading(ctx):
                    output = advance(current)
        except Blocked as error:
            output = dict(error.details, reason=error.reason)
        tips, refused = checkpoint(ctx, tips)
        reason = refused or output.get("reason")
        if reason == "native-evidence-pending":
            # The independent service can also encounter a lagging replica.
            # No delay inside the flow alarm and no clock supplied by the peer.
            key = output["request_hash"]
            require(output["head"] == tips["flow"], "wrong-flow-head")
            slept = seal_waits.get(key, 0)
            try:
                delay = seal_delay(ctx, key, slept)
            except Blocked as error:
                tips, refused = checkpoint(ctx, tips)
                reason = refused or error.reason
            else:
                log.append("waiting", dict(tips=tips, request=key))
                seal_waits[key] = slept + supervised_sleep(ctx, delay)
                current.head = tips["flow"]
                continue
        if reason in RECONNECT and reconnects < 2 and "flow" in tips:
            # Re-open the local channels, never redispatch an issued request.
            # A partial or conflicting frame will still fail the flow's byte fence.
            reconnects += 1
            current.head = tips["flow"]
            log.append("reconnect", dict(tips=tips, reason=reason))
            continue
        reconnects = 0
        if reason == "operation-accepted":
            key = output["request_hash"]
            require(output["head"] == tips["flow"], "wrong-flow-head")
            log.append("waiting", dict(tips=tips, request=key))
            try:
                settle(ctx, key)
            except (Blocked, *ERRORS) as error:
                reason = error.reason if isinstance(error, Blocked) else UNAVAILABLE
            tips, refused = checkpoint(ctx, tips)
            reason = refused or reason
        if reason not in ("operation-accepted", "flow-step-limit"):
            log.append("stop", dict(tips=tips, reason=reason, reply=fingerprint(output)))
            status = summary(output, ctx, log)
            if reason:
                status.pop("reason", None)
                raise Blocked(reason, **status)
            if linked:
                site_control.read_clock(ctx)
            return status
        require(current.head != tips["flow"] or reason == "operation-accepted", "native-no-progress")
        current.head = tips["flow"]


def bootstrap(ctx, args):
    """Only the deterministic, pre-effect opening can be completed on resume.

    Hold the order lock throughout. 'ready' commits the directory identities
    before drive can append anything. Never reconstruct a running ledger.
    """
    root, home, state = ctx.root, ctx.home, ctx.root / "state"
    start, ready = root / "initializing.json", root / "ready.json"
    binding = wire(dict(order=ctx.anchor, grant=ctx.grant, repo=ctx.checkout, location=ctx.location))
    fresh = not (args.status or args.resume)
    if fresh:
        require(not any(os.path.lexists(p) for p in (start, ready, home, state, root / "opened")),
                "state-already-exists")
    else:
        require(os.path.lexists(start) and raw_file(start) == binding, "missing-native-history")
    active = os.path.lexists(ready)
    if active and (args.status or args.resume):
        # The opening hash in ready.json and all three native headers must
        # agree. Dropping the original watch cannot select an ordinary resume.
        with locked(home / "authority") as log:
            linked = log.events[0]["data"].get("site") is True
        require(args.status or linked == getattr(ctx, "site_required", False), "native-history-conflict")
        ctx.site_required = linked
    if args.resume and getattr(ctx, "site_required", False):
        require(active, "unconfirmed-site-association")
    if not active:
        require(not args.status and args.head is None, "missing-flow-state")
        ctx.active(int(time.time()))
        from .github import Github
        from .orca import Orca
        Orca.preflight(ctx)
        require(field_adapter().validate(ctx.field, ctx.site, ctx.config["field_actors"]) is True,
                "invalid-field-configuration")
        Github.preflight(ctx)
        ctx.guard()
        ctx.active(int(time.time()))
        if fresh:
            put(start, binding, exclusive=True)
        # No accepted job, v1 work or operational event is an initial prefix.
        for path, allowed in ((home, {"jobs", "authority", "executor", "driver"}),
                              (home / "jobs", set()), (state, {"flow", "stops"})):
            if os.path.lexists(path):
                directory(path)
                require(set(os.listdir(path)) <= allowed, "native-history-conflict")
        folder(home)
        folder(home / "jobs")
        put(root / "opened", ctx.anchor.encode())
        folder(state)
    elif not args.status and not getattr(ctx, "site_required", False):
        ctx.runner()
    require(raw_file(root / "opened") == ctx.anchor.encode(), "unanchored-order")
    at = int(start.lstat().st_mtime)
    ctx.active(at)
    locations = dict(native=directory(home), jobs=directory(home / "jobs"), state=directory(state))

    def opening(path, data):
        if not active:
            folder(path)
        location = directory(path)
        event = dict(previous=location, at=at, action="open", data=data)
        tip = fingerprint(event)
        if not active:
            names = set(os.listdir(path))
            require(names in (set(), {"events"}, {"events", "head"}), "native-history-conflict")
            # Compare complete originals byte for byte. A torn line or an
            # unexplained second event is never truncated or overwritten.
            put(path / "events", wire(event))
            put(path / "head", tip.encode())
        with locked(path) as log:
            require(canonical(log.events[0]) == canonical(event), "native-history-conflict")
        locations[path.name] = tip
        return tip

    for name in ("authority", "executor", "driver"):
        opening(home / name, header(ctx))
    stops = opening(state / "stops", ctx.anchor)
    opening(state / "flow", dict(scope=initial_scope(ctx.order, ctx.anchor, ctx.checkout, ctx),
                                  location=locations["state"], stops=stops,
                                  previous=ctx.order["intent"]["previous_release"]["evidence"]))
    if active:
        require(raw_file(ready) == wire(locations), "native-history-conflict")
    else:
        put(ready, wire(locations), exclusive=True)


def control(args, *, goal=None):
    require(args.grant and args.record is args.seal is args.authority_fd is args.adapter_fd is None
            and (args.head is None or args.resume or args.status)
            and 1 <= args.max_steps <= 256 and 1 <= args.timeout <= 900, "usage")
    watch_fd = getattr(args, "intake_watch_fd", None)
    if watch_fd is not None:
        require(goal is None and args.public_rehearsal and not args.status and watch_fd > 2, "usage")
        from .common import verify_intake
        verify_intake()
        from intake.relay import Observer
        os.set_inheritable(watch_fd, False)
    ctx = PrivateOrder(args)
    ctx.site_required = watch_fd is not None
    if goal is not None and not args.status:
        goal.attach(ctx)
    fd = os.open(ctx.root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bootstrap(ctx, args)
        reopening = None
        if ctx.site_required and (args.resume or args.status):
            # Opening on the other side inspects the driver chain. Never hold
            # the driver journal lock across attach or ask for a second frame.
            with ledger(ctx, "driver") as log:
                site_control.restore(ctx, log, status=args.status)
                prior = log.events[-1]
                if args.status or (prior["action"] == "stop" and prior["data"]["reason"] is None):
                    return drive(ctx, args, log)
                ctx.internal = set()
                tips, refusal = checkpoint(ctx, {} if len(log.events) == 4 else prior["data"]["tips"], entering=True)
                if refusal or "last_accepted" in prior["data"]:
                    return drive(ctx, args, log)
                require(args.head in (None, tips["flow"]), "wrong-flow-head")
                site_control.guard(ctx, before_attach=True)
                site_control.interrupted(ctx, tips, log)
                reopening = (log.head, tips)
        if watch_fd is not None:
            # The original Run checks the custodian's opening before the driver can write.
            observer = Observer(watch_fd, ctx.anchor)
            try:
                if reopening:
                    site_control.attachment_clock(ctx, reopening[0])
                observer.attach(ctx)
            except BaseException:
                observer.close()
                raise
            goal = observer
        with ExitStack() as stack:
            # The prior attachment limit still applies to the post-attach
            # prefix comparison. Keep only the journal lock across drive().
            with site_control.reattaching(ctx, reopening[0]) if reopening else nullcontext():
                log = stack.enter_context(ledger(ctx, "driver"))
                if reopening:
                    site_control.attachment_clock(ctx, log.head)
                    require((log.head, checkpoint(ctx, reopening[1], entering=True)[0]) == reopening,
                            "native-history-conflict")
                    site_control.guard(ctx)
                    site_control.interrupted(ctx, reopening[1], log)
            if ctx.site_required and not (args.status or args.resume):
                site_control.receive(ctx, log)
            return drive(ctx, args, log)
    except BlockingIOError:
        raise Blocked("flow-busy") from None
    finally:
        os.close(fd)
        if goal is not None and not args.status:
            goal.boundary("before-return")
            if watch_fd is not None:
                goal.close()
