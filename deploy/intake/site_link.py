"""Non-secret intake links for the independent, post-integration read checks.

The host owns the first holding record. Only the existing independent custodian can open
the packet and reserve the second record. Neither digest is a permission or a verdict.
"""
import subprocess
import time
from types import SimpleNamespace

from delivery.common import Blocked, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.private_order import natural
from . import goal_link, product, sources

MISSING = "missing-site-custody"
CHANGED = "changed-site-custody"
PENDING = "unconfirmed-site-binding"
UNAVAILABLE = "site-check-unavailable"
REFUSALS = {MISSING, CHANGED, PENDING, UNAVAILABLE}
HEADER = "version source commission inspector oracle anchor promoted"


def held(ports, permit, registration=None):
    """Read the custodian's protected appointment and original, never the packet or an IPC claim."""
    from .issuer import mandate
    record = fields(sources.fact(ports.root, "site-held", MISSING),
                    "key scope custodian archive at original access projection")
    proof = permit["origin"]
    pre = fields(record["projection"], HEADER)
    require(record["key"] == digest(proof["key"]) and record["scope"] == ports.scope
            and record["custodian"] == ports.subjects["monitor"]
            and record["archive"] == ports.storage["monitor"]
            and natural(proof["last"]) <= natural(record["at"]) <= time.time_ns() // 1_000_000
            and digest(record["original"]) != digest(record["access"])
            and type(pre["version"]) is int and pre["version"] == 1
            and canonical(pre["source"]) == canonical(permit["pin"]["source"])
            and pre["commission"] == mandate(proof) and digest(pre["oracle"]) and digest(pre["promoted"])
            and digest(pre["anchor"]) and digest(pre["inspector"]) not in ports.subjects.values(), CHANGED)
    if registration is not None:
        # The challenge and open event bind the pre-existing record even within one UTC second.
        require(registration.get("site") == fingerprint(record)
                and record["at"] // 1000 <= natural(registration["at"]), CHANGED)
    return record


def screen(ports, permit, *, next_at=None):
    """Only an authenticated monitor reply can precede first consumption."""
    query = dict(key=permit["origin"]["key"])
    options = {} if next_at is None else dict(next_at=next_at)
    reply = fields(ports.ask("site-precheck", query, **options), "site")
    goal_link.check_deadline(next_at)
    return digest(reply["site"])


def challenge(comm, registration):
    """The policy verifies the neutral stamp without access to the custodian's packet."""
    permit = dict(comm.policy, origin=comm.proof, pin=comm.pin)
    pre = held(comm, permit, registration)["projection"]
    require(permit["owner_decision"] == pre["commission"], CHANGED)


def projection(pre, files):
    """The exact public portion of bind. The order anchor hashes the LF-terminated flow."""
    require(files.keys() == product.FILES, CHANGED)
    anchors = {name[:-5]: sha256(raw) for name, raw in files.items()}
    order, field = frame(files["flow.json"]), frame(files["field.json"])
    control, freeze = order["control"], field["prepare"]["freeze"]
    require(canonical(order["source"]) == canonical(pre["source"])
            and control["requirement"] == anchors["requirement"]
            and control["field"] == anchors["field"]
            and order["intent"]["previous_release"]["evidence"] == anchors["previous"]
            and freeze["references"]["oracle.json"] == pre["oracle"]
            and freeze["inspector"] == pre["inspector"]
            and fingerprint(field["bindings"]["promoted"]) == pre["promoted"], CHANGED)
    return dict(pre, order=anchors["flow"], field=anchors["field"],
                requirement=anchors["requirement"], previous=anchors["previous"])


def readback(value, order, source):
    """Strictly the public projection. This comparison does not establish who sent it."""
    fields(value, HEADER + " order field requirement previous binding")
    require(type(value["version"]) is int and value["version"] == 1
            and canonical(value["source"]) == canonical(source) and value["order"] == digest(order), CHANGED)
    for key in value.keys() - {"version", "source"}:
        digest(value[key])
    bound = {k: v for k, v in value.items() if k != "binding"}
    require(sha256(wire(bound)) == value["binding"], CHANGED)
    return {k: value[k] for k in HEADER.split()}


def check(ports, permit, registration, files, receipt):
    """Coordinator and policy independently match the protected source and their own four bytes."""
    pre = held(ports, permit, registration)["projection"]
    bound = projection(pre, {name: files[name] for name in product.FILES})
    fields(receipt, "binding record")
    require(receipt["binding"] == sha256(wire(bound)) and digest(receipt["record"]), CHANGED)
    return dict(bound, binding=receipt["binding"])


def original(book, permit, *, read_only=False):
    """An intent without a receipt can only recover the independent original. Never issue again."""
    if not book.issued("site"):
        require(not any(k in ("receipt-site", "prepared", "investigation", "intent-grant", "inputs", "launch")
                        or k.startswith("intent-inspect-") for k in book.rows), PENDING)
        return
    files = {name: raw_file(book.root / name) for name in product.FILES}
    require(book.get("order")["inputs"] == {name: sha256(raw) for name, raw in files.items()}, CHANGED)
    receipt = book.ports.ask("lookup", dict(key=book.key, kind="site"))
    check(book.ports, permit, book.reg, files, receipt)
    if "receipt-site" in book.rows:
        require(canonical(book.get("receipt-site")) == canonical(receipt), CHANGED)
    else:
        require(next(reversed(book.rows)) in ("intent-site", "refused-site"), PENDING)
        if not read_only:
            book.save("receipt-site", receipt)


def reserved(ports, home, permit, order):
    """At key use the policy domain must still see the original independent reservation."""
    from . import custody, issuer
    key = permit["origin"]["key"]
    current = ports.ask("lookup", dict(key=key, kind="preparation"))
    rows = issuer.opening(home / "custody" / key[7:], key, permit, current["head"])
    root = custody.order_root(home)
    files = {name: raw_file(root / name) for name in product.FILES}
    bound = check(ports, permit, rows["open"]["registration"], files, current["site"])
    require(bound["order"] == order and rows["receipt-site"] == current["site"], CHANGED)


def bind(book, permit, files):
    if book.issued("site"):
        original(book, permit)
        return
    until = goal_link.earliest(book.confirm_goal(), permit["through"] * 1000)
    require("order" in book.rows and "prepared" not in book.rows, PENDING)
    inputs = dict(order=sha256(files["flow.json"]), site=digest(book.reg["site"]), next_at=until)
    goal_link.check_deadline(until)
    book.save("intent-site", dict(key=book.key, action="site", inputs=inputs))
    book.check()
    try:
        sources.before_send(until)
        receipt = book.ports.ask("site-bind", dict(key=book.key), next_at=until)
    except (sources.Unsent, sources.Refused) as failure:
        # A refusal is not evidence that no write occurred. Keep the exact
        # reply for reconciliation. Neither result permits a second attempt.
        name = "unsent-site" if isinstance(failure, sources.Unsent) else "refused-site"
        book.save(name, dict(reason=failure.reason))
        raise
    # Even a late original is retained. It cannot extend this preparation window.
    check(book.ports, permit, book.reg, files, receipt)
    book.save("receipt-site", receipt)
    goal_link.check_deadline(until)


def association(*, monitor, key, order, grant):
    """Read-only handoff for a current P0 action. Historical lookups stay with keeper.authorization."""
    try:
        return _association(monitor, digest(key), digest(order), digest(grant))
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, RecursionError,
            subprocess.SubprocessError):
        raise Blocked(CHANGED) from None


def _association(monitor, key, order, grant):
    ports = monitor.ports
    ports.authorize_local("monitor", home=monitor.home, archive=monitor.vault)
    goal_link.check_read()
    saved, permit = monitor.enrolled(key)
    signed = saved["rows"]["receipt-grant"]["grant"]
    require(sha256(wire(signed)) == grant, CHANGED)
    expires = natural(signed["expires_at"]) * 1000
    try:
        with goal_link.association_reads(min(expires, natural(permit["through"]) * 1000)):
            return _recompile(monitor, key, order, grant, saved, permit)
    except Blocked as error:
        # A target wake and an expired grant do not have the same recovery.
        if error.reason == goal_link.STALE:
            require(time.time_ns() // 1_000_000 < expires, "expired-private-grant")
        raise


def _recompile(monitor, key, order, grant, saved, permit):
    from . import entry, keeper
    ports = monitor.ports
    require(directory(monitor.home) == permit["location"] and directory(monitor.vault) == ports.storage["monitor"],
            CHANGED)
    monitor.check_window(permit)
    goal_link.check_read()
    ports.current(permit["origin"])
    goal_link.check_read()
    auth = keeper.authorization(ports, monitor.vault, key)
    require(auth["order"] == order and auth["grant"] == grant, CHANGED)
    rows = saved["rows"]
    signed = rows["receipt-grant"]["grant"]
    goal_link.check_read()
    root, _ = monitor.order(key, saved)
    cabinet = monitor.home / "custody" / key[7:]
    require(directory(cabinet) == rows["open"]["anchor"]["custody"], CHANGED)
    entry.check_inputs(SimpleNamespace(root=root, path=cabinet), rows["inputs"])
    files = {name: raw_file(root / name) for name in product.FILES}
    require(all(sha256(raw) == rows["inputs"][name] for name, raw in files.items()), CHANGED)
    # Recompiling the original binding can outlive the native decision or the shorter
    # signed investigation window. An intact archive alone cannot authorize a fresh handoff.
    goal_link.check_read()
    ports.current(permit["origin"])
    goal_link.check_read()
    result = check(ports, permit, rows["open"]["registration"], files, rows["receipt-site"])
    require(result["order"] == order and keeper.staged_log(cabinet).head
            == keeper.registry(monitor.vault, key)["head"] == saved["head"], CHANGED)
    monitor.check_window(permit)
    ports.authorize_local("monitor", home=monitor.home, archive=monitor.vault)
    require(signed["issued_at"] <= int(time.time()) < signed["expires_at"], "expired-private-grant")
    return result
