"""A finite probe vocabulary. A frozen case maps to one claim, never a batch command."""
from delivery.common import fields, identifier, require

from .probe import QUERIES
from . import scenarios

READS = {*QUERIES, "api.candidates", "api.unmatched", "api.deny", "browser.open", "browser.search",
         "browser.page", "browser.restore", "browser.cold", "browser.deny", "browser.mobile",
         "browser.keyboard", "browser.reorder", "browser.aba", "browser.race", "browser.focus"}
WRITES = {"browser.save", "browser.source"}
READS.update(set(scenarios.NAMES.values()) - WRITES)
FOCUS = ("tap-open", "tap-next", "tap-disabled", "tab", "enter", "escape")
SUPPLEMENTS = scenarios.FOCUS
RACES = ("search", "page", "cold", "candidate", "source")


def parameters(probe, value):
    if type(value) is dict and "number" in value:
        return scenarios.parameters(probe, value)
    require(probe not in {"api.matrix", "browser.entry", "browser.debounce", "browser.browse", "browser.target",
                          "browser.twins", "browser.retry", "browser.pick", "browser.preload"}, "missing-directory-action")
    if probe == "browser.save" and value:
        fields(value, "sequence")
        require(value["sequence"] == "late-source", "invalid-save-sequence")
        return value
    if probe not in ("browser.race", "browser.focus"):
        fields(value, "")
        return value
    if probe == "browser.focus":
        fields(value, "surface width control", "supplement device")
        control = value["control"]
        if "supplement" in value or "device" in value:
            label, device = value.get("supplement"), value.get("device")
            require(label in SUPPLEMENTS and device in ("desktop", "touch")
                    and control in (*FOCUS, "focus-next", "focus-click", "tab-enter")
                    and (not control.startswith("tap-") or device == "touch"), "invalid-focus-control")
            if label.startswith("touch-"):
                require(device == "touch" and label == "touch-" + str(value["width"])
                        and control.startswith("tap-"), "wrong-touch-observation")
            elif label.startswith("tab-"):
                require(control in ("tab", "tab-enter") and (label == "tab-mobile") == (device == "touch"),
                        "wrong-tab-observation")
            else:
                require(control == ("focus-click" if label == "focus-click" else "focus-next"),
                        "wrong-focus-observation")
        else:
            require(control in FOCUS, "invalid-focus-control")
    else:
        fields(value, "surface width group race order abort states")
        identifier(value["group"])
        order = value["order"]
        require(value["race"] in RACES and type(order) is list and len(order) in (2, 3)
                and all(type(x) is int for x in order) and sorted(order) == list(range(len(order)))
                and (value["abort"] is None or type(value["abort"]) is int and value["abort"] in order),
                "invalid-response-order")
        states = value["states"]
        possible = {"open", "issued", "settled", *("release-" + str(i) for i in order)}
        require(type(states) is list and states and all(type(x) is str and x in possible for x in states)
                and len(set(states)) == len(states), "invalid-race-states")
        require(value["race"] != "cold" or value["surface"] == "users", "wrong-race-surface")
        require(value["race"] not in ("candidate", "source") or value["surface"] == "approval",
                "wrong-race-surface")
    require(value["surface"] in ("users", "approval") and type(value["width"]) is int
            and 320 <= value["width"] <= 1920, "invalid-probe-viewport")
    return value


def program(bindings):
    require(type(bindings) is list and bindings, "missing-probe-bindings")
    mapped, groups, writes, supplements = {}, set(), set(), set()
    for item in bindings:
        fields(item, "case step probe", "parameters")
        key = identifier(item["case"]), identifier(item["step"])
        probe = identifier(item["probe"])
        require(key not in mapped and probe in READS | WRITES, "invalid-probe-binding")
        args = parameters(probe, item.get("parameters", {}))
        if probe == "browser.race":
            require(args["group"] not in groups, "duplicate-response-group")
            groups.add(args["group"])
        if "supplement" in args:
            require(args["supplement"] not in supplements, "duplicate-focus-supplement")
            supplements.add(args["supplement"])
        if probe in WRITES:
            require(probe not in writes, "duplicate-isolated-write")
            writes.add(probe)
        mapped[key] = probe, args
    return mapped


def inventory(bindings):
    """Cardinality of the supplied inputs only, never observed coverage or a verdict."""
    probes = list(program(bindings).values())
    races = [args for name, args in probes if name == "browser.race" and args["abort"] is None]
    faults = [args for name, args in probes if name == "browser.race" and args["abort"] is not None]
    focus = [args.get("supplement", args["control"]) for name, args in probes if name == "browser.focus"]
    return dict(groups=len(races), states=sum(len(x["states"]) for x in races),
                injections=len(faults), injected_states=sum(len(x["states"]) for x in faults),
                focus=focus, steps=len(probes), checkpoints=len(probes) - len(faults) - len(focus))


def directory_contract(bindings):
    """The published denominators only. No inferred thresholds or generated expected results."""
    totals = inventory(bindings)
    if any("number" in b.get("parameters", {}) for b in bindings):
        require(tuple(b.get("parameters", {}).get("number") for b in bindings) == scenarios.SEQUENCE,
                "incomplete-directory-matrix")
    require((totals["checkpoints"], totals["groups"], totals["states"]) == (210, 180, 702)
            and len(totals["focus"]) == len(SUPPLEMENTS) and set(totals["focus"]) == set(SUPPLEMENTS),
            "incomplete-directory-matrix")
    return totals
