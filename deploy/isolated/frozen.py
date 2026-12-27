"""Ordered identities for public intake. Never infer actions, expectations or observations."""
from delivery.common import Blocked, canonical, decode, digest, fields, fingerprint, identifier, require, sha256
from delivery.flow import LIMIT

from . import matrix

KEYS = "keys.json"
RACES = "race-steps-702.jsonl"
AUX = "aux-6.json"
DATA = {KEYS, RACES, AUX}
COUNTS = dict(items=210, races=180, states=702, aux=6)


def ordered(values):
    require(len(values) == len(set(values)), "duplicate-frozen-key")
    return sha256("".join(x + "\n" for x in values).encode())


def stable(value):
    require("#" not in identifier(value), "ambiguous-frozen-key")
    return value


def anchors(refs):
    require(type(refs) is dict and refs.keys() == DATA
            and len({digest(x) for x in refs.values()}) == len(DATA), "wrong-directory-references")


def read_keys(*, originals, references):
    """Verify the independently anchored subset without the action table or a checkout."""
    anchors(references)
    require(type(originals) is dict and originals.keys() == DATA and all(
        type(b) is bytes and 0 < len(b) <= LIMIT and sha256(b) == references[k]
        for k, b in originals.items()), "unanchored-directory-input")
    try:
        keys = fields(decode(originals[KEYS]), "schema rule counts stable_ids_210 logical_keys_210 "
                      "race_ids_180 race_join_keys_702 aux_ids_6")
        require(canonical(keys["counts"]) == canonical(COUNTS) and identifier(keys["schema"])
                and identifier(keys["rule"]), "wrong-directory-contract")
        pins = {k: digest("sha256:" + keys[k]) for k in (
            "stable_ids_210", "logical_keys_210", "race_ids_180", "race_join_keys_702", "aux_ids_6")}
        states = originals[RACES].splitlines()
        aux = decode(originals[AUX])
        require(len(states) == COUNTS["states"] and type(aux) is list
                and len(aux) == COUNTS["aux"], "incomplete-frozen-keys")
        groups, joins, arrivals, focus = [], [], [], []
        seen = []
        for n, line in enumerate(states, 1):
            row = fields(decode(line), "stable_id join_key state_id step arrived_generation "
                         "arrived_kind arrived_department")
            key, step, gen = stable(row["stable_id"]), row["step"], row["arrived_generation"]
            require(type(row["state_id"]) is int and row["state_id"] == n and type(step) is int
                    and row["join_key"] == f"{key}#{step}", "wrong-frozen-step")
            if step == 0:
                require((not groups or sorted(seen) in ([1, 2], [1, 2, 3])) and gen is None
                        and row["arrived_kind"] is row["arrived_department"] is None, "wrong-frozen-start")
                groups.append(key)
                seen = []
            else:
                require(groups and key == groups[-1] and step == len(seen) + 1
                        and type(gen) is int and 1 <= gen <= 3 and gen not in seen
                        and identifier(row["arrived_kind"]) and identifier(row["arrived_department"]),
                        "wrong-frozen-arrival")
                seen.append(gen)
            joins.append(row["join_key"])
            arrivals.append(gen)
        require(sorted(seen) in ([1, 2], [1, 2, 3]), "wrong-frozen-generation")
        for n, row in enumerate(aux, 1):
            require(type(row["aux_ordinal"]) is int and row["aux_ordinal"] == n
                    and canonical(row["writes"]) == canonical(dict(business_write_cap=0,
                        fixture_adjust_cap=0, writes_allowed=[])), "wrong-frozen-aux")
            focus.append(stable(row["stable_id"]))
        require(len(groups) == COUNTS["races"] and ordered(groups) == pins["race_ids_180"]
                and ordered(joins) == pins["race_join_keys_702"] and ordered(focus) == pins["aux_ids_6"]
                and tuple(focus) == matrix.SUPPLEMENTS, "wrong-frozen-sequence")
        return dict(items=None, observed=None, races=len(groups), states=len(states), aux=len(aux),
                    pins=dict(pins, generations=fingerprint(arrivals)))
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Blocked("invalid-directory-input") from None


def bind(source, candidate):
    """Compile only key commitments and the explicit join. Raw action material stays with the custodian."""
    fields(source, "references originals mapping")
    originals = source["originals"]
    require(type(originals) is dict and originals.keys() == DATA
            and all(type(v) is str for v in originals.values()), "invalid-directory-input")
    subset = read_keys(originals={k: v.encode() for k, v in originals.items()}, references=source["references"])
    projection = dict(references=source["references"], pins=subset["pins"], mapping=source["mapping"])
    verify(projection, candidate)
    return projection


def verify(projection, candidate):
    """Recompute all four sequences and the generation at every join, including on reopen."""
    fields(projection, "references pins mapping")
    anchors(projection["references"])
    pins = fields(projection["pins"], "stable_ids_210 logical_keys_210 race_ids_180 race_join_keys_702 "
                  "aux_ids_6 generations")
    digest(pins["logical_keys_210"])  # Opaque until the full action table is available.
    rows = projection["mapping"]
    require(type(rows) is list and len(rows) == COUNTS["items"], "incomplete-frozen-mapping")
    items, groups, joins, arrivals, focus = [], [], [], [], []
    for (case, step), (probe, params) in matrix.program(candidate).items():
        if params.get("abort") is not None:
            continue
        if probe == "browser.focus":
            focus.append(identifier(params.get("supplement")))
            continue
        require(len(items) < len(rows), "wrong-frozen-item")
        row = fields(rows[len(items)], "case step stable_id")
        require((case, step) == (row["case"], row["step"]), "wrong-frozen-item")
        key = stable(row["stable_id"])
        items.append(key)
        if probe == "browser.race":
            groups.append(key)
            order, states = params["order"], params["states"]
            require(params["group"] == key and states[0] in ("open", "issued")
                    and states[1:] == [f"release-{i}" for i in order], "wrong-frozen-release")
            joins.extend(f"{key}#{i}" for i in range(len(states)))
            arrivals.extend([None, *(i + 1 for i in order)])
    require(len(items) == len(rows) and ordered(items) == pins["stable_ids_210"]
            and len(groups) == COUNTS["races"] and ordered(groups) == pins["race_ids_180"]
            and len(joins) == COUNTS["states"] and ordered(joins) == pins["race_join_keys_702"]
            and fingerprint(arrivals) == pins["generations"] and tuple(focus) == matrix.SUPPLEMENTS
            and ordered(focus) == pins["aux_ids_6"], "wrong-frozen-sequence")
