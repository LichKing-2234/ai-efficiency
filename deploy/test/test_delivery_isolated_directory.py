"""Disposable symbols exercise the adapter, never an application oracle or code from another custodian."""
from copy import deepcopy

import test_delivery_isolated as unit
from delivery.common import Blocked, decode, fingerprint, sha256
from delivery.flow import wire
from isolated import directory as plan, frozen, matrix, policy, scenarios


def control(n, params):
    if "variants" not in params:
        return None
    labels = dict(ok="example MARKER(g) display_name", diagnostic="UNMATCHED example MARKER(g)",
                  error="example status 503", real="real")
    order = [i+1 for i in params["order"]]
    rows = [dict(g=i+1, response=labels[k]) for i, k in enumerate(params["variants"])]
    result = dict(completion_order=order, generations=rows, held_endpoint="department-options")
    if n in scenarios.SERIES:
        for key, kind in enumerate(params["variants"]):
            rows[key].update(department=("TWIN_A", "TWIN_B", "TWIN_A")[key], response_kind=kind)
        result.update(held_endpoint="approver-candidates", observe_points=["before", *(f"g={i}" for i in order)])
    elif n == 23:
        rows[0].update(trigger="page 3")
        result.update(then="retry unheld")
    else:
        rows[0].update(trigger="2" if n >= 17 else "TERM_R101")
        rows[1].update(trigger="TERM_NAME")
        result.update(observe_points=["first" if order[0] == 1 else "latest", "final"])
    return result


def documents():
    schema, subset = "test-model/v3", "test-series/v1"
    items, aux, steps, groups = [], [], [], []
    for n in range(1, 217):
        key = "example-" + str(n)
        _, params = scenarios.recipe(n, fingerprint(key))
        writes = dict(business_write_cap=0, fixture_adjust_cap=0, writes_allowed=[])
        actions = ["test " + tag for tag in plan.concepts(n)]
        if n > 210:
            aux.append(dict(schema=subset, stable_id=params["supplement"], aux_ordinal=n-210,
                            writes=writes, actions=actions))
            continue
        timeout = dict(extension="forbidden", page_action_ms=6000)
        if n in (3, 4):
            timeout.update(clock="frozen", response_wait_ms=2500)
        if n == 10:
            timeout.update(absent_check_ms=1200)
        held = control(n, params)
        if held:
            timeout.update(hold_wait_s=6)
        if n == 12:
            writes.update(fixture_adjust_cap="test policy", writes_allowed=["UPDATE SRC_OTHER"])
        if n == 210:
            writes.update(business_write_cap=1, writes_allowed=["PUT /api/v1/admin/quota-reset/approver-configs"],
                          unknown_outcome="never")
        setup = dict(session="U_REP" if n == 24 else "ADMIN", fixture="frozen fixture",
                     browser_context="fresh desktop 1440x900 empty session")
        if n == 1:
            setup.update(browser_context=None)
        if n == 11:
            setup.update(browser_context="fresh empty ADMIN session no prior navigation")
        if n == 27:
            setup.update(browser_context="fresh 390x844 touch")
        if n in (3, 4):
            setup.update(clock="installed paused before entering")
        if n == 12:
            setup.update(fixture_adjust="SNAPSHOT_SWITCH SNAPSHOT_RESTORE policy")
        if n == 210:
            setup.update(position="last", write_permit="one PUT approver-configs policy")
        application = {1: "formal-api-only", 11: "formal admin users", 27: "formal settings 390x844 touch"}
        row = dict(schema=schema, stable_id=key, logical_key="unit-"+str(n), ordinal=n, explicit_save=n == 210,
                   actions=actions, application=application.get(n, "formal settings"), controlled=held,
                   timeouts=timeout, writes=writes,
                   observe_kinds=["test"], public_locators=[dict(example=n)], race_state_count=None,
                   evidence_class="controlled-response" if held else "real-admin-users-cold(required)"
                   if n == 11 else "real-app/api", setup=setup)
        if n == 11:
            row["entry"] = dict(path="/admin/users", query=dict(department_id="EXT(999)"),
                                session="ADMIN", omit_query=["view"])
        if n in scenarios.SERIES:
            groups.append(key)
            row["race_state_count"] = len(params["order"]) + 1
            for step, gen in enumerate([None, *held["completion_order"]]):
                released = held["generations"][gen-1] if step else {}
                steps.append(dict(stable_id=key, join_key=f"{key}#{step}", state_id=len(steps)+1, step=step,
                                  arrived_generation=gen, arrived_department=released.get("department"),
                                  arrived_kind=released.get("response_kind")))
        items.append(row)
    keys = dict(schema=subset, rule="test", counts=frozen.COUNTS, stable_ids_210=frozen.ordered(
        [x["stable_id"] for x in items])[7:], logical_keys_210=frozen.ordered([x["logical_key"] for x in items])[7:],
        race_ids_180=frozen.ordered(groups)[7:], race_join_keys_702=frozen.ordered([x["join_key"] for x in steps])[7:],
        aux_ids_6=frozen.ordered(matrix.SUPPLEMENTS)[7:])
    roles = dict(schema=schema, departments=dict({k: dict(rank=v) for k, v in plan.RANKS.items()},
                 OTHER_ROOT={}, OTHER_TARGET={}), directory_sources=dict(SRC_ACTIVE={}, SRC_OTHER={}),
                 users=dict.fromkeys("ADMIN U_REP U_REP_B U_PEER U_OTHER M_UNMATCHED".split(), "example"),
                 fixture_adjust=dict(SNAPSHOT_SWITCH="example", SNAPSHOT_RESTORE="example"),
                 search_terms=dict.fromkeys(["TERM_"+x for x in
                 "DEB_1 DEB_2 TWIN R101 NAME EXTID PATH_RAW PATH_DISPLAY".split()], "example"),
                 initial_configs=[dict(source="SRC_ACTIVE", department="TWIN_A", approver="U_REP", enabled=True),
                                  dict(source="SRC_ACTIVE", department="TWIN_B", approver="U_REP_B", enabled=False),
                                  dict(source="SRC_OTHER", department="OTHER_TARGET", approver="U_OTHER", enabled=True)])
    rules = dict(schema=schema, data=[dict(id=f"D{i}", rule="test 3 4 5") for i in range(1, 11)],
                 run=[dict(id=f"R{i}", rule="test") for i in (*range(2, 10), 11, 12, 13)])
    entry = dict(schema=schema, item=items[10]["stable_id"], entry=dict(path="/admin/users", query_param="department_id",
                 omit=["view"], session="ADMIN", value="EXT(999)"))
    red = dict(schema=schema, revision=policy.RED["commit"], business_write_cap=0, fixture_adjust_cap=0,
               never_run_on_red=[items[i]["stable_id"] for i in (209, 11)],
               probe=dict(from_items=[items[i]["stable_id"] for i in (1, 28)], steps=[
                   "system/version readiness egress", "ADMIN /settings", "config GET attached", "700", "trigger", "close"]))
    fault = dict(schema=schema, operations=[dict(id=k, operation="example "+v) for k, v in zip(plan.ALTER,
                 ["GET unchanged", "503", "503", "503", "MARKER(g)"])])
    return {frozen.KEYS: keys, frozen.RACES: steps, frozen.AUX: aux, plan.ROWS: items, plan.ROLES: roles,
            plan.RULES: rules, plan.COLD: entry, plan.RECOVERY: red, plan.FAULTS: fault}


def encode(doc):
    raw = {k: b"".join(map(wire, rows)) if k.endswith(".jsonl") else wire(rows) for k, rows in doc.items()}
    refs = {k: sha256(b) for k, b in raw.items()}
    return raw, refs


def sample():
    raw, refs = encode(documents())
    result = plan.read_actions(originals=raw, references_by_name=refs)
    candidate, mapping = [], []
    for r in result["definitions"]:
        n = r["parameters"]["number"]
        case = {2: "name", 12: "read-1", 24: "deny"}.get(n, "synthetic-"+str(n))
        step = "query" if n == 2 else "read"
        mapping.append(dict(case=case, step=step, stable_id=r["stable_id"]))
        candidate.append(dict(case=case, step=step, probe=r["probe"], parameters=r["parameters"]))
    directory = dict(originals={k: b.decode() for k, b in raw.items()}, references=refs, mapping=mapping)
    ops = dict(program=result["program"], controls=list(plan.ALTER), switch=1, restore=1, save=1)
    return candidate, directory, ops


def promoted(rows):
    return [dict(rows[index], case="example", step=step) for step, index in
            (("positive", 0), ("negative", 23), ("side_effects", 1))]


class Program(unit.Offline):
    def test_every_step_and_ordinal_round_trips_without_an_observation(self):
        raw, refs = encode(documents())
        program = plan.read_actions(originals=raw, references_by_name=refs)
        listing = program["listing"]
        self.assertIsNone(program["observed"])
        limits = program["source_recheck_limits"]
        self.assertEqual(limits, {d["stable_id"]: int(d["parameters"]["variants"][-1] == "error")
                                  for d in program["definitions"] if d["parameters"]["number"] in scenarios.SERIES})
        self.assertEqual((len(limits), sum(limits.values())), (180, 60))
        with self.assertRaises(Blocked):
            plan.read_actions(originals={k: raw[k] for k in frozen.DATA},
                              references_by_name={k: refs[k] for k in frozen.DATA})
        self.assertEqual([sum(k == r["kind"] for r in listing) for k in ("item", "race-state", "aux")],
                         [210, 702, 6])
        rows, bundle, operations = sample()
        self.assertEqual([x["parameters"]["number"] for x in rows], list(scenarios.SEQUENCE))
        self.assertEqual(rows[-1]["probe"], "browser.save")
        self.assertEqual([x["probe"] for x in rows].count("browser.save"), 1)
        self.assertEqual(matrix.directory_contract(rows)["states"], 702)
        projected = plan.bind(bundle, rows)
        plan.operations(dict(directory=projected, operations=operations))
        for change in (dict(program=sha256(b"other")), dict(restore=True), dict(controls=list(plan.ALTER[:-1]))):
            with self.assertRaises(Blocked):
                plan.operations(dict(directory=projected, operations=dict(operations, **change)))
        for index in (0, 1, 208, 209, 214):
            wrong = deepcopy(rows)
            wrong[index], wrong[index+1] = wrong[index+1], wrong[index]
            with self.assertRaises(Blocked):
                plan.verify(projected, wrong)

    def test_mixed_instructions_renames_deliveries_roles_and_write_caps_do_not_compile(self):
        base = documents()
        for path, change in (
                (plan.ROLES, lambda d: d["departments"]["TWIN_A"].update(rank=8)),
                (plan.RULES, lambda d: d["data"].pop()),
                (plan.COLD, lambda d: d["entry"].update(omit=[])),
                (plan.RECOVERY, lambda d: d.update(business_write_cap=1)),
                (plan.FAULTS, lambda d: d["operations"].pop()),
                (plan.ROWS, lambda d: d[9].update(logical_key="other")),
                (plan.ROWS, lambda d: d[7].update(actions=d[6]["actions"])),
                (plan.ROWS, lambda d: d[5].update(stable_id=d[4]["stable_id"])),
                (plan.ROWS, lambda d: d[12]["controlled"]["completion_order"].reverse()),
                (plan.ROWS, lambda d: d[22]["controlled"]["generations"][0].update(response="real")),
                (plan.ROWS, lambda d: d[29]["controlled"]["generations"][0].update(response_kind="error")),
                (plan.ROWS, lambda d: d[49].update(race_state_count=3)),
                (plan.ROWS, lambda d: d[200]["timeouts"].update(hold_wait_s=7)),
                (plan.ROWS, lambda d: d[209].update(explicit_save=False)),
                (plan.ROWS, lambda d: d[209]["setup"].pop("write_permit")),
                (plan.ROWS, lambda d: d[209]["setup"].update(position="first")),
                (plan.ROWS, lambda d: d[11]["setup"].update(fixture_adjust="unused")),
                (plan.ROWS, lambda d: d[26]["setup"].update(browser_context="desktop")),
                (plan.ROWS, lambda d: d[10].update(application="mock")),
                (plan.ROWS, lambda d: d[2]["setup"].pop("clock")),
                (plan.ROWS, lambda d: d[20].update(schema="other/v3")),
                (frozen.RACES, lambda d: d[20].update(arrived_kind="wrong")),
                (frozen.RACES, lambda d: d[20].update(arrived_department="wrong")),
                (frozen.AUX, lambda d: d[1].update(actions=d[0]["actions"]))):
            doc = deepcopy(base)
            change(doc[path])
            raw, refs = encode(doc)
            with self.subTest(path=path), self.assertRaises(Blocked):
                plan.read_actions(originals=raw, references_by_name=refs)
        raw, refs = encode(base)
        for key in plan.INPUTS:
            with self.assertRaises(Blocked):
                plan.read_actions(originals={k: b for k, b in raw.items() if k != key}, references_by_name=refs)
