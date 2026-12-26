"""One promoted ingress prefix, split at the existing read-only fixture samples."""
import hashlib
from collections import Counter

from delivery.common import canonical, decode, digest, fields, require
from delivery.flow import frame

from . import probe, relay
from .resources import script


def driver():
    return script("probe.py") + "\n" + script("site_probe.py")


def projection(data, site, database, started):
    """Check the full samples. Neither unchanged row counts nor successful writes suffice."""
    fields(data, "ingress database")
    ledger = data["ingress"]
    require(type(ledger) is list and ledger, "missing-site-ingress")
    mark = fields(ledger[0], "event site slot at_ns")
    require(mark["event"] == "open" and mark["site"] == site and mark["slot"] == "promoted"
            and type(mark["at_ns"]) is int and 0 < mark["at_ns"] <= started, "wrong-site-ingress")
    require(not any(type(r) is dict and r.get("event") == "attempt" for r in ledger[1:]), "site-write-attempt")
    require(len(ledger) == 1, "wrong-site-ingress")
    db = fields(data["database"], "directory approval sources notifications")
    audit = fields(db["approval"], "active writes rows")
    require(audit["active"] is True and audit["writes"] == [] and type(audit["rows"]) is list
            and sorted(map(canonical, audit["rows"])) == sorted(map(canonical, database["all"]))
            and canonical(probe.compact_db(db["directory"])) == canonical(database), "changed-site-data")
    sources, notices = db["sources"], db["notifications"]
    require(type(sources) is list and len(sources) == len(database["sources"])
            and all(type(r) is list and len(r) == 6 and type(r[0]) is type(r[1]) is int
                    and r[1] > 0 and all(x is False for x in r[2:5])
                    and type(r[5]) is str and r[5].isdecimal() for r in sources)
            and [r[0] for r in sources] == sorted(database["sources"]), "wrong-site-sources")
    require(type(notices) is list and all(type(r) is list and len(r) == 7
            and type(r[0]) is int and r[0] > 0 and r[1] is False
            and type(r[2]) is type(r[3]) is str and type(r[4]) is type(r[5]) is bool
            and type(r[6]) is str and r[6].isdecimal() for r in notices)
            and [r[0] for r in notices] == sorted({r[0] for r in notices}), "wrong-site-notifications")


def exchanges(lines, start, end):
    """Account for every opened exchange including overlapping requests and failed responses."""
    pending, closed = {}, []
    for cursor, item in lines:
        require(start <= item["at_ns"] <= end, "wrong-site-interval")
        if item["event"] == "receive":
            fields(item, "event at_ns method target")
            target = item["target"]
            require(type(target) is list and len(target) == 3 and type(target[0]) is str
                    and type(target[1]) is list and all(type(k) is str for k in target[1]),
                    "wrong-site-route")
            pending[cursor] = item
        else:
            fields(item, "event at_ns request reply")
            rid = item["request"]
            require(item["event"] == "complete" and type(rid) is int and rid in pending,
                    "orphan-site-response")
            request = pending.pop(rid)
            reply = item["reply"]
            if reply is not None:
                fields(reply, "status size sha encoding")
                require(type(reply["status"]) is type(reply["size"]) is int and reply["size"] >= 0
                        and 200 <= reply["status"] <= 599, "wrong-site-response")
            closed.append((rid, request, reply))
    require(not pending, "pending-site-response")
    return sorted(closed)


def startup(lines, site, end):
    # Only launch and readiness checks precede the first column. An early
    # failed health poll is accounted for, not counted as a measurement.
    require(lines and lines[0][0] == 0, "missing-site-ingress")
    header = fields(lines[0][1], "event at_ns site slot")
    require(header["event"] == "open" and header["slot"] == "promoted" and header["site"] == site,
            "wrong-site-ingress")
    login = []
    for _, r, reply in exchanges(lines[1:], header["at_ns"], end):
        if r["method"] == "GET" and r["target"] in (relay.route(probe.BASE+"/health/live"), relay.route(probe.READY)):
            continue
        require(reply and reply["status"] == 200, "wrong-site-setup")
        login.append((r["method"], r["target"]))
    require(login == [("POST", relay.route(relay.LOGIN)), ("GET", relay.route(probe.ME))]*2,
            "wrong-site-setup")


def link(lines, events, start, end):
    # Direct calls are serial. The browser may issue concurrent GETs, so
    # compare those as a multiset, without imposing a response FIFO.
    began, ended = events[0]["at_ns"], events[-1]["at_ns"]
    require(type(began) is type(ended) is int and start <= began <= ended <= end, "wrong-site-time")
    actual = []
    for _, request, reply in exchanges(lines, began, end):
        require(request["at_ns"] <= ended and request["method"] == "GET" and reply is not None,
                "unconfirmed-site-exchange")
        target = request["target"]
        body = None
        if target[0] in relay.TRACKED:
            # These are raw HTTP bytes. Do not equate encoded wire bytes
            # to a decoded browser body or invent missing receipt data.
            require(reply["encoding"] in (None, "identity"), "unconfirmed-site-encoding")
            body = [reply["size"], digest(reply["sha"])]
        else:
            require(reply["encoding"] is reply["sha"] is None, "wrong-site-response")
        actual.append(canonical([target, reply["status"], body]))
    replies = {e["request"]: e for e in events if e["event"] == "response"}
    bodies = {e["request"]: e for e in events if e["event"] == "body"}
    leading, page, inline, trailing = [], [], [], []
    phase = leading
    for r in events:
        if r["event"] == "context":
            phase = page
        elif r["event"] == "closed":
            phase = trailing
        if r["event"] != "service" or r["channel"] == "relay":
            continue
        require(r["method"] == "GET", "site-write-attempt")
        if r["channel"] == "api":
            target = relay.route(r["path"])
        else:
            target = relay.route(r["path"] + "?" + r.get("document", r["query"]), r["query_keys"])
        reply = replies[r["seq"]]
        body = None
        if target[0] in relay.TRACKED:
            sample = reply if r["channel"] == "api" else bodies[r["seq"]]
            body = [sample["size"], sample["sha"]]
        token = canonical([target, reply["status"], body])
        phase.append(token)
        if phase is page and r["channel"] == "api":
            inline.append(token)
    split = len(leading) + len(page)
    middle = actual[len(leading):split]
    require(leading and actual[:len(leading)] == leading and actual[split:] == trailing
            and Counter(middle) == Counter(page), "unmatched-site-ingress")
    # Permission checks run with a live page. A browser GET cannot stand
    # in for a missing direct call, even when it hits the same endpoint.
    remaining = iter(middle)
    require(all(token in remaining for token in inline), "wrong-site-read-order")


class Window:
    """Linear cursor over all columns of one inspect-promotion. No lookup can append."""
    def __init__(self, site, database):
        self.site, self.database = site, database
        self.cursor, self.last, self.data = 0, 0, None
        self.prefix = hashlib.sha256()

    def boundary(self, station, holder, key, point, *, collect, events=None):
        name = key + "-" + point
        if collect:
            value = station.machine.run_probe(holder, driver(), "site-window", str(self.cursor), key, point)
            station.facts.save(name, value)
        value = fields(station.facts.get(name), "offset raw")
        require(type(value["offset"]) is int and value["offset"] == self.cursor
                and type(value["raw"]) is str and value["raw"], "wrong-site-offset")
        lines = []
        previous = self.last
        for raw in value["raw"].encode().splitlines(keepends=True):
            item = frame(raw)
            require(type(item["at_ns"]) is int and 0 < item["at_ns"] >= previous, "reversed-site-journal")
            previous = item["at_ns"]
            lines.append((self.cursor, item))
            self.cursor += len(raw)
            self.prefix.update(raw)
        marker = fields(lines.pop()[1], "event key point at_ns started_ns data")
        start = marker["started_ns"]
        require(marker["event"] == "boundary" and marker["key"] == key and marker["point"] == point
                and type(start) is int and self.last <= start <= marker["at_ns"], "wrong-site-boundary")
        data = marker["data"]
        projection(data, self.site, self.database, start)
        if self.data is not None:
            require(canonical(self.data) == canonical(data), "changed-site-projection")
        if point == "before":
            if self.data is None:
                startup(lines, self.site, start)
            else:
                require(not lines, "unowned-site-exchange")
        else:
            db = [decode(r["raw"].encode()) for r in events if r["event"] == "database-response"]
            require(canonical(db) == canonical([data["database"]["directory"]]*2), "wrong-site-snapshot")
            link(lines, events, self.last, start)
        self.last, self.data = marker["at_ns"], data

    def verify(self, machine, holder):
        observed = machine.run_probe(holder, driver(), "site-verify", str(self.cursor))
        require(canonical(observed) == canonical(dict(data=self.data, sha="sha256:" + self.prefix.hexdigest())),
                "changed-site-journal")
