"""Exact core/v1 quantities and resource accounting for a temporary Pod."""
import re
from fractions import Fraction

from .common import digest, fields, identifier, label, require

RESOURCES = ("cpu", "memory", "ephemeral-storage")
SIDES = ("requests", "limits")
SUFFIX = {"n": -9, "u": -6, "m": -3, "": 0, "k": 3, "M": 6,
          "G": 9, "T": 12, "P": 15, "E": 18}
PATTERN = re.compile(r"\+?([0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
                     r"([eE][+-]?[0-9]+|[KMGTPE]i|[numkMGTPE]?)")


def quantity(text):
    match = type(text) is str and len(text) <= 64 and PATTERN.fullmatch(text)
    require(match, "invalid-quantity")
    number, suffix = match.groups()
    if suffix.endswith("i"):
        scale = 1024 ** ("KMGTPE".index(suffix[0]) + 1)
    else:
        power = SUFFIX[suffix] if suffix in SUFFIX else int(suffix[1:])
        require(abs(power) <= 36, "quantity-out-of-range")
        scale = Fraction(10) ** power
    value = Fraction(number) * scale
    require(value <= 2**63 - 1 and 10**9 % value.denominator == 0, "quantity-out-of-range")
    return value


def amount(key, text):
    value = quantity(text)
    scale = 1000 if key == "cpu" else 1
    require(scale % value.denominator == 0, "unsupported-resource-precision")
    return value


def display(key, value):
    if key == "cpu":
        return f"{value * 1000}m"
    if key in ("memory", "ephemeral-storage") and value and value % 2**20 == 0:
        return f"{value // 2**20}Mi"
    return str(value)


def resources(raw):
    fields(raw, "", " ".join(RESOURCES))
    return {k: amount(k, v) for k, v in raw.items()}


def defaults_for(rules):
    defaults = {s: {} for s in SIDES}
    for rule in rules:
        for side, name in zip(SIDES, ("defaultRequest", "default")):
            for key, value in rule.get(name, {}).items():
                defaults[side].setdefault(key, set()).add(value)
    return defaults


def container_resources(container, defaults):
    fields(container, "name image", "resources command args imagePullPolicy")
    label(container["name"])
    require(re.fullmatch(r"[a-z0-9][a-z0-9./:_-]*@sha256:[0-9a-f]{64}",
                         identifier(container["image"])), "unpinned-probe-image")
    digest(container["image"].split("@")[1])
    for key in ("command", "args"):
        words = container.get(key, [])
        require(type(words) is list and all(type(w) is str for w in words), "invalid-command")
    require(container.get("imagePullPolicy", "IfNotPresent") in ("Always", "Never", "IfNotPresent"),
            "invalid-pull-policy")
    raw = fields(container.get("resources", {}), "", "requests limits")
    result = {s: resources(raw.get(s, {})) for s in SIDES}
    # A user-supplied limit defaults an absent request before LimitRange admission.
    for key, value in result["limits"].items():
        result["requests"].setdefault(key, value)
    for side in SIDES:
        for key, choices in defaults[side].items():
            if key not in result[side]:
                require(len(choices) == 1, "ambiguous-default", resource=key)
                result[side][key] = next(iter(choices))
    for key, value in result["limits"].items():
        result["requests"].setdefault(key, value)
        require(result["requests"][key] <= value, "request-exceeds-limit", resource=key)
    return result


def pod_resources(order, rules):
    pod = fields(order["probe"], "apiVersion kind metadata spec")
    require(pod["apiVersion"] == "v1" and pod["kind"] == "Pod", "invalid-probe")
    meta = fields(pod["metadata"], "name namespace", "labels")
    label(meta["name"])
    labels = meta.get("labels", {})
    require(type(labels) is dict and all(type(v) is str for v in labels.values()), "invalid-labels")
    target = order["target"]
    require(meta["namespace"] == target["namespace"], "probe-namespace")
    spec = fields(pod["spec"], "containers restartPolicy",
                  "initContainers overhead activeDeadlineSeconds priorityClassName")
    require(spec["restartPolicy"] == "Never", "probe-must-be-temporary")
    if "activeDeadlineSeconds" in spec:
        seconds = spec["activeDeadlineSeconds"]
        require(type(seconds) is int and seconds > 0, "invalid-deadline")
    if "priorityClassName" in spec:
        identifier(spec["priorityClassName"])
    main, init = spec["containers"], spec.get("initContainers", [])
    require(type(main) is list and main and type(init) is list, "empty-containers")
    defaults = defaults_for(rules)
    all_containers = main + init
    usage = [container_resources(c, defaults) for c in all_containers]
    require(len({c["name"] for c in all_containers}) == len(usage), "duplicate-container")
    require(any(c["name"] == target["container"] and
                c["image"] == target["repository"] + "@" + order["image"] for c in main),
            "candidate-probe-mismatch")
    overhead = resources(spec.get("overhead", {}))
    # The v1.16 LimitRanger sums only keys common to all regular
    # containers, then takes the init peak. Overhead cannot satisfy a min.
    bounds = {s: {} for s in SIDES}
    # ResourceQuota accounts for the actual sum, init peak and Pod overhead.
    cost = {s: {} for s in SIDES}
    regular, startup = usage[:len(main)], usage[len(main):]
    for side in SIDES:
        for key in RESOURCES:
            values = [c[side][key] for c in regular if key in c[side]]
            peaks = [c[side][key] for c in startup if key in c[side]]
            total = sum(values)
            common = [total] if len(values) == len(regular) else []
            if common or peaks:
                bounds[side][key] = max(common + peaks)
            value = max([total] + peaks)
            if side == "requests" or value:
                value += overhead.get(key, 0)
            if value or values or peaks:
                cost[side][key] = value
    return usage, bounds, cost
