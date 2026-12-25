"""Reopen the fixed input program from original exchanges. No expectations, authority or dispatch."""
import re
from urllib.parse import parse_qs, urlsplit

from delivery.common import canonical, decode, fields, require
from . import interaction as ui, probe as a
from .browser import tracked_query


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
    reply = decode(raw.encode())
    cfg = a.config_data(reply)
    # A complete same-source readback may show a stale product result. The initial configuration
    # and the independent pre-PUT source check still have to match the trusted snapshot exactly.
    return (reply["code"] == 200 and canonical(cfg["source"]) == canonical(db["source"])
            and (readback or canonical(cfg["rows"]) == canonical(db["rows"])))


def entry_identity(events, runtime=None):
    replies = {e["request"]: e for e in rows(events, "response")}
    direct = {r["path"]: decode(replies[r["seq"]]["body"].encode()) for r in rows(events, "service")
              if r["channel"] == "api" and r["path"] in (a.VERSION, a.READY)}
    version, ready = direct[a.VERSION], direct[a.READY]
    actual = version["data"]["version"]
    require(version["code"] == 200 and ready["status"] == "ready"
            and all(type(actual[k]) is str and actual[k] and actual[k] == ready["version"][k]
                    and (runtime is None or runtime[k] == actual[k]) for k in ("version", "commit"))
            and len(ready["checks"]) == 3 and {c["name"] for c in ready["checks"] if c["status"] == "up"}
            == {"database", "redis", "relay"}, "wrong-directory-runtime")


def inline(events, p, cat, direct, responses, snapshots):
    n = p["number"]
    source = snapshots[0]["source"]
    identity = rows(events, "principal")
    expected = [a.ME]
    if n == 24:
        expected += a.denied_calls(cat, source)
    else:
        expected.append(a.CONFIGS)
        if n == 1:
            expected.extend(a.matrix_calls(cat))
        elif n == 2:
            expected.extend([a.VERSION, a.READY])
        elif n == 12:
            expected += [a.lookup(cat.label(3), selected=cat.target)]*2
        elif n == 210:
            expected.extend([a.NOTIFY, a.ME, a.CONFIGS, a.NOTIFY])
        if "variants" in p:
            expected += [a.candidates(source, cat.other)] * p["variants"].count("diagnostic")
        expected.append(a.CONFIGS)
    require([r["path"] for r in direct] == expected and len(identity) == expected.count(a.ME), "wrong-directory-api")
    notices = rows(events, "notification")
    notice_facts = []
    for row in direct:
        rid, path = row["seq"], row["path"]
        reply = responses[rid]
        measured = (n == 24 and path != a.ME or path.startswith(a.OPTIONS + "?"))
        require(row["method"] == "GET" and (reply["status"] == 200 or measured
                and 400 <= reply["status"] < 600), "unconfirmed-directory-api")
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
            payload = decode(reply["body"].encode())
            require(type(payload["data"]["items"]) is list and payload["code"] == 200, "missing-department-options")
    require(not notices and (n != 210 or len(set(notice_facts)) == 1), "changed-notification-read")


def matrix(events, cat, direct, responses, db, data, result):
    # _requests already paired each HTTP error with its immediate response.
    seen = [e["event"] for e in events[1:-1] if not (e["event"] == "error" and "status" in e)]
    require(seen == ["service", "response", "principal", "database-request", "database-response"]
            + ["service", "response"] * 10 + ["database-request", "database-response"], "wrong-directory-matrix")
    before = a.config_data(decode(responses[direct[1]["seq"]]["body"].encode()))
    calls = [[r["path"], responses[r["seq"]]["status"], decode(responses[r["seq"]]["body"].encode())]
             for r in direct[2:-1]]
    vector = dict(before=before, after=before, db_before=a.compact_db(data[0]), db_after=a.compact_db(data[-1]),
                  direct=calls)
    require(canonical(result) == canonical(dict(trace=[], vector=vector)), "changed-directory-api")


def response_window(events, p, cat, requests, responses, source, actions):
    if "variants" not in p:
        require(not any(e["event"] in ("upstream", "alter", "release", "delivery", "injection") for e in events),
                "unexpected-directory-hold")
        return
    held = rows(events, "upstream")
    altered = rows(events, "alter")
    require(len(held) == len(p["variants"]) and len(altered) == sum(k != "real" for k in p["variants"]),
            "incomplete-directory-hold")
    for i, (prior, kind) in enumerate(zip(held, p["variants"])):
        fragment, = actions["issue-"+str(i)]
        rid = prior["request"]
        request = requests[rid]
        mode, value = ui.issue(p, i, cat)
        if mode == "choose":
            path = a.candidates(source, cat.dept(value))
        elif mode == "find":
            path = a.lookup(value)
        else:
            path = a.lookup(page=value)
        expected = urlsplit(path)
        require(prior["index"] == i and prior["status"] == 200 and request in fragment and prior in fragment
                and request["path"] == expected.path and parse_qs(request["query"], keep_blank_values=True) ==
                parse_qs(expected.query) and decode(prior["body"].encode())["code"] == 200,
                "wrong-directory-generation")
        raw = prior["body"].encode()
        diag = None
        if kind == "diagnostic":
            diag = prior["seq"]+1
            extra = requests[diag]
            require(extra in fragment and extra["channel"] == "api" and extra["path"] == a.candidates(source, cat.other)
                    and responses[diag]["seq"] < next(e["seq"] for e in fragment if e.get("point") == "ready"
                                                      and e["event"] == "resume"), "wrong-diagnostic-generation")
            raw = responses[diag]["body"].encode()
        status, released = a.transform(cat, p["number"], i, kind, raw)
        release, = [r for r in rows(events, "release") if r["request"] == rid]
        require(release in actions["deliver"][0] and release["sha"] == a.checksum(released)
                and responses[rid]["status"] == status, "changed-directory-release")
        if kind != "real":
            change, = [r for r in altered if r["request"] == rid]
            require(change["seq"]+1 == release["seq"] and change["diagnostic"] == diag
                    and change["body"].encode() == released and change["status"] == status
                    and any(r["event"] == "wait" and r["point"] == "done" and r["index"] == i
                            and r["seq"] < change["seq"] for r in actions["deliver"][0]),
                    "wrong-directory-alteration")
    require(all(r in actions["deliver"][0] for r in rows(events, "delivery")), "late-directory-delivery")


def optional_text(value):
    return value is None or type(value) is str


def signals(state):
    value = fields(state["signals"], "details page_ms x y list list_owner list_focus active options messages "
                   "alerts diagnostic approver following members loading message_nodes")
    details = value["details"]
    require(type(value["page_ms"]) is int and value["page_ms"] > 0 and optional_text(value["active"])
            and all(type(value[k]) in (int, float) for k in ("x", "y"))
            and type(details) is list and len(details) == len(state["boxes"])
            and all(type(d) is list and len(d) == 9 and d[0] == b[0]
                    and (d[2] is None or d[2] == d[3])
                    and all(optional_text(x) for x in d[1:5]) and all(type(x) is int and x >= 0 for x in d[5:])
                    for d, b in zip(details, state["boxes"])), "wrong-directory-layout")
    listing, owner, picker = value["list"], value["list_owner"], value["approver"]
    require(type(value["list_focus"]) is bool
            and (not value["list_focus"] or listing is not None and not state["focused_next"]
                 and owner == [state["focused"], state["focused_tag"]])
            and (listing is owner is None or type(listing) is list and len(listing) == 7 and listing[6] == "listbox"
             and type(owner) is list and len(owner) == 2 and all(type(s) is str and s.strip() for s in owner)
             and all(type(v) in (int, float) for v in listing[:6]))
            and (picker is None or type(picker) is list and len(picker) == 2 and all(type(b) is bool for b in picker)),
            "wrong-directory-controls")

    def line(r):
        return type(r) is list and len(r) == 3 and optional_text(r[0]) and type(r[1]) is bool and type(r[2]) is str

    require(all(type(value[k]) is list and all(line(r) for r in value[k]) for k in ("options", "messages", "alerts"))
            and all(value[k] is None or line(value[k]) for k in ("diagnostic", "following"))
            and (value["diagnostic"][2] if value["diagnostic"] else None) == state["diagnostics"],
            "wrong-directory-content")
    loading, nodes = value["loading"], value["message_nodes"]
    require(type(nodes) is list and len(nodes) == len(value["messages"])
            and all(type(node) is list and len(node) == 2 and type(node[0]) is str and node[0]
                    and type(node[1]) is bool and (not node[1] or listing is not None) for node in nodes)
            and type(loading) is list and all(type(i) is int for i in loading)
            and loading == [i for i, node in enumerate(nodes)
                            if node == ["P", True] and value["messages"][i][0] is None],
            "wrong-directory-loading")
    controls = list(zip(state["boxes"], state["surfaces"], details))
    # One evaluate() sampled these nodes in document order. display:none can omit a
    # rectangle. CSS visibility:hidden can still have a rectangle, but cannot be shown.
    def option(name):
        return type(name) is str and (name.startswith(ui.PICKER+"option-") or name == ui.PICKER+"all")

    boxes = [(b[0], s[1] == "visible") for b, s, _ in controls if option(b[0])]
    texts = []
    i = 0
    for name, shown, text in value["options"]:
        require(option(name), "unknown-directory-option")
        if i < len(boxes) and boxes[i] == (name, shown):
            i += 1
            if name != ui.PICKER+"all":
                texts.append(text)
        else:
            require(not shown, "unboxed-directory-option")
    require(i == len(boxes) and texts[:25] == state["options"], "wrong-directory-options")

    members = value["members"]
    prefix = ui.APPROVER+"option-"
    require(type(members) is list and all(type(row) is list and len(row) == 4 and line(row[:3])
            and row[0] and row[0].startswith(prefix) for row in members)
            and [m[2] for m in members] == state["fullChoices"], "wrong-directory-members")
    indices = [i for i, (box, _, _) in enumerate(controls) if box[0].startswith(prefix)]
    require([m[3] for m in members if m[3] is not None] == indices
            and [m[2] for m in members if m[3] is not None][:25] == state["choices"],
            "wrong-directory-member-order")
    for name, shown, _, index in members:
        if index is None:
            require(not shown, "unboxed-directory-member")
        else:
            require(type(index) is int and controls[index][0][0] == name
                    and (controls[index][1][1] == "visible") is shown, "conflicting-directory-member")

    for box, surface, detail in controls:
        name = box[0]
        if name == ui.TRIGGER:
            require(detail[4] == state["open"], "conflicting-directory-expansion")
        elif name == ui.SAVE or name == "next":
            require(box[1] is state["save" if name == ui.SAVE else "disabled"], "conflicting-directory-disabled")
        elif name == ui.APPROVER+"select":
            require(picker == [surface[1] == "visible", not box[1]], "conflicting-directory-approver")
        elif name == "quota-reset-unmatched-representatives":
            require(value["diagnostic"] and value["diagnostic"][:2] == [name, surface[1] == "visible"],
                    "conflicting-directory-diagnostic")
    selectors = sum(b[0] == ui.APPROVER+"select" for b, _, _ in controls)
    require(selectors <= 1, "ambiguous-directory-approver")
    if picker and picker[0]:
        require(selectors == 1, "unboxed-directory-approver")
    if value["diagnostic"] and value["diagnostic"][1]:
        require(any(b[0] == "quota-reset-unmatched-representatives" for b, _, _ in controls),
                "unboxed-directory-diagnostic")


def shape(state):
    nullable = ("focused", "focused_tag", "label", "pager", "query", "open", "diagnostics", "errorText", "selected")
    require(type(state) is dict and all(state[k] is None or type(state[k]) is str for k in nullable)
            and all(type(state[k]) is int for k in ("width", "height", "scroll", "entry", "section"))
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


def interaction(step, sample, p, cat, db, previous):
    dom = rows(sample, "dom")
    calls = [r for r in rows(sample, "service") if r["channel"] == "browser"]
    require(all(e["input_type"] in ("focusin", "focusout", "pointerdown", "touchstart", "keydown",
                "click", "input") and type(e["trusted"]) is type(e["next"]) is bool
                and type(e.get("node")) is int and e["node"] > 0
                and type(e["at_us"]) is int and e["at_us"] >= 0
                and type(e["page_ms"]) is int and e["page_ms"] > 0
                and all(e[k] is None or re.match(r"^(admin-department-picker|quota-reset-(department|approver|save))",
                                                 e[k]) for k in ("target", "related"))
                and all(optional_text(e[k]) for k in ("tag", "role", "related", "related_tag", "value"))
                and (type(e["detail"]) is int and e["detail"] >= 0 if e["input_type"] == "click"
                     else e["detail"] is None)
                and (e["value"] is None or e["target"] == ui.PICKER+"search" and e["input_type"] == "input")
                and (e["input_type"] != "touchstart" or p["device"] == "touch"
                     and e["pointer"] in (None, "touch")) for e in dom), "wrong-directory-input")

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
    elif step == "pointer":
        event = one(sample, "pointer")
        box = event["box"]
        require(box["width"] > 0 and box["height"] > 0 and event["x"] == box["x"]+box["width"]/2
                and event["y"] == box["y"]+box["height"]/2, "wrong-directory-pointer")
        require(any(e["input_type"] == "pointerdown" and e["trusted"] is True and e["pointer"] == "mouse"
                    and abs(e["x"]-event["x"]) < 1 and abs(e["y"]-event["y"]) < 1 for e in dom),
                "missing-directory-pointer")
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
    clocked = n in (3, 4)
    require(len(rows(events, "clock")) == int(clocked), "wrong-directory-clock")
    tick = one(events, "clock")["start"] if clocked else None
    if clocked:
        require(type(tick) is int and tick > 0 and one(events, "context")["seq"] <
                one(events, "clock")["seq"] < one(events, "navigate")["seq"], "wrong-directory-clock")
    db = data[0]
    prior = None
    for i, (step, enter, leave) in enumerate(zip(recipe, pairs[::2], pairs[1::2])):
        require((enter["event"], leave["event"]) == ("action", "view")
                and type(enter["index"]) is type(leave["index"]) is int and enter["index"] == leave["index"] == i
                and enter["name"] == leave["name"] == step and leave["us"]-enter["us"] <= 6000000,
                "wrong-directory-action")
        sample = events[enter["seq"]-1:leave["seq"]]
        actions.setdefault(step, []).append(sample)
        shape(leave["state"])
        require(type(enter["page_ms"]) is int and enter["page_ms"] > 0 and
                (not clocked or enter["page_ms"] == tick), "wrong-directory-page-clock")
        if n != 24 and step not in ("leave", "switch", "restore"):
            require(leave["state"]["address"] == urlsplit(ui.navigation(cat, n)).path, "wrong-directory-location")
        if step.startswith("advance-"):
            tick += int(step[8:])
        require(type(leave["tick"]) is type(tick) and leave["tick"] == tick
                and (not clocked or leave["state"]["signals"]["page_ms"] == tick), "wrong-directory-clock")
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
        require(not clocked or received[-1]["us"]-received[0]["us"] <= 2500000, "long-directory-wait")
        start = actions["term"][0][0]["seq"]
        require(any(r["seq"] > start and r["seq"] < received[-1]["seq"] and r["path"] == a.OPTIONS
                    and parse_qs(r["query"]).get("q") == [cat.deb[1]]
                    for r in rows(events, "service") if r["channel"] == "browser"), "missing-debounce-request")
    if n == 28:
        require(any(r["channel"] == "browser" and r["path"] == a.CANDIDATES
                    for r in rows(actions["key-Enter"][-1], "service")),
                "unobserved-directory-key")
    return actions


def stages(events, actions, p):
    """Match each wait and intermediate state to the action that owns it."""
    expected = {}
    for name, fragments in actions.items():
        for sample in fragments:
            required = []
            def pause(point, index=None):
                required.extend([(kind, point, index) for kind in ("wait", "resume")])
            def snapshot(point):
                required.append(("state", point, None))
            if name == "cold":
                snapshot("cold-entry")
                pause("cold-readback")
                snapshot("cold-resolved")
            elif name == "hold":
                snapshot("open")
            elif name.startswith("issue-"):
                pause("ready", int(name[6:]))
                snapshot("pending-" + name[6:])
            elif name == "deliver":
                snapshot("issued")
                for index in p["order"]:
                    pause("done", index)
                    pause("render")
                    snapshot("release-" + str(index))
                pause("settle")
                snapshot("settled")
            elif name == "save":
                pause("save-source")
                snapshot("after-save")
            elif name in ("reload", "enter"):
                pause("revisit")
                if name == "reload":
                    snapshot("after-refresh")
            actual = [r for r in sample if r["event"] in ("wait", "resume", "state")]
            require([(r["event"], r["point"], r.get("index")) for r in actual] == required,
                    "wrong-directory-stage")
            expected.update({r["seq"]: r for r in sample})
    require(all(e["seq"] in expected for e in events if e["event"] in ("pointer", "state")
                or e["event"] in ("wait", "resume") and e["point"] not in ("navigate", "complete")
                or e["event"] == "dom" and e["input_type"] not in ("focusin", "focusout")),
            "orphan-directory-stage")


def session(events, p, cat, direct, browser, responses, result, db, data):
    n = p["number"]
    navigation, location, close = [one(events, kind) for kind in ("navigate", "location", "closed")]
    context = one(events, "context")
    require(db[1]["seq"] < context["seq"] < navigation["seq"]
            and canonical(context["viewport"]) == canonical(dict(width=p["width"], height=p["height"]))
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
                ("asset", "body", "dom", "state", "filtered", "delivery", "alter", "intent", "interaction")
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
    for r in browser:
        require(r["method"] == "GET" or n == 210 and r["method"] == "PUT", "unexpected-directory-write")
        if r["path"] in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY) or "document" in r:
            query = r.get("document", r["query"])
            require(r["query_keys"] == sorted(parse_qs(query, keep_blank_values=True))
                    and tracked_query(r["query"]), "wrong-directory-query")
        else:
            require(not r["query"] and type(r["query_keys"]) is list, "unexpected-directory-query")
    tracked = [dict(method=r["method"], path=r["path"], query=parse_qs(r["query"], keep_blank_values=n == 11),
                    elapsed_ms=None) for r in browser if r["path"] in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY)]
    require(canonical(tracked) == canonical(result["trace"]), "wrong-directory-trace")
    actions = walk(events, p, cat, data, frames[0]["seq"] if frames else pauses[1]["seq"], location["seq"])
    stages(events, actions, p)
    if n == 2:
        entry_identity(events)
        redacted = one(events, "redacted")
        require(redacted == events[-2] and redacted["status"] == 0
                and canonical(redacted["data"]) == canonical(a.entry_data(events))
                and db[1]["seq"] < direct[2]["seq"] < direct[3]["seq"] < navigation["seq"], "wrong-entry-redaction")
    if n == 11:
        require(all(r["input_type"] in ("focusin", "focusout") for r in rows(events, "dom")),
                "unexpected-cold-interaction")
    if n == 12:
        require(all(doc in stage and frame in stage for doc, frame, stage in
                    zip(docs[1:], frames[1:], actions["enter"])), "wrong-switched-readback")
    if n == 24:
        require(all(r in actions["permissions"][0] for r in direct[1:]), "unobserved-permissions")
    if n == 210:
        refresh = one(events, "refresh")
        reload = actions["reload"][0]
        revisits = [e for e in reload if e.get("point") == "revisit"]
        refreshed = next(e for e in reload if e.get("point") == "after-refresh")
        require(refresh in reload and refresh["path"] == navigation["path"] == ui.SETTINGS
                and refresh["seq"] < revisits[0]["seq"] < docs[1]["seq"] <
                responses[docs[1]["seq"]]["seq"] < revisits[1]["seq"] < frames[1]["seq"]
                < refreshed["seq"] < location["seq"]
                and refreshed["state"]["address"] == frames[1]["path"] == location["path"] == docs[1]["path"]
                and requests_refresh_get(browser, frames[1]), "wrong-directory-refresh")
        require(db[1]["seq"] < direct[2]["seq"] < navigation["seq"] and direct[-2] in actions["notifications"][0]
                and frames[1] in actions["reload"][0] and docs[1] in actions["reload"][0]
                and all(r in actions["save"][0] for r in direct[3:5]) and one(events, "put-response")["status"] == 200
                and same_config(one(events, "put-response")["body"], data[1], readback=True),
                "wrong-directory-save")
    return actions


def requests_refresh_get(browser, frame):
    return any(r["seq"] == frame["request"] and r["method"] == "GET"
               and r["path"] == a.CONFIGS and not r["query"] for r in browser)


def observation(events, probe, params, cat, requests, responses, result):
    n = params["number"]
    direct = [r for r in requests.values() if r["channel"] == "api"]
    browser = [r for r in requests.values() if r["channel"] == "browser"]
    db, data = db_frames(events, n, cat)
    inline(events, params, cat, direct, responses, data)
    if probe == "api.matrix":
        matrix(events, cat, direct, responses, db, data, result)
        return
    actions = session(events, params, cat, direct, browser, responses, result, db, data)
    response_window(events, params, cat, requests, responses, data[0]["source"], actions)
    for view in rows(events, "state"):
        shape(view["state"])
    require(canonical(result["vector"]) == canonical(a.project_capture(events, params)), "changed-directory-vector")
