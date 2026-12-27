"""Fixed entry points inside the independently confined validator domain only."""
import os
from pathlib import Path
from types import SimpleNamespace

from . import site_control as custody, site_validation as validation, site_window
from .common import canonical, digest, fields, fingerprint, require, sha256, verify_intake
from .flow import directory, frame, wire
from .operations import Queue
from .orca import subject
from .peers import session
from .private_field import _adapter
from .private_order import PrivateOrder, natural

DENIED = "unverified-site-reader"
CHANGED = validation.CHANGED


def current(mode):
    # File names, role and purpose are fixed. The caller cannot supply an order
    # root, a signer, a custody location, a principal, or an executable.
    view = fields(custody.fact("judge-" + str(os.getpid())),
                  "pid parent role purpose order grant request pin domain inspector assignment access "
                  "root repo signers custody at through origin")
    require(natural(view["pid"]) == os.getpid() and natural(view["parent"]) == os.getppid()
            and view["role"] == "validator" and view["purpose"] == mode and digest(view["access"])
            and (view["origin"] is None if mode == "seal" else digest(view["origin"]))
            and natural(view["at"]) <= custody.now_ms() < natural(view["through"]), DENIED)
    return view


def dispatch(ctx, op, auth, first):
    """Only the second, actually issued validator request can name these measurements."""
    from .controller import check_authority
    job, stamp, instance = validation.measurement(op.queue, auth, op.request)
    require("dispatch" in op.issued, DENIED)
    flow = custody.snapshot(ctx, "flow")
    original = validation.only(op.queue, "inspect-promotion").terminal
    rows = [(i, e) for i, e in enumerate(flow.events) if e["action"] == "request"
            and e["data"]["action"] == validation.ACTION]
    require(len(rows) == 1, CHANGED)
    pos, row = rows[0]
    prior = [e for e in flow.events[:pos] if e["action"] == "received" and e["data"]["request"] == original["request"]]
    issued = [e for e in flow.events[pos:] if e["action"] == "sent" and e["data"]["request"] == op.key]
    accepted = [e for e in flow.events[pos:] if e["action"] == "accepted" and e["data"]["request"] == op.key]
    require(len(prior) == len(issued) == len(accepted) == 1 and prior[0]["data"] == original
            and row["data"] == op.request and row["previous"] == op.request["previous"]
            and issued[0]["data"] == op.approval and accepted[0]["data"] == op.ack
            and stamp["at"] <= prior[0]["at"] <= row["at"] <= op.approval["issued_at"] <= issued[0]["at"]
            <= op.ack["at"] <= accepted[0]["at"] <= op.issued["dispatch"], CHANGED)
    if first:
        check_authority(auth)
        op.check_failure()
        # Even one registered completion rules out a first decision now.
        # An absent local receipt permits only a lookup of the original.
        _, completed = validation.native_prefix(op)
        require(not completed and op.queue.last is op and not op.terminal and validation.ITEM not in op.items
                and auth.events[-1] == validation.approved(auth, op)
                and flow.events[-1] == accepted[0], DENIED)
    return job, instance, validation.assignment(op, stamp)


def review(result, link, association, job, op, archive, proof):
    """Recompute each item, including both failure categories. Return no predicate or private observation."""
    fields(result, "receipt record checks validator_checks")
    record = fields(result["record"], "version frozen binding acceptance promotion instance terminal request "
                    "operation original validator_request location requirements must_stop reasons replay")
    expected = op.ctx.requirement["oracle"]["requirements"]
    identity = dict(version=1, frozen={k: v for k, v in association.items() if k != "binding"},
                    binding=association["binding"], acceptance=op.args["acceptance"],
                    promotion=job.request["arguments"]["promotion"], instance=link["instance"],
                    terminal=link["terminal"], request=link["measurement"], operation=job.accepted["operation"],
                    original=proof["evidence"], validator_request=op.key, location=archive["custody"])
    require(all(canonical(record[k]) == canonical(v) for k, v in identity.items())
            and sha256(wire(record)) == digest(result["receipt"]) and record["replay"] is False
            and record["requirements"].keys() == expected.keys(), CHANGED)
    rows = {(r["case"], r["step"]): fingerprint(r) for r in job.config["bindings"]["promoted"]}
    reasons = set()
    for case, entry in record["requirements"].items():
        fields(entry, "item columns")
        columns = fields(entry["columns"], "positive negative side_effects")
        require(entry["item"] == sha256(wire(dict(identity, ac=case, columns=columns))), CHANGED)
        for kind, column in columns.items():
            require(column["action"] == rows[case, kind] and column["proof"] == proof["data"]["checks"][case][kind],
                    CHANGED)
            failed, unknown = column["confirmed_differences"], column["unproven"]
            require(type(failed) is type(unknown) is list and column["verdict"] ==
                    ("failed" if failed else "unknown" if unknown else "passed"), CHANGED)
            if failed:
                reasons.add("business-failure")
            if unknown:
                reasons.add("unproven")
    require(record["reasons"] == sorted(reasons) and record["must_stop"] is bool(reasons), CHANGED)
    if reasons:
        require(result["checks"] == result["validator_checks"] == {}, CHANGED)
    else:
        validation.columns(op, proof["data"]["checks"], result["checks"], result["validator_checks"])
        require(all(result["validator_checks"][case]["check"] == entry["item"]
                    for case, entry in record["requirements"].items()), CHANGED)
    return sorted(reasons)


def verified(view, ctx, op, archive, assignment, at):
    require(view["pin"] == fingerprint(archive) and view["domain"] == archive["mandate"]["judge"]
            and view["order"] == ctx.anchor and view["grant"] == ctx.grant and view["request"] == op.key
            and view["inspector"] == archive["held"]["projection"]["inspector"]
            and view["assignment"] == fingerprint(assignment) and view["access"] != archive["held"]["access"]
            and natural(view["at"]) <= at < min(natural(view["through"]), archive["mandate"]["through"]), DENIED)
    if view["purpose"] == "seal":
        ctx.active(at // 1000)
        validation.after_dispatch(assignment, at)


def decide(ctx, view, archive, association, op, job, instance, assigned, receipt):
    """Seal once outside the order. The other two paths perform no writes, including after a crash."""
    with site_window.part():
        _adapter(job)
    from isolated import site_check, store

    def original(path):
        with site_window.part():
            return store.read(path)

    mode = view["purpose"]
    first = mode == "seal"
    root = Path(view["custody"])
    with site_window.part():
        require(root.is_absolute() and root.resolve(strict=True) == root, DENIED)
    with site_window.part():
        require(directory(root) == archive["custody"]
                and all(not root.is_relative_to(p) and not p.is_relative_to(root)
                        for p in (job.root, job.repo, Path(__file__).resolve().parents[2])), DENIED)
    link = validation.identity(op, job, instance, assigned)
    folder = root / ("native-" + op.key[7:])
    report_path = folder / "validator.report.json"

    def guard():
        with site_window.part():
            require(current(mode) == view, DENIED)
        with site_window.part():
            require(custody.archive_for(ctx) == (archive, association), DENIED)
        with site_window.part():
            require(directory(root) == archive["custody"], DENIED)
        at = custody.now_ms()
        verified(view, ctx, op, archive, assigned, at)
        return at

    guard()
    packet = original(root / ("site-packet-" + association["anchor"][7:]))
    require(sha256(packet) == association["anchor"], CHANGED)
    args = dict(job=job, terminal=link["terminal"], validator_request=op.key, custody=root, packet=packet,
                **{k: association[k] for k in ("anchor", "binding", "inspector", "commission")})
    if first:
        require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == assigned["session"], DENIED)
        with site_window.part():
            require(not os.path.lexists(root / ("site-" + link["measurement"][7:])), validation.PENDING)
        intent = dict(link=link, member=view, at=guard(), binding=association["binding"])
        with site_window.part():
            store.folder(folder, create=True, exclusive=True)
        with site_window.part():
            store.put(folder / "intent.json", wire(intent))
        guard()
        with site_window.part():
            result = site_check.seal(**args)
    else:
        with site_window.part():
            store.folder(folder)
        intent = fields(frame(original(folder / "intent.json")), "link member at binding")
        origin = intent["member"]
        require(origin["purpose"] == "seal" and fingerprint(intent) == view["origin"]
                and intent["link"] == link and intent["binding"] == association["binding"]
                and all(view[k] == origin[k] for k in ("root", "custody", "repo", "signers")), CHANGED)
        verified(origin, ctx, op, archive, assigned, natural(intent["at"]))
        guard()
        with site_window.part():
            result = site_check.locate(**args) if receipt is None else site_check.reopen(receipt=receipt, **args)
    proof = validation.only(op.queue, "inspect-promotion").terminal
    reasons = review(result, link, association, job, op, archive, proof)
    now = guard()
    if first:
        at = now
    else:
        at = natural(frame(original(folder / "completion.json"))["at"])
    require(intent["at"] <= at <= now, CHANGED)
    verified(intent["member"], ctx, op, archive, assigned, at)
    report = dict(session=assigned["session"], taskId=assigned["task"], dispatchId=assigned["dispatch"],
                  subject=subject(op.scope, op.scope["suite"]), at=at//1000, request=op.key, round=op.scope["round"],
                  acceptance=op.args["acceptance"], measurements=fingerprint(op.args["measurements"]),
                  verdict="reject" if reasons else "accept", checks=result["validator_checks"])
    value = dict(link, receipt=result["receipt"], reportPath=str(report_path), report=report,
                 checks=result["checks"], reasons=reasons, at=at)
    complete = wire(dict(intent=fingerprint(intent), at=at, result=fingerprint(value)))
    if first:
        guard()
        with site_window.part():
            store.put(report_path, wire(report))
        guard()
        with site_window.part():
            store.put(folder / "completion.json", complete)
    with site_window.part():
        require(set(os.listdir(folder)) == {"intent.json", "validator.report.json", "completion.json"}, CHANGED)
    require(original(report_path) == wire(report) and original(folder / "completion.json") == complete, CHANGED)
    guard()
    return value


def entry(query=None):
    """No supplied identity, root, alternate module, channel, nonce or expected answers."""
    verify_intake()
    if query is not None:
        fields(query, "order grant request receipt")
        if query["receipt"] is not None:
            digest(query["receipt"])
    mode = "seal" if query is None else "locate" if query["receipt"] is None else "reopen"
    view = current(mode)
    if query is not None:
        require(all(view[k] == query[k] for k in ("order", "grant", "request")), DENIED)
    # This process has its own protected membership, never the driver's.
    # Start with the known limit and narrow it as the originals arrive.
    root = Path(view["root"])
    with site_window.restrict(view, view["at"], view["through"], DENIED):
        with site_window.part():
            ctx = PrivateOrder(SimpleNamespace(order=root / "flow.json", state=root / "state", repo=view["repo"],
                                              anchor=view["order"], grant=view["grant"], public_rehearsal=view["signers"]))
        ctx.site_required = True
        until = min(view["through"], ctx.policy["expires_at"] * 1000) if mode == "seal" else view["through"]
        with site_window.restrict(ctx, view["at"], until, DENIED):
            archive, association = custody.archive_for(ctx)
            site_window.shorten(ctx, archive["mandate"]["through"], DENIED)
            site_window.check(ctx)
            value = _decision(ctx, view, archive, association, query)
    # Native worker_done only names its actual original. The privileged read
    # process, never a worker prompt, returns the two answer-free projections.
    if query is None:
        return dict(reportPath=value["reportPath"], verdict=value["report"]["verdict"])
    return value


def _decision(ctx, view, archive, association, query):
    with site_window.part():
        driver = custody.snapshot(ctx, "driver")
    ctx.site_receipt = custody.receipt(ctx, driver, archive, association)
    with site_window.part():
        auth = custody.snapshot(ctx, "authority")
    with site_window.part():
        executor = custody.snapshot(ctx, "executor")
    queue = Queue(ctx, executor, read_only=True, authority=auth)
    op = validation.only(queue, validation.ACTION)
    job, instance, assigned = dispatch(ctx, op, auth, query is None)
    verified(view, ctx, op, archive, assigned, custody.now_ms())
    return decide(ctx, view, archive, association, op, job, instance, assigned, query and query["receipt"])
