"""Read-only core/v1 inputs, LimitRange intersections and ResourceQuota headroom."""
import os
import subprocess
import time
from pathlib import Path

from .common import (MAX_AGE, PROJECTIONS, decode, digest, envelope, fields, fingerprint, identifier,
                     label, proof_rows, require)
from .quantities import RESOURCES, SIDES, amount, display, pod_resources, quantity, resources


def admission_scope(plan):
    return {"order": plan["data"]["order"], "plan": fingerprint(plan),
            "target": plan["data"]["baseline"]["comparison"]["target"]}


def verify_admission(order, plan, receipt, at):
    """Verify a previously authorized, redacted server dry-run. Never submit a Pod."""
    require("admission" in order, "missing-projections")
    fields(receipt, "source order plan target probe image dryRun status observed_at checks evidence")
    require(all(receipt[k] == v for k, v in admission_scope(plan).items())
            and receipt["probe"] == fingerprint(order["probe"]) and receipt["image"] == order["image"],
            "wrong-admission-scope")
    observed = receipt["observed_at"]
    require(type(observed) is int and 0 <= at - observed <= MAX_AGE,
            "stale-or-future-evidence")
    require(observed > plan["at"], "admission-not-newer")
    require(receipt["source"] == "approved-server-dry-run" and receipt["dryRun"] == "All",
            "unapproved-dry-run")
    require(receipt["status"] == 201, "admission-denied")
    checks = fields(receipt["checks"], " ".join(PROJECTIONS))
    for key in PROJECTIONS:
        check = fields(checks[key], "verified actual")
        require(check["verified"] is True and check["actual"] == order["admission"][key],
                "unverified-projection", projection=key)
    return digest(receipt["evidence"])


def collect(order, context, namespace, kubeconfig, challenge):
    """The sole live adapter. No discovery, context switching, or raw output."""
    target = order["target"]
    require(context == target["context"] and namespace == target["namespace"], "wrong-target")
    require(kubeconfig and Path(kubeconfig).is_absolute() and Path(kubeconfig).is_file(),
            "explicit-kubeconfig-required")
    data = {"target": target, "challenge": challenge, "observed_at": int(time.time())}
    for key, kind in (("limits", "LimitRange"), ("quotas", "ResourceQuota")):
        resource = kind.lower() + "s"
        result = subprocess.run(
            ["kubectl", "--context=" + context, "--namespace=" + namespace,
             "--kubeconfig=" + kubeconfig, "--request-timeout=15s", "get",
             "--raw=/api/v1/namespaces/" + namespace + "/" + resource],
            env={"PATH": os.environ["PATH"], "KUBECTL_KUBERC": "false", "GIT_ALLOW_PROTOCOL": "",
                 "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
        require(result.returncode == 0, "collection-failed")
        data[key] = decode(result.stdout)
        objects(data[key], kind, namespace)
    data["evidence"] = fingerprint(data)
    return data


def objects(data, kind, namespace):
    fields(data, "apiVersion kind metadata items")
    require(data["kind"] == kind + "List" and data["apiVersion"] == "v1", "wrong-list-type")
    meta = fields(data["metadata"], "resourceVersion", "continue remainingItemCount selfLink")
    remaining = meta.get("remainingItemCount", 0)
    require(identifier(meta["resourceVersion"]) != "0" and meta.get("continue", "") == ""
            and type(remaining) is int and remaining == 0, "partial-list")
    require(type(data["items"]) is list, "invalid-list")
    found = {}
    for obj in data["items"]:
        # Embedded objects in a typed raw API list can omit TypeMeta.
        fields(obj, "metadata spec", "apiVersion kind status" if kind == "ResourceQuota"
               else "apiVersion kind")
        require(obj.get("kind", kind) == kind and obj.get("apiVersion", "v1") == "v1",
                "wrong-item-type")
        meta = obj["metadata"]
        require(type(meta) is dict and meta.get("namespace") == namespace
                and not meta.get("deletionTimestamp"), "wrong-or-unstable-scope")
        name = identifier(meta.get("name"))
        require(name not in found, "duplicate-object")
        found[name] = obj
    return [found[name] for name in sorted(found)]


def limit_rules(items, applied):
    rules = {"Container": [], "Pod": []}
    for obj in items:
        entries = fields(obj["spec"], "limits")["limits"]
        require(type(entries) is list and entries, "empty-limit-range")
        for entry in entries:
            fields(entry, "type", "min max default defaultRequest maxLimitRequestRatio")
            scope = entry["type"]
            if scope == "PersistentVolumeClaim":
                continue
            require(scope in ("Container", "Pod"), "unknown-limit-scope")
            rule = {}
            for key, raw in entry.items():
                if key == "type":
                    continue
                if key == "maxLimitRequestRatio":
                    fields(raw, "", " ".join(RESOURCES))
                    values = {k: quantity(v) for k, v in raw.items()}
                    require(all(v >= 1 for v in values.values()), "invalid-ratio")
                else:
                    require(scope == "Container" or key in ("min", "max"), "pod-default")
                    values = resources(raw)
                if values:
                    rule[key] = values
            require(rule, "empty-limit-rule")
            rules[scope].append(rule)
            applied.append((obj["metadata"]["name"], obj["metadata"].get("uid"), entry))
    return rules


def amounts(usage):
    return {s: {k: display(k, v) for k, v in usage[s].items()} for s in SIDES}


def evaluate_limits(scope, index, usage, rules, violations, regular=()):
    ratios = {}
    for key in RESOURCES:
        req = usage["requests"].get(key)
        limit = usage["limits"].get(key)
        if req and limit is not None:
            ratios[key] = str(limit / req)
        # Apply this completeness check to effective values, after defaults.
        # An init peak can restore either side of a missing common key, but
        # the resulting simulated Pod ratio cannot prove the regular budget.
        missing = {}
        if any(key not in c["requests"] for c in regular):
            missing["missing_regular_request"] = True
        if any(key not in c["limits"] for c in regular):
            missing["missing_regular_limit"] = True
        for rule in rules:
            minimum = rule.get("min", {}).get(key)
            maximum = rule.get("max", {}).get(key)
            ratio = rule.get("maxLimitRequestRatio", {}).get(key)
            # A Pod maximum additionally bounds the known regular sum, without overhead.
            unsafe = {}
            if maximum is not None and regular:
                if "missing_regular_limit" in missing:
                    unsafe["missing_regular_limit"] = True
                if any(sum(c[side].get(key, 0) for c in regular) > maximum for side in SIDES):
                    unsafe["regular_total_exceeds_max"] = True
            for name, bound, violated in (
                ("min", minimum, minimum is not None and
                 (req is None or req < minimum or (limit is not None and limit < minimum))),
                ("max", maximum, maximum is not None and
                 (unsafe or limit is None or limit > maximum or (req is not None and req > maximum))),
                # Keep the comparison on its own line so a short circuit skips its trace event.
                ("ratio", ratio, ratio is not None and
                 (missing or not req or not limit or
                  limit > req * ratio)),
            ):
                if violated:
                    violations.append({"scope": scope, "index": index, "resource": key, "rule": name,
                                       "bound": str(bound) if name == "ratio" else display(key, bound)})
                    if name == "max":
                        violations[-1].update(unsafe)
                    elif name == "ratio":
                        violations[-1].update(missing)
    return dict(amounts(usage), ratios=ratios)


def selector_matches(spec, pod, containers):
    best_effort = not any(c[side].get(key) for c in containers
                          for side in SIDES for key in ("cpu", "memory"))
    terminating = "activeDeadlineSeconds" in pod
    scopes = {"Terminating": terminating, "NotTerminating": not terminating,
              "BestEffort": best_effort, "NotBestEffort": not best_effort,
              "CrossNamespacePodAffinity": False}
    selected = spec.get("scopes", [])
    require(type(selected) is list, "invalid-quota-scopes")
    matches = []
    for scope in selected:
        require(type(scope) is str and scope in scopes, "unknown-quota-scope")
        matches.append(scopes[scope])
    if "scopeSelector" in spec:
        expressions = fields(spec["scopeSelector"], "matchExpressions")["matchExpressions"]
        require(type(expressions) is list and expressions, "invalid-selector")
        for expr in expressions:
            fields(expr, "scopeName operator", "values")
            scope, op, values = expr["scopeName"], expr["operator"], expr.get("values", [])
            require(type(values) is list and all(type(v) is str and v for v in values),
                    "invalid-selector-values")
            if scope == "PriorityClass":
                require("priorityClassName" in pod, "unknown-priority-class")
                if op in ("In", "NotIn"):
                    require(values, "empty-selector")
                    matches.append((pod["priorityClassName"] in values) == (op == "In"))
                    continue
                exists = True
            else:
                require(type(scope) is str and scope in scopes, "unknown-quota-scope")
                exists = scopes[scope]
            require(op in ("Exists", "DoesNotExist") and not values, "unknown-selector")
            matches.append(exists == (op == "Exists"))
    return all(matches)


QUOTA = {"pods": ("count", "pods"), "count/pods": ("count", "pods")}
for resource in RESOURCES:
    QUOTA[resource] = ("requests", resource)
    for side in SIDES:
        QUOTA[side + "." + resource] = (side, resource)


def pod_keys(series):
    require(type(series) is dict, "invalid-quota")
    for key in series:
        if key in QUOTA:
            yield key
        elif key in ("configmaps", "secrets", "replicationcontrollers", "services",
                     "services.nodeports", "services.loadbalancers", "persistentvolumeclaims",
                     "requests.storage"):
            continue
        else:
            # Validate object-count and PVC class names before excluding them.
            if key.startswith("count/"):
                name = key[len("count/"):]
            else:
                name, sep, suffix = key.partition(".storageclass.storage.k8s.io/")
                require(sep and suffix in ("requests.storage", "persistentvolumeclaims"),
                        "unknown-quota-resource")
            require(0 < len(name) <= 253, "invalid-quota-name")
            for part in name.split("."):
                label(part)


def reservations(raw):
    require(type(raw) is dict and raw.keys() <= QUOTA.keys(), "invalid-reserve")
    result = {}
    for key, value in raw.items():
        pair = QUOTA[key]
        require(pair not in result, "duplicate-reserve")
        result[pair] = amount(pair[1], value)
    return result


def evaluate_quota(obj, spec, keys, containers, total, reserve, violations, index):
    status = fields(obj.get("status"), "hard used")
    hard, used = status["hard"], status["used"]
    require(type(hard) is dict and type(used) is dict and
            hard.keys() == spec["hard"].keys() and set(keys) == set(pod_keys(used)),
            "incomplete-quota")
    report = {}
    for key in keys:
        side, resource = QUOTA[key]
        cap, taken = amount(resource, hard[key]), amount(resource, used[key])
        require(cap == amount(resource, spec["hard"][key]), "unobserved-quota-change")
        reserved = reserve.get((side, resource), 0)
        if side == "count":
            cost = 1
        else:
            require(all(resource in c[side] for c in containers), "missing-quota-resource",
                    resource=resource, side=side)
            cost = total[side][resource]
        left = cap - taken - reserved - cost
        if left < 0:
            violations.append({"scope": "ResourceQuota", "index": index,
                               "resource": key, "rule": "hard"})
        report[key] = {k: display(resource, v) for k, v in
                       (("hard", cap), ("used", taken), ("reserved", reserved),
                        ("probe", cost), ("remaining", left))}
    return report


def resource_records(value):
    """Walk only typed probe, resource export and assessment records.

    Neither metadata, individual amount maps nor lists of scope names are
    independent proofs. A quota assessment is a table keyed by resource.
    """
    if type(value) is not dict or not value:
        return
    yield value
    for key in ("spec", "resources", "scopeSelector", "status", "quota_usage", "pod"):
        yield from resource_records(value.get(key))
    for key in ("containers", "initContainers", "items", "matchExpressions", "limits", "quotas", "violations"):
        rows = value.get(key)
        if type(rows) is dict and "items" in rows:  # LimitRangeList or ResourceQuotaList
            yield from resource_records(rows)
        if type(rows) is list and rows:
            yield rows
            for row in rows:
                if key == "quotas":
                    yield from proof_rows(row)
                else:
                    yield from resource_records(row)


def assess(order, data, challenge="initial", since=0):
    envelope(data, order, "limits quotas", challenge, since)
    return assessment(order, data)[0]


def assessment(order, data):
    """The deterministic calculation and the exact preimage of its rules snapshot."""
    ns = order["target"]["namespace"]
    limits = objects(data["limits"], "LimitRange", ns)
    quotas = objects(data["quotas"], "ResourceQuota", ns)
    applied = []
    rules = limit_rules(limits, applied)
    containers, bounds, cost = pod_resources(order, rules["Container"])
    regular = containers[:len(order["probe"]["spec"]["containers"])]
    reserve = reservations(order["reserve"])
    violations = []
    report = {"containers": [evaluate_limits("Container", i, usage, rules["Container"], violations)
                             for i, usage in enumerate(containers)],
              "pod": evaluate_limits("Pod", 0, bounds, rules["Pod"], violations, regular),
              "quota_usage": amounts(cost),
              "quotas": [], "violations": violations}
    for obj in quotas:
        spec = fields(obj["spec"], "hard", "scopes scopeSelector")
        require(spec["hard"], "empty-quota")
        keys = list(pod_keys(spec["hard"]))
        if not keys and "status" in obj:
            # A previous Pod quota can still be enforced while a spec change settles.
            status = fields(obj["status"], "", "hard used")
            for series in status.values():
                require(not list(pod_keys(series)), "unobserved-quota-change")
        if keys and selector_matches(spec, order["probe"]["spec"], containers):
            index = len(report["quotas"])
            report["quotas"].append(evaluate_quota(obj, spec, keys, containers, cost,
                                                  reserve, violations, index))
            applied.append((obj["metadata"]["name"], obj["metadata"].get("uid"),
                            spec.get("scopes"), spec.get("scopeSelector")))
    # The report already binds effective hard/used. Ignore unrelated objects,
    # volatile ListMeta, annotations, and changes to non-Pod counters.
    report["snapshot"] = fingerprint(applied)
    report["order"] = fingerprint(order)
    require(not violations, "resource-violations", **report)
    return report, applied
