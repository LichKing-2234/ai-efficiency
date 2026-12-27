"""Storage routines for the independently confined monitor. No execution authority.

The monitor selects vault, home, keys and the immutable permit from its own protected enrollment.
It must authenticate the peer and enforce the role boundaries *before* calling these routines.
The execution arm must not be able to address vault. A separate pathname is not that guarantee.
"""
import os

from delivery.common import canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file
from delivery.journal import Journal, locked
from delivery.private_order import folder, put, sync
from . import custody, sighting
from .sources import outside


def staged_log(cabinet):
    """The custodian is waiting synchronously at a durable event, holding the writer lock."""
    path = cabinet / "ledger"
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        log = Journal(fd, directory(path))
        log.load()
        return log
    finally:
        os.close(fd)


def registry(vault, key, *, contents=False):
    """Independent, read-only lookup. Absence of a local cache never reopens a consumed key."""
    directory(vault)
    slot = vault / digest(key)[7:]
    if not os.path.lexists(slot):
        require(not contents, "lost-intake-registry")
        return dict(head=None)
    directory(slot)
    directory(slot / "originals")
    claim = fields(frame(raw_file(slot / "claim")), "registration permit keys")
    with locked(slot / "history") as log:
        previous, last, rows, site_intent = None, None, {}, None
        for row in log.events:
            data = fields(row["data"], "key head event", "requester seen")
            require("seen" not in data or type(data["seen"]) is dict, "lost-intake-registry")
            event = data["event"]
            require(data["key"] == key and data["head"] == fingerprint(event)
                    and row["action"] == ("consume" if previous is None else "retain")
                    and event["action"] not in rows, "lost-intake-registry")
            if previous is None:
                opening = event["data"]["value"]
                require(event["action"] == "open" and opening["registration"] == claim["registration"]
                        and opening["anchor"]["origin"]["key"] == key
                        and opening["anchor"]["keys"] == claim["keys"]
                        and fingerprint(opening["anchor"]["permit"]) == claim["permit"],
                        "lost-intake-registry")
            else:
                require(event["previous"] == previous, "lost-intake-registry")
            sighting.review(event, last, key, data.get("seen"))
            last = event
            seconds = {}
            for item in event["data"]["proofs"]:
                raw = raw_file(slot / "originals" / digest(item)[7:])
                require(sha256(raw) == item, "missing-intake-original")
                if "seen" in event["data"]:
                    sighting._check_original(event["data"]["seen"], key, item, raw, seconds, peer=data.get("seen"))
            previous = data["head"]
            rows[event["action"]] = event["data"]["value"]
            if event["action"] == "intent-site":
                site_intent = dict(head=previous, at=event["at"])
            if event["action"] == "receipt-site":
                require(site_intent is not None, "unconfirmed-site-binding")
                site_intent["received"] = event["at"]
        receipt = dict(head=digest(previous))
        return dict(receipt, rows=rows, requester=data.get("requester"), site_intent=site_intent) if contents else receipt


def retain(query, *, vault, home, keys, permit, requester=None, registration=None, monitor_seen=None):
    """Persist one exact append, including originals, in the monitor's private domain before effect.

    No path, content or executable is accepted in query. A timeout is reconciled only by registry.
    """
    fields(query, "key previous head")
    key = digest(query["key"])
    require(key == permit["origin"]["key"] and directory(home) == permit["location"],
            "wrong-custody-subject")
    outside(home, vault)
    directory(vault)
    slot = vault / key[7:]
    cabinets = home / "custody"
    directory(cabinets)
    cabinet = cabinets / key[7:]
    require(raw_file(cabinets / "root") == custody.reservation(home, key), "changed-registration")
    directory(cabinet)
    directory(cabinet / "objects")
    claimed = raw_file(cabinet / "claim")
    claim = fields(frame(claimed), "registration permit keys")
    if registration is not None:
        require(canonical(registration) == canonical(claim["registration"]), "changed-registration")
    log = staged_log(cabinet)
    opening, event = log.events[0], log.events[-1]
    original = opening["data"]["value"]
    anchor = dict(origin=permit["origin"], permit=permit, keys=keys, custody=directory(cabinet),
                  store=directory(home / ("checkout-" + key[7:])), order=directory(custody.order_root(home)))
    require(claim["permit"] == fingerprint(permit) and claim["keys"] == keys
            and opening["action"] == "open" and original["registration"] == claim["registration"]
            and canonical(original["anchor"]) == canonical(anchor) and log.head == digest(query["head"]),
            "wrong-custody-subject")
    first = query["previous"] is None
    if first:
        require(len(log.events) == 1 and not os.path.lexists(slot), "already-consumed-delegation")
        # Never repurpose a half-created slot. The supervisor resolves an interrupted initial write.
        slot.mkdir(mode=0o700)
        sync(vault)
        folder(slot / "originals")
        put(slot / "claim", claimed, exclusive=True)
    directory(slot)
    originals = slot / "originals"
    directory(originals)
    require(raw_file(slot / "claim") == claimed, "changed-registration")
    with locked(slot / "history", create=first) as archive:
        if not first:
            require(len(log.events) == len(archive.events) + 1
                    and event["previous"] == digest(query["previous"]) == archive.events[-1]["data"]["head"],
                    "unanchored-intake-history")
        previous = log.events[-2] if not first else None
        local = monitor_seen if sighting.follows_launch(event["action"], previous and previous["action"]) else None
        lookup = sighting.placement(event, previous, key, local)
        observed = {}
        proofs = event["data"]["proofs"]
        require(type(proofs) is list and proofs == sorted(set(proofs)), "missing-intake-original")
        for proof in proofs:
            name = digest(proof)[7:]
            body = raw_file(cabinet / "objects" / name)
            require(sha256(body) == proof, "missing-intake-original")
            put(originals / name, body)
            if proof in lookup:
                observed[proof] = body
        record = dict(key=key, head=log.head, event=event)
        if local is not None:
            record["seen"] = local
        if requester is not None:
            record["requester"] = dict(pid=requester["pid"], launch=requester["launch"])
        archive.append("consume" if first else "retain", record)
        # A disagreement stops confirmation, not preservation. Reuse the two
        # existing originals. Registry repeats this check on every reopening.
        sighting.review(event, previous, key, local)
        seconds = {}
        for proof, body in observed.items():
            sighting._check_original(event["data"]["seen"], key, proof, body, seconds, peer=local)
    return dict(head=log.head)


def authorization(ports, vault, key):
    """Deliver the independent order/grant anchors from the archive, never a caller-provided digest."""
    from . import policy, site_custody
    saved = registry(vault, key, contents=True)
    rows = saved["rows"]
    anchor, inputs = rows["open"]["anchor"], rows["inputs"]
    require(anchor["keys"] == ports.keys and "accept" in rows, "changed-registration")

    def read(name):
        expected = digest(inputs[name])
        body = raw_file(vault / key[7:] / "originals" / expected[7:])
        require(sha256(body) == expected, "missing-intake-original")
        return body

    order, index = frame(read("flow.json")), frame(read("isolation.json"))
    intent = dict(key=key, action="grant", inputs=dict(order=inputs["flow.json"],
                                                       isolation=inputs["isolation.json"]))
    require(rows["intent-grant"] == intent and index["inspector"] == ports.keys["inspector"]
            and rows["prepared"] == {k: v for k, v in inputs.items() if k not in ("grant.json", "grant.sig")},
            "unconfirmed-policy-reservation")
    signed = policy.approved(ports, anchor["permit"], order, index, rows["receipt-grant"], live=False)
    require(all(read(name) == body for name, body in signed.items()), "changed-signed-policy")
    site_custody.evidence(ports, vault, saved)
    return dict(order=inputs["flow.json"], grant=inputs["grant.json"], signer=ports.keys[policy.POLICY])
