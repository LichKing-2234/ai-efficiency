"""Original owner input and an independently witnessed, pre-anchor change of coordinating Run."""
import os
from dataclasses import dataclass

from delivery import goal, goal_native
from delivery.common import MAX_AGE, canonical, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import frame
from delivery.private_order import natural
from . import goal_link, handoff, origin, seed, sources

CHANGED = "revoked-or-changed-delegation"
WRONG = handoff.INVALID


def originals(watch, live):
    """Only the custodian's fixed, independently anchored view. No paths or originals from the caller."""
    source, c = watch.initial, watch.watch.config
    raw = sources.original(watch.trust, "directive", handoff.MISSING)
    require(sha256(raw) == source["directive"], CHANGED)
    index = fields(frame(raw), "version key goal target stage subject tenant item identity made decisions records")
    require(natural(index["version"]) == 1 and index["key"] == watch.key and index["goal"] == c["goal"]
            and all(index[k] == source[k] for k in ("target", "stage", "subject")), WRONG)
    route = dict(tenant=identifier(index["tenant"]), item=natural(index["item"]), session=c["coordinator"],
                 request=source["request"], orca=c["binaries"]["orca"], directive=source["directive"])
    reserved = {fingerprint(v) for v in (c["coordinator"], c["origin"], c.get("verifier"),
                c["supervision"]["seats"]["observer"]["session"], c["run"], source["request"]["run"],
                c.get("origin_route", {}).get("run")) if v}
    pinned = fields(index["records"], "owner grant sent inbox check tenure")
    data, principals, domains, evidence = {}, {}, {}, {digest(live["original"])}
    for name, ref in pinned.items():
        raw = sources.original(watch.trust, "directive-" + name, handoff.MISSING)
        require(sha256(raw) == digest(ref), CHANGED)
        part = fields(frame(raw), "principal domain original data")
        # The origin can hold the input, grant and outgoing message. Neither
        # the recipient, the non-consuming reader nor the host can stand in for it.
        role = "origin" if name in ("owner", "grant", "sent") else name
        actor, domain, record = (digest(part[k]) for k in ("principal", "domain", "original"))
        require(actor != source["subject"] and actor not in reserved and record not in evidence
                and principals.setdefault(actor, role) == domains.setdefault(domain, role) == role, WRONG)
        evidence.add(record)
        data[name] = part["data"]
    return index, route, data, sorted(reserved)


def receipt(watch, route, data):
    request, c = route["request"], watch.watch.config
    key, sender = request["handoff"], request["sender"]
    address = dict(session=c["coordinator"], run=request["run"], generation=request["generation"])

    def sole(name, endpoint):
        packet = fields(data[name], "messages " + " ".join(endpoint))
        require(canonical({k: packet[k] for k in endpoint}) == canonical(endpoint)
                and type(packet["messages"]) is list and len(packet["messages"]) == 1, WRONG)
        _, rows = handoff.selected(packet, [key])
        require(key in rows, WRONG)
        return rows[key]

    sent = sole("sent", dict(session=sender))
    inbox = sole("inbox", address)
    peek = dict(address, consumed=[], query=["check", "--run", request["run"], "--all", "--types", "handoff"])
    check = fields(sole("check", peek), "id type from subject body payload")
    for row in (sent, inbox):
        fields(row, "id type run_id to_handle from_handle created_at delivered_at subject body payload",
               "thread_id task_id dispatch_id read_at status accepted delivered queued ok replayed deliveredAt")
        require(row["run_id"] == request["run"] and row["to_handle"] == "run:" + request["run"]
                and all(row.get(k) is None for k in ("thread_id", "task_id", "dispatch_id")), WRONG)
        event, payload = handoff.message(row, request)
        require(event["envelope"] == watch.initial["envelope"], WRONG)
        handoff.compare(row, check, payload)
    require(c["received_at"] == goal_native.milliseconds(inbox["delivered_at"]), WRONG)
    return dict(created=inbox["created_at"], delivered=inbox["delivered_at"], envelope=event["envelope"])


def authorization(watch, route, data, delivery):
    c, request = watch.watch.config, route["request"]
    owner = fields(data["owner"], "kind id session actor text at tenant")
    actor = fields(owner["actor"], "kind id", "device")
    require(owner["kind"] == "owner-input" and owner["tenant"] == route["tenant"]
            and owner["session"] == request["sender"] and actor["kind"] == "owner" and identifier(actor["id"])
            and identifier(owner["id"]) != request["handoff"] and handoff.text(owner["text"]), "not-original-owner")
    grant = fields(data["grant"], "kind event key sender recipient envelope goal target at until")
    stamp = handoff.timestamp
    earliest, latest = goal_native.mail_interval(delivery["created"])
    require(grant["kind"] == "handoff" and grant["event"] == fingerprint(owner) and grant["key"] == watch.key
            and grant["sender"] == request["sender"] and grant["recipient"] == route["session"]
            and grant["envelope"] == delivery["envelope"] and grant["goal"] == c["goal"]
            and grant["target"] == c["target"] and stamp(owner["at"]) <= earliest
            and stamp(grant["at"]) <= earliest <= latest < stamp(grant["until"]), WRONG)
    spans = data["tenure"]
    require(type(spans) is list and len(spans) == 2, WRONG)
    for span, expected in zip(spans, (request, c)):
        fields(span, "session run generation at until")
        require(span["session"] == c["coordinator"] and span["run"] == expected["run"]
                and natural(span["generation"]) == expected["generation"], WRONG)
    first, last = spans
    require(first["at"] == delivery["delivered"] and first["until"] == last["at"]
            and stamp(first["at"]) < stamp(last["at"]) <= c["supervision"]["at"] * 1_000_000
            and stamp(last["until"]) == c["supervision"]["until"] * 1_000_000
            and first["run"] != c.get("origin_route", {}).get("run")
            and all(row["run"] != first["run"] for row in c.get("coverage", {}).get("work", {}).values()), WRONG)
    return goal_native.milliseconds(last["at"])


def history(index, route, owner, delivery):
    snapshot = {}
    rows = origin.native_rows(route, seed.CONTROL, snapshot=snapshot, assignment={})
    made = handoff.made_event(route, rows)
    require(snapshot.get("uid") and fingerprint(snapshot) == index["identity"]
            and fingerprint(made) == index["made"]
            and handoff.timestamp(delivery["delivered"]) <= made["at"] * 1_000_000, handoff.UNLINKED)
    decisions, end = [], 0
    for n, row in enumerate(rows):
        body = row.get("data") or {}
        require(row["kind"] not in ("closed", "cancelled", "revoked", "withdrawn", "deleted", "reassigned")
                and not any(row.get(k) for k in ("revokedAt", "deletedAt"))
                and "ask" not in body and "answers" not in body, CHANGED)
        if row["actor"]["kind"] == "owner":
            require(origin.principal(row) == origin.principal(owner), "not-original-owner")
        if origin.decision_event(row):
            decisions.append(fingerprint(row))
            end = n
    require(fingerprint(decisions) == index["decisions"], CHANGED)
    return rows[:end + 1]


@dataclass(frozen=True)
class Reading:
    proof: dict
    receipt: dict
    instance: str
    live: dict
    effective: int

    def duties(self, records):
        for row in records.values():
            if row["kind"] == "execution-bound":
                require(fingerprint(row["run"]) not in self.proof["reserved"], "wrong-goal-authority")
            elif row["kind"] in ("assigned", "wait", "direct") and "coverage" not in row and "authority" not in row:
                require(row["at"] >= self.effective, "wrong-goal-authority")

    def imported(self, manifest, index):
        # The delivery grammar also accepts identical rounded milliseconds.
        # Here the original precision and the full custody inventory are fixed.
        require(manifest["received"] == self.receipt["delivered"] and "segment" not in manifest
                and all(manifest[k] == sorted(index[k]) for k in ("originals", "attempts"))
                and set(index["observations"]) <= set(manifest["observations"]), CHANGED)

    def recheck(self, watch, index):
        # The final native read must stay outside the journal and root locks.
        require(read(watch, index["decision"]["route"]) == self, CHANGED)

    def confirm(self, watch):
        # Even an unchanged custody head cannot excuse a withdrawn original.
        originals(watch, self.live)
        watch.watch.verify()
        require(not os.path.lexists(watch.watch.cancel) and watch.source() == watch.initial
                and canonical(sources.fact(watch.trust, "directive-current", handoff.MISSING)) == canonical(self.live),
                CHANGED)
        goal_link.check_deadline(self.live["through"])
        handoff.checkpoint()


def read(watch, selected):
    c, ctx = watch.watch.config, watch.watch
    with goal_link.commands(watch.read_until):
        live = fields(sources.fact(watch.trust, "directive-current", handoff.MISSING),
                      "link original since at through active messages pending revocations amendments")
        active = dict(session=c["coordinator"], run=c["run"], generation=c["generation"])
        require(live["link"] == watch.link and canonical(live["active"]) == canonical([active])
                and live["messages"] == [watch.initial["request"]["handoff"]]
                and live["pending"] == live["revocations"] == live["amendments"] == []
                and c["supervision"]["at"] <= natural(live["at"]) <= goal.now_ms() < natural(live["through"])
                <= min(c["supervision"]["until"], live["at"] + MAX_AGE * 1000), CHANGED)
        with goal_link.commands(live["through"]):
            here = c["coordinator"]
            instance = origin.identify(ctx, here, chat=True)
            run = handoff.current(ctx, origin.invoke, here, c["run"], c["generation"], "wrong-origin-run")
            index, route, data, reserved = originals(watch, live)
            require(selected is None or canonical(selected) == canonical(route), WRONG)
            delivery = receipt(watch, route, data)
            require(live["since"] == delivery["delivered"], CHANGED)
            effective = authorization(watch, route, data, delivery)
            rows = history(index, route, data["owner"], delivery)
            require(handoff.current(ctx, origin.invoke, here, c["run"], c["generation"], "wrong-origin-run") == run
                    and origin.identify(ctx, here, chat=True) == instance, CHANGED)
            proof = origin.compact(dict(
                key=watch.key, goal=watch.link, directive=route["directive"], orca=route["orca"],
                source=fingerprint([route, run]), item=route["item"], cursor=rows[-1]["id"], last=rows[-1]["at"],
                decisions=index["decisions"], events=fingerprint(rows), count=len(rows), reserved=reserved))
            reading = Reading(origin.binding(proof), delivery, instance, live, effective)
            reading.confirm(watch)
            return reading
