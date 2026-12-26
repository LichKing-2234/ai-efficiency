"""One promoted ingress prefix, split at the existing read-only fixture samples."""
import hashlib
from collections import Counter, defaultdict
from heapq import heappop, heappush

from delivery.common import canonical, decode, digest, fields, require
from delivery.flow import frame

from . import probe, relay
from .browser import deployed_asset
from .evidence import DIRECT_LIMIT, check_http_clock, direct_sizes, returned_calls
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
    offset, previous = -1, start
    for cursor, item in lines:
        require(type(item["at_ns"]) is int and previous <= item["at_ns"] <= end, "wrong-site-interval")
        previous = item["at_ns"]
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
        require(type(cursor) is int and cursor > offset, "wrong-site-offset")
        offset = cursor
    require(not pending, "pending-site-response")
    return sorted(closed)


def startup(lines, site, end):
    # Only launch and readiness checks precede the first column. An early
    # failed health poll is accounted for, not counted as a measurement.
    require(lines and lines[0][0] == 0, "missing-site-ingress")
    header = fields(lines[0][1], "event at_ns site slot")
    require(header["event"] == "open" and header["slot"] == "promoted" and header["site"] == site,
            "wrong-site-ingress")
    # relay.serve writes both accounts in this order. login() must extract a
    # token field, then the exact role and address. No token value is retained.
    setup = []
    for role in ("admin", "user"):
        identity = dict(role=role, email=relay.account(role, site)+"@example.com")
        setup.extend([("POST", relay.route(relay.LOGIN), dict(tokens=dict(access_token=0))),
                      ("GET", relay.route(probe.ME), identity)])
    login = []
    for _, r, reply in exchanges(lines[1:], header["at_ns"], end):
        require(reply is None or reply["sha"] is reply["encoding"] is None, "wrong-site-response")
        if r["method"] == "GET" and r["target"] in (relay.route(probe.BASE+"/health/live"), relay.route(probe.READY)):
            continue
        require(reply and reply["status"] == 200, "wrong-site-setup")
        login.append((r["method"], r["target"], reply["size"]))
    require(len(login) == len(setup) and all(
        method == verb and target == route and len(canonical(dict(data=data))) <= size <= DIRECT_LIMIT
        for (method, target, size), (verb, route, data) in zip(login, setup)), "wrong-site-setup")


def _assign(calls, receipts, *, reverse=False):
    """Merge two ordered logs. No receive can skip the earliest outstanding response."""
    if reverse:
        calls = [((-end[0], -end[1]), (-start[0], -start[1]), token, size, rid)
                 for start, end, token, size, rid in calls]
        receipts = [(-stamp, token, size, offset) for stamp, token, size, offset in reversed(receipts)]
    openings = sorted(calls, reverse=True)
    deadlines = sorted(((end, rid) for _, end, _, _, rid in calls), reverse=True)
    ready, paired, inline = defaultdict(list), {}, None
    for stamp, token, size, offset in receipts:
        while deadlines and deadlines[-1][1] in paired:
            deadlines.pop()
        limit = deadlines[-1][0]
        require(stamp <= limit[0], "wrong-site-receive")
        # Sequence breaks a clock tie within the probe, byte order within
        # the journal. A later call cannot open across an unmatched end.
        while openings and openings[-1][0][0] <= stamp and openings[-1][0] < limit:
            _, end, key, wanted, rid = openings.pop()
            if wanted is None:
                heappush(ready[key], (end, rid))
            else:
                # Adjacent service/response events leave room for at most
                # one open direct read, nested inside any overlapping page call.
                require(inline is None, "wrong-site-read-order")
                inline = (key, wanted, rid)
        if inline and inline[0] == token and size in inline[1]:
            rid, inline = inline[2], None
        else:
            require(ready[token], "wrong-site-receive")
            _, rid = heappop(ready[token])
        paired[rid] = offset
    return paired


def link(lines, events, start, end):
    check_http_clock(events)
    began, ended = events[0]["at_ns"], events[-1]["at_ns"]
    require(type(began) is type(ended) is int and start <= began <= ended <= end, "wrong-site-time")
    actual = []
    for offset, request, reply in exchanges(lines, began, end):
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
            # The browser requires a nonempty document or JS body. Its
            # decoded length need not equal the encoded ingress length.
            require(not deployed_asset(target[0]) or reply["size"] > 0, "empty-site-asset")
        token = canonical([target, reply["status"], body])
        actual.append((request["at_ns"], token, reply["size"], offset))

    calls, direct = [], set()
    returned = returned_calls(events)
    linked = defaultdict(dict)
    for i, e in enumerate(events, 1):
        kind = e["event"]
        if kind in ("response", "source-read", "source-upstream", "upstream", "body"):
            rid = e["request"]
            require(type(rid) is int and 0 < rid < i and events[rid-1]["event"] == "service"
                    and kind not in linked[rid], "wrong-site-response")
            linked[rid][kind] = (i, e)
    for rid, r in enumerate(events, 1):
        if r["event"] != "service" or r["channel"] == "relay":
            continue
        require(r["method"] == "GET", "site-write-attempt")
        parts = linked[rid]
        require(r["seq"] == rid and "response" in parts, "unconfirmed-site-exchange")
        finish, reply = parts["response"]
        begin = (r["at_ns"], rid)
        size = None
        if r["channel"] == "api":
            require(finish == rid + 1, "wrong-site-read-order")
            direct.add(rid)
            target = relay.route(r["path"])
            size = direct_sizes(events, finish, returned is None or rid in returned)
            sample = reply
        else:
            require(r["channel"] == "browser", "wrong-site-route")
            target = relay.route(r["path"] + "?" + r.get("document", r["query"]), r["query_keys"])
            require(("source-read" in parts) == ("source-upstream" in parts)
                    and not ("upstream" in parts and "source-upstream" in parts), "wrong-site-response")
            if "source-read" in parts:
                i, marker = parts["source-read"]
                begin = (marker["at_ns"], i)
            # The ingress forwarded the original upstream, not a later
            # release, injected failure, or transformed browser payload.
            origin = parts.get("upstream") or parts.get("source-upstream")
            if origin:
                require(begin[1] < origin[0] < finish, "wrong-site-response")
                finish, reply = origin
                sample = reply
            else:
                sample = parts.get("body", (None, None))[1]
        body = None
        if target[0] in relay.TRACKED:
            require(sample is not None, "unconfirmed-site-exchange")
            body = [sample["size"], sample["sha"]]
        token = canonical([target, reply["status"], body])
        calls.append((begin, (reply["at_ns"], finish), token, size, rid))
    require(direct and Counter(c[2] for c in calls) == Counter(r[1] for r in actual), "unmatched-site-ingress")
    first = _assign(calls, actual)
    # The two sweeps give the earliest and latest possible synchronous
    # assignments. Equivalent browser permutations do not matter.
    last = _assign(calls, actual, reverse=True)
    require(all(first[rid] == last[rid] for rid in direct), "ambiguous-site-ingress")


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
