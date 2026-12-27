"""Freeze typed predicates before admission and independently re-read sealed observations."""
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from delivery.common import Blocked, canonical, decode, digest, fields, fingerprint, identifier, require, sha256

from . import frozen, interaction, predicates as rules, probe, scenarios
from .evidence import check_capture, event_row, response_json
from .observations import edge_offsets, entry_identity, layout, rows


ENDPOINTS = {probe.ME: "me", probe.CONFIGS: "configs", probe.CANDIDATES: "candidates",
             probe.OPTIONS: "options", probe.LEGACY: "legacy", probe.NOTIFY: "notifications",
             probe.VERSION: "version", probe.READY: "ready"}
VIEW = ("section legacy label controls options option_layout selected members choices available candidates rows diagnostic errors error "
        "pager next save expanded query overflow focus approver notices candidate_alert listbox active loading held content edge_offsets empty presented inspection trail received exposure selected_member")
COPY = {
    "placeholder": ("Select department", "选择部门"),
    "unselected": ("Department", "部门"),
    "all": ("All departments", "全部部门"),
    "select-member": ("Select a department member", "选择该部门成员"),
    "loading": ("Loading...", "加载中..."),
    "load-error": ("Failed to load departments.", "加载部门失败。"),
    "candidates-error": ("Failed to load approvers. Select the department again.", "审批人加载失败，请重新选择部门。"),
    "no-departments": ("No departments in the latest directory snapshot.", "最新组织架构快照中没有部门。"),
    "no-candidates": ("No active matched members for this department", "该部门暂无活跃且已匹配的成员"),
    "controlled-error": ("Isolated controlled failure",),
}
LABELS = {label: symbol for symbol, labels in COPY.items() for label in labels}


def definition_for(plan, name, params):
    """The mapping was anchored by directory.verify. Never use a key or role supplied by a probe."""
    directory = plan["freeze"]["directory"]
    index = scenarios.SEQUENCE.index(params["number"])
    return dict(stable_id=directory["mapping"][index]["stable_id"], logical_key=directory["logical"][index],
                probe=name, parameters=params)


def fields_for(*, definition):
    """Return the exact required observation names and types, without access to site, suite or result."""
    fields(definition, "stable_id logical_key probe parameters")
    key = frozen.stable(definition["stable_id"])
    identifier(definition["logical_key"])
    p = definition["parameters"]
    n = p["number"]
    name, recipe = scenarios.recipe(n, fingerprint(key))
    require(definition["probe"] == name and canonical(p) == canonical(recipe), "wrong-business-definition")
    result = dict(role="text", database="snapshots", api="calls")
    if n == 1:
        return result
    result.update(browser="requests", location="text", page_errors="count", inputs="inputs")
    if n in (3, 4):
        result["clock"] = "clock"
    for i, action in enumerate(interaction.steps(p)):
        result[f"view/{i}:{action}"] = "view"
    if n == 11:
        points = ["cold-entry", "cold-resolved"]
    elif n == 210:
        result["replace_all"] = "rows"
        result["stored"] = "rows"
        points = ["after-save", "after-refresh"]
    elif "variants" in p:
        points = ["open", *[f"pending-{i}" for i in range(len(p["order"]))], "issued",
                  *[f"release-{i}" for i in p["order"]], "settled"]
        for i in p["order"]:
            result[f"generation/{i+1}"] = "delivery"
    else:
        points = []
    for point in points:
        result["state/"+point] = "view"
    return result


def validate(kind, value):
    if kind == "view":
        fields(value, VIEW)
        return (all(type(value[name]) is list for name in
                    ("controls", "options", "option_layout", "members", "choices", "available", "candidates", "rows",
                     "errors", "focus", "notices"))
                and len(value["options"]) == len(value["option_layout"])
                and len(value["controls"]) == len(value["edge_offsets"]) == len(value["exposure"])
                and value["inspection"] in ("inactive", "done", "unknown", "sampled")
                and type(value["presented"]) is list and type(value["trail"]) is list
                and all(len(row) == 5 and (row[0] is None or type(row[0]) is int)
                        and all(type(flag) is bool for flag in row[1:]) for row in value["option_layout"])
                and all(type(value[name]) is int for name in ("section", "legacy"))
                and type(value["overflow"]) is bool and (value["loading"] is None or type(value["loading"]) is bool)
                and len(value["focus"]) == 4
                and type(value["held"]) is list and all(type(g) is int and g > 0 for g in value["held"])
                and type(value["focus"][1]) is type(value["focus"][3]) is bool
                and all(type(c) is list and len(c) == 12 and type(c[0]) is str
                        and type(c[10]) is type(c[11]) is bool
                        and all(type(b) is bool for b in c[1:5]) for c in value["controls"])
                and all(value[name] is None or type(value[name]) is bool for name in ("next", "save")))
    if kind == "text":
        return type(value) is str and bool(value)
    if kind == "count":
        return type(value) is int and value >= 0
    if kind == "delivery":
        return type(value) is list and len(value) == 4
    width = {"snapshots": 4, "calls": 4, "requests": 7, "inputs": 6, "clock": 3, "rows": 4}[kind]
    return type(value) is list and all(type(row) is list and len(row) == width for row in value)


SCHEMA = "directory-predicates-v2"


def scope_copy(scope):
    # After retained() has checked the closed shape, only the names are nested.
    return None if scope is None else dict(scope, relations=list(scope["relations"]))


def packet(definition, checks, record_only):
    # The entry needs a comparison on the intersection, independent of each
    # side's signed scope. No expected values or commitments enter the field.
    binding = fingerprint(definition)
    committed = ({k: fingerprint([binding, k, v]) for k, v in checks.items()}
                 if definition["parameters"]["number"] == 2 else fingerprint(checks))
    return dict(schema=SCHEMA, binding=binding, checks=committed,
                record_only=scope_copy(record_only))


def predicates_for(*, definition):
    """Return domains, never default expectations. No evidence, selectors or callbacks as inputs."""
    fields_for(definition=definition)
    return dict(schema=SCHEMA, binding=fingerprint(definition), **rules.domains(definition["parameters"]))


def retained(schema, scope, inspector=None):
    if scope is None:
        return set()
    fields(scope, "binding inspector basis relations")
    subject = digest(scope["inspector"])
    require(scope["binding"] == schema["binding"] and (inspector is None or subject == inspector)
            and digest(scope["basis"]) not in {subject, schema["binding"], sha256(b""), fingerprint(None),
                                               fingerprint(""), fingerprint({}), fingerprint([])},
            "unbound-record-only")
    names = scope["relations"]
    require(type(names) is list and names and all(type(k) is str for k in names)
            and names == sorted(set(names)) and set(names) <= set(schema["recordable"])
            and all(set(group) - set(names) for group in schema["coverage"]),
            "invalid-record-only")
    return set(names)


def commitment(definition, predicates):
    schema = predicates_for(definition=definition)
    fields(predicates, "schema binding checks record_only")
    excluded = retained(schema, predicates["record_only"])
    requested, domains = predicates["checks"], schema["checks"]
    require(predicates["schema"] == schema["schema"] and predicates["binding"] == schema["binding"]
            and type(requested) is dict and requested and requested.keys() == domains.keys() - excluded
            and all(any(type(requested[k]) is type(v) and requested[k] == v for v in domain)
                    for k, domain in domains.items() if k not in excluded), "invalid-business-predicates")
    return packet(definition, requested, predicates["record_only"])


def expectation(*, definition, predicates):
    """Compile a complete, independently authored key. Only the digest enters the suite."""
    return fingerprint(commitment(definition, predicates))


def distinct(candidate, red):
    left, right = candidate["checks"], red["checks"]
    require(any(left[k] != right[k] for k in left.keys() & right.keys()),
            "indistinguishable-business-baseline")


def compile_predicates(*, originals, references_by_name, candidate, red):
    """Custodian side only. Re-read the approved program before compiling the ordered suite."""
    from .directory import read_actions
    actions = read_actions(originals=originals, references_by_name=references_by_name)
    definitions = actions["definitions"]
    require(type(candidate) is list and len(candidate) == len(definitions), "incomplete-business-suite")
    projected = [commitment(d, p) for d, p in zip(definitions, candidate)]
    steps = [dict(stable_id=d["stable_id"], expect=fingerprint(row)) for d, row in zip(definitions, projected)]
    baseline = commitment(definitions[1], red)
    defect = fingerprint(baseline)
    distinct(projected[1], baseline)
    require(len({p["record_only"]["inspector"] for p in (*projected, baseline) if p["record_only"]}) <= 1,
            "mixed-business-inspector")
    selection = dict(schema=SCHEMA, program=actions["program"], steps=projected, red=baseline)
    return dict(program=actions["program"], steps=steps, defect=defect, selection=selection)


def definitions(directory):
    for i, n in enumerate(scenarios.SEQUENCE):
        stable = directory["mapping"][i]["stable_id"]
        name, params = scenarios.recipe(n, fingerprint(stable))
        yield dict(stable_id=stable, logical_key=directory["logical"][i], probe=name, parameters=params)


def bound_scope(definition, row, expected, inspector, *, reason="wrong-business-commitment"):
    fields(row, "schema binding checks record_only")
    schema = predicates_for(definition=definition)
    require(row["schema"] == SCHEMA and row["binding"] == schema["binding"]
            and fingerprint(row) == expected, reason)
    excluded = retained(schema, row["record_only"], inspector)
    checks = row["checks"]
    empty = (fingerprint({}), fingerprint(None), sha256(b""))
    if definition["parameters"]["number"] == 2:
        require(type(checks) is dict and checks.keys() == schema["checks"].keys() - excluded
                and all(any(v == fingerprint([row["binding"], k, value]) for value in schema["checks"][k])
                        for k, v in checks.items()), "invalid-entry-commitment")
    else:
        require(digest(checks) not in empty, "wrong-business-commitment")
    return scope_copy(row["record_only"])


def bind_selection(oracle, directory):
    """Validate both sides and return the candidate scopes in the original program order."""
    scopes = freeze_selection(oracle, directory)
    scopes[1] = scopes[1]["candidate"]
    return scopes


def freeze_selection(oracle, directory):
    """Intake keeps both independently verified read scopes, never the expectations."""
    selection = fields(oracle["selection"], "schema program steps red")
    commitments = selection["steps"]
    suite = [s for case in oracle["cases"] for s in case["steps"]]
    require(selection["schema"] == SCHEMA and selection["program"] == directory["program"]
            and type(commitments) is list and len(commitments) == len(suite) == len(scenarios.SEQUENCE),
            "unbound-business-selection")
    ordered = list(definitions(directory))
    scopes = [bound_scope(d, row, step["expect"], oracle["inspector"])
              for d, row, step in zip(ordered, commitments, suite)]
    red = selection["red"]
    old = bound_scope(ordered[1], red, oracle["red"]["defect"], oracle["inspector"], reason="invalid-red-commitment")
    distinct(commitments[1], red)
    scopes[1] = dict(candidate=scopes[1], red=old)
    return scopes


def verify_scopes(freeze):
    scopes = freeze["retention"]
    require(type(scopes) is list and len(scopes) == len(scenarios.SEQUENCE), "incomplete-business-scopes")
    for d, scope in zip(definitions(freeze["directory"]), scopes):
        if d["parameters"]["number"] == 2:
            pair = fields(scope, "candidate red")
            retained(predicates_for(definition=d), pair["red"], freeze["inspector"])
            scope = pair["candidate"]
        if scope is not None:
            retained(predicates_for(definition=d), scope, freeze["inspector"])


class Symbols:
    """Replace generated identities by their exact rank, source, role or generation. Do not infer a selection."""

    def __init__(self, cat, db, params):
        self.cat = cat
        self.users = dict(zip(db["people"], ("rep", "peer", "second", "other", "admin")))
        self.sources = dict(zip(db["sources"], ("A", "B")))
        self.markers = {cat.marker(params["number"], i+1): "G"+str(i+1)
                        for i in range(len(params.get("order", [])))}
        self.names = {cat.account(k): role for k, role in zip(
            ("a", "peer", "b", "other", "admin", "missing"), (*self.users.values(), "missing"))}
        for key, role in list(self.names.items()):
            suffix = key.split(cat.key)[1]
            self.names[key+"@example.com"] = "email:"+role
            self.names["member-"+cat.key+suffix] = "member:"+role
            self.names["Person "+cat.key+suffix] = "person:"+role
        self.names.update(self.markers)
        self.names.update(zip(cat.deb, ("prefix", "term")))
        self.names.update({"Representative": "representative", "组代表": "representative"})
        key = re.escape(cat.key)
        self.token = re.compile(
            rf"(?:Department |Alternate ){key}[0-9]{{4}}(?: / (?:Department |Alternate ){key}[0-9]{{4}})?"
            rf"|(?:dept-|raw-){key}[0-9]{{4}}|"
            + "|".join(re.escape(t) for t in sorted(self.names, key=len, reverse=True)))

    def source(self, number):
        return self.sources.get(number, "unknown") if type(number) is int else "unknown"

    def user(self, number):
        return self.users.get(number, "unknown") if type(number) is int else "unknown"

    def value(self, text):
        if text is None or text == "":
            return text
        if type(text) is not str:
            return "invalid"
        if text in self.names:
            return self.names[text]
        if text in LABELS:
            return LABELS[text]
        if self.token.fullmatch(text) and text[-4:].isdecimal():
            k = int(text[-4:])
            if 1 <= k <= 1000:
                c = self.cat
                for prefix, value in (("D", c.dept(k)), ("P", c.path(k)), ("N", c.label(k)), ("raw", c.raw(k)),
                                      ("altP", c.alternate(1)+" / "+c.alternate(k)), ("altN", c.alternate(k))):
                    if text == value:
                        return prefix + str(k)
                if text == c.path(4):
                    return "P4"
        return "other"

    def displayed(self, text):
        """Ordered business content, independent of localized chrome and separators."""
        if not text:
            return text
        if type(text) is not str:
            return ["invalid"]
        if text in LABELS:
            return [LABELS[text]]
        tokens = [self.value(m.group()) for m in self.token.finditer(text)]
        return tokens or ["other"]

    def control(self, name):
        if not name:
            return name
        option = interaction.PICKER+"option-"
        candidate = interaction.APPROVER+"option-"
        if name.startswith(option):
            return option+self.value(name[len(option):])
        if name.startswith(candidate):
            number = name[len(candidate):]
            return candidate+(self.user(int(number)) if re.fullmatch(r"[1-9][0-9]*", number) else "unknown")
        return name

    def view(self, data, held, received=()):
        signals = data["signals"]
        geometry = layout(data)
        controls = []
        for box, surface, details, (_, visible, _, _) in zip(
                data["boxes"], data["surfaces"], signals["details"], geometry):
            name, disabled, x, y, w, h = box
            _, _, hit, selected = surface
            inside_x = 0 <= x and x+w <= data["width"]
            inside_y = 0 <= y and y+h <= data["height"]
            titles = ["matches-label" if name == interaction.TRIGGER and t and t == data["label"]
                      else self.value(t) for t in details[2:4]]
            controls.append([self.control(name), not disabled, visible, inside_x and inside_y, hit, selected,
                             details[1], *titles, details[4], inside_x, inside_y])
        # Only the first selector supplied the panel. A later namesake
        # can have the sole layout box when the first has none.
        panel = signals["panel"]
        copies = {row[2] for row in panel["copies"]} if panel else set()
        picker = rules.one([i for i, c in enumerate(controls) if c[0] == rules.CHOICE and i not in copies])
        actionable = picker is not None and geometry[picker][3] and signals["approver"] == [True, True]
        members = []
        for name, _, text, index in signals["members"]:
            shown = usable = False
            if index is not None:
                shown = geometry[index][1]
                usable = geometry[index][3] and actionable
            members.append([self.control(name), self.displayed(text), index, shown, usable,
                            index is not None and controls[index][1], index is not None and controls[index][4]])
        slots = {slot: i for i, (slot, *_) in enumerate(geometry) if slot is not None}
        option_layout = []
        for slot, (_, styled, _) in enumerate(signals["options"]):
            index = slots.get(slot)
            flags = geometry[index][1:] if index is not None else (False, False, False)
            option_layout.append([index, styled, *flags])
        # A comparison of two observed fields must not collapse different
        # unknown strings to the same symbolic "other". Do not compare whole
        # frames or ask the custodian to predict these raw content digests.
        content = {k: fingerprint(data[k]) for k in ("label", "query", "pager", "selected", "diagnostics")}
        for label, flag in (("styled", 1), ("options", 2)):
            content[label] = fingerprint([[key, text] for (key, _, text), info in zip(signals["options"], option_layout)
                                          if info[flag] and key.startswith(rules.OPTION)])
        for key, index in (("members", None), ("visible", 3), ("available", 4)):
            content[key] = fingerprint([[node[0], node[2]] for node, member in zip(signals["members"], members)
                                        if index is None or member[index]])
        exposure = ["hidden" if s[1] == "hidden" else "exposed" if g[1] else "scrollable" if g[2] else
                    "empty" if not b[4] or not b[5] else "unproven" if d[9][2] else "clipped"
                    for b, s, d, g in zip(data["boxes"], data["surfaces"], signals["details"], geometry)]
        notices = []
        for name in ("messages", "alerts", "diagnostic", "following"):
            lines = signals[name] if name in ("messages", "alerts") else [signals[name]]
            for line in lines:
                if line is not None:
                    slot = signals["hints"][len(notices)]
                    shown = slot is not None and geometry[slot][1]
                    if slot is not None and exposure[slot] == "unproven":
                        shown = None
                    notices.append([name, self.control(line[0]), shown, self.displayed(line[2])])
        adjacent = signals["candidate_alert"]
        if adjacent is not None:
            adjacent += len(signals["messages"])
            content["candidate_alert"] = fingerprint(signals["alerts"][signals["candidate_alert"]][2])
        hints = signals["empty"]
        empty = None
        if hints:
            _, styled, text = signals["messages"][hints[0]]
            empty = [styled, notices[hints[0]][2], self.displayed(text)]
        changes = []
        if signals["watch"]:
            cut = signals["watch"]["cut"]
            for change in signals["watch"]["changes"]:
                # The callback occurred between two reads. Do not assign an
                # unwitnessed request state or a JS writer to that instant.
                changes.append([change["ordinal"], change["at"], change["cause"],
                                [self.control(k) for k in change["removed"]], self.view(change["state"], []),
                                cut is not None and change["ordinal"] <= cut[1]])
        selection = panel["selection"] if panel and panel["selection"] is not None else data["selected"]
        unread = any(row[2] is not None and exposure[row[2]] == "unproven" for row in members)
        return dict(section=data["section"], legacy=data["entry"], label=self.value(data["label"]),
                    controls=controls, options=[[self.control(k), info[2], self.displayed(text)]
                                                for (k, _, text), info in zip(signals["options"], option_layout)],
                    option_layout=option_layout, edge_offsets=edge_offsets(data), empty=empty,
                    inspection="unknown" if unread else "inactive", presented=members, trail=changes,
                    received=list(received),
                    exposure=exposure, selected_member=bool(panel and (panel["prefix"] or panel["selected"])),
                    members=members, choices=[m[1] for m in members if m[3]],
                    available=[m[1] for m in members if m[4]], candidates=[m[1] for m in members],
                    selected=self.displayed(selection), rows=[self.displayed(x) for x in data["rows"]],
                    diagnostic=self.displayed(data["diagnostics"]), errors=[self.displayed(x) for x in data["errors"]],
                    error=self.displayed(data["errorText"]),
                    pager=None if data["pager"] is None else re.findall(r"[0-9]+", data["pager"]),
                    next=data["disabled"], save=data["save"], expanded=data["open"],
                    query=self.value(data["query"]), overflow=data["scroll"] > data["width"],
                    focus=[self.control(data["focused"]), data["focused_next"], data["focused_tag"], signals["list_focus"]],
                    approver=signals["approver"] if picker is None else [geometry[picker][1], controls[picker][1]],
                    notices=notices, candidate_alert=adjacent, active=self.control(signals["active"]),
                    listbox=signals["list"][-1] if signals["list"] else None,
                    loading=rules.observed_any(notices[i][2] for i in signals["loading"]), held=held, content=content)

    def query(self, query):
        def parameter(k, v):
            if k == "source_id":
                return self.source(int(v)) if v.isdecimal() else "invalid"
            if k in ("page", "page_size"):
                return v
            return self.value(v)
        return {k: [parameter(k, v) for v in items]
                for k, items in parse_qs(query, keep_blank_values=True).items()}

    def option(self, item):
        if item is None:
            return None
        return [self.value(item.get(k)) for k in ("external_id", "name", "display_path")]

    def settings(self, items):
        return [[self.value(d), self.value(path), self.user(user), enabled]
                for d, path, user, enabled in items]

    def reply(self, path, raw, status, *, status_only=False):
        if raw is None:
            return None
        reply = response_json(raw)
        if status_only or status != 200:
            # Permission calls measure HTTP status, even on an unexpected 200.
            # project_capture already consumed the applicable strings and settings.
            return reply.get("code") if type(reply) is dict and type(reply.get("code")) is int else None
        if path == probe.READY:
            return reply["status"]
        code = reply.get("code")
        data = reply.get("data")
        if not isinstance(data, dict):
            return code
        if path == probe.CONFIGS:
            cfg = probe.config_data(reply)
            return [code, self.source(cfg["source"]), self.settings(cfg["rows"])]
        if path == probe.OPTIONS:
            return [code, data.get("page"), data.get("page_size"), data.get("total"),
                    [self.option(x) for x in data["items"]], self.option(data.get("selected"))]
        if path == probe.CANDIDATES:
            def members(key):
                return [[self.value(x.get("directory_member_external_id")), self.user(x.get("user_id")),
                         x.get("representative"), self.displayed(x.get("display_name")),
                         self.value(x.get("email"))] for x in data.get(key, [])]
            return [code, members("items"), members("unmatched_representatives")]
        if path == probe.LEGACY:
            return [code, len(data["items"])]
        return code


def window_frames(events):
    """Join every sample to requests already issued and not yet delivered. Not a DOM indicator."""
    generation = {r["request"]: r["index"]+1 for r in rows(events, "upstream")}
    active, received, sent = {}, [], {}
    for r in events:
        if r["event"] == "service" and r["seq"] in generation:
            active[r["seq"]] = generation[r["seq"]]
        elif r["event"] == "release":
            sent[r["request"]] = r["seq"]
        elif r["event"] == "delivery":
            require(active.pop(r["request"], None) == r["index"]+1, "wrong-directory-receipt")
            received.append([r["request"], r["index"]+1, sent[r["request"]], r["seq"]])
        elif r["event"] in ("state", "view", "panel"):
            yield dict(frame=r["seq"], held=[[rid, g] for rid, g in active.items()], received=received[:])
    require(not active, "missing-directory-receipt")


def presentation(frame, anchor, segments, names, cat, params):
    """Do not union DOM across releases. Combine exposure only in the same ordered open list."""
    index = int(anchor["point"][8:])
    status, _ = interaction.inspection_step(params, index, cat, anchor["state"], segments)
    if not segments:
        if frame["inspection"] != "unknown":
            frame["inspection"] = status
        return
    frame["inspection"] = "sampled"
    visible = [e for e in segments if e["operation"] != "close"]
    opened = ([anchor] if segments[0]["operation"] != "open" else []) + visible
    readings = [names.view(e["state"], frame["held"]) for e in opened]
    observed = []
    for rows_at_index in zip(*(reading["members"] for reading in readings)):
        first = rows_at_index[0]
        # Each flag needs its own witness. In particular the combined
        # availability bit was computed on one row and picker in one frame.
        observed.append([*first[:3], *(any(m[i] for m in rows_at_index) for i in (3, 4)),
                         *(any(m[3] and m[i] for m in rows_at_index) for i in (5, 6))])
        if not observed[-1][3] and any(row[2] is not None and reading["exposure"][row[2]] == "unproven"
                                       for row, reading in zip(rows_at_index, readings)):
            frame["inspection"] = "unknown"
    frame["presented"] = observed
    frame["trail"] = [[e["seq"], e["operation"], e["amount"]] for e in segments]
    for key, index in (("visible", 3), ("available", 4)):
        frame["content"][key] = fingerprint([[row[0], row[2]] for row, flags in
            zip(opened[0]["state"]["signals"]["members"], observed) if flags[index]])


def project(events, params, cat):
    db = [decode(r["raw"].encode()) for r in rows(events, "database-response")]
    names = Symbols(cat, db[0], params)
    values = dict(role=rows(events, "principal")[0]["role"], api=[], database=[
        [r["operation"], names.source(d["source"]), d["stamp"][0], d["stamp"] == db[0]["stamp"]]
        for r, d in zip(rows(events, "database-response"), db)])
    if params["number"] != 1:
        values.update(browser=[], inputs=[], location=rows(events, "location")[0]["path"],
                      page_errors=sum(e.get("failure") == "page-error" for e in rows(events, "error")))
    if params["number"] in (3, 4):
        start = rows(events, "clock")[0]["start"]
        values["clock"] = [[a["index"], a["page_ms"]-start, b["tick"]-start]
                           for a, b in zip(rows(events, "action"), rows(events, "view"))]
    if params["number"] == 210:
        put, = [r for r in rows(events, "service") if r["method"] == "PUT"]
        values["replace_all"] = names.settings(probe.rows(decode(put["body"].encode())["items"]))
        values["stored"] = names.settings(db[1]["rows"])
    responses = {r["request"]: r for r in rows(events, "response")}
    bodies = {r["request"]: r["body"] for r in rows(events, "body")}
    upstream = {r["request"]: r for r in rows(events, "upstream")}
    timeline = {f["frame"]: f for f in window_frames(events)}

    def frame_for(row):
        timing = timeline[row["seq"]]
        return names.view(row["state"], [g for _, g in timing["held"]], timing["received"])

    phase = "initial"
    for r in events:
        if r["event"] in ("action", "view"):
            phase = f"{r['index']}:{r['name']}"
            if r["event"] == "view":
                values["view/"+phase] = frame_for(r)
        elif r["event"] == "state":
            frame = values["state/"+r["point"]] = frame_for(r)
            if params.get("race") == "candidate" and r["point"].startswith("release-"):
                presentation(frame, r, [e for e in rows(events, "panel") if e["origin"] == r["seq"]],
                             names, cat, params)
        elif r["event"] == "dom" and r["input_type"] in ("keydown", "input", "touchstart", "click"):
            values["inputs"].append([phase, r["input_type"], names.control(r["target"]), r["key"],
                                     r["trusted"], names.value(r["value"])])
        elif r["event"] == "service":
            path = urlsplit(r["path"])
            rid = r["seq"]
            reply = responses[rid]
            if r["channel"] == "api":
                values["api"].append([ENDPOINTS[path.path], names.query(path.query), reply["status"],
                                      names.reply(path.path, reply.get("body"), reply["status"],
                                                  status_only=params["number"] == 24 and path.path != probe.CONFIGS)])
            elif r["channel"] == "browser" and path.path in (
                    probe.OPTIONS, probe.CONFIGS, probe.CANDIDATES, probe.LEGACY, probe.NOTIFY):
                # A page notification response has a status but no captured
                # payload. Never substitute the separately authenticated API read.
                # browser_reply consumes only the status on errors. A controlled
                # generation additionally owns the verified transform output.
                content = None
                if path.path != probe.NOTIFY and (reply["status"] == 200 or rid in upstream):
                    content = names.reply(path.path, bodies[rid], reply["status"])
                values["browser"].append([phase, r["method"], ENDPOINTS[path.path], names.query(r["query"]),
                                          reply["channel"], reply["status"], content])
                if rid in upstream:
                    origin = upstream[rid]
                    i = origin["index"]
                    values[f"generation/{i+1}"] = [params["order"].index(i)+1, params["variants"][i],
                                                   names.reply(path.path, origin["body"], origin["status"]), content]
    return values


def verified_events(definition, raw, key, result, site):
    fields_for(definition=definition)
    # Neutral projection consumes either complete wire. The station and
    # readback bind the required clock format to their actual slot.
    check_capture(raw, key, definition["probe"], definition["parameters"], result, site=site, promoted=None)
    require("failure" not in result, "unobserved-business-step")
    return [event_row(line) for line in raw.splitlines()]


def observations_for(*, definition, raw, key, result, site, facts=None):
    """Inspect originals without supplying expected values. Missing external write witnesses stay unknown."""
    events = verified_events(definition, raw, key, result, site)
    db = [decode(r["raw"].encode()) for r in rows(events, "database-response")]
    api, requests, replies = [], [], []
    responses = {r["request"]: r for r in rows(events, "response")}
    bodies = {r["request"]: r for r in rows(events, "body")}
    action = None
    for event in events:
        if event["event"] == "action":
            action = event["index"]
        if event["event"] != "service":
            continue
        rid = event["seq"]
        if event["channel"] == "api":
            api.append(dict(request=event, response=responses[rid]))
        elif event["channel"] == "browser":
            requests.append(dict(action_index=action, request=event))
            if rid in bodies or event["path"] == probe.NOTIFY:
                replies.append(dict(request_index=len(requests)-1, response=responses[rid], body=bodies.get(rid)))
    writes = None
    if facts is not None:
        from .readback import check_candidate_write, witness
        require(facts.key == "sha256:"+key and facts.intent["action"] == "measure"
                and facts.raw("events") == raw and canonical(facts.get("response")) == canonical(result),
                "wrong-business-witness")
        before, after = [witness(SimpleNamespace(facts=facts), None, point, collect=False, verify=False)
                         for point in ("before", "after")]
        require(before["at_ns"] <= events[0]["at_ns"] <= events[-1]["at_ns"] <= after["started_ns"],
                "wrong-write-time")
        checked = check_candidate_write(before["data"], after["data"], site, definition["probe"], key, raw, result)
        require(facts.get("write-audit") == checked, "changed-write-audit")
        writes = after["data"]["ingress"][len(before["data"]["ingress"]):]
    return dict(api=api, requests=requests, replies=replies, database=db, writes=writes,
                actions=rows(events, "action"), dom=rows(events, "dom"),
                source_rechecks=[r for r in events if r["event"] in ("source-read", "source-upstream")],
                frames=[r for r in events if r["event"] in ("view", "state", "panel")], timeline=list(window_frames(events)),
                controlled=[r for r in events if r["event"] in ("upstream", "alter", "release", "delivery")])


def recompute(*, definition, raw, key, result, site, record_only=None):
    """Check the full original before interpreting any behavioral value, including on reopen."""
    events = verified_events(definition, raw, key, result, site)
    try:
        values = project(events, definition["parameters"], probe.Directory(site))
        names = fields_for(definition=definition)
        require(values.keys() == names.keys() and all(validate(kind, values[k]) for k, kind in names.items()),
                "incomplete-business-observation")
        schema = predicates_for(definition=definition)
        excluded = retained(schema, record_only)
        complete = rules.relations(definition["parameters"], values)
        require(complete.keys() == schema["checks"].keys(), "incomplete-business-relations")
        checks = {k: v for k, v in complete.items() if k not in excluded}
        # Only a value outside every admissible choice is a definite mismatch
        # without access to the inspector's packet. Preserve both lists if a
        # different relation could not be established from the same original.
        unproven = {k for k, v in checks.items() if v in (None, "unproven", "unknown")}
        incompatible = [k for k, v in checks.items() if k not in unproven and not any(
            type(value) is type(v) and v == value for value in schema["checks"][k])]
        return dict(actual=fingerprint(packet(definition, checks, record_only)), vector=fingerprint(result["vector"]),
                    events=sha256(raw), projection=fingerprint(values), values=values, checks=checks,
                    unproven=sorted(unproven), incompatible=sorted(incompatible),
                    record_only=scope_copy(record_only), recorded={k: complete[k] for k in sorted(excluded)})
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError):
        raise Blocked("incomplete-business-observation") from None


def judge(*, definition, predicates, frozen, raw, key, result, site):
    """Read-only inspector. The expected digest must come from the previously anchored suite."""
    require(expectation(definition=definition, predicates=predicates) == frozen, "changed-business-predicates")
    proof = recompute(definition=definition, raw=raw, key=key, result=result, site=site,
                      record_only=predicates["record_only"])
    differences = [k for k, v in predicates["checks"].items() if canonical(v) != canonical(proof["checks"][k])]
    require((not differences) == (proof["actual"] == frozen), "inconsistent-business-comparison")
    confirmed = sorted(set(differences) - set(proof["unproven"]))
    verdict = "failed" if confirmed else "unknown" if proof["unproven"] else "passed"
    return dict(frozen=frozen, differences=sorted(differences), confirmed_differences=confirmed,
                matched=verdict == "passed", verdict=verdict, **proof)


def confirmed(ctx, facts, name, params, key, *, prefix="", collect=False, purpose=None):
    raw = facts.raw(prefix+"events")
    definition = definition_for(ctx.plan, name, params)
    freeze = ctx.plan["freeze"]
    require(type(freeze.get("retention")) is list and len(freeze["retention"]) == len(scenarios.SEQUENCE),
            "incomplete-business-scopes")
    scope = freeze["retention"][scenarios.SEQUENCE.index(params["number"])]
    if params["number"] == 2:
        pair = fields(scope, "candidate red")
        side = {("measure", None): "candidate",
                ("inspect-promotion", "site-read"): "candidate",
                ("inspect-promotion", "comparison"): "candidate",
                ("provision", "comparison"): "red",
                ("inspect-restore", "comparison"): "red"}.get((facts.intent["action"], purpose))
        require(side and bool(prefix) == (purpose is not None), "wrong-comparison-phase")
        scope = pair[side]
    if scope is not None:
        retained(predicates_for(definition=definition), scope, digest(freeze["inspector"]))
    proof = recompute(definition=definition, raw=raw, record_only=scope,
                      key=key, result=facts.get(prefix+"response"), site=ctx.site["local"]["name"])
    if params["number"] == 2:
        if purpose == "site-read":
            # Promotion checks run before the separate red/green comparison capture.
            runtime = facts.prior(["promote"]).get("site")["state"]["runtime"]
        elif purpose == "comparison":
            runtime = facts.get("comparison-runtime")
        else:
            require(not prefix and purpose is None, "wrong-directory-runtime")
            runtime = facts.get("before")
        entry_identity([event_row(line) for line in raw.splitlines()], runtime)
    if collect:
        facts.save(prefix+"business", proof)
    require(canonical(facts.get(prefix+"business")) == canonical(proof), "changed-business-observation")
    return proof["actual"]
