"""Compile an independently pinned action set. Input prose and the optional custodian checker never run."""
import re

from delivery.common import Blocked, canonical, decode, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import LIMIT

from . import frozen, interaction, matrix, scenarios

ROWS = "inputs-210.jsonl"
ROLES = "roles-inputs.json"
RULES = "constraints-inputs.json"
COLD = "cold-entry-inputs.json"
RECOVERY = "red-recovery-inputs.json"
FAULTS = "fault-operations.json"
INPUTS = {*frozen.DATA, ROWS, ROLES, RULES, COLD, RECOVERY, FAULTS}
RANKS = dict(ROOT_A=1, ROOT_B=2, TWIN_A=3, TWIN_B=4, UNMATCHED=5, R101=101, R999=999)
ALTER = ("hold-release", "local-503-browse", "local-503-paging", "local-503-candidates", "marked-real")


def concepts(n):
    """Ordered action discriminants. The custodian anchors the full text; no text is passed to Playwright."""
    opening = ["enter", "picker"]
    target = ["TERM_NAME", "R999"]
    next_page = "next 2"
    if n in (3, 4):
        click = ["80", "pointer next", "219"] if n == 4 else ["299"]
        return ["clock", *opening, "TERM_DEB_1", "120", "TERM_DEB_2", *click, "observe",
                "1", "observe", "450", "observe"]
    if n in scenarios.BROWSE:
        return [*opening, "hold", "next 2" if n >= 17 else "TERM_R101", "TERM_NAME"]
    if n in scenarios.SERIES:
        order, _ = scenarios.PERMUTATIONS[n - 30]
        return ["enter", "hold approver-candidates", *["TWIN_A", "TWIN_B", "TWIN_A"][:len(order)]]
    if n in (25, 26):
        return ["snapshot", *opening, *([next_page] if n == 26 else []), *target, "approver",
                "first", "400", "snapshot"]
    if n in (211, 212):
        return ["390 touch" if n == 211 else "360 touch", "enter", "tap trigger", "tap next",
                "tap option", "tap trigger"]
    if n in (213, 215):
        return ["desktop keyboard" if n == 213 else "mobile keyboard", *opening, "Tab", "Tab", "Enter", "Escape"]
    if n in (214, 216):
        return ["clock", *opening, "type", *(["debounce next"] if n == 216 else [])]
    revisit = ["enter", "picker", "TERM_EXTID", "result", "lookup EXT(999) TERM_TWIN"]
    return {
        1: ["GET department-options 1 6 50 20", "GET 20 EXT(101) TERM_TWIN TERM_NAME TERM_EXTID "
            "TERM_PATH_RAW TERM_PATH_DISPLAY"],
        2: ["enter", "trigger"], 5: [*opening, "next 6", "R101"],
        6: [*opening, "TERM_NAME", "R999 offered"], 7: [*opening, "TERM_EXTID", "R999 offered"],
        8: [*opening, "TERM_PATH_DISPLAY"], 9: [*opening, "TERM_PATH_RAW"],
        10: [*opening, *target, "reopen", next_page, "Escape"],
        11: ["fresh ADMIN", "/admin/users department_id EXT(999)", "no interaction"],
        12: [*opening, "TERM_EXTID", "R999", "leave", "SNAPSHOT_SWITCH", *revisit,
             "leave", "SNAPSHOT_RESTORE", *revisit, "finally SNAPSHOT_RESTORE"],
        21: [*opening, "UNMATCHED", "picker", "TWIN_A", "approver"],
        22: [*opening, "TERM_TWIN", "TWIN_A", "picker", "TERM_TWIN", "TWIN_B"],
        23: [*opening, next_page, "hold 3", "503", "unhold", "retry"],
        24: ["U_REP", "auth/me", "settings", "department-options", "directory/departments",
             "approver-candidates EXT(3)", "approver-configs", "notification-settings"],
        27: ["390x844 touch", *opening, "boxes scroll", next_page, *target],
        28: ["enter", "focus", "Enter", "Escape", "Enter", "TERM_TWIN", "ArrowDown", "Home", "ArrowDown", "Enter"],
        29: ["enter", "700", "picker", *target, "800"],
        210: ["snapshot", "GET notification-settings", *opening, *target, "approver", "U_REP",
              "trusted click save", "GET approver-configs", "db read", "reload", "GET notification-settings",
              "snapshot"],
    }[n]


def matches(text, spec):
    value = identifier(text)
    for token in spec.split():
        hit = re.search(r"(?<![a-zA-Z0-9_])" + re.escape(token) + r"(?![a-zA-Z0-9_])", value)
        if not hit:
            return False
        value = value[hit.end():]
    return True


def instructions(values, expected):
    require(type(values) is list and len(values) == len(expected)
            and all(matches(a, b) for a, b in zip(values, expected)), "wrong-directory-instructions")


def dependencies(doc, items):
    from .policy import RED
    roles, rules, cold, red = (doc[k] for k in (ROLES, RULES, COLD, RECOVERY))
    dept = roles["departments"]
    require(canonical({k: dept[k]["rank"] for k in RANKS}) == canonical(RANKS)
            and {"OTHER_ROOT", "OTHER_TARGET"} <= dept.keys()
            and set(roles["directory_sources"]) == {"SRC_ACTIVE", "SRC_OTHER"}
            and set(roles["users"]) == {"ADMIN", "U_REP", "U_PEER", "U_OTHER", "U_REP_B", "M_UNMATCHED"}
            and set(roles["fixture_adjust"]) == {"SNAPSHOT_SWITCH", "SNAPSHOT_RESTORE"}
            and set(roles["search_terms"]) == {"TERM_DEB_1", "TERM_DEB_2", "TERM_TWIN", "TERM_R101",
                "TERM_NAME", "TERM_EXTID", "TERM_PATH_RAW", "TERM_PATH_DISPLAY"}, "wrong-directory-roles")
    initial = [[r[k] for k in ("source", "department", "approver", "enabled")] for r in roles["initial_configs"]]
    require(canonical(initial) == canonical([["SRC_ACTIVE", "TWIN_A", "U_REP", True],
             ["SRC_ACTIVE", "TWIN_B", "U_REP_B", False], ["SRC_OTHER", "OTHER_TARGET", "U_OTHER", True]])
            and [r["id"] for r in rules["data"]] == [f"D{i}" for i in range(1, 11)]
            and [r["id"] for r in rules["run"]] == [f"R{i}" for i in (*range(2, 10), 11, 12, 13)]
            and matches(rules["data"][8]["rule"], "3 4 5"), "wrong-directory-fixture")
    entry = cold["entry"]
    require(cold["item"] == items[10]["stable_id"] and entry["session"] == "ADMIN"
            and entry["path"] == "/admin/users" and entry["query_param"] == "department_id"
            and entry["omit"] == ["view"] and matches(entry["value"], "EXT(999)")
            and items[10]["entry"] == dict(path=entry["path"], query={"department_id": "EXT(999)"},
                session="ADMIN", omit_query=["view"]), "wrong-directory-entry")
    require(red["revision"] == RED["commit"]
            and canonical([red["business_write_cap"], red["fixture_adjust_cap"]]) == b"[0,0]"
            and red["probe"]["from_items"] == [items[i]["stable_id"] for i in (1, 28)]
            and red["never_run_on_red"] == [items[i]["stable_id"] for i in (209, 11)],
            "wrong-directory-recovery")
    instructions(red["probe"]["steps"], ["system/version readiness egress", "ADMIN /settings", "config GET attached",
                                       "700", "trigger", "close"])
    ops = doc[FAULTS]["operations"]
    require([r["id"] for r in ops] == list(ALTER), "wrong-directory-controls")
    instructions([r["operation"] for r in ops], ["GET unchanged", "503", "503", "503", "MARKER(g)"])


def controlled(row, profile, states):
    n = row["ordinal"]
    if "variants" not in profile:
        require(row["controlled"] is row["race_state_count"] is None, "unexpected-directory-control")
        return
    spec = row["controlled"]
    order, variants = profile["order"], profile["variants"]
    gens = spec["generations"]
    candidate = n in scenarios.SERIES
    require(spec["held_endpoint"] == ("approver-candidates" if candidate else "department-options")
            and canonical(spec["completion_order"]) == canonical([k+1 for k in order])
            and len(gens) == len(order)
            and canonical([r["g"] for r in gens]) == canonical(list(range(1, len(gens)+1))),
            "wrong-directory-release")
    if candidate:
        require(type(row["race_state_count"]) is int and row["race_state_count"] == len(gens)+1
                and [r["department"] for r in gens] == ["TWIN_A", "TWIN_B", "TWIN_A"][:len(gens)]
                and [r["response_kind"] for r in gens] == variants, "wrong-directory-generation")
        instructions(spec["observe_points"], ["before", *(f"g={i+1}" for i in order)])
        require(states[0]["stable_id"] == row["stable_id"] and states[0]["step"] == 0,
                "wrong-directory-start")
        for i, k in enumerate(order, 1):
            state = states[i]
            require(state["stable_id"] == row["stable_id"] and state["step"] == i
                    and state["arrived_generation"] == k+1 and state["arrived_kind"] == variants[k]
                    and state["arrived_department"] == gens[k]["department"], "wrong-directory-arrival")
    else:
        require(row["race_state_count"] is None, "unexpected-directory-state")
        if n == 23:
            require(matches(gens[0]["trigger"], "3") and matches(spec["then"], "retry unheld"),
                    "wrong-directory-retry")
        else:
            instructions([x["trigger"] for x in gens], ["2" if n >= 17 else "TERM_R101", "TERM_NAME"])
            instructions(spec["observe_points"], ["first" if order[0] == 0 else "latest", "final"])
    descriptions = dict(error="503", ok="MARKER(g) display_name", diagnostic="UNMATCHED MARKER(g)", real="real")
    instructions([r["response"] for r in gens], [descriptions[k] for k in variants])


def item(row, n, profile):
    instructions(row["actions"], concepts(n))
    write = row["writes"]
    if n in (12, 210):
        fields(write, "business_write_cap fixture_adjust_cap writes_allowed", "unknown_outcome")
        require(canonical(write["business_write_cap"]) == canonical(int(n == 210))
                and len(write["writes_allowed"]) == 1, "wrong-directory-write")
        if n == 12:
            require(matches(write["writes_allowed"][0], "UPDATE SRC_OTHER")
                    and matches(write["fixture_adjust_cap"], "policy"), "wrong-directory-switch")
        else:
            require(matches(write["writes_allowed"][0], "PUT /api/v1/admin/quota-reset/approver-configs")
                    and matches(write["unknown_outcome"], "never") and canonical(write["fixture_adjust_cap"]) == b"0",
                    "wrong-directory-save")
    else:
        require(canonical(write) == canonical(dict(business_write_cap=0, fixture_adjust_cap=0, writes_allowed=[])),
                "wrong-directory-write")
    if n in scenarios.AUXILIARY:
        return
    fields(row, "actions application controlled evidence_class explicit_save logical_key observe_kinds ordinal "
           "public_locators race_state_count schema setup stable_id timeouts writes", "entry" if n == 11 else "")
    extra = {3: "clock", 4: "clock", 12: "fixture_adjust", 210: "position write_permit"}
    setup = fields(row["setup"], "fixture session browser_context " + extra.get(n, ""))
    surface = {1: "formal-api-only", 11: "formal admin users", 27: "formal settings 390x844 touch"}
    require(matches(setup["fixture"], "frozen fixture") and matches(row["application"], surface.get(n, "formal settings")),
            "wrong-directory-surface")
    if n != 1:
        viewport = {11: "fresh empty ADMIN session no prior navigation", 27: "fresh 390x844 touch"}
        require(matches(setup["browser_context"], viewport.get(n, "fresh desktop 1440x900 empty session")),
                "wrong-directory-context")
    if n == 12:
        require(matches(setup["fixture_adjust"], "SNAPSHOT_SWITCH SNAPSHOT_RESTORE policy"), "wrong-directory-switch")
    if n == 210:
        require(matches(setup["position"], "last") and matches(setup["write_permit"], "one PUT approver-configs policy"),
                "wrong-directory-save")
    timeout = dict(extension="forbidden", page_action_ms=6000)
    if "variants" in profile:
        timeout.update(hold_wait_s=6)
    if n in (3, 4):
        require(matches(setup["clock"], "installed paused before entering"), "wrong-directory-clock")
        timeout.update(clock="frozen", response_wait_ms=2500)
    if n == 10:
        timeout.update(absent_check_ms=1200)
    evidence = "controlled-response" if "variants" in profile else (
        "real-admin-users-cold(required)" if n == 11 else "real-app/api")
    require(type(row["ordinal"]) is int and row["ordinal"] == n and row["explicit_save"] is (n == 210)
            and row["setup"]["session"] == ("U_REP" if n == 24 else "ADMIN")
            and canonical(row["timeouts"]) == canonical(timeout) and row["evidence_class"] == evidence
            and (n == 1) == (row["setup"]["browser_context"] is None)
            and row["observe_kinds"] and row["public_locators"], "wrong-directory-action")


def references(refs):
    require(type(refs) is dict and refs.keys() == INPUTS and len({digest(r) for r in refs.values()}) == len(refs),
            "wrong-directory-references")


def read_actions(*, originals, references_by_name):
    """Static preparation only. Return the case-neutral probes and ordered join list, never a pass count."""
    references(references_by_name)
    require(type(originals) is dict and originals.keys() == INPUTS and all(type(b) is bytes and 0 < len(b) <= LIMIT
            and sha256(b) == references_by_name[k] for k, b in originals.items()), "unanchored-directory-input")
    subset = frozen.read_keys(originals={k: originals[k] for k in frozen.DATA},
                              references={k: references_by_name[k] for k in frozen.DATA})
    try:
        doc = {k: decode(raw) for k, raw in originals.items() if k not in (ROWS, frozen.RACES)}
        items = [decode(b) for b in originals[ROWS].splitlines()]
        states = [decode(b) for b in originals[frozen.RACES].splitlines()]
        aux = doc[frozen.AUX]
        schema, legacy = doc[ROLES]["schema"], doc[frozen.KEYS]["schema"]
        require(len(items) == 210 and schema.endswith("/v3") and legacy.endswith("/v1")
                and all(r["schema"] == schema for r in (*items, *(doc[k] for k in (COLD, RULES, RECOVERY, FAULTS))))
                and all(r["schema"] == legacy for r in aux), "mixed-directory-version")
        dependencies(doc, items)
        index = 0
        definitions, listing = [], []
        for n in scenarios.SEQUENCE:
            row = aux[n-211] if n in scenarios.AUXILIARY else items[n-1]
            key = frozen.stable(row["stable_id"])
            probe, params = scenarios.recipe(n, fingerprint(key))
            item(row, n, params)
            label = "aux" if n in scenarios.AUXILIARY else "item"
            if label == "item":
                controlled(row, params, states[index:])
            definitions.append(dict(stable_id=key, logical_key=identifier(row.get("logical_key", key)),
                                    probe=probe, parameters=params))
            listing.append(dict(stable_id=key, kind=label))
            if n in scenarios.SERIES:
                listing.extend(dict(stable_id=key, kind="race-state", step=i) for i in range(len(params["states"])))
                index += len(params["states"])
        pins = subset["pins"]
        require(index == len(states) and frozen.ordered([r["stable_id"] for r in items]) == pins["stable_ids_210"]
                and frozen.ordered([r["logical_key"] for r in items]) == pins["logical_keys_210"],
                "wrong-directory-items")
        limits = {d["stable_id"]: interaction.recheck_limit(d["parameters"]) for d in definitions
                  if d["parameters"].get("race") == "candidate"}
        return dict(definitions=definitions, listing=listing, observed=None, pins=pins, source_recheck_limits=limits,
                    program=fingerprint(dict(definitions=definitions, references=references_by_name)))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        raise Blocked("invalid-directory-input") from None


def bind(directory, candidate):
    fields(directory, "references originals mapping")
    result = read_actions(originals={k: v.encode() for k, v in directory["originals"].items()},
                          references_by_name=directory["references"])
    mapping = directory["mapping"]
    require(type(mapping) is list and len(mapping) == len(result["definitions"])
            and all(m["stable_id"] == row["stable_id"] for m, row in zip(mapping, result["definitions"])),
            "wrong-directory-items")
    projection = dict(references=directory["references"], mapping=mapping, program=result["program"],
                      logical=[r["logical_key"] for r in result["definitions"]], pins=result["pins"])
    verify(projection, candidate)
    return projection


def verify(projection, candidate):
    fields(projection, "references mapping program logical pins")
    references(projection["references"])
    keys, logical = projection["mapping"], projection["logical"]
    require(type(keys) is type(logical) is list and len(keys) == len(logical) == len(scenarios.SEQUENCE),
            "incomplete-directory-mapping")
    definitions = []
    regular, groups, joins, generations, labels, focus = [], [], [], [], [], []
    for (case, step), (name, params) in matrix.program(candidate).items():
        i = len(definitions)
        require(i < len(keys), "wrong-directory-items")
        row = fields(keys[i], "case step stable_id")
        key = frozen.stable(row["stable_id"])
        n = scenarios.SEQUENCE[i]
        expected = scenarios.recipe(n, fingerprint(key))
        require((case, step) == (row["case"], row["step"]) and name == expected[0]
                and canonical(params) == canonical(expected[1]), "wrong-directory-step")
        definitions.append(dict(stable_id=key, logical_key=identifier(logical[i]), probe=name, parameters=params))
        if n in scenarios.AUXILIARY:
            focus.append(key)
        else:
            regular.append(key)
            labels.append(logical[i])
        if n in scenarios.SERIES:
            groups.append(key)
            joins.extend(f"{key}#{step}" for step in range(len(params["states"])))
            generations.extend([None, *(k+1 for k in params["order"])])
    require(len(set(regular + focus)) == len(definitions) and tuple(focus) == matrix.SUPPLEMENTS
            and projection["pins"] == dict(stable_ids_210=frozen.ordered(regular), logical_keys_210=frozen.ordered(labels),
                race_ids_180=frozen.ordered(groups), race_join_keys_702=frozen.ordered(joins),
                aux_ids_6=frozen.ordered(focus), generations=fingerprint(generations))
            and projection["program"] == fingerprint(dict(definitions=definitions, references=projection["references"])),
            "wrong-directory-program")


def operations(freeze):
    """Check the separately supplied scope. The action set itself can never grant these permissions."""
    ops = fields(freeze["operations"], "program controls switch restore save")
    require(ops["program"] == freeze["directory"]["program"] and ops["controls"] == list(ALTER)
            and canonical([ops[k] for k in ("switch", "restore", "save")]) == b"[1,1,1]",
            "wrong-directory-permissions")
