"""Controller-side checks of the native validator and the separate, private site decision."""
import subprocess
import sys

from . import promotion, site_control, site_window
from .common import Blocked, canonical, decode, digest, fields, fingerprint, require, response_bytes, sha256
from .field_port import FieldJob, field_result
from .flow import CLI, LIMIT, frame, raw_file, wire
from .native_process import environment
from .operations import Queue, seal_record, validate_permit
from .peers import admitted, check_dispatch, check_report, worker_message, worker_time
from .private_order import WORKERS, natural

ACTION = "independent-site-check"
RECOVERY = ("restore", "inspect-restore", "close", "inspect-close")
FOLLOWING = frozenset(RECOVERY)
CHANGED = "changed-site-original"
PENDING = "unconfirmed-site-decision"
ITEM = "site-receipt.json"


def linked(op):
    return op.action == ACTION and getattr(op.ctx, "site_required", False)


def _retained(op, name):
    # The registry holds a digest. Operation.read reopens the original.
    with site_control.bound_reading(op.ctx):
        return op.read(name)


def spec(op):
    # No private material, custody path or user-supplied program travels with this dispatch.
    instruction = ("Run only the fixed local command below once in the assigned independent domain. "
                   "It checks this dispatch and the original promoted observations and writes your private report. "
                   "Do not write the order, edit the report, obtain another measurement, change roles or retry. "
                   "On success return exactly one native worker_done with the returned absolute reportPath. "
                   "A refusal, lost result or incomplete evidence cannot be reported as acceptance.\n")
    return instruction.encode() + canonical(dict(command=[sys.executable, "-IBS", str(CLI), "site-judge"],
        request=op.key, order=op.ctx.anchor, approval=op.permit, operation=op.operation,
        measurements=op.args["measurements"], acceptance=fingerprint(op.args["acceptance"])))


def only(queue, action):
    found = [op for op in queue.jobs.values() if op.action == action]
    require(len(found) == 1, "ambiguous-site-operation")
    return found[0]


def approved(auth, op):
    from .controller import approved as permit
    events = [e for e in auth.events if e["action"] == "approved" and e["data"]["request"] == op.key]
    require(len(events) == 1 and permit(auth, op.key, op.permit) == op.approval
            and events[0]["data"]["proof"] == dict(grant=op.ctx.grant, issuer=op.ctx.policy["issuer"],
                method="policy", action=op.action, actor=op.ctx.actor(op.action), order=op.ctx.anchor,
                request=op.key, at=events[0]["at"], previous=events[0]["previous"]), CHANGED)
    return events[0]


def sealed(auth, op):
    prior = approved(auth, op)
    seals = [e for e in auth.events if e["action"] == "sealed" and e["data"]["request"] == op.key]
    require(len(seals) == 1 and op.terminal and op.terminal["outcome"] == "done"
            and seals[0]["previous"] == fingerprint(prior) and op.finished <= seals[0]["at"]
            and seals[0]["data"] == seal_record(op.terminal, seals[0]["at"]), "missing-independent-seal")
    op.ctx.active(seals[0]["at"])
    return seals[0]


def measurement(queue, auth, request):
    """Rebuild A from the unique field original, before approval and again on each consumption."""
    ctx = queue.ctx
    key = ctx.check(request)
    require(request["action"] == ACTION, CHANGED)
    launch, op = (only(queue, action) for action in ("promote", "inspect-promotion"))
    jobs = list(queue.jobs.values())
    following = jobs[jobs.index(op)+1:]
    require(jobs.index(launch)+1 == jobs.index(op)
            and (not following or only(queue, ACTION) is following[0] and following[0].key == key), CHANGED)
    promotion.check_handoff(op)
    prior = sealed(auth, launch)
    stamp = sealed(auth, op)
    require(approved(auth, op)["previous"] == fingerprint(prior) and launch.args["subject"] == op.args["subject"]
            and launch.terminal["data"]["subject"] == op.args["subject"]
            and op.args["promotion"] == sha256(wire(launch.terminal)), CHANGED)
    job = FieldJob(ctx.root, ctx.repo, op.request, op.approval, op.ack, ctx.field)
    raw = frame(_retained(op, "field-receipt.json"))
    with site_control.bound_reading(ctx):
        field_result(job, raw)
    require(raw.pop("operation") == op.operation and canonical(raw) == canonical(op.terminal), CHANGED)
    anchor = sha256(wire(raw))
    scope = request["scope"]
    wanted = promotion.subject(scope)
    require(canonical(request["arguments"]) == canonical(dict(acceptance=wanted, measurements=[anchor]))
            and wanted == raw["data"]["subject"] == op.args["subject"] == promotion.subject(op.scope)
            and len({key, anchor, op.key, raw["evidence"]}) == 4
            and raw["data"]["active"] == dict(commit=scope["candidate"], image=scope["image"])
            and raw["data"]["ready"] is raw["data"]["isolated"] is True, CHANGED)
    with site_control.bound_reading(ctx):
        runtime = raw_file(ctx.root / "field" / op.key[7:] / "runtime.json")
    require(sha256(runtime) == raw["data"]["comparison"]["runtime"], CHANGED)
    instance = digest(frame(runtime)["instance"])
    if following:
        worker = following[0]
        require(approved(auth, worker)["previous"] == fingerprint(stamp)
                and worker.operation != op.operation and (not worker.issued or
                    stamp["at"] < worker.issued["dispatch"]), CHANGED)
    return job, stamp, instance


def assignment(op, stamp):
    """The actual independent dispatch must exist even if the driver's launch reply was lost."""
    from .orca import Orca
    ctx = op.ctx
    with site_control.bound_reading(ctx):
        record = site_control.fact("assignment-" + op.key[7:])
    fields(record, "order grant receipt request operation inspector task show")
    require(record["order"] == ctx.anchor and record["grant"] == ctx.grant and record["request"] == op.key
            and record["operation"] == op.operation and record["receipt"] == ctx.site_receipt
            and record["inspector"] == ctx.field["prepare"]["freeze"]["inspector"], CHANGED)
    task, show = record["task"], record["show"]
    require(task["run_id"] == ctx.config["run"] and natural(task["created_by_run_generation"]) == ctx.config["generation"]
            and task["task_title"] == "AE " + op.key[7:] and task["spec"].encode() == spec(op) == _retained(op, "spec")
            and task["status"] == show["dispatch"]["status"] == "dispatched", CHANGED)
    check_dispatch(dict(taskId=task["id"], dispatchId=task["dispatch_id"]))
    with site_control.bound_reading(ctx):
        proof = Orca(op).dispatch_proof(task, show, ctx.config["workers"]["validator"], stamp["at"])
    if "dispatch.json" in op.items:
        require(wire(proof) == _retained(op, "dispatch.json"), CHANGED)
    validate_permit(ctx, op.request, op.approval, proof["opened"])
    return proof


def columns(op, proof, checks, native):
    """Both public projections must come from the same three original columns per requirement."""
    expected = op.ctx.requirement["oracle"]["requirements"]
    require(type(checks) is type(native) is dict and checks.keys() == native.keys() == proof.keys() == expected.keys(),
            "incomplete-site-coverage")
    evidence = set()
    for case, item in native.items():
        row = fields(proof[case], "positive negative side_effects")
        evidence.update(digest(v) for v in row.values())
        spec = expected[case]
        wanted = dict(positive=spec["positive"], negative=spec["negative"], check=digest(item["check"]),
                      observed=canonical({k: row[k] for k in ("positive", "negative")}).decode(),
                      side_effects=row["side_effects"])
        receipt = dict(positive=spec["positive"], negative=spec["negative"],
                       evidence=sha256(wire(dict(ac=case, **wanted))))
        require(canonical(item) == canonical(wanted) and canonical(checks[case]) == canonical(receipt), CHANGED)
        evidence.update((item["check"], receipt["evidence"]))
    require(len(evidence) == 5 * len(expected), "reused-evidence")


def identity(op, job, instance, proof):
    return dict(order=op.ctx.anchor, grant=op.ctx.grant, admission=op.ctx.site_receipt, request=op.key,
                operation=op.operation, assignment=fingerprint(proof), instance=instance,
                measurement=job.accepted["request"], terminal=op.args["measurements"][0])


def read_original(op, receipt):
    """Fixed one-shot local reader. No write mode, private inputs, inherited sockets or caller commands."""
    query = dict(order=op.ctx.anchor, grant=op.ctx.grant, request=op.key, receipt=receipt)
    try:
        body, env = wire(query), environment("git")
        with site_window.part():
            result = subprocess.run([sys.executable, "-IBS", str(CLI), "site-original"], input=body,
                                    cwd=CLI.parent, env=env, close_fds=True,
                                    capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        raise Blocked(PENDING) from None
    require(result.returncode == 0 and not result.stderr and 0 < len(result.stdout) <= LIMIT, PENDING)
    reply = frame(result.stdout)
    require(reply.pop("ok") is True and reply.pop("deployment_authorized") is False
            and result.stdout == response_bytes(reply, True), CHANGED)
    return reply


def span(stamp, *, completion=None):
    """Inclusive UTC nanoseconds. A short fraction only identifies an interval."""
    require(type(stamp) is str, "invalid-worker-time")
    seconds, ns = worker_time(stamp, completion="T" in stamp if completion is None else completion)
    digits = len(stamp.partition(".")[2].partition("+")[0].rstrip("Z"))
    lower = seconds * 10**9 + ns
    return lower, lower + 10**(9 - digits) - 1


def start_bound(proof):
    """A native completion must follow both starts, even when one has lower precision."""
    created, _ = span(proof["created_at"])
    opened, latest = span(proof["dispatched_at"], completion=False)
    require(created <= latest, "worker-out-of-order")
    return created, max(created, opened)


def relative(at, stamp):
    """Order a millisecond against an Orca clock at their common precision. Zero means overlap."""
    lo, hi = span(stamp)
    at = natural(at)
    return (at > hi // 10**6) - (at < lo // 10**6)


def after_dispatch(proof, at):
    # The protected original dispatched snapshot was actually consumed by
    # the independent intent. A seconds-only dispatch is not a .000 clock.
    require(relative(at, proof["dispatched_at"]) >= 0 and relative(at, proof["created_at"]) >= 0,
            "worker-out-of-order")


def native_prefix(op):
    """Read only this operation's registered bytes. Never infer earlier tips from a fresh lookup."""
    role = WORKERS.get(op.action)
    if not role:
        return 0, {}
    mapping, done = role + ".mapping.json", role + ".done.json"
    site = linked(op)
    if "dispatch.json" not in op.items:
        require(not ({"completion.json", "task.json", mapping, done} & op.items.keys()), CHANGED)
        return 0, {}
    assigned = frame(_retained(op, "dispatch.json"))
    created, start = start_bound(assigned)
    if site:
        check_dispatch(dict(taskId=assigned["task"], dispatchId=assigned["dispatch"]))
        require(op.items.get("spec") == sha256(spec(op)), CHANGED)
        require("dispatch" in op.issued and natural(assigned["previous_seal"]) < op.issued["dispatch"]
                <= created // 10**9 and natural(assigned["opened"]) == start // 10**9
                <= op.retained_at["dispatch.json"],
                "worker-out-of-order")
    latest = start
    clocks = {}

    def observed(name, source, clock):
        nonlocal latest
        # An early, single-source clock uses the original provider parser.
        # The completed dispatch mapping itself must carry an ISO end time.
        lo, hi = span(clock, completion=True if name == mapping else None)
        if site:
            require(start <= hi and lo // 10**9 <= op.retained_at[name], "worker-out-of-order")
            require(source not in clocks or clocks[source] == clock, "native-original-conflict")
        clocks[source] = clock
        latest = max(latest, lo)

    if "completion.json" in op.items:
        first = fields(frame(_retained(op, "completion.json")), "source clock")
        require(first["source"] in ("task", "dispatch"), CHANGED)
        observed("completion.json", first["source"], first["clock"])
    if "task.json" in op.items:
        task = frame(_retained(op, "task.json"))
        require(task["id"] == assigned["task"] and task["dispatch"] == assigned["dispatch"]
                and task["created_at"] == assigned["created_at"] and task["status"] == "completed"
                and task["spec"] == op.items["spec"] and task["run"] == op.ctx.config["run"], CHANGED)
        observed("task.json", "task", task["completed_at"])
    if mapping in op.items:
        dispatch = frame(_retained(op, mapping))["dispatch"]
        require(dispatch["id"] == assigned["dispatch"] and dispatch["taskId"] == assigned["task"]
                and dispatch["status"] == "completed" and dispatch["dispatchedAt"] == assigned["dispatched_at"]
                and dispatch["assigneeHandle"] == assigned["sender"], CHANGED)
        observed(mapping, "dispatch", dispatch["completedAt"])
    if done in op.items:
        row = decode(_retained(op, done))
        sender, payload = worker_message(row)
        require(sender == assigned["sender"] and row["run_id"] == op.ctx.config["run"]
                and row["to_handle"] == "run:" + row["run_id"] and row["type"] == "worker_done"
                and payload["taskId"] == assigned["task"] and payload["dispatchId"] == assigned["dispatch"], CHANGED)
        observed(done, "message", row["created_at"])
        if site:
            require("task.json" in op.items and mapping in op.items, CHANGED)
            require(latest // 10**6 <= natural(op.site_seen)
                    and op.retained_at[mapping] <= op.site_seen // 1000 <= op.retained_at[done],
                    "worker-out-of-order")
    return max(latest // 10**6, op.site_seen or 0), clocks


def completion(op, assigned, clocks, value, retain):
    """Reconcile native originals on first receipt, independent seal, status and recovery."""
    after_dispatch(assigned, value["at"])
    order = [relative(value["at"], clock) for clock in clocks.values()]
    require(all(delta <= 0 for delta in order), "worker-out-of-order")
    if "validator.done.json" in op.items:
        _, payload = worker_message(decode(_retained(op, "validator.done.json")))
        require(payload["reportPath"] == value["reportPath"] and payload["outcome"] == "succeeded", CHANGED)
    if not {"task.json", "validator.mapping.json", "validator.done.json"} <= op.items.keys():
        require(not retain and not op.terminal and ITEM not in op.items, PENDING)
        return
    # No order between the three native records. A late rediscovery cannot
    # replace the first local receipt or conceal a known reversal.
    require(op.site_seen >= value["at"], "worker-out-of-order")
    if 0 in order:
        # A path in worker_done alone does not witness consumption when clocks
        # overlap. The original host must have observed these exact bytes.
        with site_control.reading(op.ctx):
            original = site_control.fact("completion-" + op.key[7:])
        fields(original, "order grant request assignment result report task mapping message original")
        require(digest(original["original"]) and original == dict(order=op.ctx.anchor, grant=op.ctx.grant,
                request=op.key, assignment=fingerprint(assigned), result=fingerprint(value),
                report=sha256(wire(value["report"])), task=op.items["task.json"],
                mapping=op.items["validator.mapping.json"], message=op.items["validator.done.json"],
                original=original["original"]), CHANGED)
        if retain or "site-consumption.json" in op.items:
            # Even a read-only replay reopens the bytes of an existing item.
            raw = wire(original)
            with site_control.reading(op.ctx):
                op.retain("site-consumption.json", raw)
        else:
            require(ITEM not in op.items and not op.terminal, PENDING)


def lookup(op, *, retain=False, auth=None):
    """Ask only for the already sealed originals. A missing controller copy never selects seal."""
    from .orca import subject
    ctx = op.ctx
    queue, auth = history(ctx, queue=op.queue, auth=auth if auth is not None else op.queue.authority)
    with site_control.reading(ctx):
        job, stamp, instance = measurement(queue, auth, op.request)
    dispatch = assignment(op, stamp)
    # No private lookup can cure a reversal already proved by this prefix.
    _, clocks = native_prefix(op)
    prior = frame(_retained(op, ITEM)) if ITEM in op.items else None
    wanted = digest(prior["receipt"]) if prior is not None else None
    with site_control.reading(ctx):
        value = read_original(op, wanted)
    link = identity(op, job, instance, dispatch)
    fields(value, " ".join(link) + " receipt reportPath report checks reasons at")
    require(all(value[k] == v for k, v in link.items()) and digest(value["receipt"])
            and (wanted is None or value["receipt"] == wanted)
            and (prior is None or canonical(value) == canonical(prior)), CHANGED)
    report = fields(value["report"], "session taskId dispatchId subject at request round acceptance measurements "
                                     "verdict checks")
    stop = value["reasons"]
    require(stop in ([], ["business-failure"], ["unproven"], ["business-failure", "unproven"])
            and report["verdict"] == ("reject" if stop else "accept")
            and report["session"] == dispatch["session"] and report["taskId"] == dispatch["task"]
            and report["dispatchId"] == dispatch["dispatch"] and report["request"] == op.key
            and report["subject"] == subject(op.scope, op.scope["suite"])
            and report["round"] == op.scope["round"] and report["acceptance"] == op.args["acceptance"]
            and report["measurements"] == fingerprint(op.args["measurements"])
            and dispatch["opened"] <= natural(report["at"]) == natural(value["at"]) // 1000
            and value["at"] <= site_control.now_ms(), CHANGED)
    ctx.active(report["at"])
    completion(op, dispatch, clocks, value, retain)
    if stop:
        require(value["checks"] == report["checks"] == {}, CHANGED)
    else:
        columns(op, only(op.queue, "inspect-promotion").terminal["data"]["checks"],
                value["checks"], report["checks"])
    if retain:
        raw = wire(value)
        with site_control.reading(ctx):
            op.retain(ITEM, raw)
    else:
        site_control.read_clock(ctx)
    require(not stop, "independent-rejection")
    return value


def projection(op, report, data):
    saved = frame(_retained(op, ITEM))
    require(not saved["reasons"] and canonical(report) == canonical(saved["report"])
            and data["model"] == op.ctx.config["workers"]["validator"]["model"]
            and data["acceptance"] == report["acceptance"] and data["measurements"] == report["measurements"]
            and canonical(data["checks"]) == canonical(saved["checks"]), CHANGED)
    for name, row in report["checks"].items():
        require(_retained(op, "ac-" + fingerprint(name)[7:] + ".json") == wire(dict(ac=name, **row)), CHANGED)


def verify(op, auth, *, final):
    """Bind the retained projections to original worker_done, task, mapping and authority seal."""
    from .orca import subject
    value = lookup(op, auth=auth)
    require(ITEM in op.items and op.terminal and op.terminal["outcome"] == "done", PENDING)
    data = fields(op.terminal["data"], "source model acceptance measurements checks")
    source, report = data["source"], value["report"]
    native = frame(_retained(op, "validator.mapping.json"))["dispatch"]
    require(source["opened_at"] == op.terminal["started_at"] == worker_time(native["dispatchedAt"], completion=False)[0]
            and op.terminal["at"] == worker_time(native["completedAt"], completion=True)[0]
            and source["received_at"] == op.retained_at["validator.done.json"]
            and source["reportPath"] == value["reportPath"] and _retained(op, "validator.report.json") == wire(report)
            and source["receipt"] == op.items["validator.done.json"]
            and source["report"] == op.items["validator.report.json"]
            and source["mapping"] == op.items["validator.mapping.json"]
            and op.terminal["evidence"] == op.items["task.json"]
            and source["session"] == op.terminal["worker"], CHANGED)
    check_report(report, source, subject(op.scope, op.scope["suite"]), intake=True)
    message = decode(_retained(op, "validator.done.json"))
    with site_control.reading(op.ctx):
        model = admitted(message, source, directory=op.path, role="validator", at=report["at"], intake=True)
    require(model == data["model"], CHANGED)
    projection(op, report, data)
    if final:
        sealed(auth, op)
    anchor = sha256(wire(op.terminal))
    site_control.read_clock(op.ctx)
    return anchor


def recovery(queue, auth, worker, *, request=None, receipts=None):
    """Check exactly the executed suffix. An unfinished last job is not a closed order."""
    actions = RECOVERY
    jobs = list(queue.jobs.values())
    suffix = jobs[jobs.index(worker)+1:]
    require([op.action for op in suffix] == list(actions[:len(suffix)]), CHANGED)
    prior = worker
    for op in suffix:
        field, _ = promotion.PREDECESSORS[op.action]
        stamp = sealed(auth, prior)
        require(op.args[field] == sha256(wire(prior.terminal))
                and approved(auth, op)["previous"] == fingerprint(stamp)
                and promotion.subject(op.scope) == worker.args["acceptance"], CHANGED)
        if receipts is not None:
            require(op.terminal and receipts.get(op.action) == sha256(wire(op.terminal)), CHANGED)
        prior = op
    if receipts is not None:
        require(len(suffix) == len(actions) and receipts.get(ACTION) == sha256(wire(worker.terminal)), PENDING)
        require(sealed(auth, prior) == auth.events[-1], CHANGED)
    if request is not None:
        if suffix and fingerprint(request) == prior.key:
            return  # This same accepted request is being checked at its issuance fence.
        require(len(suffix) < len(actions) and request["action"] == actions[len(suffix)], CHANGED)
        sealed(auth, prior)
        field, _ = promotion.PREDECESSORS[request["action"]]
        require(request["arguments"][field] == sha256(wire(prior.terminal)), CHANGED)


def history(ctx, *, queue=None, auth=None):
    """Reuse the caller's locked originals. Each missing ledger needs its own current read."""
    if auth is None:
        with site_control.reading(ctx):
            auth = site_control.snapshot(ctx, "authority")
    if queue is None:
        with site_control.reading(ctx):
            log = site_control.snapshot(ctx, "executor")
        with site_control.reading(ctx):
            queue = Queue(ctx, log, read_only=True, authority=auth)
    return queue, auth


def closed(ctx, receipts):
    """Reconcile the private driver receipts with both protected ledgers, also on read-only replay."""
    queue, auth = history(ctx)
    recovery(queue, auth, only(queue, ACTION), receipts=receipts)
    site_control.read_clock(ctx)


def before(ctx, request, *, queue=None, auth=None):
    """Shared decision point for authorization, acceptance, issuance and post-site recovery."""
    if not getattr(ctx, "site_required", False) or request["action"] not in FOLLOWING | {ACTION}:
        return
    queue, auth = history(ctx, queue=queue, auth=auth)
    site_control.read_clock(ctx)
    if request["action"] == ACTION:
        measurement(queue, auth, request)
    else:
        worker = only(queue, ACTION)
        verify(worker, auth, final=True)
        require(promotion.subject(request["scope"]) == worker.args["acceptance"], CHANGED)
        recovery(queue, auth, worker, request=request)
    site_control.read_clock(ctx)


def replay(ctx, queue, auth, *, status=False):
    """Never make a new dispatch or materialize an original when reviewing an existing prefix."""
    workers = [op for op in queue.jobs.values() if linked(op)]
    require(len(workers) <= 1, CHANGED)
    if not workers:
        require(not any(op.action in FOLLOWING for op in queue.jobs.values()), CHANGED)
        return
    op = workers[0]
    with site_control.reading(ctx):
        measurement(queue, auth, op.request)
    if op.terminal:
        final = op is not queue.last or any(e["action"] == "sealed" and e["data"]["request"] == op.key
                                            for e in auth.events)
        verify(op, auth, final=final)
        recovery(queue, auth, op)
    elif ITEM in op.items or (status and "dispatch.json" in op.items):
        # An interrupted read may find a genuine decision. Without the native
        # terminal this is still pending, never authority to continue.
        lookup(op, auth=auth)
    site_control.read_clock(ctx)
