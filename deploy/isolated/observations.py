"""Reopen the fixed input program from original exchanges. No expectations, authority or dispatch."""
import json
import re
from collections import deque
from math import floor, ceil
from decimal import Decimal, localcontext
from urllib.parse import parse_qs, urlsplit

from delivery.common import Blocked, canonical, decode, fields, require
from . import interaction as ui, probe as a
from .browser import current_config, input_node, permit_put, tracked_query
from .evidence import (browser_failure, callback_kind, control_batch, control_fields, coordinate_number,
                       response_json, window_requests)


def rows(events, kind):
    return [e for e in events if e["event"] == kind]


def one(events, kind):
    found = rows(events, kind)
    require(len(found) == 1, "missing-directory-event")
    return found[0]


def db_frames(events, n, cat):
    pairs = [e for e in events if e["event"] in ("database-request", "database-response")]
    operations = ["read", *{12: ["switch", "restore", "read"], 210: ["read"]}.get(n, []), "read"]
    require([(e["event"], e["operation"]) for e in pairs] ==
            [(kind, op) for op in operations for kind in ("database-request", "database-response")]
            and all(y["seq"] == x["seq"]+1 for x, y in zip(pairs[::2], pairs[1::2])), "wrong-directory-db")
    data = [decode(e["raw"].encode()) for e in pairs[1::2]]
    first = data[0]
    people, sources = first["people"], first["sources"]
    require(len(people) == len(set(people)) == 5 and len(sources) == len(set(sources)) == 2
            and all(type(i) is int and i > 0 for i in people + sources), "wrong-directory-roles")
    for i, (item, op) in enumerate(zip(data, operations)):
        clock, stamp = item["clock"], item["stamp"]
        change = n == 210 and i > 0
        expected = cat.expected(sources, people, op == "switch")
        if change:
            # A missing, disabled or stale target can be an observed product failure. The existing
            # rows, the other source, the authorized member and the writer's scope cannot change.
            current = item["rows"]
            require(type(current) is list and len(current) in (2, 3)
                    and canonical(current[:2]) == canonical(expected["rows"])
                    and (len(current) == 2 or len(current[2]) == 4 and current[2][0] == cat.target
                         and type(current[2][1]) is str and type(current[2][2]) is int
                         and current[2][2] == people[0] and type(current[2][3]) is bool),
                    "unscoped-directory-change")
            expected["rows"] = current
            expected["all"] = [[sources[0], *r] for r in current] + expected["all"][-1:]
        require(canonical(a.compact_db(item)) == canonical(expected)
                and (not change or canonical(item) == canonical(data[1]))
                and type(clock) is list and len(clock) == 2 and all(type(t) is int and t > 0 for t in clock)
                and clock[0] == first["clock"][0] and clock[1]-clock[0] == (1000000 if op == "switch" else -1000000)
                and type(stamp) is list and len(stamp) == 2 and type(stamp[0]) is int and stamp[0] == len(item["all"])
                and re.fullmatch("[0-9a-f]{32}", stamp[1]) and stamp == data[int(change)]["stamp"],
                "changed-directory-snapshot")
    return pairs, data


def same_config(raw, db, *, readback=False):
    reply = response_json(raw)
    cfg = a.config_data(reply)
    # A complete same-source readback may show a stale product result. The initial configuration
    # and the independent pre-PUT source check still have to match the trusted snapshot exactly.
    return (reply["code"] == 200 and canonical(cfg["source"]) == canonical(db["source"])
            and (readback or canonical(cfg["rows"]) == canonical(db["rows"])))


def entry_identity(events, runtime=None):
    replies = {e["request"]: e for e in rows(events, "response")}
    direct = {r["path"]: response_json(replies[r["seq"]]["body"]) for r in rows(events, "service")
              if r["channel"] == "api" and r["path"] in (a.VERSION, a.READY)}
    version, ready = direct[a.VERSION], direct[a.READY]
    actual = version["data"]["version"]
    require(version["code"] == 200 and ready["status"] == "ready"
            and all(type(actual[k]) is str and actual[k] and actual[k] == ready["version"][k]
                    and (runtime is None or runtime[k] == actual[k]) for k in ("version", "commit"))
            and len(ready["checks"]) == 3 and {c["name"] for c in ready["checks"] if c["status"] == "up"}
            == {"database", "redis", "relay"}, "wrong-directory-runtime")


def _program(p, cat, source):
    """Ordered main-thread milestones shared by completed and interrupted reads.

    HTTP replies are already paired by _requests. Route diagnostics belong to
    the window, not to this sequence. A prefix may stop before any milestone.
    """
    n = p["number"]
    order = []

    def db(op="read"):
        order.extend([("database-request", op), ("database-response", op)])

    def call(path):
        order.append(("api", path))
        if path == a.ME:
            order.append("principal")

    def pause(point, index=None):
        order.extend([("wait", point, index), ("resume", point, index)])

    def state(point):
        order.append(("state", point))

    if n == 1:
        call(a.ME)
        db()
        call(a.CONFIGS)
        for path in a.matrix_calls(cat):
            call(path)
        call(a.CONFIGS)
        db()
        return order

    order.extend([("relay", "/health"), "network-check"])
    call(a.ME)
    if n != 24:
        call(a.CONFIGS)
    db()
    if n == 2:
        call(a.VERSION)
        call(a.READY)
    if n == 210:
        call(a.NOTIFY)
    order.append("context")
    if n in (3, 4):
        order.append("clock")
    order.append("navigate")
    pause("navigate")
    if n not in (11, 24):
        order.append("attached")
    for i, name in enumerate(ui.steps(p)):
        order.append(("action", i, name))
        if name == "permissions":
            for path in a.denied_calls(cat, source):
                call(path)
        elif name == "pointer":
            order.append("pointer")
        elif name == "cold":
            state("cold-entry")
            pause("cold-readback")
            state("cold-resolved")
        elif name == "hold":
            state("open")
        elif name.startswith("issue-"):
            pause("ready", int(name[6:]))
            state("pending-"+name[6:])
        elif name == "deliver":
            state("issued")
            for index in p["order"]:
                pause("done", index)
                pause("render")
                state("release-"+str(index))
            pause("settle")
            state("settled")
        elif name in ("switch", "restore", "restored"):
            db("read" if name == "restored" else name)
        elif name == "lookup":
            call(a.lookup(cat.label(3), selected=cat.target))
        elif name == "save":
            order.extend(["intent", "interaction"])
            pause("save-source")
            order.extend(["PUT", "put-response"])
            call(a.ME)
            call(a.CONFIGS)
            db()
            state("after-save")
        elif name in ("reload", "enter"):
            if name == "reload":
                order.append("refresh")
            pause("revisit")
            order.append("attached")
            if name == "reload":
                state("after-refresh")
        elif name == "notifications":
            call(a.NOTIFY)
        order.append(("view", i, name))
    order.append("location")
    pause("complete")
    order.append("closed")
    if n != 24:
        call(a.CONFIGS)
    db()
    if n == 2:
        order.append("redacted")
    return order


def _pointer(row):
    # The driver logs the original box and the exact unrounded click point
    # before yielding to mouse.click. No callback or next view is needed.
    box = row.get("box")
    require(row.keys() == {"event", "seq", "us", "box", "x", "y"}
            and type(box) is dict and box.keys() == {"x", "y", "width", "height"}
            and all(coordinate_number(x) for x in box.values())
            and all(coordinate_number(row[axis]) and box[size] > 0
                    and row[axis] == box[axis] + box[size]/2
                    for axis, size in (("x", "width"), ("y", "height"))), "wrong-directory-pointer")


def _pointer_input(sample):
    event = one(sample, "pointer")
    require(any(e["input_type"] == "pointerdown" and e["trusted"] is True and e["pointer"] == "mouse"
                and abs(e["x"]-event["x"]) < 1 and abs(e["y"]-event["y"]) < 1
                for e in rows(sample, "dom")), "missing-directory-pointer")


def _milestone(row, p):
    kind = row["event"]
    if kind == "service":
        if row["channel"] == "browser":
            return "PUT" if row["method"] == "PUT" else None
        if "variants" not in p or urlsplit(row["path"]).path != a.CANDIDATES:
            return row["channel"], row["path"]
    if kind in ("action", "view"):
        require(type(row["index"]) is int, "wrong-directory-action")
        return kind, row["index"], row["name"]
    if kind in ("database-request", "database-response"):
        return kind, row["operation"]
    if kind == "state":
        require(row.keys() == {"seq", "us", "event", "point", "state"}, "wrong-directory-stage")
        return kind, row["point"]
    if kind in ("wait", "resume"):
        require(row.keys() <= {"seq", "us", "event", "point", "index"}
                and ("index" not in row or type(row["index"]) is int), "wrong-directory-stage")
        return kind, row["point"], row.get("index")
    if kind in ("principal", "network-check", "context", "clock", "navigate", "attached", "intent",
                "interaction", "put-response", "refresh", "location", "closed", "redacted", "pointer"):
        return kind
    return None


def _check_trace(browser, n, trace):
    tracked = [dict(method=r["method"], path=r["path"], query=parse_qs(r["query"], keep_blank_values=n == 11),
                    elapsed_ms=None) for r in browser if r["path"] in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY)]
    require(canonical(tracked) == canonical(trace), "wrong-directory-trace")


def _check_browser_calls(browser, n):
    for r in browser:
        require(r["method"] == "GET" or n == 210 and r["method"] == "PUT", "unexpected-directory-write")
        keys, query = r["query_keys"], r["query"]
        require(type(keys) is list and all(type(k) is str for k in keys)
                and keys == sorted(set(keys)) and type(query) is str, "wrong-directory-query")
        # Traffic.route stores the original query on tracked calls and
        # separately on documents. Other paths retain only distinct names.
        if "document" in r:
            require(query == "" and type(r["document"]) is str
                    and set(keys) <= {"section", "department_id", "view"}
                    and keys == sorted(parse_qs(r["document"], keep_blank_values=True)), "wrong-directory-query")
        elif r["path"] in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY):
            require(keys == sorted(parse_qs(query, keep_blank_values=True)) and tracked_query(query),
                    "wrong-directory-query")
        else:
            require(query == "", "unexpected-directory-query")


def _permission_batch(batch, responses):
    # No await between these calls. Only the final request of a prefix may lack a reply.
    for earlier, following in zip(batch, batch[1:]):
        reply = responses[earlier["seq"]]
        require(reply["seq"] + 1 + (reply["status"] >= 400) == following["seq"], "unobserved-permissions")


_RECORDED = {
    "context": "viewport touch", "navigate": "path", "clock": "start", "attached": "request path",
    "action": "index name page_ms", "view": "index name state tick", "location": "path", "closed": "",
    "network-check": "network", "principal": "role user", "notification": "request settings",
    "database-request": "operation", "database-response": "operation raw",
    "intent": "target choice", "interaction": "action target trusted", "refresh": "path",
    "redacted": "status data",
}


def _recorded(events, p):
    """Check what the producer already emitted, even if the next await failed."""
    tick = start = None
    for row in events:
        kind = row["event"]
        if kind in _RECORDED:
            require(row.keys() == {"seq", "us", "event", *_RECORDED[kind].split()}, "wrong-directory-stage")
        if kind == "context":
            require(type(row["touch"]) is bool and canonical(row["viewport"]) ==
                    canonical(dict(width=p["width"], height=p["height"])), "wrong-directory-context")
        elif kind == "database-response":
            require(type(row["raw"]) is str, "wrong-directory-db")
        elif kind in ("location", "attached"):
            require(type(row["path"]) is str and "?" not in row["path"] and "#" not in row["path"],
                    "wrong-directory-location")
        elif kind == "refresh":
            require(row["path"] == ui.SETTINGS, "wrong-directory-refresh")
        elif kind == "clock":
            tick = row["start"]
            require(type(tick) is int and tick > 0, "wrong-directory-clock")
        elif kind == "action":
            start = row["seq"]
            require(type(row["page_ms"]) is int and row["page_ms"] > 0 and
                    (tick is None or row["page_ms"] == tick), "wrong-directory-page-clock")
        elif kind == "pointer":
            _pointer(row)
        elif kind == "view":
            step = row["name"]
            if step.startswith("advance-"):
                tick += int(step[8:])
            require(type(row["tick"]) is type(tick) and row["tick"] == tick
                    and (tick is None or row["state"]["signals"]["page_ms"] == tick), "wrong-directory-clock")
            if step == "pointer":
                _pointer_input(events[start-1:row["seq"]])
        elif kind == "redacted":
            # The subprocess input is constructed even on a nonzero exit.
            # Rebuild it from the same browser calls, attached body and path.
            data = a.entry_data(events)
            canonical(data)
            require(type(row["status"]) is int, "wrong-entry-redaction")
            if row["status"]:
                require(row["data"] is None, "wrong-entry-redaction")
            else:
                # REDACT converts this value to int. Paths are already
                # query-free and _check_browser_calls checks sorted keys.
                data["source"] = int(data["source"])
                require(canonical(row["data"]) == canonical(data), "wrong-entry-redaction")


def _inline_calls(events, p, expected, positions, count):
    """Check the last synchronous edge too, up to the actual catch or finally.

    On the guest's Python, wait_for with a positive timeout enters perform
    in the current task. Page calls and record_controls may then suspend.
    The driver makes synchronous API and database calls without yielding.
    """
    handler = browser_failure(events)
    for i in range(count):
        pos = positions[i]
        stop = positions[i+1] if i+1 < len(positions) else handler
        if stop is None:
            continue
        row = events[pos-1]
        kind = row["event"]
        inline = kind in ("put-response", "principal", "database-request") or (
            kind == "action" and row["name"] in ("switch", "restore", "restored", "lookup", "notifications", "reload"))
        if kind == "service" and row["channel"] == "api":
            reply = events[pos]
            # _requests pairs the synchronous reply and any HTTP error.
            if reply["event"] == "response" and reply["request"] == pos:
                pos = reply["seq"] + (reply["status"] >= 400)
                target = expected[i+1]
                inline = target == "principal" or (
                    isinstance(target, tuple) and target[0] in ("api", "database-request"))
                if row["path"] == a.NOTIFY and reply["status"] == 200:
                    inline = events[pos]["event"] != "notification"
        if inline:
            require(pos + 1 == stop, "unobserved-permissions" if p["number"] == 24 else
                    "wrong-directory-save" if p["number"] == 210 else "interrupted-browser-step")


def _sequence(events, p, cat, source, *, interrupted):
    expected = _program(p, cat, source)
    seen, positions = [], []
    for r in events:
        key = _milestone(r, p)
        if key is not None:
            seen.append(key)
            positions.append(r["seq"])
        if r["event"] == "database-response":
            require(events[r["seq"]-2]["event"] == "database-request", "wrong-directory-db")
        if r["event"] in ("principal", "notification"):
            reply = events[r["seq"]-2]
            path = a.ME if r["event"] == "principal" else a.NOTIFY
            require(reply["event"] == "response" and events[reply["request"]-1]["channel"] == "api"
                    and events[reply["request"]-1]["path"] == path, "wrong-directory-api")
    if interrupted and p["number"] == 12:
        # Session.run can restore in finally rather than by the planned action.
        # It cannot resume the program after such a restore.
        for size in (2, 1):
            if seen[-size:] == [("database-request", "restore"), ("database-response", "restore")][:size]:
                start = len(seen) - size
                if expected[start:start+1] != [("database-request", "restore")]:
                    # A restore from finally runs straight into the handler.
                    # The planned restore can still proceed to an async read.
                    seen = seen[:-size]
                    require(positions[-1] + 1 == browser_failure(events), "interrupted-browser-step")
                    require(("database-response", "switch") in seen and ("database-request", "restore") not in seen,
                            "wrong-directory-adjustment")
                break
    require(seen == (expected[:len(seen)] if interrupted else expected), "wrong-directory-stage")
    _recorded(events, p)
    _inline_calls(events, p, expected, positions, len(seen))
    if interrupted and (seen[-1:] == ["location"] or expected[len(seen):len(seen)+1] == ["location"]):
        # After the final view there is no next action's page.evaluate.
        # A cut may lack location or wait complete, but cannot already
        # contain a callback before the browser handler takes over.
        require(positions[-1] + 1 == browser_failure(events), "interrupted-browser-step")
    if p["number"] != 1:
        reads = _read_points(events, p, expected, positions[:len(seen)])
        _body_drains(events, p, cat, reads)


def _read_points(events, p, expected, positions):
    """Assign emitted listener batches to actual calls to record_controls.

    The listener has no batch ID. An empty read is invisible. Only adjacent
    main-thread milestones can bound a read, never a page timestamp or a GET.
    """
    handler = browser_failure(events)
    stop = handler or len(events)
    reads = {}
    cleared = 0
    candidate = p.get("race") == "candidate"
    for i, (left, right) in enumerate(zip([0, *positions], [*positions, stop])):
        prior = expected[i-1] if i else None
        target = expected[i] if i < len(expected) else None
        gap = events[left:right-1]
        if (candidate and prior and prior[0] == "state" and prior[1].startswith("release-")
                and target and target[0] == "wait" and target[1] in ("done", "settle")):
            # Each real panel operation has its own finally read. Validate
            # their number and origins against inspection_step below.
            continue
        batch = control_batch(gap)
        if not batch:
            continue
        if target and target[0] == "view":
            reads[batch[0]["seq"]] = batch
            if target[2] == "leave":
                cleared = batch[-1]["seq"]
        elif prior == "refresh" and target == ("wait", "revisit", None):
            # The old handle is dropped immediately after this read.
            require(batch[-1] is gap[-1], "interrupted-browser-step")
            cleared = batch[-1]["seq"]
        else:
            require(target == "closed" or candidate and prior == ("resume", "render", None),
                    "unexpected-control-read")
    if handler:
        # The handler gathers one more read alongside outstanding callbacks.
        # A new document can install a new handle after a leave or refresh.
        cleanup = control_batch(events[handler:-2])
        if cleanup and cleared:
            require(any(r["event"] == "resume" and r.get("point") == "revisit"
                        for r in events[cleared:handler]), "unexpected-control-read")
    return reads


def _body_drains(events, p, cat, reads):
    """Reconstruct the guaranteed batches of Session's successful finish_bodies calls.

    Registration follows response order. The swap itself has no event, so only
    consume through a proven lower bound. A second swap must also cover arrivals
    up to the last completion of the first batch, even with out-of-order bodies.
    """
    pending = deque()
    finished = {}

    def drain(through, stop):
        require(through and through < stop, "missing-browser-response")
        earliest = through
        while pending and pending[0][0] <= through:
            _, rid = pending.popleft()
            require(rid in finished, "incomplete-browser-drain")
            earliest = max(earliest, finished.pop(rid))
        return earliest

    def browse(stop):
        drain(drain(first.get(a.OPTIONS), stop), stop)

    n = p["number"]
    first = {}
    step = term = matched = config = None
    database = resumed = start = 0
    for row in events:
        kind, seq = row["event"], row["seq"]
        if kind == "response" and row.get("channel") in ("browser", "controlled"):
            rid, path = row["request"], row["path"]
            if callback_kind(path):
                pending.append((seq, rid))
                first.setdefault(path, seq)
                request = events[rid-1]
                if config is None and path == a.CONFIGS and request["method"] == "GET":
                    config = row
                if term and not matched and path == a.OPTIONS and parse_qs(request["query"]).get("q") == [cat.deb[1]]:
                    matched = seq
        elif kind in ("asset", "body"):
            finished[row["request"]] = seq
        elif kind == "error" and "failure" in row:
            finished.pop(row.get("request"), None)
        elif kind == "wait" and row["point"] in ("navigate", "revisit"):
            # enter installed expect_response before calling navigate.
            config = None
        elif kind == "resume" and row["point"] in ("navigate", "revisit", "cold-readback"):
            resumed = seq
        elif kind == "attached":
            rid = row["request"]
            require(type(rid) is int and config and rid == config["request"], "wrong-directory-section")
            drain(max(resumed, config["seq"]), seq)
        elif kind == "database-response":
            database = seq
        elif kind == "state" and row["point"] == "after-save":
            drain(database, seq)
        elif kind == "state" and row["point"] == "cold-resolved":
            drain(resumed, seq)
        elif kind == "action":
            step, start = row["name"], seq
            first.clear()
            if step == "term":
                term, matched = seq, None
        elif step and step.startswith("issue-") and p["race"] == "candidate" and (
                kind == "service" and row["channel"] == "browser" and row["path"] == a.CANDIDATES
                or kind == "wait" and row["point"] == "ready"):
            # Both the reservation and ready.wait follow browse. Either can
            # appear first. The held click itself never waits for its reply.
            browse(seq)
            step = None
        elif step and (seq in reads or kind == "view"):
            # The first emitted entry already proves perform returned. Leave
            # instead reads the old document *inside* perform, before draining.
            batch = reads.get(seq, ())
            if step == "leave" and batch:
                start = batch[-1]["seq"]
                continue
            clicked = any(r.get("input_type") == "click" and r.get("trusted") is True
                          and r.get("target") == ui.PICKER+"option-"+cat.target for r in batch)
            if step in ("open", "tap", "tap-again", "tap-next", "retry") or step.startswith(("next-", "find-")):
                browse(seq)
            elif step.startswith("choose-") or step == "tap-option" or step == "offered" and clicked:
                drain(first.get(a.CANDIDATES), seq)
            elif step == "key-Enter" and n == 28:
                # The pre-key active element was not recorded. Either browse
                # or selection must have completed. Use the earlier bound.
                option, choice = first.get(a.OPTIONS, seq), first.get(a.CANDIDATES, seq)
                end = drain(min(option, choice), seq)
                if option < choice:
                    drain(min(end, choice), seq)
            elif step == "received":
                drain(matched and max(start, matched), seq)
            elif step == "leave":
                drain(start, seq)
            step = None


def _blocked(events, p, cat, source, actual):
    # Traffic.block records the reason at abort time. A response with no
    # matching route does the same. fetch_once and the PUT redirect log only.
    labels = {"blocked-non-local": "non-local", "blocked-non-application": "non-application",
              "blocked-write": "unexpected-write"}
    blocked = []
    for r in rows(events, "error"):
        if "reason" not in r:
            continue
        reason = r["reason"]
        if reason in ("unattributed-write", "changed-save-source", "write-redirect"):
            require(p["number"] == 210, "unattributed-isolated-write")
        if "request" in r and reason in ("write-redirect", "unattributed-upstream"):
            continue
        blocked.append(labels.get(reason, reason))
    # This exception appends a label without a separate reason event. It
    # can only arise while forwarding the one permitted application recheck.
    if "incomplete-failure-source" in actual:
        index = actual.index("incomplete-failure-source")
        anchor = next(r["seq"] for r in rows(events, "state") if r["point"] == "issued")
        read = next(r for r in events[anchor:] if r["event"] == "service")
        require(read["channel"] == "browser" and read["path"] == a.CONFIGS and not read["query"]
                and ui.recheck_origin(events[:read["seq"]-1], p, cat, source), "wrong-probe-failure")
        actual = actual[:index] + actual[index+1:]
    require(actual == blocked, "wrong-probe-failure")


def _save_progress(events, responses, cat, db, vector):
    intents = rows(events, "intent")
    puts = [r for r in rows(events, "service") if r["method"] == "PUT"]
    payload = vector.get("put")
    # The reservation precedes the first await. A failed route can hold
    # a payload without a service event. An intent alone proves neither.
    waits = [r for r in rows(events, "wait") if r["point"] == "save-source"]
    if intents:
        choice = intents[0]["choice"]
        require(intents[0]["target"] == ui.SAVE and canonical(choice) == canonical(cat.row(999, db["people"][0])),
                "unattributed-isolated-write")
    rejected = [r for r in rows(events, "error") if r.get("reason") in ("unattributed-write", "changed-save-source")]
    if rejected:
        require(len(rejected) == 1 and intents and intents[0]["seq"] < rejected[0]["seq"] and not puts
                and bool(waits) == (rejected[0]["reason"] == "changed-save-source"), "unattributed-isolated-write")
    if "put" in vector:
        require((payload is None and not waits and not puts and not rejected) or
                intents and permit_put(payload, db["rows"], choice, cat), "unattributed-isolated-write")
    if not rows(events, "interaction"):
        return
    click = one(events, "interaction")
    require(click["target"] == ui.SAVE and click["action"] == "click" and click["trusted"] is True,
            "missing-save-source")
    rid = click["seq"] + 1
    # A terminal prefix may end on the click or the wakeup. Once
    # another callback has run, the synchronous route must have logged
    # its GET, and after wakeup either its PUT or a source rejection.
    handler = browser_failure(events)
    if rid == handler:
        return
    read = events[rid-1]
    require(read["event"] == "service" and read["channel"] == "browser" and read["method"] == "GET"
            and read["path"] == a.CONFIGS and not read["query"] and (not waits or rid < waits[0]["seq"]),
            "missing-save-source")
    resumed = next((r for r in rows(events, "resume") if r["point"] == "save-source"), None)
    if rejected and waits:
        require(resumed and resumed["seq"] + 1 == rejected[0]["seq"], "changed-save-source")
    if not resumed:
        return
    # source_ready is signalled in finally, also when save_body failed.
    receipts = [r for r in events[:resumed["seq"]-1] if r.get("request") == rid and
                (r["event"] == "body" or r["event"] == "error" and "failure" in r and r["failure"] != "network")]
    require(receipts, "missing-save-source")
    accepted = (receipts[-1]["event"] == "body" and responses[rid]["status"] == 200
                and responses[rid]["channel"] == "browser"
                and a.config_data(response_json(receipts[-1]["body"])) == {k: db[k] for k in ("source", "rows")})
    require(not rejected or not accepted, "changed-save-source")
    if not puts:
        require(rejected or resumed["seq"] + 1 == handler, "changed-save-source")
        return
    put, = puts
    sent = decode(put["body"].encode())
    require(accepted and resumed["seq"]+1 == put["seq"]
            and permit_put(sent, db["rows"], choice, cat) and not put["query"]
            and ("put" not in vector or canonical(sent) == canonical(payload)), "changed-save-source")
    for item in rows(events, "state"):
        if item["point"] == "after-save":
            require(any(r["request"] == put["seq"] and r["seq"] < item["seq"] for r in rows(events, "body"))
                    and not any(r.get("request") == put["seq"] and "failure" in r for r in rows(events, "error")),
                    "missing-write-readback")


def direct_prefix(events, p, cat, requests, responses, result):
    """Check the actual synchronous frontier, not just the count of calls left in the file."""
    n = p["number"]
    direct = [r for r in requests.values() if r["channel"] == "api"]
    browser = [r for r in requests.values() if r["channel"] == "browser"]
    # A database response is logged before parsing. Only a continuing
    # caller establishes its value and the browser's fixture checks.
    db = {}
    last = max((r["seq"] for r in events if _milestone(r, p) is not None), default=0)
    for r in rows(events, "database-response"):
        if r["seq"] == last:
            break
        data = response_json(r["raw"])
        data.pop("clock")
        data.pop("stamp")
        if not db:
            db = data
            if n != 1:
                require(data == cat.expected(data["sources"], data["people"]), "changed-directory-snapshot")
                if n != 24:
                    before = a.config_data(response_json(responses[direct[1]["seq"]]["body"]))
                    require(before == {k: db[k] for k in ("source", "rows")}, "changed-directory-config")
    source = db.get("source")
    _sequence(events, p, cat, source, interrupted=True)
    history(events, p, incomplete=True)
    if db:
        require(all(actor["user"] == db["people"][0 if n == 24 else 4] for actor in rows(events, "principal")),
                "wrong-directory-actor")
    for r in rows(events, "network-check"):
        socket = r["network"]["socket"]
        require(type(socket) is bool and r["network"] ==
                dict(interfaces=["lo"], socket=socket, outbound="no-route", relay=200), "wrong-directory-network")
    for r in rows(events, "navigate"):
        require(r["path"] == ui.navigation(cat, n), "wrong-directory-document")
    _check_browser_calls(browser, n)
    if n == 24:
        _permission_batch(direct[1:], responses)
    if n == 210 and rows(events, "put-response"):
        # No callback can run between the write receipt and these reads.
        seq = one(events, "put-response")["seq"]
        for r in direct[3:5]:
            require(r["seq"] == seq+1, "wrong-directory-save")
            seq += 3 if r["path"] == a.ME else 2
        reads = rows(events, "database-request")
        require(len(reads) < 2 or reads[1]["seq"] == seq+1, "wrong-directory-save")
    vector = result["vector"]
    if "blocked" in vector:
        _check_trace(browser, n, result["trace"])
        _blocked(events, p, cat, source, vector["blocked"])
        require(n == 210 or vector["put"] is None, "wrong-probe-failure")
    if rows(events, "closed"):
        _blocked(events, p, cat, source, [])
    if n == 210:
        _save_progress(events, responses, cat, db, vector)
    response_window(events, p, cat, requests, responses, source)
    if p.get("race") == "candidate":
        inspections(events, p, cat, None, db)


def inline(events, p, cat, direct, responses, snapshots):
    n = p["number"]
    identity = rows(events, "principal")
    require(len(identity) == sum(r["path"] == a.ME for r in direct), "wrong-directory-api")
    notices = rows(events, "notification")
    notice_facts = []
    for row in direct:
        rid, path = row["seq"], row["path"]
        reply = responses[rid]
        measured = (n == 24 and path != a.ME or path.startswith(a.OPTIONS + "?"))
        require(row["method"] == "GET" and (reply["status"] == 200 or measured), "unconfirmed-directory-api")
        if path == a.ME:
            actor = identity.pop(0)
            require(actor["seq"] == reply["seq"]+1 and actor["role"] == ("user" if n == 24 else "admin")
                    and type(actor["user"]) is int and actor["user"] == snapshots[0]["people"][0 if n == 24 else 4],
                    "wrong-directory-actor")
        elif path == a.CONFIGS and n != 24:
            require(same_config(reply["body"], snapshots[0 if row == direct[1] else -1],
                                readback=n == 210 and row != direct[1]), "changed-directory-config")
        elif path == a.NOTIFY and reply["status"] == 200:
            record = notices.pop(0)
            require(record["seq"] == reply["seq"]+1 and record["request"] == rid, "wrong-notification-read")
            a.disabled_notice(canonical(dict(code=200, data=record["settings"])))
            notice_facts.append((reply["size"], reply["sha"]))
        elif path.startswith(a.OPTIONS+"?") and n != 24 and reply["status"] == 200:
            payload = response_json(reply["body"])
            require(type(payload["data"]["items"]) is list and payload["code"] == 200, "missing-department-options")
    require(not notices and (n != 210 or len(set(notice_facts)) == 1), "changed-notification-read")


def matrix(events, cat, direct, responses, db, data, result):
    # _requests already paired each HTTP error with its immediate response.
    seen = [e["event"] for e in events[1:-1] if not (e["event"] == "error" and "status" in e)]
    require(seen == ["service", "response", "principal", "database-request", "database-response"]
            + ["service", "response"] * 10 + ["database-request", "database-response"], "wrong-directory-matrix")
    before = a.config_data(response_json(responses[direct[1]["seq"]]["body"]))
    calls = [[r["path"], responses[r["seq"]]["status"], response_json(responses[r["seq"]]["body"])]
             for r in direct[2:-1]]
    vector = dict(before=before, after=before, db_before=a.compact_db(data[0]), db_after=a.compact_db(data[-1]),
                  direct=calls)
    require(canonical(result) == canonical(dict(trace=[], vector=vector)), "changed-directory-api")


def response_window(events, p, cat, requests, responses, source, actions=None):
    """A ready receipt proves the callback's transform, even before any release."""
    if "variants" not in p:
        require(not any(e["event"] in ("upstream", "alter", "release", "delivery", "injection") for e in events),
                "unexpected-directory-hold")
        return
    complete = actions is not None
    held = {r["index"]: r for r in rows(events, "upstream")}
    variants = p["variants"]
    opened = {r["name"]: r["seq"] for r in rows(events, "action")}
    ready = {r["index"]: r["seq"] for r in rows(events, "resume") if r["point"] == "ready"}
    waiting = {r["index"]: r["seq"] for r in rows(events, "wait") if r["point"] == "done"}
    done = {r["index"]: r["seq"] for r in rows(events, "resume") if r["point"] == "done"}
    reserved = window_requests(events, p, requests)
    diagnostics = {rid: r for rid, r in requests.items() if r["channel"] == "api"
                   and urlsplit(r["path"]).path == a.CANDIDATES}
    require(ready.keys() <= held.keys() <= set(range(len(reserved))) and len(held) == len(rows(events, "upstream"))
            and (not complete or len(held) == len(variants)), "incomplete-directory-hold")
    if p["race"] == "candidate":
        # Each candidate route consumes the one query reserved by issue,
        # even if the fetch fails before emitting any upstream event.
        require(reserved == [rid for rid, r in requests.items()
                             if r["channel"] == "browser" and r["path"] == a.CANDIDATES],
                "wrong-directory-generation")
    for i, rid in enumerate(reserved):
        kind = variants[i]
        request = requests[rid]
        mode, value = ui.issue(p, i, cat)
        if mode == "choose":
            path = a.candidates(source, cat.dept(value))
        elif mode == "find":
            path = a.lookup(value)
        else:
            path = a.lookup(page=value)
        expected = urlsplit(path)
        # The candidate route reserves a particular query. Page/search
        # windows hold by path alone until a complete run checks the action.
        if complete or p["race"] == "candidate":
            require(opened.get("issue-"+str(i), len(events)) < rid and parse_qs(request["query"], keep_blank_values=True) ==
                    parse_qs(expected.query), "wrong-directory-generation")
        if i not in held:
            continue
        prior = held[i]
        stop = ready.get(i, len(events))
        require(prior["request"] == rid and rid < prior["seq"] < stop
                and request["path"] == expected.path, "wrong-directory-generation")
        diag = None
        if kind == "diagnostic":
            # The await on the held body allows the main wait either side
            # of the API call. Only this generation's resume proves return.
            found = [k for k in diagnostics if prior["seq"] < k < stop]
            if found:
                diag, = found
                extra = diagnostics.pop(diag)
                require(prior["status"] == 200 and extra["path"] == a.candidates(source, cat.other),
                        "wrong-diagnostic-generation")
        change = [r for r in rows(events, "alter") if r["request"] == rid]
        release = [r for r in rows(events, "release") if r["request"] == rid]
        if i not in ready:
            require(not change and not release, "wrong-directory-generation")
            continue
        require(prior["status"] == 200 and (not complete or response_json(prior["body"])["code"] == 200),
                "wrong-directory-generation")
        raw = prior["body"].encode()
        if kind == "diagnostic":
            require(diag in responses and responses[diag]["status"] == 200 and responses[diag]["seq"] < stop,
                    "wrong-diagnostic-generation")
            raw = a.encode(response_json(responses[diag]["body"]))
        status, released = a.transform(cat, p["number"], i, kind, raw)
        if change:
            (item,) = change
            require(item["diagnostic"] == diag and item["body"].encode() == released and item["status"] == status
                    and waiting[i] < item["seq"], "wrong-directory-alteration")
        if release:
            (sent,) = release
            require(sent["seq"] > waiting[i] and sent["sha"] == a.checksum(released)
                    and (kind == "real" or change and change[0]["seq"]+1 == sent["seq"]), "changed-directory-release")
        if i in done:
            receipt, = [r for r in rows(events, "delivery") if r["request"] == rid]
            require(release and not receipt["failed"] and release[0]["seq"] < receipt["seq"] < done[i],
                    "wrong-client-delivery")
        if complete:
            require(release and release[0] in actions["deliver"][0] and responses[rid]["status"] == status,
                    "changed-directory-release")
    require(not diagnostics, "wrong-diagnostic-generation")
    if complete:
        require(all(r in actions["deliver"][0] for r in rows(events, "delivery")), "late-directory-delivery")


def optional_text(value):
    return value is None or type(value) is str


def coordinate(text):
    # Chromium reports finite CSS pixel values. Preserve the given decimal,
    # without rounding it through an integer box or accepting JSON floats.
    require(type(text) is str and re.fullmatch(
        r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,20})?(?:e-[1-9][0-9]?)?", text),
        "invalid-directory-coordinate")
    return Decimal(text)


def edges(box, detail):
    x, y, width, height = box[2:]
    raw = detail[9][3]
    require(type(raw) is list and len(raw) == 4, "missing-directory-edges")
    l, t, r, b = map(coordinate, raw)
    require(l <= r and t <= b and (floor(l), floor(t)) == (x, y)
            and width == (ceil(r)-x if l < r else 0)
            and height == (ceil(b)-y if t < b else 0), "conflicting-directory-edges")
    return l, t, r, b


def edge_offsets(state):
    """Signed outward excess in CSS pixels, in L T R B order."""
    result = []
    with localcontext() as context:
        context.prec = 160
        for box, detail in zip(state["boxes"], state["signals"]["details"]):
            l, t, r, b = edges(box, detail)
            result.append([format(v, "f") if v else "0" for v in
                           (-l, -t, r-state["width"], b-state["height"])])
    return result


def _span(rect, edge, chain, axis, travel):
    low, high = rect[axis], rect[axis+2]
    for port in chain:
        if high <= low:
            return False
        overflow = port[5+axis]
        if overflow == "visible":
            continue
        if port[0] in travel and overflow in ui.SCROLL_Y:
            offset = port[7][axis]
            distance = port[7][axis+2]-port[3+axis]
            low, high = low+offset-distance, high+offset
        low = max(low, port[1+axis])
        high = min(high, port[1+axis]+port[3+axis])
    return max(low, 0) < min(high, edge)


def scrollport(clip):
    require(type(clip) is list and len(clip) == 8 and clip[0] in ("clip", "list", "panel")
            and all(type(i) is int and i >= 0 for i in clip[3:5])
            and all(mode in ("auto", "scroll", "overlay", "visible", "hidden", "clip") for mode in clip[5:7]),
            "wrong-directory-clipping")
    if clip[0] == "clip":
        require(clip[7] is None and clip[5:7] != ["visible", "visible"], "wrong-directory-clipping")
    else:
        scroll = clip[7]
        require(type(scroll) is list and len(scroll) == 4 and all(type(i) is int for i in scroll)
                and all(0 <= scroll[j] <= scroll[j+2]-clip[j+3] for j in (0, 1)), "wrong-directory-scroll")
    return [clip[0], coordinate(clip[1]), coordinate(clip[2]), *clip[3:]]


def layout(state):
    with localcontext() as context:
        context.prec = 160
        return _layout(state)


def _layout(state):
    """Intersect inner clips before allowing travel in a measured outer scrollport."""
    signals = state["signals"]
    result = []
    ports = {}
    for index, (box, surface, detail) in enumerate(zip(state["boxes"], state["surfaces"], signals["details"])):
        name, disabled = box[:2]
        slot, raw, probes, _ = detail[9]
        require(type(raw) is list and type(probes) is list and all(type(b) is bool for b in probes),
                "wrong-directory-clipping")
        rect = edges(box, detail)
        chain = [scrollport(c) for c in raw]
        owners = ui.scroll_owners(signals, name, raw, ports, require, index=index)

        def intersects(travel):
            return (_span(rect, state["width"], chain, 0, travel) and
                    _span(rect, state["height"], chain, 1, travel))

        styled, hit = surface[1] == "visible", surface[2]
        overlap = intersects(())
        visible = styled and overlap
        scroll = styled and not overlap and bool(owners) and intersects(owners)
        option = name.startswith(ui.PICKER+"option-") or name == ui.PICKER+"all"
        require((type(slot) is int and slot >= 0) if option else slot is None, "wrong-directory-option-index")
        if hit:
            for axis in (0, 1):
                middle = (rect[axis]+rect[axis+2])/2
                bounds = [(0, state[("width", "height")[axis]])]
                bounds.extend((c[1+axis], c[3+axis]) for c in chain if c[5+axis] != "visible")
                require(overlap and all(l <= middle < l+extent for l, extent in bounds),
                        "conflicting-directory-hit")
        require(len(probes) == (4 if overlap else 0), "wrong-directory-fragments")
        # A missed centre is not complete occlusion. If no part of a
        # positive intersection is witnessed, a visibility claim is unknown.
        exposed = visible and (hit or any(probes))
        result.append((slot, exposed, scroll, exposed and not disabled and hit))
    return result


def signals(state):
    value = fields(state["signals"], "details page_ms x y list list_owner list_refs list_focus active options messages "
                   "alerts candidate_alert diagnostic approver following members loading message_nodes panel empty watch hints")
    details = value["details"]
    require(type(value["page_ms"]) is int and value["page_ms"] > 0 and optional_text(value["active"])
            and all(type(value[k]) in (int, float) for k in ("x", "y"))
            and type(details) is list and len(details) == len(state["boxes"])
            and all(type(d) is list and len(d) == 10
                    and all(optional_text(x) for x in d[1:5]) and all(type(x) is int and x >= 0 for x in d[5:9])
                    and type(d[9]) is list and len(d[9]) == 4
                    for d in details), "wrong-directory-layout")
    listing, owner, picker = value["list"], value["list_owner"], value["approver"]
    require(type(value["list_focus"]) is bool
            and (listing is owner is None or type(listing) is list and len(listing) == 7 and listing[6] == "listbox"
             and type(owner) is list and len(owner) == 2 and all(type(s) is str and s.strip() for s in owner)
             and all(type(v) in (int, float) for v in listing[:6]))
            and (picker is None or type(picker) is list and len(picker) == 2 and all(type(b) is bool for b in picker)),
            "wrong-directory-controls")

    def line(r):
        return type(r) is list and len(r) == 3 and optional_text(r[0]) and type(r[1]) is bool and type(r[2]) is str

    require(all(type(value[k]) is list and all(line(r) for r in value[k]) for k in ("options", "messages", "alerts"))
            and all(value[k] is None or line(value[k]) for k in ("diagnostic", "following")),
            "wrong-directory-content")
    loading, nodes = value["loading"], value["message_nodes"]
    require(type(nodes) is list and len(nodes) == len(value["messages"])
            and all(type(node) is list and len(node) == 2 and type(node[0]) is str and node[0]
                    and type(node[1]) is bool and (not node[1] or listing is not None) for node in nodes)
            and type(loading) is list and all(type(i) is int for i in loading),
            "wrong-directory-loading")
    empty = value["empty"]
    require(type(empty) is list and all(type(i) is int for i in empty), "wrong-directory-empty")
    panel = value["panel"]
    if panel is not None:
        fields(panel, "id owned expanded filter selection selected focus port fallback rows point wheel prefix copies")
        for position in (panel["point"], panel["wheel"]):
            require(position is None or type(position) is list and len(position) == 2
                    and all(type(i) is int and 0 <= i < state[k]
                            for i, k in zip(position, ("width", "height"))), "wrong-directory-panel-point")
        require(type(panel["prefix"]) is type(panel["owned"]) is bool and optional_text(panel["id"])
                and (not panel["owned"] or panel["id"] and panel["id"].strip())
                and panel["expanded"] in ("true", "false", None)
                and optional_text(panel["filter"]) and optional_text(panel["selection"])
                and type(panel["selected"]) is list and all(type(t) is str for t in panel["selected"])
                and panel["focus"] in ("input", "inside", "body", "other")
                and type(panel["rows"]) is list and all(type(b) is bool for b in panel["rows"])
                and (panel["port"] is None or scrollport(panel["port"])[0] in ("panel", "list")),
                "wrong-directory-panel")
    members = value["members"]
    require(type(members) is list and all(type(row) is list and len(row) == 4 and line(row[:3])
            and row[0] and row[0].startswith(ui.APPROVER+"option-") for row in members),
            "wrong-directory-members")
    require(type(value["hints"]) is list, "missing-directory-hint")
    layout(state)
    ui.check_readings(state, require)


def shape(state, params):
    nullable = ("focused", "focused_tag", "label", "pager", "query", "open", "diagnostics", "errorText", "selected")
    require(type(state) is dict and all(state[k] is None or type(state[k]) is str for k in nullable)
            and all(type(state[k]) is int for k in ("width", "height", "scroll", "entry", "section"))
            and (state["width"], state["height"]) == (params["width"], params["height"])
            and type(state["address"]) is str and type(state["focused_next"]) is bool
            and all(state[k] is None or type(state[k]) is bool for k in ("disabled", "save"))
            and all(type(state[k]) is list and all(type(v) is str for v in state[k])
                    for k in ("choices", "options", "rows", "errors", "fullChoices"))
            and type(state["boxes"]) is list and all(len(box) == 6 and type(box[0]) is str
                and type(box[1]) is bool and all(type(v) is int for v in box[2:])
                and min(box[4:]) >= 0 for box in state["boxes"])
            and type(state["surfaces"]) is list and len(state["surfaces"]) == len(state["boxes"])
            and all(type(s) is list and len(s) == 4 and s[0] == b[0] and s[1] in ("visible", "hidden")
                    and type(s[2]) is bool and (s[3] is None or type(s[3]) is str)
                    for s, b in zip(state["surfaces"], state["boxes"])),
            "missing-directory-dom")
    signals(state)


def _input_row(e, p):
    """Required listener fields also apply to the last (possibly cleanup) read."""
    kind = e.get("input_type")
    control_fields(e, detailed=True)
    require(type(e["page_ms"]) is int and e["page_ms"] > 0
            and all(optional_text(e[k]) for k in ("tag", "role", "related", "related_tag", "value"))
            and (e["related"] is None or re.match(r"^(admin-department-picker|quota-reset-(department|approver|save))",
                                                  e["related"]))
            and (type(e["detail"]) is int and e["detail"] >= 0 if kind == "click" else e["detail"] is None)
            and (e["value"] is None or e["target"] == ui.PICKER+"search" and kind == "input")
            and (kind != "touchstart" or p["device"] == "touch" and e["pointer"] in (None, "touch")),
            "wrong-directory-input")


def input_documents(events, responses, params, *, incomplete=False):
    """Match the collector's document lifetime, including late and cross-action focus events."""
    nodes = pending = request = None
    opened = 0
    bodies = set()
    for row in events:
        kind = row["event"]
        point = row.get("point")
        if incomplete and kind in ("state", "view", "panel"):
            # Failure skips the normal observation walk. Only check the
            # snapshots already emitted, without requiring later actions.
            try:
                for frame in ui.samples(row["state"]):
                    shape(frame, params)
            except (IndexError, KeyError, TypeError, ValueError, RuntimeError, AttributeError, StopIteration):
                raise Blocked("incomplete-directory-observation") from None
        if kind == "wait" and point in ("navigate", "revisit"):
            require(pending is None and point == ("revisit" if opened else "navigate")
                    and opened < {12: 3, 210: 2}.get(params["number"], 1), "wrong-input-navigation")
            pending, request, nodes = point, None, None
        elif kind == "service" and "document" in row:
            require(pending is not None and request is None, "wrong-input-document")
            request = row["seq"]
        elif kind == "resume" and point in ("navigate", "revisit"):
            require(pending == point and request in responses and responses[request]["seq"] < row["seq"],
                    "missing-input-document")
            opened += 1
            nodes, pending = {}, None
        elif incomplete and kind == "body":
            bodies.add(row["request"])
        elif incomplete and kind == "error" and "failure" in row:
            bodies.discard(row.get("request"))
        elif incomplete and kind == "attached":
            rid = row.get("request")
            require(type(rid) is int and rid in bodies and request is not None and request < rid
                    and events[rid-1]["method"] == "GET" and responses[rid]["path"] == a.CONFIGS
                    and responses[rid]["status"] == 200, "wrong-directory-section")
        elif kind == "closed" or kind == "view" and row.get("name") == "leave":
            nodes = None
        elif kind == "dom":
            require(nodes is not None and input_node(nodes, row), "wrong-document-input-node")
            _input_row(row, params)


def interaction(step, sample, p, cat, db, previous):
    dom = rows(sample, "dom")
    calls = [r for r in rows(sample, "service") if r["channel"] == "browser"]
    require(all(e["input_type"] != "wheel" or step == "deliver" and p.get("race") == "candidate"
                for e in dom), "wrong-directory-input")

    def trigger(e):
        return e["target"] in (ui.TRIGGER, ui.TRIGGER+"-label", ui.TRIGGER+"-content")

    if p["number"] in (28, 213, 214, 215, 216) and step != "pointer":
        require(not any(e["input_type"] in ("pointerdown", "touchstart") for e in dom),
                "non-keyboard-interaction")
        clicks = [e for e in dom if e["input_type"] == "click"]
        # A single test id can cover multiple pagination buttons. Match the
        # document-local DOM identity in addition to a nonempty named target.
        if clicks:
            keys = [e for e in dom if e["input_type"] == "keydown"]
            require(len(clicks) == len(keys) == 1 and step == "key-Enter", "non-keyboard-activation")
            key, click = keys[0], clicks[0]
            require(key["key"] == "Enter" and key["seq"] < click["seq"] and key["at_us"] <= click["at_us"]
                    and key["trusted"] and click["trusted"] and key["pointer"] is click["pointer"] is None
                    and click["detail"] == 0 and click["key"] is None
                    and key["target"] and key["tag"] and key["tag"].strip()
                    and all(key[k] == click[k] for k in ("node", "target", "tag", "role", "next")),
                    "non-keyboard-activation")
        if step in ("term", "find-twin"):
            typed = [e for e in dom if e["input_type"] in ("keydown", "input")]
            require(typed and all(e["target"] == ui.PICKER+"search" and e["trusted"] for e in typed)
                    and all(i and typed[i-1]["input_type"] == "keydown" and typed[i-1]["key"] is None
                            for i, e in enumerate(typed) if e["input_type"] == "input"),
                    "non-keyboard-search")

    def clicked(test_id, kind="click", *, prefix=False, next_button=False):
        require(any(e["trusted"] is True and e["input_type"] == kind
                    and (trigger(e) if test_id == ui.TRIGGER and prefix else
                         (e["target"] or "").startswith(test_id) if prefix else e["target"] == test_id)
                    and (not next_button or e["next"] is True) for e in dom), "missing-directory-input")

    def query(path):
        found = [r for r in calls if r["path"] == path]
        unique = "variants" in p or p["number"] in (3, 4, 12, 210)
        require(found and (not unique or len(found) == 1)
                and all(r["method"] == "GET" for r in found), "missing-directory-request")
        if path == a.CANDIDATES:
            require(all(parse_qs(r["query"], keep_blank_values=True).get("source_id") == [str(db["source"])]
                        for r in found),
                    "wrong-directory-source")

    tap = step.startswith("tap")
    kind = "touchstart" if tap else "click"
    if step in ("open", "tap", "tap-again"):
        clicked(ui.TRIGGER, kind, prefix=True)
        query(a.OPTIONS)
    elif step == "trigger":
        require(sum(e["input_type"] == "click" and e["trusted"] is True and (
                trigger(e) or e["target"] == "quota-reset-department-select")
                    for e in dom) == 1, "wrong-entry-click")
    elif step.startswith("next-") or step in ("tap-next", "retry"):
        clicked(ui.PICKER+"pagination", kind, next_button=True)
        query(a.OPTIONS)
    elif step.startswith("find-"):
        clicked(ui.PICKER+"search", "input")
        query(a.OPTIONS)
    elif step.startswith("choose-") or step in ("offered", "tap-option"):
        rank = int(step[7:]) if step.startswith("choose-") else (21 if tap else 999)
        if step == "offered" and not any(e["input_type"] == "click" for e in dom):
            require(previous is not None and not any(b[0] == ui.PICKER+"option-"+cat.target
                    for b in previous["boxes"]) and not any(r["path"] == a.CANDIDATES for r in calls),
                    "unmeasured-directory-offer")
            return
        clicked(ui.PICKER+"option-"+cat.dept(rank), kind)
        query(a.CANDIDATES)
    elif step.startswith("issue-"):
        mode, value = ui.issue(p, int(step[6:]), cat)
        if mode == "choose":
            clicked(ui.TRIGGER, prefix=True)
            query(a.OPTIONS)
            clicked(ui.PICKER+"option-"+cat.dept(value))
        elif mode == "next":
            clicked(ui.PICKER+"pagination", next_button=True)
        else:
            clicked(ui.PICKER+"search", "input")
    elif step == "approver":
        clicked(ui.APPROVER+"select")
    elif step in ("first", "representative"):
        clicked(ui.APPROVER+"option-"+(str(db["people"][0]) if step == "representative" else ""), prefix=step == "first")
    elif step == "save":
        clicked(ui.SAVE)
    elif step.startswith("key-"):
        require([e["key"] for e in dom if e["trusted"] is True and e["input_type"] == "keydown"] == [step[4:]],
                "wrong-directory-key")
        if step == "key-Enter" and p["number"] == 28 and previous["query"] == cat.label(3):
            query(a.CANDIDATES)
    elif step == "focus":
        keys = [e for e in dom if e["input_type"] == "keydown"]
        require(keys and all(e["key"] == "Tab" and e["trusted"] for e in keys)
                and any(e["input_type"] == "focusin" and trigger(e) and e["trusted"]
                        and e["seq"] > keys[-1]["seq"] for e in dom), "missing-native-tab-focus")
    elif step in ("prefix", "term"):
        clicked(ui.PICKER+"search", "input")
    elif step.startswith("wait-"):
        require(sample[-1]["us"]-sample[0]["us"] >= int(step[5:])*1000
                and all(e["input_type"] in ("focusin", "focusout") for e in dom), "short-directory-wait")


def walk(events, p, cat, data, start, finish):
    n = p["number"]
    actions = {}
    pairs = [e for e in events if e["event"] in ("action", "view")]
    recipe = ui.steps(p)
    require(len(pairs) == 2*len(recipe) and start < pairs[0]["seq"] and pairs[-1]["seq"] < finish,
            "incomplete-directory-action")
    db = data[0]
    prior = None
    for i, (step, enter, leave) in enumerate(zip(recipe, pairs[::2], pairs[1::2])):
        require((enter["event"], leave["event"]) == ("action", "view")
                and type(enter["index"]) is type(leave["index"]) is int and enter["index"] == leave["index"] == i
                and enter["name"] == leave["name"] == step and leave["us"]-enter["us"] <= 6000000,
                "wrong-directory-action")
        sample = events[enter["seq"]-1:leave["seq"]]
        actions.setdefault(step, []).append(sample)
        shape(leave["state"], p)
        if n != 24 and step not in ("leave", "switch", "restore"):
            require(leave["state"]["address"] == urlsplit(ui.navigation(cat, n)).path, "wrong-directory-location")
        if step in ("switch", "restore", "restored", "save"):
            observed = one(sample, "database-response")
            require(observed["operation"] == (step if step in ("switch", "restore") else "read"),
                    "wrong-directory-adjustment")
            db = decode(observed["raw"].encode())
        if step == "lookup":
            r = one([x for x in sample if x.get("channel") == "api"], "service")
            require(r["path"] == a.lookup(cat.label(3), selected=cat.target), "wrong-switched-lookup")
        if step in ("prefix", "term") or step.startswith("find-"):
            typed = cat.deb[int(step == "term")] if not step.startswith("find-") else ui.terms(cat)[step[5:]]
            require(any(e["input_type"] == "input" and e["target"] == ui.PICKER+"search"
                        and e["trusted"] is True and e["value"] == typed for e in rows(sample, "dom")),
                    "wrong-directory-term")
        interaction(step, sample, p, cat, db, prior)
        prior = leave["state"]
    if "term" in actions:
        received = actions["received"][0]
        require(n not in (3, 4) or received[-1]["us"]-received[0]["us"] <= 2500000, "long-directory-wait")
        start = actions["term"][0][0]["seq"]
        require(any(r["seq"] > start and r["seq"] < received[-1]["seq"] and r["path"] == a.OPTIONS
                    and parse_qs(r["query"]).get("q") == [cat.deb[1]]
                    for r in rows(events, "service") if r["channel"] == "browser"), "missing-debounce-request")
    if n == 28:
        require(any(r["channel"] == "browser" and r["path"] == a.CANDIDATES
                    for r in rows(actions["key-Enter"][-1], "service")),
                "unobserved-directory-key")
    return actions


def source_recheck(events, params, cat, sample, db):
    """Re-derive one optional application recheck, never an inspector's request."""
    complete = sample is not None
    markers = rows(events, "source-read")
    upstream = rows(events, "source-upstream")
    issued = next((r for r in rows(events, "state") if r["point"] == "issued"), None)
    browser = [r for r in rows(events, "service") if r["channel"] == "browser"]
    choices = [r["seq"] for r in browser if r["path"] == a.CANDIDATES]
    last_request = choices[-1] if len(choices) == len(params["order"]) else len(events)
    calls = [r for r in browser if (issued and r["seq"] > issued["seq"])
             or r["path"] == a.CONFIGS and r["seq"] > last_request]
    if not issued:
        require(not complete and not calls and not markers and not upstream, "unbound-panel-event")
        return
    require(len(upstream) <= len(markers) <= len(calls) <= ui.recheck_limit(params)
            and (not complete or calls == rows(sample, "service") and len(upstream) == len(calls)),
            "unbound-panel-event")
    if not calls:
        return
    call = calls[0]
    rid = call["seq"]
    cursor = ui.recheck_origin(events[:rid-1], params, cat, db["source"])
    require(cursor and call["path"] == a.CONFIGS and call["method"] == "GET" and not call["query"],
            "wrong-source-cursor")
    receipt = next((r for r in rows(events, "delivery") if r["request"] == cursor["parent"]), None)
    done = next((r for r in rows(events, "resume") if r["point"] == "done" and r["index"] == cursor["index"]), None)
    # The route sets linking before awaiting its parent's body. In that
    # case only source-read can wake done. A later app request cannot
    # retroactively delay an already acknowledged parent.
    if receipt and rid < receipt["seq"] and done:
        require(markers and markers[0]["seq"] < done["seq"], "wrong-source-cursor")
    if receipt and not receipt["failed"] and receipt["seq"] < rid:
        # save_body returns without yielding after acknowledge. Awaiting
        # that already completed task cannot suspend the new route.
        require(markers and markers[0]["seq"] == rid+1, "wrong-source-cursor")
    if markers:
        marker = markers[0]
        anchor = next((r for r in rows(events, "state") if r["point"] == "release-"+str(cursor["index"])), None)
        require(marker["resource"] in ("xhr", "fetch") and marker["request"] == rid
                and (not upstream or upstream[0]["request"] == rid)
                and canonical({k: marker[k] for k in cursor}) == canonical(cursor)
                and receipt and not receipt["failed"] and receipt["seq"] < marker["seq"]
                and (not anchor or marker["seq"] < anchor["seq"]), "wrong-source-cursor")
    if any(r["request"] == rid for r in rows(events, "response")):
        # forward_source checks the upstream before fulfilling the route.
        require(upstream and current_config(a, json.loads(upstream[0]["body"].encode()), db),
                "changed-failure-source")
    if not complete:
        return
    # The asynchronous source response itself can drain until close.
    body = one([r for r in rows(events, "body") if r["request"] == rid], "body")
    require(current_config(a, response_json(body["body"]), db), "changed-failure-source")


def inspections(events, params, cat, sample, db):
    source_recheck(events, params, cat, sample, db)
    accounted = set()
    stop = browser_failure(events) or len(events)
    for anchor in rows(events, "state"):
        if not anchor["point"].startswith("release-"):
            continue
        index = int(anchor["point"][8:])
        # Until the next send or settle, only inspect() can read controls.
        # Each attempted operation reads once in finally, even if it failed.
        pos = anchor["seq"]
        segments = []
        end = pos
        while end < stop-1 and events[end]["event"] != "wait":
            end += 1
        advanced = end < stop-1
        panels = rows(events[pos:end], "panel")
        last = panels[-1]["seq"] if panels else pos
        tail = control_batch(events[last:end])
        # The last panel was emitted inside finally. Any later callback
        # before the handler needs another operation that could suspend.
        progressed = advanced or last < end
        for segment in panels:
            op, amount = ui.inspection_step(params, index, cat, anchor["state"], segments)
            require(op != "stop", "changed-panel-premise")
            require(op not in ("inactive", "unknown", "done")
                    and set(segment) == {"event", "seq", "us", "index", "operation", "origin", "amount", "state"}
                    and type(segment["index"]) is type(segment["origin"]) is type(segment["amount"]) is int
                    and (segment["index"], segment["origin"], segment["operation"], segment["amount"]) ==
                    (index, anchor["seq"], op, amount), "wrong-panel-operation")
            before = (segments or [anchor])[-1]["state"]
            inputs = events[pos:segment["seq"]-1]
            control_batch(inputs)
            # Progress beyond finally proves the full native segment passed.
            if progressed or segment is not panels[-1]:
                require(ui.panel_input(inputs, op, amount, before), "wrong-panel-input")
            shape(segment["state"], params)
            require(segment["state"]["signals"]["page_ms"] >= before["signals"]["page_ms"],
                    "reversed-panel-observation")
            segments.append(segment)
            accounted.update(range(pos+1, segment["seq"]+1))
            pos = segment["seq"]
        if progressed:
            op, _ = ui.inspection_step(params, index, cat, anchor["state"], segments)
            require(op != "stop", "changed-panel-premise")
            finished = op in ("inactive", "unknown", "done")
            require((advanced and finished and not tail) or (not advanced and not finished),
                    "wrong-panel-operation")
    require(all(r["seq"] in accounted for r in rows(events, "panel"))
            and (sample is None or all(r["seq"] in accounted or r["input_type"] in ("focusin", "focusout")
                                       for r in rows(sample, "dom"))), "unbound-panel-event")


def stages(events, actions):
    covered = {r["seq"] for fragments in actions.values() for sample in fragments for r in sample}
    require(all(e["seq"] in covered for e in events if e["event"] == "pointer"
                or e["event"] == "dom" and e["input_type"] not in ("focusin", "focusout")),
            "orphan-directory-stage")


def session(events, p, cat, direct, browser, responses, result, db, data):
    n = p["number"]
    navigation, location, close = [one(events, kind) for kind in ("navigate", "location", "closed")]
    context = one(events, "context")
    require(db[1]["seq"] < context["seq"] < navigation["seq"]
            and context["touch"] is (p["device"] == "touch"), "wrong-directory-context")
    path = ui.navigation(cat, n)
    docs = [r for r in browser if r["path"] in ("/admin/users", "/settings")]
    assets = rows(events, "asset")
    require(len(docs) == {12: 3, 210: 2}.get(n, 1) and docs[0] == browser[0]
            and navigation["path"] == path and all(r["path"]+"?"+r["document"] == path for r in docs)
            and any(r["path"].startswith("/assets/") and r["path"].endswith(".js") for r in assets),
            "wrong-directory-document")
    require(events[3] == one(events, "network-check")
            and canonical(events[3]["network"]) == canonical(
                dict(interfaces=["lo"], socket=False, outbound="no-route", relay=200)), "wrong-directory-network")
    pauses = [e for e in events if e.get("point") in ("navigate", "complete")]
    require([(e["event"], e["point"]) for e in pauses] == [
                ("wait", "navigate"), ("resume", "navigate"), ("wait", "complete"), ("resume", "complete")]
            and responses[direct[0 if n == 24 else 1]["seq"]]["seq"] < db[0]["seq"] < db[1]["seq"]
            < navigation["seq"] < pauses[0]["seq"] < docs[0]["seq"] < responses[docs[0]["seq"]]["seq"]
            < pauses[1]["seq"] < location["seq"] < pauses[2]["seq"] < pauses[3]["seq"] < close["seq"]
            and close["seq"]+1 == (db[-2]["seq"] if n == 24 else direct[-1]["seq"])
            and all(r["seq"] < close["seq"] for r in browser), "wrong-directory-session")
    require(all(r["seq"] < close["seq"] for r in events if r["event"] in
                ("asset", "body", "dom", "state", "panel", "filtered", "delivery", "alter", "intent", "interaction")
                or r.get("channel") in ("browser", "controlled")), "late-directory-events")
    frames = rows(events, "attached")
    require(len(frames) == (0 if n in (11, 24) else len(docs)), "missing-directory-section")
    bodies = {r["request"]: r for r in rows(events, "body")}
    for i, f in enumerate(frames):
        request = f["request"]
        require(f["path"] == "/settings" and request in bodies and docs[i]["seq"] < request
                and bodies[request]["seq"] < f["seq"] and responses[request]["path"] == a.CONFIGS
                and responses[request]["status"] == 200 and same_config(bodies[request]["body"], data[i],
                                                                       readback=n == 210 and i == 1),
                "wrong-directory-section")
    _check_browser_calls(browser, n)
    _check_trace(browser, n, result["trace"])
    actions = walk(events, p, cat, data, frames[0]["seq"] if frames else pauses[1]["seq"], location["seq"])
    stages(events, actions)
    if n == 2:
        entry_identity(events)
        redacted = one(events, "redacted")
        require(redacted == events[-2] and redacted["status"] == 0
                and canonical(redacted["data"]) == canonical(a.entry_data(events))
                and db[1]["seq"] < direct[2]["seq"] < direct[3]["seq"]
                < responses[direct[3]["seq"]]["seq"] < context["seq"], "wrong-entry-redaction")
    if n == 11:
        require(all(r["input_type"] in ("focusin", "focusout") for r in rows(events, "dom")),
                "unexpected-cold-interaction")
    if n == 12:
        require(all(doc in stage and frame in stage for doc, frame, stage in
                    zip(docs[1:], frames[1:], actions["enter"])), "wrong-switched-readback")
    if n == 24:
        # No await in the permission loop. Browser traffic may overlap
        # these reads, but its callbacks cannot split this synchronous run.
        batch = direct[1:]
        require(all(r in actions["permissions"][0] for r in batch), "unobserved-permissions")
        _permission_batch(batch, responses)
    if n == 210:
        refresh = one(events, "refresh")
        _save_progress(events, responses, cat, data[0], result["vector"])
        reload = actions["reload"][0]
        revisits = [e for e in reload if e.get("point") == "revisit"]
        refreshed = next(e for e in reload if e.get("point") == "after-refresh")
        require(refresh in reload and refresh["path"] == navigation["path"] == ui.SETTINGS
                and refresh["seq"] < revisits[0]["seq"] < docs[1]["seq"] <
                responses[docs[1]["seq"]]["seq"] < revisits[1]["seq"] < frames[1]["seq"]
                < refreshed["seq"] < location["seq"]
                and refreshed["state"]["address"] == frames[1]["path"] == location["path"] == docs[1]["path"]
                and requests_refresh_get(browser, frames[1]), "wrong-directory-refresh")
        saved = one(events, "put-response")
        # commit() records the completed PUT, then reads identity (including
        # principal), configuration and DB before yielding to finish_bodies.
        require(db[1]["seq"] < direct[2]["seq"] < responses[direct[2]["seq"]]["seq"] < context["seq"]
                and direct[-2] in actions["notifications"][0]
                and frames[1] in actions["reload"][0] and docs[1] in actions["reload"][0]
                and all(r in actions["save"][0] for r in direct[3:5])
                and saved["status"] == 200 and saved["seq"] + 1 == direct[3]["seq"]
                and responses[direct[3]["seq"]]["seq"] + 2 == direct[4]["seq"]
                and responses[direct[4]["seq"]]["seq"] + 1 == db[2]["seq"]
                and same_config(saved["body"], data[1], readback=True),
                "wrong-directory-save")
    return actions


def requests_refresh_get(browser, frame):
    return any(r["seq"] == frame["request"] and r["method"] == "GET"
               and r["path"] == a.CONFIGS and not r["query"] for r in browser)


def history(events, params, *, incomplete=False):
    """No extra scheduled samples. Require every interval and every passive batch in order."""
    monitored = params.get("race") in ("page", "search") and len(params["order"]) == 2
    names = (["pending-1", "issue-1", "issued", *("release-"+str(i) for i in params["order"]),
              "settled", "deliver"] if monitored else [])
    cursor = slot = stamp = 0
    for row in events:
        if row["event"] not in ("view", "state", "panel"):
            continue
        state = row["state"]
        item = state["signals"]["watch"]
        if row.get("point", row.get("name")) not in names:
            require(item is None, "foreign-directory-watch")
            continue
        fields(item, "slot cursor at changes truncated cut")
        require(slot < len(names) and names[slot] == row.get("point", row.get("name"))
                and all(type(item[k]) is int for k in ("slot", "cursor", "at"))
                and item["slot"] == slot and item["truncated"] is False
                and type(item["changes"]) is list, "wrong-directory-watch")
        cut = item["cut"]
        if names[slot].startswith("release-"):
            require(type(cut) is list and len(cut) == 3 and all(type(v) is int for v in cut)
                    and cut[0] == int(names[slot][8:]) and cursor <= cut[1] <= item["cursor"]
                    and stamp <= cut[2] <= item["at"], "missing-directory-release-cut")
        else:
            require(cut is None, "foreign-directory-release-cut")
        for change in item["changes"]:
            fields(change, "ordinal at cause removed state")
            cursor += 1
            require(type(change["ordinal"]) is int and change["ordinal"] == cursor
                    and type(change["at"]) is int and change["at"] >= stamp
                    and (cut is None or (change["at"] <= cut[2] if cursor <= cut[1] else change["at"] >= cut[2]))
                    and change["cause"] in ("mutation", "scroll")
                    and type(change["removed"]) is list
                    and all(type(k) is str and k.startswith(ui.PICKER+"option-") for k in change["removed"])
                    and (not change["removed"] or change["cause"] == "mutation"),
                    "wrong-directory-change")
            stamp = change["at"]
            sub = change["state"]
            shape(sub, params)
            require(sub["signals"]["watch"] is None and sub["address"] == state["address"],
                    "foreign-directory-change")
        require(item["cursor"] == cursor and item["at"] >= stamp, "incomplete-directory-watch")
        slot, stamp = slot+1, item["at"]
    require(incomplete or slot == len(names), "missing-directory-watch")


def observation(events, probe, params, cat, requests, responses, result):
    n = params["number"]
    direct = [r for r in requests.values() if r["channel"] == "api"]
    browser = [r for r in requests.values() if r["channel"] == "browser"]
    db, data = db_frames(events, n, cat)
    inline(events, params, cat, direct, responses, data)
    if probe == "api.matrix":
        matrix(events, cat, direct, responses, db, data, result)
        _sequence(events, params, cat, data[0]["source"], interrupted=False)
        return
    actions = session(events, params, cat, direct, browser, responses, result, db, data)
    _sequence(events, params, cat, data[0]["source"], interrupted=False)
    response_window(events, params, cat, requests, responses, data[0]["source"], actions)
    for view in rows(events, "state"):
        shape(view["state"], params)
    history(events, params)
    if params.get("race") == "candidate":
        require([r["seq"] for r in browser if r["path"] == a.CANDIDATES] ==
                [r["request"] for r in rows(events, "upstream")], "unattributed-candidate-request")
        inspections(events, params, cat, actions["deliver"][0], data[0])
    require(canonical(result["vector"]) == canonical(a.project_capture(events, params)), "changed-directory-vector")
