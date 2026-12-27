"""Evidence completeness only. Whether the observed behavior is correct belongs to the oracle."""
import json
from math import isfinite
from urllib.parse import parse_qs, urlencode

from delivery.common import (Blocked, canonical, decode, digest, fingerprint, invalid_number, require, sha256,
                             unique_object)

from .browser import application_path, deployed_asset, permit_put, race_path, tracked_query
from .matrix import READS, WRITES, parameters
from .probe import (BASE, CANDIDATES, CONFIGS, HTTP_CLOCK, LEGACY, ME, NOTIFY, OPTIONS, READY, VERSION, Catalog,
                    Directory, body_fact, browser_reply, compact_db, config_data, disabled_notice, option_data)
from .relay import reply_body


DIRECT_LIMIT = 4 * 1024 * 1024  # probe.call reads one extra byte before emitting any response.
_BODY = {"size", "sha", "body"}
_BROWSER_PAYLOAD = {
    "alter": _BODY | {"index", "status", "kind_name", "diagnostic"},
    "body": _BODY, "upstream": _BODY | {"index", "status"},
    "write-upstream": _BODY | {"status"}, "put-response": _BODY | {"status"},
    "source-read": {"document", "parent", "release", "index", "position", "source", "department", "resource"},
    "source-upstream": _BODY | {"status"},
    "injection": {"index", "fault"}, "delivery": {"index", "failed"}, "release": {"index", "sha"},
}


def coordinate_number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def event_row(line):
    """Decode a Capture line, never an order, response frame or HTTP body.

    Playwright returns numbers for the bounding box. The driver divides by
    two even for an integral center. Count numeric tokens, not distinct values:
    a float elsewhere cannot borrow an equal coordinate in this same row.
    """
    count = 0

    def coordinate(token):
        nonlocal count
        value = float(token)
        require(isfinite(value), "invalid-json-number")
        count += 1
        return value

    row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_object,
                     parse_float=coordinate, parse_constant=invalid_number)
    if count:
        require(type(row) is dict and (row.get("event") == "pointer" or
                row.get("event") == "dom" and row.get("input_type") in ("pointerdown", "wheel")),
                "invalid-json-number")
        allowed = [row.get("x"), row.get("y")]
        if row["event"] == "pointer" and type(row.get("box")) is dict:
            allowed.extend(row["box"].get(k) for k in ("x", "y", "width", "height"))
        require(count == sum(type(x) is float for x in allowed), "invalid-json-number")
    return row


def control_reference(value):
    """interactions.ref retains the nearest test id only for these prefixes."""
    return value is None or type(value) is str and value.startswith((
        "admin-department-picker", "quota-reset-department", "quota-reset-approver", "quota-reset-save"))


def control_fields(row, *, detailed):
    """The same listener writes both projections, including during cleanup."""
    kind = row.get("input_type")
    keys = {"event", "seq", "us", "input_type", "key", "target", "trusted", "at_us", "next", "pointer"}
    if detailed:
        keys.update(("node", "detail", "tag", "role", "related", "related_tag", "page_ms", "value"))
    if kind in ("pointerdown", "wheel"):
        keys.update(("x", "y"))
        require(all(coordinate_number(row.get(k)) for k in ("x", "y")), "wrong-directory-input")
    if kind == "wheel":
        keys.update(("delta", "mode"))
        require(detailed and type(row.get("delta")) is type(row.get("mode")) is int, "wrong-directory-input")
    require(row.keys() == keys and kind in ("focusin", "focusout", "pointerdown", "touchstart", "keydown",
                                            "click", "input", "wheel")
            and type(row["trusted"]) is type(row["next"]) is bool
            and type(row["at_us"]) is int and row["at_us"] >= 0
            and (row["pointer"] is None or type(row["pointer"]) is str and row["pointer"] != "")
            and control_reference(row["target"]), "wrong-directory-input")
    # The listener filters before enqueueing. A related element, next button
    # or trusted event cannot stand in for either of the two retained fields.
    require(row["target"] is not None or row["key"] is not None or kind == "pointerdown"
            or detailed and kind in ("focusin", "focusout", "touchstart", "click"), "wrong-directory-input")


def _page_events(probe, params):
    kinds = {"wait", "resume", "asset", "body", "dom", "filtered", "state"}
    if "number" in params:
        kinds.update(("action", "view", "attached", "location", "closed"))
        if params["number"] in (4, 216):
            kinds.add("pointer")
        if params["number"] == 2:
            kinds.add("redacted")
        if "variants" in params:
            kinds.update(("upstream", "alter", "release", "delivery"))
            if params["race"] == "candidate":
                kinds.update(("panel", "source-read", "source-upstream"))
        if probe == "browser.save":
            kinds.update(("refresh", "intent", "interaction", "write-upstream", "put-response"))
        return kinds
    if probe == "browser.focus":
        kinds.add("supplement")
    if probe in WRITES:
        kinds.add("refresh")
    if probe == "browser.save":
        kinds.update(("intent", "interaction", "write-upstream", "put-response"))
    if probe in ("browser.race", "browser.reorder", "browser.aba") or (
            probe == "browser.save" and params.get("sequence") == "late-source"):
        kinds.update(("upstream", "release"))
    if probe == "browser.race":
        kinds.add("delivery")
        if params.get("abort") is not None:
            kinds.add("injection")
    return kinds


def _interior(events, probe, params):
    """Only probe.execute emits begin/end. No driver can start or finish a second request."""
    require(probe == "setup-login" or probe in READS or probe in WRITES, "unknown-isolated-probe")
    allowed = {"service", "response", "error"}
    if "number" in params:
        allowed.update(("principal", "database-request", "database-response"))
        if probe.startswith("browser."):
            allowed.update(("network-check", "context"))
        if probe in ("browser.save", "browser.deny"):
            allowed.add("notification")
        if params["number"] in (3, 4):
            allowed.add("clock")
    if probe == "setup-login":
        allowed.update(("login-intent", "identity"))
    elif probe.startswith("browser."):
        allowed.update(("database-request", "database-response", "navigate"))
    navigated = False
    for row in events[1:-1]:
        kind = row["event"]
        require(kind in allowed and not {"probe", "dataset", "first_error", "result"} & row.keys(),
                "wrong-isolated-frame")
        # Browser interaction events have a keyboard key, not a receipt identity.
        if "key" in row:
            require(kind == "dom" and row["key"] in
                    (None, "Enter", "Tab", "Escape", "ArrowDown", "ArrowUp", "Home", "End"),
                    "wrong-isolated-frame")
        if kind == "navigate":
            navigated = True
            allowed.remove("navigate")
            allowed.update(_page_events(probe, params))
        if row.get("channel") in ("browser", "controlled"):
            require(navigated, "wrong-isolated-frame")
        if kind in ("wait", "resume"):
            point = row.get("point")
            if point in ("ready", "done", "render", "settle"):
                require(probe == "browser.race" or "variants" in params, "wrong-isolated-frame")
            if point == "before-delivery":
                require(probe in ("browser.reorder", "browser.aba") or
                        probe == "browser.save" and params.get("sequence") == "late-source", "wrong-isolated-frame")


def _controlled_path(probe, params):
    if probe == "browser.race" or "variants" in params:
        return race_path(params["race"])
    if probe == "browser.save" and params.get("sequence") == "late-source":
        return CONFIGS
    return {"browser.aba": CANDIDATES, "browser.reorder": OPTIONS}.get(probe)


def _service_allowed(row, probe, numbered=False):
    channel, path, method = row.get("channel"), row.get("path"), row.get("method")
    if channel == "browser":
        keys = {"event", "seq", "us", "channel", "method", "path", "query", "body"}
        if numbered:
            keys.add("query_keys")
            if path in ("/settings", "/admin/users"):
                keys.add("document")
            if row.keys() != keys:
                return False
        return (probe.startswith("browser.") and application_path(path) and row.keys() <= keys
                and (method == "GET" and row.get("body") is None
                     or method == "PUT" and probe == "browser.save" and path == CONFIGS))
    if row.keys() != {"event", "seq", "us", "channel", "method", "path"}:
        return False
    if channel == "relay":
        return probe.startswith("browser.") and row["seq"] == 2 and method == "GET" and path == "/health"
    if channel != "api" or type(path) is not str:
        return False
    if method == "POST":
        return probe == "setup-login" and path == BASE + "/auth/login"
    allowed = {ME, CONFIGS, OPTIONS, CANDIDATES}
    if numbered:
        allowed.update((NOTIFY, LEGACY, VERSION, READY))
    return method == "GET" and path.split("?")[0] in allowed


def _browser_event(row, request, prior, controlled_path, params):
    """Validate a prefix of one Playwright exchange. Other requests can complete out of order."""
    kind, path = row["event"], request["path"]
    reply, source = prior.get("response"), prior.get("upstream")
    delivered = prior.get("alter", source)
    require("network" not in prior or kind == "delivery", "conflicting-network-failure")
    if kind == "response":
        require(row.keys() == {"event", "seq", "us", "request", "status", "path", "channel"}
                and row["path"] == path and row["channel"] == ("controlled" if source else "browser")
                and (not source or "release" in prior and row["status"] == delivered["status"])
                and ("source-read" not in prior or "source-upstream" in prior
                     and prior["source-upstream"]["status"] == row["status"] == 200),
                "wrong-browser-response")
        return
    if kind == "asset":
        require(row.keys() == {"event", "seq", "us", "request", "path", "size", "sha"}
                and reply and deployed_asset(path) and row["path"] == path and reply["status"] == 200
                and type(row["size"]) is int and row["size"] > 0 and digest(row["sha"]),
                "invalid-deployed-asset")
        return
    require(path in (OPTIONS, CONFIGS, CANDIDATES, LEGACY)
            and row.keys() == {"event", "seq", "us", "request"} | _BROWSER_PAYLOAD[kind], "wrong-browser-endpoint")
    if kind in ("source-read", "source-upstream"):
        require(path == CONFIGS and request["method"] == "GET" and not request["query"]
                and not reply and (kind == "source-read" or "source-read" in prior), "wrong-source-exchange")
    elif kind == "body":
        origin = delivered or prior.get("write-upstream") or prior.get("source-upstream")
        require(reply and "failure" not in prior and (not origin or row["sha"] == origin["sha"]), "changed-browser-body")
    elif kind in ("write-upstream", "put-response"):
        require(request["method"] == "PUT" and (kind == "write-upstream" and not reply
                or kind == "put-response" and reply and "write-upstream" in prior
                and row["sha"] == prior["write-upstream"]["sha"] and row["status"] == reply["status"]),
                "wrong-write-response")
    else:
        require(request["method"] == "GET" and path == controlled_path
                and type(row.get("index")) is int, "wrong-controlled-request")
        if kind == "upstream":
            require(not reply, "late-probe-upstream")
        elif kind == "alter":
            require("variants" in params and source and not reply and "release" not in prior
                    and 0 <= row["index"] < len(params["variants"]) and source["index"] == row["index"]
                    and params["variants"][row["index"]] == row["kind_name"] != "real",
                    "unauthorized-controlled-response")
        elif kind in ("release", "injection"):
            require(source and not reply and not {"release", "injection"} & prior.keys()
                    and source["index"] == row["index"]
                    and (kind == "injection" or row.get("sha") == delivered["sha"]), "changed-isolated-release")
        elif kind == "delivery":
            # Check the owner here. The window checks adjacency at its
            # delivery step, after establishing which step was reached.
            require(type(row.get("failed")) is bool and (not source or source["index"] == row["index"])
                    and ("network" in prior if row["failed"] else
                         source and "body" in prior and "failure" not in prior), "wrong-client-delivery")


def _network_error(row, events, requests, linked, aborted, complete):
    """requestfailed belongs to a routed request or an explicitly recorded local abort."""
    rid = row.get("request")
    require(row.keys() == {"seq", "us", "event", "failure", "request"}
            and type(rid) is int and (rid in requests or rid in aborted), "orphan-network-failure")
    if rid in aborted:
        aborted.remove(rid)
        return
    prior = linked[rid]
    require(requests[rid]["channel"] == "browser"
            and not {"network", "body", "asset", "delivery", "put-response"} & prior.keys(),
            "conflicting-network-failure")
    if complete:
        # A normal request failure cannot also prove successful delivery. Only a frozen
        # abort can finish a window with a failed receipt. Other failures remain diagnostic.
        sent = prior.get("injection")
        following = events[row["seq"]]
        require(sent and following["event"] == "delivery" and following.get("failed") is True
                and following.get("request") == rid and following.get("index") == sent["index"],
                "wrong-network-failure")
    prior["network"] = row


def _browser_errors(events):
    """Inner handler entries, excluding HTTP, callback and execute() errors."""
    return (r for r in events[1:-2] if r["event"] == "error" and "request" not in r
            and "failure" in r and r["failure"] != "page-error")


def browser_failure(events):
    return next((r["seq"] for r in _browser_errors(events)), None)


def control_batch(interval):
    # One evaluate may suspend. Once it returns there is no await between
    # the entries spliced from the listener, including focus events.
    batch = [r for r in interval if r["event"] == "dom"]
    require(not batch or batch[0]["seq"] + len(batch) - 1 == batch[-1]["seq"], "split-control-read")
    return batch


def _exercise_writes(events, probe, handler):
    """Synchronous runs in exercise(), which has no numbered action plan."""
    def database(op):
        return [("database-request", op), ("database-response", op)]

    # Each API call is one inline request/reply pair. A failed call can
    # stop this turn, with any HTTP error logged before the handler.
    identity = [("api", ME), ("api", CONFIGS)]
    if probe == "browser.source":
        plans = {"draft": database("switch") + identity, "source-change": database("restore")}
    else:
        plans = {"put-response": identity + database("read")}
    for row in events:
        if row["seq"] == handler:
            break
        # The same Traffic.route also handles the supplemental save. Its
        # check and dispatch are synchronous on either side of the wait.
        click = row["event"] == "interaction"
        resumed = row["event"] == "resume" and row.get("point") == "save-source"
        if (click or resumed) and row["seq"] + 1 != handler:
            following = events[row["seq"]]
            require(following["event"] == "service" and following["channel"] == "browser"
                    and following["path"] == CONFIGS and not following.get("query")
                    and following["method"] == ("GET" if click else "PUT")
                    or resumed and following["event"] == "error" and following.get("reason") == "changed-save-source",
                    "missing-save-source" if click else "changed-save-source")
        point = row.get("point") if row["event"] == "state" else row["event"]
        if point not in plans:
            continue
        pos = row["seq"]
        for kind, target in plans[point]:
            if pos+1 == handler:
                break
            require(pos < len(events), "interrupted-browser-step")
            item = events[pos]
            if kind == "api":
                require(item["event"] == "service" and item["channel"] == kind and item["path"] == target,
                        "interrupted-browser-step")
                if pos+2 == handler:
                    break
                # _direct_reply already checked the immediate response.
                reply = events[pos+1]
                require(reply["event"] == "response" and reply["request"] == item["seq"],
                        "wrong-direct-response")
                pos += 2 + (reply["status"] >= 400)
                if reply["status"] != 200:
                    require(pos+1 == handler, "wrong-direct-response")
                    break
            else:
                require(item["event"] == kind and item.get("operation") == target, "wrong-database-read")
                pos += 1


def _step_boundaries(events, probe, params):
    """Immediate main-task edges. Entering a wait is itself synchronous.

    Each edge constrains both ends: seeing the right end proves its
    predecessor, and a cut after the left end cannot have yielded to a
    callback before the inner handler. Cleanup starts a different turn.
    """
    numbered = "number" in params
    handler = browser_failure(events)
    outgoing, incoming = {}, {}

    def edge(left, right, *, reverse=True):
        outgoing[left] = right
        if reverse:
            incoming.setdefault(right, set()).add(left)

    if not numbered or params["number"] in (11, 24):
        edge("navigate", ("wait", "navigate"))
    edge(("state", "cold-entry"), ("wait", "cold-readback"))
    if numbered:
        if params["number"] in (3, 4):
            edge("clock", "navigate")
        edge("location", ("wait", "complete"))
    else:
        # The supplemental driver has no Session action loop. The modern
        # open/page paths can await again after their last snapshot.
        edge(("state", "immediate"), ("wait", "focus-settle"))
        for page in range(2, 6):
            edge(("state", "page-" + str(page)), ("wait", "page", page+1))
        final = {
            "browser.cold": ("cold-resolved",), "browser.deny": ("permission",),
            "browser.race": ("settled",), "browser.focus": ("settled",),
            "browser.restore": ("restored",), "browser.source": ("source-restored",),
            "browser.save": ("after-refresh",), "browser.search": ("external-id", "legacy-by_id"),
            "browser.open": ("legacy-open",), "browser.page": ("legacy-beyond_first_page",),
        }
        for point in final.get(probe, ()):
            edge(("state", point), ("wait", "complete"), reverse=probe not in ("browser.open", "browser.page"))
    if probe == "browser.race" or "variants" in params:
        order = params["order"]
        if not numbered and params["race"] == "cold":
            edge(("state", "open"), ("wait", "ready", 0))
        # Session can suspend on history.evaluate before a send. Candidate
        # release frames may instead lead to real operations in inspect().
        watch = numbered and params["race"] in ("page", "search") and len(order) > 1
        edge(("resume", "done"), ("wait", "render"))
        if not watch:
            edge(("state", "issued"), ("wait", "done", order[0]))
        if not numbered or params["race"] != "candidate":
            for i, index in enumerate(order):
                if i+1 == len(order):
                    edge(("state", "release-"+str(index)), ("wait", "settle"))
                elif not watch:
                    edge(("state", "release-"+str(index)), ("wait", "done", order[i+1]))

    def marker(row):
        kind = row["event"]
        if kind not in ("wait", "resume", "state"):
            return kind
        point = row.get("point")
        require(type(point) is str, "interrupted-browser-step")
        if kind == "wait" and point in ("ready", "done", "page"):
            require(type(row.get("index")) is int, "interrupted-browser-step")
            return kind, point, row["index"]
        return kind, point

    # The bare transport examples have no measured page or required
    # navigation/completion waits. Every observed wait still binds its source.
    measured = numbered or events[0].get("dataset") or handler
    prior = None
    for row in events:
        if row["seq"] == handler:
            break
        current = marker(row)
        if current in incoming:
            require(prior in incoming[current], "interrupted-browser-step")
        if measured and prior in outgoing:
            require(current == outgoing[prior], "interrupted-browser-step")
        if current == "location":
            require(prior == "view", "interrupted-browser-step")
        prior = current
    if measured and not numbered and probe in WRITES:
        _exercise_writes(events, probe, handler)


def _exercise_reads(events, probe):
    """The unnumbered exercise only reads at results() and exception cleanup."""
    slot = None
    installed = False
    seen = set()
    handler = browser_failure(events)
    for row in events:
        kind, point = row["event"], row.get("point")
        if row["seq"] == handler:
            slot = "cleanup"
        elif kind == "resume" and point == "navigate":
            installed = True
        elif kind == "resume" and point == "complete":
            slot = "results"
        elif (probe == "browser.source" and kind == "database-response" and row.get("operation") == "restore"
              or probe == "browser.save" and kind == "state" and point == "after-save"):
            slot = "before-refresh"
        elif kind == "refresh":
            slot = None
        elif kind == "dom":
            require(slot and installed, "unexpected-control-read")
            if events[row["seq"]-2]["event"] != "dom":
                require(slot not in seen, "split-control-read")
                seen.add(slot)
            control_fields(row, detailed=False)


def returned_calls(events):
    """Synchronous reads known to have passed json.loads, even on an interrupted trace."""
    if "failure" not in events[-2] or events[-2]["event"] != "error":
        return None  # Normal completion requires all of them.
    # browser() may log a second error and drain callbacks. Session.run()
    # can restore a source in finally. Neither proves the failed call returned.
    progress, returned = False, set()
    handler = browser_failure(events) or len(events)
    probe = events[0].get("probe", "")
    for row in reversed(events):
        kind = row["event"]
        if (kind in ("network-check", "identity", "principal", "notification", "context", "navigate",
                     "action", "view", "location", "closed", "refresh", "login-intent")
                or kind == "database-request" and row.get("operation") != "restore"
                or kind == "dom" and row["seq"] < handler):
            progress = True
        elif kind == "alter" and type(row.get("diagnostic")) is int:
            returned.add(row["diagnostic"])
        elif kind == "service" and row.get("channel") in ("api", "relay"):
            # An independent diagnostic runs inside a held route. Only its
            # own transformation proves that it resumed, not the main action.
            if (type(probe) is str and probe.startswith("browser.") and probe != "browser.deny"
                    and type(row.get("path")) is str and row["path"].split("?")[0] == CANDIDATES):
                continue
            if progress:
                returned.add(row["seq"])
            progress = True
    return returned


def direct_sizes(events, end, parsed):
    """Possible raw lengths of a synchronous response ending at 1-based seq end."""
    request, reply, following = events[end-2:end+1]
    path = request["path"]
    minimum = int(parsed)  # Even a scalar JSON value needs a byte.
    if path == ME and following["event"] == "principal":
        role, user = following.get("role"), following.get("user")
        require(reply["status"] == 200 and role in ("admin", "user") and type(user) is int,
                "wrong-directory-actor")
        # account() inserts the same ASCII dataset key in both strings.
        name = Directory(None).account("admin" if role == "admin" else "a")
        data = dict(username=name, email=name+"@example.com", role=role, id=user)
        dataset = events[0].get("dataset")
        require(type(dataset) is str, "wrong-directory-actor")
        minimum = len(canonical(dict(data=data))) + 2 * len(dataset)
    if path == NOTIFY and following["event"] == "notification":
        require(reply["status"] == 200 and following.get("request") == request["seq"],
                "wrong-notification-read")
        encoded = canonical(dict(code=200, data=following.get("settings")))
        try:
            disabled_notice(encoded)
        except (KeyError, TypeError, RuntimeError):
            raise Blocked("wrong-notification-read") from None
        minimum = len(encoded)
    # The loopback forwarder strips transfer framing. HTTPConnection reads
    # no payload for these statuses, even if a length header was present.
    maximum = 0 if reply["status"] in (204, 304) else DIRECT_LIMIT
    if "size" in reply:
        size = reply["size"]
        require(type(size) is int and minimum <= size <= maximum, "wrong-direct-size")
        return range(size, size+1)
    return range(minimum, maximum+1)


def response_json(body):
    """Replay a byte consumer of body_fact, retaining the strict key and number rules."""
    return json.loads(body.encode("utf-8"), object_pairs_hook=unique_object,
                      parse_float=invalid_number, parse_constant=invalid_number)


def _direct_reply(row, request, raw, events, parsed, numbered):
    """Check the inline response and return whether call() could have returned a value."""
    keys = {"event", "seq", "us", "request", "status"}
    relay = request["channel"] == "relay"
    if request["path"] not in (ME, BASE + "/auth/login"):
        keys.update(("size", "sha"))
    if raw is not None:
        keys.add("body")
    require(row["event"] == "response" and row.keys() == keys
            and row["seq"] == request["seq"] + 1, "wrong-direct-response")
    direct_sizes(events, row["seq"], parsed)
    if "size" in row and raw is None:
        require((row["size"] == 0) == (digest(row["sha"]) == sha256(b"")), "wrong-direct-size")
    if parsed and numbered:
        if request["path"] == NOTIFY and row["status"] == 200:
            require(events[row["seq"]]["event"] == "notification", "wrong-notification-read")
        if request["path"] == ME:
            actor = events[row["seq"]]
            role = "user" if events[0]["probe"] == "browser.deny" else "admin"
            require(row["status"] == 200 and actor["event"] == "principal" and actor.get("role") == role,
                    "wrong-directory-actor")
        if request["path"] in (VERSION, READY):
            require(row["status"] == 200, "unconfirmed-directory-api")
    if raw is not None:
        # Match json.loads(raw), including JSON whitespace and byte encodings.
        # The stricter event decoder and the browser callback have different inputs.
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            require(not parsed, "invalid-direct-json")
            return False
        if parsed and numbered and request["path"] == CONFIGS and events[0]["probe"] != "browser.deny":
            # configs() consumes the fields before the caller can continue, even
            # if a later request never returns. permissions uses call() directly.
            require(row["status"] == 200, "unconfirmed-directory-api")
            try:
                config_data(payload)
            except (KeyError, TypeError):
                raise Blocked("incomplete-directory-observation") from None
    if relay and (parsed or row["status"] == 200):
        fact = body_fact("/health", reply_body(200))
        require(row["status"] == 200 and all(row[k] == v for k, v in fact.items()), "wrong-relay-response")
    return row.get("size") != 0 and row["status"] not in (204, 304)


def _failure_tail(events, end, result, params):
    """Separate execute()'s terminal error from browser() and request-scoped callbacks."""
    inner = list(_browser_errors(events))
    vector = result.get("vector")
    if "number" in params:
        require(result.keys() == {"failure", "trace", "vector"}, "wrong-probe-failure")
        if inner:
            require(any(r["event"] == "context" for r in events[:inner[0]["seq"]-1]), "wrong-probe-failure")
        else:
            # The outer handler discards the page result. Between entering
            # Session.run and completing the final wait, browser catches first.
            entered = any(r["event"] in ("clock", "navigate") for r in events)
            finished = any(r["event"] == "resume" and r.get("point") == "complete" for r in events)
            require((not entered or finished) and result["trace"] == [] and vector == {}, "wrong-probe-failure")
    if end is None:
        if not inner:
            return  # No interrupted call or browser handler is established.
        end = inner[0]["seq"] - 1
    else:
        before = events[:end]
        if not any(r["event"] == "navigate" for r in before) or any(
                r["event"] == "closed" or r["event"] == "resume" and r.get("point") == "complete" for r in before):
            # Legacy API attempts can retain a diagnostic vector. It is never compared.
            require(not inner and end == len(events)-2 and ("number" not in params
                    or result.get("trace") == [] and vector == {}), "wrong-direct-response")
            return

    # Session.run may first restore a switched source in finally. The browser
    # handler then keeps its partial result and drains outstanding callbacks.
    require(not any(r["event"] == "closed" for r in events)
            and len(inner) == 1 and inner[0]["seq"] > end and inner[0].keys() == events[-2].keys()
            and inner[0]["failure"] == result["failure"] and type(vector) is dict
            and vector.keys() == {"blocked", "put"} and type(vector["blocked"]) is list
            and type(result.get("trace")) is list, "wrong-probe-failure")
    restored = []
    for r in events[end:-2]:
        kind = r["event"]
        if kind in ("database-request", "database-response"):
            require(r["seq"] < inner[0]["seq"] and params.get("number") == 12 and r.get("operation") == "restore",
                    "wrong-direct-response")
            restored.append(kind)
        else:
            # A route already suspended on its parent or release event can
            # finish linking during cleanup. No new service can start here.
            # A broken inline call has not yielded to callbacks. The
            # handler can, however, drain the outstanding tasks afterwards.
            require(r["seq"] >= inner[0]["seq"], "wrong-direct-response")
            require(kind in ("error", "asset", "dom", "filtered", "response", "body", "delivery", "upstream",
                             "write-upstream", "source-read", "source-upstream", "alter", "release", "injection")
                    or kind in ("wait", "resume") and r.get("point") == "before-delivery",
                    "wrong-direct-response")
    if restored:
        changes = [r.get("operation") for r in events[:end] if r["event"] == "database-response"]
        require(changes[-1:] == ["switch"] and restored in (["database-request"],
                ["database-request", "database-response"]), "wrong-direct-response")


def callback_kind(path):
    """Traffic.response enqueues only these two kinds of callbacks."""
    if path in (OPTIONS, LEGACY, CONFIGS, CANDIDATES):
        return "body"
    if deployed_asset(path):
        return "asset"


def _results(linked, through, stop, *, refresh=False):
    """A later main-thread operation proves Traffic.results actually returned."""
    for prior in linked.values():
        reply = prior.get("response")
        if not reply or reply["seq"] >= stop or reply.get("channel") not in ("browser", "controlled"):
            continue
        kind = callback_kind(reply["path"])
        # Immediately before refresh, results also indexed every tracked
        # reply, including any registered during gather. Assets aren't indexed.
        if kind and (reply["seq"] <= through or refresh and kind == "body"):
            require(kind in prior and prior[kind]["seq"] < stop and "failure" not in prior,
                    "incomplete-browser-drain")


def _close(events, probe, complete, params, linked):
    """results() can drain after networkidle. No callbacks run inside the final synchronous reads."""
    if "number" not in params and probe in ("browser.save", "browser.source"):
        refresh = next((e["seq"] for e in events if e["event"] == "refresh"), None)
        if refresh:
            through = max((e["seq"] for e in events[:refresh-1] if e["event"] == "dom"
                           or e["event"] == "state" and e.get("point") == "after-save"
                           or e["event"] == "database-response" and e.get("operation") == "restore"), default=0)
            _results(linked, through, refresh, refresh=True)
    done = next((e["seq"] for e in events if e["event"] == "resume" and e.get("point") == "complete"), None)
    if done is None:
        return  # An interrupted page need not reach complete. _session requires it for site observations.
    after = next((e["seq"] for e in events[done:] if e["event"] == "database-request"
                  or e["event"] == "service" and e["channel"] == "api"), None)
    if after is None:
        require(not complete, "wrong-browser-close")
        return
    expected = [] if probe == "browser.deny" else ["service", "response"]
    expected.extend(("database-request", "database-response"))
    stop = -1 if complete else -2  # The final exception, if any, belongs to execute().
    tail = events[after-1:stop]
    if probe == "browser.entry" and tail and tail[-1]["event"] == "redacted":
        tail = tail[:-1]
    if not complete and tail and tail[-1]["event"] == "error" and "status" in tail[-1]:
        tail = tail[:-1]  # The final synchronous GET failed and logged its own HTTP error.
    require([e["event"] for e in tail] == (expected if complete else expected[:len(tail)]), "wrong-browser-close")
    if not complete and "number" not in params:
        last_control = max((r["seq"] for r in events[done:after-1] if r["event"] == "dom"), default=done)
        _results(linked, last_control, after)


def _delayed_callback(events):
    """The ordinary held GET waits once. It never enters Window.pending."""
    held = [r for r in events if r["event"] in ("upstream", "release")
            or r["event"] in ("wait", "resume") and r.get("point") == "before-delivery"]
    if not held:
        return
    # The bare transport format has no measured page or mandatory pause.
    if not events[0].get("dataset") and not any(r.get("point") == "before-delivery" for r in held):
        return
    kinds = [r["event"] for r in held]
    require(kinds in (["upstream", "wait"], ["upstream", "wait", "resume", "release"])
            and all(type(r.get("request")) is int and r["request"] == held[0]["request"] for r in held)
            and all(a["seq"] + 1 == b["seq"] for a, b in zip(held[::2], held[1::2])),
            "wrong-delayed-request")


def _held_call(request, params):
    # The diagnostic is synchronous inside a route callback. Its caller is
    # separate from Session.run, which can still enter (and time out in) wait.
    return ("variants" in params and request["channel"] == "api"
            and request["path"].split("?")[0] == CANDIDATES)


def _body_callback(events, row, request, reply):
    """save_body emits the original before its byte consumer, with no await between them."""
    try:
        browser_reply(request["path"], request["method"], reply["status"], row["body"].encode())
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        following = events[row["seq"]]
        require(following["event"] == "error" and following.get("request") == request["seq"]
                and following.get("failure") == type(exc).__name__, "wrong-browser-callback")
        return False
    return True


def _route_error(row, requests, linked):
    """Only aborts before service registration can own a later requestfailed by their own seq."""
    reason = row["reason"]
    if "request" not in row:
        require(row.keys() == {"seq", "us", "event", "reason"} and reason in (
            "blocked-non-local", "blocked-non-application", "blocked-write", "unexpected-query",
            "unexpected-navigation", "extra-candidate", "observation-request", "unattributed-source",
            "unknown-failure-source", "invalid-failure-source", "changed-failure-source",
            "unattributed-write", "changed-save-source"), "wrong-probe-failure")
        return True
    rid = row["request"]
    require(row.keys() == {"seq", "us", "event", "reason", "request"}
            and (type(rid) is int and requests.get(rid, {}).get("channel") == "browser"
                 or rid is None and reason == "unattributed-response")
            and reason in ("write-redirect", "unattributed-upstream", "unattributed-response"),
            "wrong-probe-failure")
    if reason == "write-redirect":
        prior = linked[rid].get("write-upstream")
        require(prior and prior["seq"]+1 == row["seq"] and 300 <= prior["status"] < 400,
                "wrong-write-response")
    return False


def _requests(events, params, result):
    requests, responses, linked = {}, {}, {}
    probe = events[0]["probe"]
    complete = "failure" not in result
    # Completed supplemental pages replay browser_reply in _page.
    check_callbacks = "number" in params or not complete and probe.startswith("browser.")
    returned = returned_calls(events) if not complete else None
    if not complete:
        require(type(result["failure"]) is str and result["failure"] and events[-2]["event"] == "error"
                and events[-2].keys() == {"seq", "us", "event", "failure"}
                and events[-2]["failure"] == result["failure"], "wrong-probe-failure")
    controlled_path = _controlled_path(probe, params)
    aborted = set()
    navigated = False
    context = False
    stopped = None
    closed = False
    for row in events:
        event = row["event"]
        if closed:
            require(event in ("end", "redacted", "database-request", "database-response")
                    or event == "service" and row.get("channel") == "api"
                    or event == "response" and row.get("channel") is None
                    or event == "error" and (row is events[-2] or "status" in row), "wrong-browser-close")
        if event == "closed":
            closed = True
        if event == "context":
            context = True
        if event == "navigate":
            navigated = True
        if event == "filtered":
            require(row.keys() == {"event", "seq", "us", "path", "method"} and row["method"] == "POST"
                    and row["path"] == "/api/v1/telemetry/web-vitals", "wrong-browser-filter")
            aborted.add(row["seq"])
        if event == "error" and "status" not in row:
            if row.get("failure") == "network":
                _network_error(row, events, requests, linked, aborted, complete)
            elif row.get("failure") == "page-error":
                require(navigated and row.keys() == {"seq", "us", "event", "failure"}, "wrong-page-error")
            else:
                # A clock install can fail inside Session.run before navigate.
                require(not complete and (navigated or row is events[-2] or context
                        and row.keys() == {"seq", "us", "event", "failure"}), "wrong-probe-failure")
                if "request" in row and "failure" in row:
                    rid = row["request"]
                    require(type(rid) is int and rid in responses and requests[rid]["channel"] == "browser"
                            and requests[rid]["path"] in (OPTIONS, LEGACY, CONFIGS, CANDIDATES)
                            and row.keys() == {"seq", "us", "event", "failure", "request"}
                            and "failure" not in linked[rid]
                            and (not check_callbacks or "body" not in linked[rid]
                                 or linked[rid].get("parse-error") is True), "wrong-probe-failure")
                    linked[rid]["failure"] = row
                elif "number" in params:
                    if "reason" in row:
                        if _route_error(row, requests, linked):
                            aborted.add(row["seq"])
                    else:
                        require(row.keys() == {"seq", "us", "event", "failure"}, "wrong-probe-failure")
                elif row.keys() == {"seq", "us", "event", "reason"}:
                    # Traffic.block aborts before dispatch. Only a failed trace can contain it.
                    aborted.add(row["seq"])
            continue
        if event == "service":
            require(_service_allowed(row, probe, "number" in params), "wrong-probe-request")
            require(stopped is None, "wrong-direct-response")
            following = events[row["seq"]]
            if row["channel"] != "browser" and (following["event"] != "response"
                    or following.get("request") != row["seq"]):
                require(not complete or row is events[-3], "wrong-direct-response")
                require(not complete, "unconfirmed-service-request")
                if not _held_call(row, params):
                    stopped = row["seq"]
            requests[row["seq"]] = row
            linked[row["seq"]] = {}
            continue
        if event not in ("response", "asset") and event not in _BROWSER_PAYLOAD:
            continue
        rid = row.get("request")
        require(type(rid) is int and rid in requests, "orphan-probe-response")
        request, prior = requests[rid], linked[rid]
        require(event not in prior, "duplicate-probe-response")
        if event in ("response", "upstream", "alter", "write-upstream", "put-response", "source-upstream"):
            require(type(row.get("status")) is int and 200 <= row["status"] <= 599, "invalid-probe-status")
        raw = None
        business = request["path"].split("?")[0] in (OPTIONS, CONFIGS, CANDIDATES, LEGACY, READY, VERSION)
        if "body" in _BROWSER_PAYLOAD.get(event, ()) or (
                event == "response" and business and request["channel"] == "api"):
            require(type(row.get("body")) is str, "missing-probe-body")
            raw = row["body"].encode()
            require(business and sha256(raw) == row.get("sha") and type(row.get("size")) is int
                    and len(raw) == row["size"], "changed-probe-body")
        else:
            require("body" not in row, "unexpected-probe-body")
        if request["channel"] == "browser":
            _browser_event(row, request, prior, controlled_path, params)
            if check_callbacks and event == "body" and not _body_callback(events, row, request, prior["response"]):
                prior["parse-error"] = True
            if "number" in params and event == "write-upstream" and 300 <= row["status"] < 400:
                redirect = events[row["seq"]]
                require(redirect["event"] == "error" and redirect.get("reason") == "write-redirect"
                        and redirect.get("request") == rid, "wrong-write-response")
            if event == "response" and request["method"] == "PUT":
                require("write-upstream" in prior and prior["write-upstream"]["status"] == row["status"]
                        and not 300 <= row["status"] < 400, "missing-write-upstream")
        elif not _direct_reply(row, request, raw, events, returned is None or rid in returned, "number" in params):
            require(not complete, "unconfirmed-service-request")
            if not _held_call(request, params):
                stopped = row["seq"] + (row["status"] >= 400)
        prior[event] = row
        if event == "response":
            responses[rid] = row
    if probe.startswith("browser.") and (complete or len(events) > 3):
        # browser() calls network() once, before authenticated(). execute() can fail even earlier.
        require(requests.get(2, {}).get("channel") == "relay"
                and (2 in responses or not complete and len(events) == 4), "missing-relay-check")
        _close(events, probe, complete, params, linked)
        if "number" not in params:
            _exercise_reads(events, probe)
    # Both call() and Traffic.response() log HTTP errors synchronously, on the original request.
    errors = [e for e in events if e["event"] == "error" and "status" in e]
    failed = [e for e in responses.values() if e["status"] >= 400]
    require(len(errors) == len(failed) and all(
        err.keys() == {"seq", "us", "event", "request", "status"}
        and err["seq"] == reply["seq"] + 1 and type(err["request"]) is int
        and err["request"] == reply["request"] and err["status"] == reply["status"]
        for err, reply in zip(errors, failed)), "wrong-http-error")
    if not complete:
        _failure_tail(events, stopped, result, params)
        if probe == "browser.race" or "variants" in params:
            _interrupted_window(events, params, requests, linked)
    if controlled_path and probe != "browser.race" and "variants" not in params:
        _delayed_callback(events)
    if complete or closed:
        for rid, request in requests.items():
            if request["channel"] != "browser":
                continue
            if closed:
                require(rid in responses or "injection" in linked[rid] and "delivery" in linked[rid],
                        "unconfirmed-browser-request")
            kind = callback_kind(request["path"])
            if kind == "asset":
                require("asset" in linked[rid], "missing-deployed-asset")
            elif kind == "body":
                if rid in responses:
                    require("body" in linked[rid] and "failure" not in linked[rid], "missing-browser-body")
                else:
                    require("injection" in linked[rid], "unconfirmed-browser-request")
    return requests, responses


def _direct_observation(probe, direct, responses, vector, catalog):
    calls = [e for e in direct if e["path"] != ME]
    require(len(calls) == 3 and all(e["method"] == "GET" for e in calls), "missing-real-api")
    if probe == "api.deny":
        require([e["path"] for e in calls] == [OPTIONS, CONFIGS, CANDIDATES], "wrong-permission-requests")
        observed = {e["path"]: responses[e["seq"]]["status"] for e in calls}
    else:
        first, request, last = calls
        require(first["path"] == last["path"] == CONFIGS
                and responses[first["seq"]]["seq"] < request["seq"]
                and responses[request["seq"]]["seq"] < last["seq"], "wrong-source-read-order")
        before, after = (config_data(response_json(responses[e["seq"]]["body"])) for e in (first, last))
        if probe in catalog.queries:
            endpoint = OPTIONS
            params = dict(page=1, page_size=20)
            params.update(catalog.queries[probe])
        else:
            require(probe in ("api.candidates", "api.unmatched"), "unknown-api-probe")
            endpoint = CANDIDATES
            params = dict(source_id=before["source"],
                          department_external_id=catalog.target if probe == "api.candidates" else catalog.other)
        require(request["path"] == endpoint + "?" + urlencode(params), "wrong-api-query")
        reply = responses[request["seq"]]
        observed = dict(params=params, status=reply["status"], unchanged=before == after,
                        result=option_data(probe, response_json(reply["body"])))
    require(canonical(vector) == canonical(observed), "unverified-api-observation")


def _release(events, params, requests, responses):
    upstream = [e for e in events if e["event"] == "upstream"]
    # Window assigns indices when the browser sends each request, before the upstream fetch completes.
    held = sorted(upstream, key=lambda e: e["request"])
    releases = [e for e in events if e["event"] in ("release", "injection")]
    altered = {e["request"]: e for e in events if e["event"] == "alter"}
    require([e["index"] for e in held] == list(range(len(params["order"])))
            and [e["index"] for e in releases] == params["order"], "incomplete-isolated-race")
    for row in releases:
        source = held[row["index"]]
        injected = row["index"] == params["abort"]
        rid = row["request"]
        delivered = altered.get(rid, source)
        expected = race_path(params["race"])
        require(source["request"] == rid and source["seq"] < row["seq"]
                and requests[rid]["channel"] == "browser" and requests[rid]["method"] == "GET"
                and requests[rid]["path"] == expected
                and (row["event"] == "injection") == injected
                and (injected or row["sha"] == delivered["sha"]), "changed-isolated-release")
        if injected:
            require(rid not in responses, "injected-response-delivered")
        else:
            require(rid in responses and responses[rid]["seq"] > row["seq"]
                    and responses[rid]["status"] == delivered["status"] and responses[rid]["channel"] == "controlled"
                    and any(e["event"] == "body" and e["seq"] > responses[rid]["seq"]
                            and e["request"] == rid and e["sha"] == delivered["sha"] for e in events),
                    "missing-isolated-delivery")
    return releases


def window_requests(events, params, requests):
    """The first eligible GETs acquire their slots before hold_response can yield."""
    start = 0 if params["race"] == "cold" else next(
        (e["seq"] for e in events if e["event"] == "state" and e.get("point") == "open"), len(events))
    target = race_path(params["race"])
    return [rid for rid, r in requests.items() if rid > start and r["channel"] == "browser"
            and r["method"] == "GET" and r["path"] == target][:len(params["order"])]


def _receipt(row, prior, rid, index, failed):
    origin = prior["event"] == "error" and prior.get("failure") == "network" if failed else prior["event"] == "body"
    require(origin and row["event"] == "delivery" and row["request"] == rid == prior.get("request")
            and row["index"] == index and row["failed"] is failed and prior["seq"] + 1 == row["seq"],
            "wrong-client-delivery")


def _interrupted_window(events, params, requests, linked):
    """Stopping may leave pending tasks. It cannot split a synchronous acknowledgement."""
    slots = window_requests(events, params, requests)
    waiting = None
    for row in events:
        kind = row["event"]
        if kind in ("upstream", "alter", "release", "injection", "delivery"):
            i = row["index"]
            require(0 <= i < len(slots) and slots[i] == row["request"], "wrong-client-delivery")
            if kind in ("release", "injection"):
                require(waiting == i and (kind == "injection") == (i == params["abort"])
                        and (kind != "injection" or row["fault"] == "abort-after-read"), "wrong-race-timeline")
        if row.get("point") == "done" and kind in ("wait", "resume"):
            i = row.get("index")
            require(type(i) is int and 0 <= i < len(slots), "wrong-race-timeline")
            if kind == "wait":
                waiting = i
            else:
                received = linked[slots[i]].get("delivery")
                require(received and received["seq"] < row["seq"] and received["failed"] is (i == params["abort"]),
                        "wrong-client-delivery")
                waiting = None
    for i, rid in enumerate(slots):
        history = linked[rid]
        if "response" in history:
            require(history["response"]["channel"] == "controlled", "wrong-race-window")
        if "alter" in history:
            require("release" in history and history["alter"]["seq"]+1 == history["release"]["seq"],
                    "changed-directory-release")
        # Either callback pops a pending slot. A read/parse exception in
        # save_body bypasses acknowledge. requestfailed can precede upstream.
        failed = "network" in history
        if failed or "body" in history and "failure" not in history:
            prior = history["network" if failed else "body"]
            _receipt(events[prior["seq"]], prior, rid, i, failed)
        else:
            require("delivery" not in history, "wrong-client-delivery")
    # A failed callback can acknowledge a slot even before the upstream
    # arrived. Only the main program stages have to form a prefix.
    _race_timeline(events, params, slots, complete=False)


def _race_steps(params, complete):
    yield "state", "open", None
    for index in range(len(params["order"])):
        yield "wait", "ready", index
        yield "resume", "ready", index
        yield "state", "pending-"+str(index), None
    yield "state", "issued", None
    for index in params["order"]:
        yield "wait", "done", index
        if complete:
            yield "injection" if index == params["abort"] else "release", None, index
            yield "delivery", None, index
        yield "resume", "done", index
        yield "wait", "render", None
        yield "resume", "render", None
        yield "state", "release-"+str(index), None
    yield "wait", "settle", None
    yield "resume", "settle", None
    yield "state", "settled", None


def _race(events, params, requests, responses):
    """Reconstruct Window.wait and the state machine in browser.race, not just the release order."""
    _release(events, params, requests, responses)
    _race_timeline(events, params, window_requests(events, params, requests), complete=True)


def _race_timeline(events, params, slots, *, complete):
    steps = _race_steps(params, complete)
    held = {e["index"]: e for e in events if e["event"] == "upstream"}
    previous = 0
    for row in events:
        kind, point, i = row["event"], row.get("point"), row.get("index")
        if kind in ("wait", "resume") and point == "complete":
            require(next(steps, None) is None, "wrong-race-timeline")
        if not (kind == "state" or point in ("ready", "done", "render", "settle")
                or complete and kind in ("release", "injection", "delivery")):
            continue
        require(next(steps, None) == (kind, point, i) and (i is None or type(i) is int)
                and (kind not in ("wait", "resume", "state") or "request" not in row), "wrong-race-timeline")
        if kind == "state" and point == "open" and complete:
            require(slots == [held[j]["request"] for j in range(len(held))], "wrong-race-window")
        if complete and kind == "state" and (point.startswith("pending-") or point == "open" and params["race"] != "cold"):
            previous = row["seq"]
        if kind == "resume" and point == "ready":
            # Both the request and fetch can precede wait. Only resume
            # proves the fetch returned.
            require(i in held and previous < held[i]["request"] < held[i]["seq"] < row["seq"], "wrong-race-ready")
        if kind == "wait" and point == "render":
            # Both drivers log wait before yielding after done. A receipt
            # need not wake done immediately, and a prefix can stop earlier.
            prior = events[row["seq"]-2]
            require(prior["event"] == "resume" and prior.get("point") == "done", "wrong-race-timeline")
        if kind == "wait" and point in ("done", "settle"):
            # Candidate inspection may add panels after a release. Its
            # last synchronous return still has to touch this wait.
            if params.get("race") == "candidate" and "number" in params:
                require(events[row["seq"]-2]["event"] in ("state", "panel"), "interrupted-browser-step")
        if kind == "injection":
            require(row["fault"] == "abort-after-read", "wrong-client-delivery")
        if kind == "delivery":
            _receipt(row, events[row["seq"]-2], slots[i], i, i == params["abort"])
    require(not complete or next(steps, None) is None, "wrong-race-timeline")


def _save(events, put, responses, vector, catalog):
    intents = [e for e in events if e["event"] == "intent"]
    clicks = [e for e in events if e["event"] == "interaction"]
    require(len(intents) == len(clicks) == 1 and intents[0]["seq"] < clicks[0]["seq"] < put["seq"]
            and intents[0]["target"] == clicks[0]["target"] == "quota-reset-save-approvers"
            and clicks[0]["action"] == "click" and clicks[0]["trusted"] is True
            and put["channel"] == "browser" and put["path"] == CONFIGS and not put["query"]
            and decode(put["body"].encode()) == vector["put"]
            and permit_put(vector["put"], vector["before"]["rows"], intents[0]["choice"], catalog),
            "unattributed-isolated-write")
    if catalog.key:
        checks = [e for e in events if e["event"] == "service" and e["method"] == "GET"
                  and e["channel"] == "browser" and e["path"] == CONFIGS and clicks[0]["seq"] < e["seq"] < put["seq"]]
        require(len(checks) == 1 and not checks[0]["query"] and checks[0]["seq"] == clicks[0]["seq"]+1,
                "missing-save-source")
        rid = checks[0]["seq"]
        observed = [e for e in events if e["event"] == "body" and e["request"] == rid]
        start, ready = _pause(events, "save-source")
        require(len(observed) == 1 and rid < start < ready == put["seq"]-1 and observed[0]["seq"] < ready
                and responses[rid]["status"] == 200
                and responses[rid]["channel"] == "browser"
                and config_data(response_json(observed[0]["body"])) == vector["before"], "changed-save-source")
    upstream = [e for e in events if e["event"] == "write-upstream"]
    reply = responses[put["seq"]]
    require(len(upstream) == 1 and upstream[0]["request"] == put["seq"]
            and put["seq"] < upstream[0]["seq"] < reply["seq"]
            and upstream[0]["status"] == reply["status"] and not 300 <= reply["status"] < 400
            and (not catalog.key or vector.get("put_status") == reply["status"]), "missing-write-upstream")
    # Require observations in order, but never decide that the response or any rows were correct.
    observed = next((e for e in events if e["event"] == "put-response" and e["seq"] > reply["seq"]
                     and e["request"] == put["seq"] and e["sha"] == upstream[0]["sha"]
                     and e["status"] == reply["status"]), None)
    require(observed, "missing-write-readback")
    read = _config_read(events, responses, observed["seq"], "api")
    if catalog.key:
        require(config_data(response_json(events[read - 1]["body"])) == vector["readback"],
                "changed-save-readback")
    def sample(e):
        value = decode(e["raw"].encode())
        return compact_db(value) if isinstance(catalog, Directory) else value
    db = next((e for e in events if e["event"] == "database-response" and e["operation"] == "read"
               and e["seq"] > read and sample(e) == vector["database"]), None)
    require(db, "missing-write-readback")
    refresh = next((e for e in events if e["event"] == "refresh" and e["seq"] > db["seq"]), None)
    require(refresh, "missing-write-readback")
    loaded = _config_read(events, responses, refresh["seq"], "browser")
    if catalog.key:
        body = next(e for e in events if e["event"] == "body" and e["request"] == events[loaded - 1]["request"])
        states = _snapshots(events, "after-save", "after-refresh")
        require(db["seq"] < states["after-save"]["seq"] < refresh["seq"] < loaded < states["after-refresh"]["seq"]
                and config_data(decode(body["body"].encode())) == vector["refresh_get"], "changed-save-readback")


def _config_read(events, responses, after, channel):
    request = next((e for e in events if e["seq"] > after and e["event"] == "service"
                    and e["channel"] == channel and e["method"] == "GET" and e["path"] == CONFIGS), None)
    require(request and request["seq"] in responses, "missing-config-read")
    response = responses[request["seq"]]
    if channel == "browser":
        require(any(e["event"] == "body" and e["seq"] > response["seq"]
                    and e["request"] == request["seq"] for e in events), "missing-config-body")
    return response["seq"]


def _source(events, responses, vector, *, measured):
    switched, restored = [e for e in events if e["event"] == "database-response" and e["operation"] != "read"]
    before, after = vector["db_before"], vector["db_after"]
    alternate = decode(switched["raw"].encode())
    require(alternate == vector["alternate"] and alternate["source"] != before["source"]
            and alternate["name"] == "Synthetic Alternate" and before["name"] == "Synthetic Directory"
            and before == decode(restored["raw"].encode()) == vector["restored"] == after,
            "unverified-source-switch")
    checked = _config_read(events, responses, switched["seq"], "api")
    if measured:
        require(config_data(response_json(events[checked - 1]["body"])) == vector["switched_get"],
                "changed-source-readback")
    changed = _config_read(events, responses, checked, "browser")
    require(changed < restored["seq"], "missing-source-readback")
    checked = _config_read(events, responses, restored["seq"], "browser")
    final = _config_read(events, responses, checked, "api")
    if measured:
        states = _snapshots(events, "draft", "source-change", "source-restored")
        refresh, = [e for e in events if e["event"] == "refresh"]
        require(states["draft"]["seq"] < switched["seq"] < changed < states["source-change"]["seq"]
                < restored["seq"] < refresh["seq"] < events[checked - 1]["request"] < checked
                < states["source-restored"]["seq"] < final
                and all(canonical(states[k]["state"]) == canonical(vector[v]) for k, v in (
                    ("draft", "draft"), ("source-change", "switched_page"), ("source-restored", "reloaded")))
                and config_data(response_json(events[final - 1]["body"])) == vector["after"],
                "changed-source-readback")


def _snapshots(events, *required):
    """Index real DOM observations without letting a repeated point replace the first."""
    rows = {}
    for row in events:
        if row["event"] == "state":
            point = row.get("point")
            require(type(point) is str and point and point not in rows
                    and type(row.get("state")) is dict, "ambiguous-browser-state")
            rows[point] = row
    require(all(point in rows for point in required), "missing-browser-state")
    return rows


def _pause(events, point, request=None):
    rows = [e for e in events if e.get("point") == point and e["event"] in ("wait", "resume")]
    require([e["event"] for e in rows] == ["wait", "resume"]
            and all(e.get("request") == request for e in rows), "wrong-probe-wait")
    return rows[0]["seq"], rows[1]["seq"]


def _delayed(events, requests, responses, probe, catalog):
    """The original GET must already be held when the specific successor(s) are sent."""
    aba = probe == "browser.aba"
    race = "candidate" if aba else "search"
    late, = _release(events, dict(race=race, order=[0], abort=None), requests, responses)
    held, = [e for e in events if e["event"] == "upstream"]
    first = requests[late["request"]]
    start, end = held["seq"], late["seq"]
    if catalog.key:
        start, end = _pause(events, "before-delivery", late["request"])
        require(_snapshots(events, "opened")["opened"]["seq"] < first["seq"] < held["seq"] < start < end
                < late["seq"], "wrong-delayed-request")
    later = [e for e in requests.values() if e["channel"] == "browser" and e["path"] == first["path"]
             and start < e["seq"] and e["seq"] in responses and responses[e["seq"]]["seq"] < end]
    require(len(later) >= (2 if aba else 1), "missing-later-requests")
    if catalog.key:
        field = "department_external_id" if aba else "q"
        require(parse_qs(first["query"]).get(field) == [catalog.target if aba else catalog.other],
                "wrong-delayed-request")
        for dept in ([catalog.other, catalog.target] if aba else [catalog.target]):
            match = next((e for e in later if e["seq"] > start and parse_qs(e["query"]).get(field) == [dept]), None)
            require(match, "wrong-delayed-request")
            start = responses[match["seq"]]["seq"]


def _picker(events, probe, params, vector):
    """Only the exercised picker can supply its snapshots. Preserve the historical select's separate path."""
    legacy = {"browser.open": [], "browser.search": ["legacy-by_name", "legacy-by_id"],
              "browser.page": ["legacy-beyond_first_page"]}
    points = _snapshots(events)
    if vector.get("legacy") is True:
        require(probe in legacy and list(points) == ["legacy-open", *legacy[probe]], "wrong-legacy-steps")
        return
    expected = ["opened"]
    if probe == "browser.search":
        expected.extend(["debounce", "same-name", "external-id"])
    elif probe == "browser.source":
        expected.extend(["draft", "source-change", "source-restored"])
    elif probe in ("browser.page", "browser.restore", "browser.mobile", "browser.keyboard", "browser.save"):
        expected.extend("page-" + str(i) for i in range(2, 7))
        if probe == "browser.restore":
            expected.append("restored")
        if probe == "browser.save":
            if params.get("sequence") == "late-source":
                expected.extend(["held-source", "before-late-source", "after-late-source"])
            expected.extend(["after-save", "after-refresh"])
    require(list(points) == expected, "wrong-picker-steps")


def _session(events, probe, path, direct, browser, responses, trace):
    """Bind browser()'s synchronous API and database samples to the same navigation and completion."""
    deny = probe == "browser.deny"
    expected = [ME] if deny else [ME, CONFIGS] + ([ME, CONFIGS] if probe in WRITES else []) + [CONFIGS]
    require([r["path"] for r in direct] == expected
            and all(responses[r["seq"]]["status"] == 200 for r in direct), "wrong-browser-api")
    db = [e for e in events if e["event"] in ("database-request", "database-response")]
    mutations = {"browser.save": ["read"], "browser.source": ["switch", "restore"]}
    operations = ["read", *mutations.get(probe, []), "read"]
    require([(e["event"], e["operation"]) for e in db] ==
            [(kind, op) for op in operations for kind in ("database-request", "database-response")]
            and all(b["seq"] == a["seq"] + 1 for a, b in zip(db[::2], db[1::2])), "wrong-database-read")
    navigation = next(e["seq"] for e in events if e["event"] == "navigate")
    start, opened = _pause(events, "navigate")
    finish, done = _pause(events, "complete")
    first = browser[0]["seq"]
    after = db[-2]["seq"] if deny else direct[-1]["seq"]
    require(responses[direct[0 if deny else 1]["seq"]]["seq"] < db[0]["seq"] < db[1]["seq"] < navigation
            and navigation < start < first < responses[first]["seq"] < opened < finish < done < after
            and browser[0]["path"] == path
            and (deny or responses[after]["seq"] < db[-2]["seq"])
            and all(opened < e["seq"] < finish for e in events if e["event"] in ("state", "refresh", "intent"))
            and all(r["seq"] < after and (r["seq"] not in responses or responses[r["seq"]]["seq"] < after)
                    for r in browser), "wrong-browser-session")
    # Direction and request order come from the route callback, never from the order bodies completed.
    tracked = [r for r in browser if r["path"] in (OPTIONS, CONFIGS, CANDIDATES, LEGACY)]
    require(len(trace) == len(tracked) and all(
        r["seq"] > responses[first]["seq"] and type(r.get("query")) is str and tracked_query(r["query"])
        and item["method"] == r["method"] and item["path"] == r["path"]
        and item["query"] == parse_qs(r["query"], keep_blank_values=probe == "browser.cold")
        for item, r in zip(trace, tracked)), "wrong-browser-trace")
    if probe in WRITES:
        refresh, = [e for e in events if e["event"] == "refresh"]
        marker = next((e for e in events if e["event"] == "put-response"), None) if probe == "browser.save" else db[3]
        reloads = [r["seq"] for r in browser if r["seq"] > refresh["seq"] and r["path"] == path]
        reads = [r["seq"] for r in tracked if r["seq"] > refresh["seq"] and r["path"] == CONFIGS]
        require(marker and opened < marker["seq"] < direct[2]["seq"] < responses[direct[3]["seq"]]["seq"]
                < db[-4]["seq"] < db[-3]["seq"] < refresh["seq"]
                and reloads and reads and responses[reloads[0]]["seq"] < reads[0]
                and refresh.get("path") == "/settings?section=organization-login", "wrong-refresh-order")


def _cold(events, browser, responses, vector):
    states = _snapshots(events, "cold-entry", "cold-resolved")
    entry, resolved = states["cold-entry"], states["cold-resolved"]
    navigation = [e["seq"] for e in events if e["event"] == "navigate"]
    documents = [e["seq"] for e in browser if e["path"] == "/admin/users"]
    reads = [e["seq"] for e in events if e["event"] == "service"
             and e["channel"] == "api" and e["path"] == CONFIGS]
    require(list(states) == ["cold-entry", "cold-resolved"] and len(navigation) == len(documents) == 1
            and navigation[0] < documents[0] < responses[documents[0]]["seq"] < entry["seq"] < resolved["seq"]
            and (not reads or reads[0] < navigation[0] and resolved["seq"] < reads[-1]),
            "wrong-cold-position")
    boundaries = [(e["event"], e["point"]) for e in events
                  if e.get("point") in ("cold-entry", "cold-readback", "cold-resolved")]
    require(boundaries == [("state", "cold-entry"), ("wait", "cold-readback"),
                           ("resume", "cold-readback"), ("state", "cold-resolved")]
            and all(e["seq"] < entry["seq"] for e in events if e.get("point") == "navigate")
            and all(e["seq"] > resolved["seq"] for e in events if e.get("point") == "complete"),
            "wrong-cold-readback")
    # A broken label is still an observation. Do not infer it from the URL or from the catalog.
    require(all("label" in row["state"] and (row["state"]["label"] is None
                or type(row["state"]["label"]) is str) for row in (entry, resolved))
            and canonical(resolved["state"]) == canonical(vector.get("cold")), "changed-cold-state")
    lookups = []
    for row in browser:
        if row["path"].split("?")[0] == OPTIONS:
            reply = responses.get(row["seq"])
            require(reply and row["method"] == "GET" and row["path"] == OPTIONS and type(row.get("query")) is str
                    and responses[documents[0]]["seq"] < row["seq"] < resolved["seq"],
                    "wrong-cold-request")
            lookups.append(parse_qs(row["query"], keep_blank_values=True))
    require(canonical(lookups) == canonical(vector.get("lookups")), "changed-cold-lookups")


def _page(events, browser, responses, path, probe, params, catalog, vector):
    """Reconstruct the site-specific observations from the checked exchanges."""
    bodies = {e["request"]: e for e in events if e["event"] == "body"}
    refresh = [e["seq"] for e in events if e["event"] == "refresh"]
    require(len(refresh) == int(probe in ("browser.save", "browser.source")), "wrong-refresh-count")
    observed_replies = []
    for row in browser:
        rid, route = row["seq"], row["path"]
        if rid in bodies:
            reply = responses[rid]
            observed_replies.append((reply["seq"], browser_reply(
                route, row["method"], reply["status"], bodies[rid]["body"].encode())))
    replies = sorted(observed_replies, key=lambda pair: pair[0])
    if refresh:
        require([r for seq, r in replies if seq < refresh[0]] == vector["before_refresh"],
                "changed-pre-refresh-replies")
    require([r for seq, r in replies if not refresh or seq > refresh[0]] == vector["responses"],
            "changed-browser-replies")
    deep = probe == "browser.cold" or params.get("race") == "cold"
    entry = path + ("?department_id=" + catalog.target if deep else
                    "?section=organization-login" if path == "/settings" else "")
    require([e["path"] for e in events if e["event"] == "navigate"] == [entry]
            and not vector["blocked"], "missing-deployed-page")
    database = [decode(e["raw"].encode()) for e in events if e["event"] == "database-response"
                and e["operation"] == "read"]
    observed = [vector["db_before"]]
    if probe == "browser.save":
        observed.append(vector["database"])
    observed.append(vector["db_after"])
    require(database == observed and (probe == "browser.save" or database[0] == database[-1]),
            "changed-browser-database")
    api_reads = [config_data(response_json(responses[e["seq"]]["body"]))
                 for e in events if e["event"] == "service" and e["channel"] == "api" and e["path"] == CONFIGS]
    expected = [] if probe == "browser.deny" else [vector["before"], vector["after"]]
    if probe in ("browser.source", "browser.save"):
        expected.insert(1, vector["switched_get" if probe == "browser.source" else "readback"])
    require(api_reads == expected, "changed-browser-source-reads")
    if probe not in ("browser.focus", "browser.race", "browser.cold", "browser.deny"):
        _picker(events, probe, params, vector)
    if probe == "browser.deny":
        states = _snapshots(events, "permission")
        require(list(states) == ["permission"] and type(vector.get("path")) is str
                and type(vector.get("approval")) is int and vector["approval"] >= 0
                and canonical(states["permission"]["state"]) == canonical(
                    dict(path=vector["path"], approval=vector["approval"])), "wrong-permission-observation")
    elif probe == "browser.restore":
        states = _snapshots(events, "restored")
        require(type(vector.get("off_page")) is bool and type(vector.get("restored")) is str
                and canonical(states["restored"]["state"]) == canonical(
                    dict(off_page=vector["off_page"], restored=vector["restored"])), "wrong-restore-observation")
    elif probe == "browser.focus":
        points = _snapshots(events, "focus-open", "immediate", "settled")
        extra = {"focus-next": ["focused-control"], "focus-click": ["focused-control"], "tab-enter": ["after-tab"]}
        inputs = [e for e in events if e["event"] == "dom" and e["trusted"] is True]
        require([e["parameters"] for e in events if e["event"] == "supplement"] == [params]
                and list(points) == ["focus-open", *extra.get(params["control"], []), "immediate", "settled"]
                and vector["control"] == params["control"] and vector["supplement"] == params.get("supplement")
                and vector["device"] == params.get("device", "touch")
                and all(canonical(points[name]["state"]) == canonical(vector[field])
                        and points[name]["state"]["width"] == params["width"]
                        for name, field in (("focus-open", "before_focus"), ("immediate", "immediate"),
                                            ("settled", "settled")))
                and inputs, "incomplete-focus-observation")
        control = params["control"]
        if control.startswith("tap-"):
            require(any(e["input_type"] == "touchstart" and (control == "tap-open" or e["next"])
                        for e in inputs), "missing-touch-event")
        elif control.startswith("tab"):
            require(any(e["input_type"] == "keydown" and e["key"] == "Tab" for e in inputs), "missing-tab-event")
        elif control in ("focus-next", "focus-click"):
            require("focused-control" in points
                    and any(e["input_type"] == "focusin" and e["next"] for e in inputs)
                    and (control != "focus-click" or any(e["input_type"] == "click" and e["next"] for e in inputs)),
                    "missing-focus-event")
    elif probe == "browser.save":
        states = _snapshots(events, "after-save", "after-refresh")
        refresh, = [e for e in events if e["event"] == "refresh"]
        require(canonical(states["after-save"]["state"]) == canonical(vector["saved_page"])
                and canonical(states["after-refresh"]["state"]) == canonical(vector["refreshed_page"])
                and states["after-save"]["seq"] < refresh["seq"] < states["after-refresh"]["seq"]
                and sum(e["event"] == "dom" and e["target"] == "quota-reset-save-approvers"
                        and e["input_type"] == "click" and e["trusted"] is True for e in events) == 1,
                "missing-page-readback")


def check_http_clock(events):
    """Only the promoted numbered wire has a guest clock on every HTTP boundary."""
    previous = 0
    for row in events:
        if row["event"] in HTTP_CLOCK or row["event"] in ("begin", "end"):
            stamp = row.get("at_ns")
            require(type(stamp) is int and 0 < stamp >= previous, "wrong-site-clock")
            previous = stamp
        else:
            require("at_ns" not in row, "wrong-site-clock")


def check_capture(raw, key, probe, params, result, *, site=None, promoted=False):
    catalog = (Directory if "number" in params else Catalog)(site)
    parameters(probe, params)
    lines = raw.splitlines(keepends=True)
    try:
        reader = event_row if probe.startswith("browser.") else decode
        events = [reader(line) for line in lines]
        require(len(events) >= 2 and all(type(e) is dict and type(e.get("event")) is str
                and canonical(e) + b"\n" == line and type(e.get("seq")) is int
                and e["seq"] == i and type(e.get("us")) is int and e["us"] >= 0
                for i, (e, line) in enumerate(zip(events, lines), 1)), "incomplete-isolated-events")
    except (ValueError, RecursionError):
        raise Blocked("incomplete-isolated-events") from None
    first, last = events[0], events[-1]
    require(first["event"] == "begin" and first.get("key") == key and first.get("probe") == probe
            and first.get("dataset", "") == catalog.key and not {"result", "first_error"} & first.keys()
            and last["event"] == "end" and last.get("result") == fingerprint(result)
            and not {"key", "probe", "dataset"} & last.keys() and "first_error" in last
            and last["first_error"] == next((e["seq"] for e in events if e["event"] == "error"), None)
            and all(x["us"] <= y["us"] for x, y in zip(events, events[1:])), "wrong-isolated-events")
    if probe == "browser.race" and site is not None and "failure" not in result:
        require([e.get("index") for e in events if e["event"] == "delivery"] == params["order"],
                "missing-client-delivery")
    if "number" in params:
        # A neutral business reader has no slot. Both collection and readback
        # know the slot and require its exact format. Keep the original bytes
        # intact for the independent ingress join and the proof digest.
        require(site and type(first.get("at_ns")) is type(last.get("at_ns")) is int
                and 0 < first["at_ns"] <= last["at_ns"], "missing-directory-site")
        require(first.keys() == {"seq", "us", "event", "probe", "key", "dataset", "at_ns"}
                and last.keys() == {"seq", "us", "event", "result", "first_error", "at_ns"},
                "wrong-isolated-events")
        timed = any("at_ns" in row for row in events[1:-1])
        if promoted is not None and any(row["event"] in HTTP_CLOCK for row in events):
            require(timed is promoted, "wrong-site-clock")
        if timed:
            check_http_clock(events)
            for row in events[1:-1]:
                row.pop("at_ns", None)
    _interior(events, probe, params)
    requests, responses = _requests(events, params, result)
    if "number" in params and probe.startswith("browser."):
        from .observations import input_documents
        input_documents(events, responses, params, incomplete="failure" in result)
    if "number" in params and "failure" in result:
        from .observations import direct_prefix
        try:
            direct_prefix(events, params, catalog, requests, responses, result)
        except (IndexError, KeyError, ValueError, AttributeError, TypeError, StopIteration, RuntimeError):
            raise Blocked("wrong-directory-api") from None
    direct = [e for e in requests.values() if e["channel"] == "api"]
    browser = [e for e in requests.values() if e["channel"] == "browser"]
    relay = [e for e in requests.values() if e["channel"] == "relay"]
    confirmed = set(responses) | {e["request"] for e in events
                                  if e["event"] in ("upstream", "write-upstream", "source-upstream")}
    puts = [e for e in requests.values() if e["method"] == "PUT"]
    counts = {name: sum(e["event"] == name for e in events)
              for name in ("service", "response", "upstream", "write-upstream", "release", "injection", "state",
                           "error", "filtered")}
    counts.update(direct=len(direct), browser=len(browser), relay=len(relay), put=len(puts),
                  ae_confirmed=sum(e["seq"] in confirmed for e in (*direct, *browser)),
                  confirmed=len(confirmed), unconfirmed=len(requests)-len(confirmed),
                  direct_confirmed=sum(e["seq"] in confirmed for e in direct),
                  browser_api_confirmed=sum(e["seq"] in confirmed and e["path"].startswith("/api/v1/")
                                            for e in browser),
                  source_reads=sum(e["path"] == CONFIGS and e["method"] == "GET" for e in requests.values()),
                  browser_config_reads=sum(e["path"] == CONFIGS and e["method"] == "GET" for e in browser),
                  api_config_reads=sum(e["path"] == CONFIGS and e["method"] == "GET" for e in direct),
                  option_queries=sum(e["path"].split("?")[0] == OPTIONS for e in requests.values()),
                  controlled=sum(e.get("channel") == "controlled" for e in responses.values()),
                  dom=sum(e["event"] == "dom" for e in events),
                  waits=sum(e["event"] == "wait" for e in events),
                  first_error=events[-1]["first_error"])
    # These are counts from this capture, independent of the frozen inventory and verdict.
    counts.update(checkpoints=0, groups=0, states=0, supplement=None, injections=0, injected_states=0)
    if "number" in params and params.get("race") == "candidate":
        from .interaction import recheck_limit
        checks = {e["request"] for e in events if e["event"] == "source-read"}
        counts.update(source_recheck_limit=recheck_limit(params), source_rechecks=len(checks),
                      source_recheck_bytes=sum(e["size"] for e in events if e["event"] == "source-upstream"),
                      source_received_bytes=sum(e["size"] for e in events
                                                if e["event"] == "body" and e["request"] in checks),
                      browser_candidates=sum(e["path"] == CANDIDATES for e in browser),
                      extra_candidate_attempts=sum(e.get("reason") == "extra-candidate"
                                                   for e in events if e["event"] == "error"))
    if "failure" in result:
        if probe.startswith("browser."):
            _step_boundaries(events, probe, params)
        return counts
    require(not counts["unconfirmed"], "unconfirmed-service-request")
    require(type(result["vector"]) is dict and type(result["trace"]) is list, "invalid-probe-result")
    if probe == "setup-login":
        roles = ["admin", "user"]
        require(not browser and not relay and not params and result == dict(vector=dict(roles=roles), trace=[])
                and [e["event"] for e in events[1:-1]] == [
                    "login-intent", "service", "response", "service", "response", "identity"] * 2
                and [e["role"] for e in events if e["event"] == "identity"] == roles
                and [e["role"] for e in events if e["event"] == "login-intent"] == roles
                and [(r["method"], r["path"]) for r in direct] == [("POST", BASE + "/auth/login"), ("GET", ME)] * 2
                and all(responses[r["seq"]]["status"] == 200 and responses[r["seq"]]["seq"] == r["seq"]+1
                        and "body" not in r for r in direct), "wrong-synthetic-login")
        return counts
    if "number" in params:
        from .observations import observation
        try:
            observation(events, probe, params, catalog, requests, responses, result)
        except (IndexError, KeyError, TypeError, ValueError, RuntimeError, AttributeError, StopIteration):
            raise Blocked("incomplete-directory-observation") from None
        if "variants" in params:
            _race(events, params, requests, responses)
        if probe == "browser.save":
            require(len(puts) == 1, "missing-write-readback")
            _save(events, puts[0], responses, result["vector"], catalog)
        if probe == "browser.cold":
            _cold(events, browser, responses, result["vector"])
        if probe == "browser.focus":
            counts["supplement"] = params["supplement"]
        else:
            counts["checkpoints"] = 1
            if probe == "browser.race":
                counts.update(groups=1, states=len(params["states"]))
        _step_boundaries(events, probe, params)
        counts.update(alterations=sum(e["event"] == "alter" for e in events))
        return counts
    require(direct and direct[0]["path"] == ME and all(e["seq"] in responses for e in direct)
            and sum(e["path"] == ME for e in direct) == 1 + int(probe in WRITES and site is not None)
            and responses[direct[0]["seq"]]["status"] == 200, "missing-real-api")
    if probe.startswith("browser."):
        path = "/admin/users" if probe == "browser.cold" or params.get("surface") == "users" else "/settings"
        served = {e["path"] for e in events if e["event"] == "asset"}
        require(path in served and any(p.startswith("/assets/") for p in served)
                and any(e["event"] == "navigate" and e["path"].split("?")[0] == path for e in events)
                and type(result["vector"].get("blocked")) is list
                and type(result["vector"].get("responses")) is list
                and not {"pass", "passed", "verdict", "approved"} & result["vector"].keys(), "missing-real-browser")
        if site is not None:
            _page(events, browser, responses, path, probe, params, catalog, result["vector"])
        if probe == "browser.cold":
            _cold(events, browser, responses, result["vector"])
        if site is not None:
            _session(events, probe, path, direct, browser, responses, result["trace"])
    else:
        require(not browser and not result["trace"]
                and all(responses[e["seq"]]["status"] == 200 for e in direct
                        if e["path"] == CONFIGS and probe != "api.deny")
                and any(e["path"].split("?")[0] in (OPTIONS, CANDIDATES) for e in direct),
                "missing-real-api")
        _direct_observation(probe, direct, responses, result["vector"], catalog)
    changes = [e["operation"] for e in events if e["event"] == "database-response" and e["operation"] != "read"]
    require(changes == (["switch", "restore"] if probe == "browser.source" else []), "wrong-source-changes")
    if changes:
        _source(events, responses, result["vector"], measured=bool(catalog.key))
    require(len(puts) == (1 if probe == "browser.save" else 0), "unexpected-isolated-write-count")
    if puts:
        _save(events, puts[0], responses, result["vector"], catalog)
    if probe == "browser.race":
        _race(events, params, requests, responses)
        states = _snapshots(events, *params["states"])
        vector = result["vector"]
        require(vector["group"] == params["group"] and canonical(vector["fault"]) == canonical(params["abort"])
                and canonical(vector["states"]) == canonical({x: states[x]["state"] for x in params["states"]}),
                "missing-race-states")
    elif probe == "browser.save" and params.get("sequence") == "late-source":
        late, = _release(events, dict(race="source", order=[0], abort=None), requests, responses)
        held, = [e for e in events if e["event"] == "upstream"]
        states = _snapshots(events, "held-source", "before-late-source", "after-late-source")
        if site is not None:
            start, end = _pause(events, "before-delivery", held["request"])
            intent, = [e for e in events if e["event"] == "intent"]
            reads = [e for e in events if e["event"] == "database-response"]
            require(held["seq"] < start < states["held-source"]["seq"] < intent["seq"]
                    and reads[1]["seq"] < states["before-late-source"]["seq"] < end < late["seq"]
                    and states["after-late-source"]["seq"] < states["after-save"]["seq"],
                    "wrong-save-release-order")
        require(held["seq"] < states["held-source"]["seq"] < puts[0]["seq"]
                and responses[puts[0]["seq"]]["seq"] < states["before-late-source"]["seq"] < late["seq"]
                and responses[late["request"]]["seq"] < states["after-late-source"]["seq"]
                and all(canonical(states[k+"-late-source"]["state"]) == canonical(result["vector"][k+"_late"])
                        for k in ("before", "after")), "wrong-save-release-order")
    elif probe in ("browser.aba", "browser.reorder"):
        _delayed(events, requests, responses, probe, catalog)
    else:
        require(not counts["upstream"] and not counts["release"] and not counts["injection"], "unexpected-injection")
    if probe.startswith("browser."):
        _step_boundaries(events, probe, params)
    if probe == "browser.focus":
        counts["supplement"] = params.get("supplement", params["control"])
    elif probe == "browser.race" and counts["injection"]:
        counts.update(injections=1, injected_states=len(result["vector"]["states"]))
    else:
        counts["checkpoints"] = 1
        if probe == "browser.race":
            counts.update(groups=1, states=len(result["vector"]["states"]))
    return counts
