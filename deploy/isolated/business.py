"""Freeze typed predicates before admission and independently re-read sealed observations."""
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from delivery.common import Blocked, canonical, decode, digest, fields, fingerprint, identifier, require, sha256

from . import frozen, interaction, predicates as rules, probe, scenarios
from .evidence import check_capture
from .observations import entry_identity, rows


ENDPOINTS = {probe.ME: "me", probe.CONFIGS: "configs", probe.CANDIDATES: "candidates",
             probe.OPTIONS: "options", probe.LEGACY: "legacy", probe.NOTIFY: "notifications",
             probe.VERSION: "version", probe.READY: "ready"}
VIEW = ("section legacy label controls options selected choices candidates rows diagnostic errors error "
        "pager next save expanded query overflow focus approver notices listbox active")
COPY = {
    "placeholder": ("Select department", "选择部门"),
    "unselected": ("Department", "部门"),
    "all": ("All departments", "全部部门"),
    "select-member": ("Select a department member", "选择该部门成员"),
    "loading": ("Loading...", "加载中..."),
    "load-error": ("Failed to load departments.", "加载部门失败。"),
    "candidates-error": ("Failed to load approvers. Select the department again.", "审批人加载失败，请重新选择部门。"),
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
                    ("controls", "options", "choices", "candidates", "rows", "errors", "focus", "notices"))
                and all(type(value[name]) is int for name in ("section", "legacy"))
                and type(value["overflow"]) is bool and len(value["focus"]) == 4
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


def packet(definition, checks, record_only):
    # Commit separately to the compared values. The field needs the scope,
    # never the independent expected values or their private rationale.
    return dict(schema=SCHEMA, binding=fingerprint(definition), checks=fingerprint(checks), record_only=record_only)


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


def expectation(*, definition, predicates):
    """Compile a complete, independently authored key. Only the digest enters the suite."""
    schema = predicates_for(definition=definition)
    fields(predicates, "schema binding checks record_only")
    excluded = retained(schema, predicates["record_only"])
    requested, domains = predicates["checks"], schema["checks"]
    require(predicates["schema"] == schema["schema"] and predicates["binding"] == schema["binding"]
            and type(requested) is dict and requested and requested.keys() == domains.keys() - excluded
            and all(any(type(requested[k]) is type(v) and requested[k] == v for v in domain)
                    for k, domain in domains.items() if k not in excluded), "invalid-business-predicates")
    return fingerprint(packet(definition, requested, predicates["record_only"]))


def compile_predicates(*, originals, references_by_name, candidate, red):
    """Custodian side only. Re-read the approved program before compiling the ordered suite."""
    from .directory import read_actions
    actions = read_actions(originals=originals, references_by_name=references_by_name)
    definitions = actions["definitions"]
    require(type(candidate) is list and len(candidate) == len(definitions), "incomplete-business-suite")
    steps = [dict(stable_id=d["stable_id"], expect=expectation(definition=d, predicates=p))
             for d, p in zip(definitions, candidate)]
    defect = expectation(definition=definitions[1], predicates=red)
    require(red["record_only"] == candidate[1]["record_only"] and defect != steps[1]["expect"],
            "indistinguishable-business-baseline")
    projected = [packet(d, p["checks"], p["record_only"]) for d, p in zip(definitions, candidate)]
    require(len({p["record_only"]["inspector"] for p in projected if p["record_only"]}) <= 1,
            "mixed-business-inspector")
    selection = dict(schema=SCHEMA, program=actions["program"], steps=projected, red=fingerprint(red["checks"]))
    return dict(program=actions["program"], steps=steps, defect=defect, selection=selection)


def definitions(directory):
    for i, n in enumerate(scenarios.SEQUENCE):
        stable = directory["mapping"][i]["stable_id"]
        name, params = scenarios.recipe(n, fingerprint(stable))
        yield dict(stable_id=stable, logical_key=directory["logical"][i], probe=name, parameters=params)


def bind_selection(oracle, directory):
    """Intake rechecks each step digest and retains only the pre-authorized record-only scopes."""
    selection = fields(oracle["selection"], "schema program steps red")
    commitments = selection["steps"]
    suite = [s for case in oracle["cases"] for s in case["steps"]]
    require(selection["schema"] == SCHEMA and selection["program"] == directory["program"]
            and type(commitments) is list and len(commitments) == len(suite) == len(scenarios.SEQUENCE),
            "unbound-business-selection")
    scopes = []
    for d, row, step in zip(definitions(directory), commitments, suite):
        fields(row, "schema binding checks record_only")
        require(row["schema"] == SCHEMA and row["binding"] == fingerprint(d)
                and digest(row["checks"]) not in (fingerprint({}), fingerprint(None), sha256(b""))
                and fingerprint(row) == step["expect"], "wrong-business-commitment")
        retained(predicates_for(definition=d), row["record_only"], oracle["inspector"])
        scopes.append(row["record_only"])
    red = dict(commitments[1], checks=digest(selection["red"]))
    require(red["checks"] not in (fingerprint({}), fingerprint(None), sha256(b""))
            and fingerprint(red) == oracle["red"]["defect"] and red != commitments[1], "invalid-red-commitment")
    return scopes


def verify_scopes(freeze):
    scopes = freeze["retention"]
    require(type(scopes) is list and len(scopes) == len(scenarios.SEQUENCE), "incomplete-business-scopes")
    for d, scope in zip(definitions(freeze["directory"]), scopes):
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
            return candidate+(self.user(int(number)) if number.isdecimal() else "unknown")
        return name

    def view(self, data):
        signals = data["signals"]
        controls = []
        for box, surface, details in zip(data["boxes"], data["surfaces"], signals["details"]):
            name, disabled, x, y, w, h = box
            _, visibility, hit, selected = surface
            visible = visibility == "visible" and w > 0 and h > 0
            inside_x = 0 <= x and x+w <= data["width"]
            inside_y = 0 <= y and y+h <= data["height"]
            titles = ["matches-label" if name == interaction.TRIGGER and t and t == data["label"]
                      else self.value(t) for t in details[2:4]]
            controls.append([self.control(name), not disabled, visible, inside_x and inside_y, hit, selected,
                             details[1], *titles, details[4], inside_x, inside_y])
        notices = []
        for name in ("messages", "alerts", "diagnostic", "following"):
            lines = signals[name] if name in ("messages", "alerts") else [signals[name]]
            notices.extend([name, self.control(line[0]), line[1], self.displayed(line[2])]
                           for line in lines if line is not None)
        return dict(section=data["section"], legacy=data["entry"], label=self.value(data["label"]),
                    controls=controls, options=[[self.control(k), visible, self.displayed(text)]
                                                for k, visible, text in signals["options"]],
                    choices=[self.displayed(x) for x in data["choices"]],
                    candidates=[self.displayed(x) for x in data["fullChoices"]],
                    selected=self.displayed(data["selected"]), rows=[self.displayed(x) for x in data["rows"]],
                    diagnostic=self.displayed(data["diagnostics"]), errors=[self.displayed(x) for x in data["errors"]],
                    error=self.displayed(data["errorText"]),
                    pager=None if data["pager"] is None else re.findall(r"[0-9]+", data["pager"]),
                    next=data["disabled"], save=data["save"], expanded=data["open"],
                    query=self.value(data["query"]), overflow=data["scroll"] > data["width"],
                    focus=[self.control(data["focused"]), data["focused_next"], data["focused_tag"], signals["list_focus"]],
                    approver=signals["approver"], notices=notices, active=self.control(signals["active"]),
                    listbox=signals["list"][-1] if signals["list"] else None)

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

    def reply(self, path, raw):
        if raw is None:
            return None
        reply = decode(raw.encode())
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
    phase = "initial"
    for r in events:
        if r["event"] in ("action", "view"):
            phase = f"{r['index']}:{r['name']}"
            if r["event"] == "view":
                values["view/"+phase] = names.view(r["state"])
        elif r["event"] == "state":
            values["state/"+r["point"]] = names.view(r["state"])
        elif r["event"] == "dom" and r["input_type"] in ("keydown", "input", "touchstart", "click"):
            values["inputs"].append([phase, r["input_type"], names.control(r["target"]), r["key"],
                                     r["trusted"], names.value(r["value"])])
        elif r["event"] == "service":
            path = urlsplit(r["path"])
            rid = r["seq"]
            reply = responses[rid]
            if r["channel"] == "api":
                values["api"].append([ENDPOINTS[path.path], names.query(path.query), reply["status"],
                                      names.reply(path.path, reply.get("body"))])
            elif r["channel"] == "browser" and path.path in (
                    probe.OPTIONS, probe.CONFIGS, probe.CANDIDATES, probe.LEGACY):
                content = names.reply(path.path, bodies[rid])
                values["browser"].append([phase, r["method"], ENDPOINTS[path.path], names.query(r["query"]),
                                          reply["channel"], reply["status"], content])
                if rid in upstream:
                    origin = upstream[rid]
                    i = origin["index"]
                    values[f"generation/{i+1}"] = [params["order"].index(i)+1, params["variants"][i],
                                                   names.reply(path.path, origin["body"]), content]
    return values


def verified_events(definition, raw, key, result, site):
    fields_for(definition=definition)
    require("failure" not in result, "unobserved-business-step")
    check_capture(raw, key, definition["probe"], definition["parameters"], result, site=site)
    return [decode(line) for line in raw.splitlines()]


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
            if rid in bodies:
                replies.append(dict(request_index=len(requests)-1, response=responses[rid], body=bodies[rid]))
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
                frames=[r for r in events if r["event"] in ("view", "state")],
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
        # Out-of-domain observations are real product differences. Never compile
        # them as an expectation or discard the underlying vector.
        return dict(actual=fingerprint(packet(definition, checks, record_only)), vector=fingerprint(result["vector"]),
                    events=sha256(raw), projection=fingerprint(values), values=values, checks=checks,
                    record_only=record_only, recorded={k: complete[k] for k in sorted(excluded)})
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, RecursionError):
        raise Blocked("incomplete-business-observation") from None


def judge(*, definition, predicates, frozen, raw, key, result, site):
    """Read-only inspector. The expected digest must come from the previously anchored suite."""
    require(expectation(definition=definition, predicates=predicates) == frozen, "changed-business-predicates")
    proof = recompute(definition=definition, raw=raw, key=key, result=result, site=site,
                      record_only=predicates["record_only"])
    differences = [k for k, v in predicates["checks"].items() if canonical(v) != canonical(proof["checks"][k])]
    require((not differences) == (proof["actual"] == frozen), "inconsistent-business-comparison")
    return dict(frozen=frozen, differences=sorted(differences), matched=not differences, **proof)


def confirmed(ctx, facts, name, params, key, *, prefix="", collect=False, purpose=None):
    raw = facts.raw(prefix+"events")
    definition = definition_for(ctx.plan, name, params)
    freeze = ctx.plan["freeze"]
    require(type(freeze.get("retention")) is list and len(freeze["retention"]) == len(scenarios.SEQUENCE),
            "incomplete-business-scopes")
    scope = freeze["retention"][scenarios.SEQUENCE.index(params["number"])]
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
        entry_identity([decode(line) for line in raw.splitlines()], runtime)
    if collect:
        facts.save(prefix+"business", proof)
    require(canonical(facts.get(prefix+"business")) == canonical(proof), "changed-business-observation")
    return proof["actual"]
