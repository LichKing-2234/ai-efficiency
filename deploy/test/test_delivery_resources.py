"""Namespace-scoped evidence, exact quantities, intersections and fake client boundary."""
import copy
import json
import unittest
from fractions import Fraction

from delivery_support import Sandbox, order, policy, quota, sha, snapshot
from delivery.common import Blocked
from delivery.quantities import quantity
from delivery.resources import assess


class ResourceChecks(unittest.TestCase):
    def setUp(self):
        self.o = order(sha("tool"), "1" * 40)
        self.x = snapshot(self.o["target"])
        self.pod = self.o["probe"]["spec"]
        self.main = self.pod["containers"][0]
        self.usage = self.main["resources"]
        self.limits = self.x["limits"]["items"]
        self.quotas = self.x["quotas"]["items"]

    def check(self):
        return assess(self.o, self.x)

    def blocked(self, reason=None):
        with self.assertRaises(Blocked) as stopped:
            self.check()
        if reason:
            self.assertEqual(stopped.exception.reason, reason)
        return stopped.exception.details

    def test_ratio_regression_and_reservations(self):
        self.usage["limits"].update(cpu="100m", memory="256Mi")
        report = self.blocked("resource-violations")
        self.assertEqual(report["containers"][0]["ratios"],
                         {"cpu": "10", "memory": "4", "ephemeral-storage": "2"})
        self.assertEqual(sorted((v["resource"], v["rule"]) for v in report["violations"]),
                         [("cpu", "ratio"), ("memory", "ratio")])
        self.usage["limits"].update(cpu="12m", memory="76Mi")
        report = self.check()
        self.assertEqual(report["containers"][0]["ratios"],
                         {"cpu": "6/5", "memory": "19/16", "ephemeral-storage": "2"})
        self.assertEqual({k: v["remaining"] for k, v in report["quotas"][0].items()},
                         {"count/pods": "4978", "requests.cpu": "16190m",
                          "requests.memory": "12928Mi"})

    def test_quantities_are_exact(self):
        for value, expected in (("1.2", Fraction(6, 5)), ("1200m", Fraction(6, 5)),
                                ("1e-3", Fraction(1, 1000)), ("0.25Gi", 256 * 2**20),
                                ("1E+3", 1000), ("16M", 16000000), ("25k", 25000),
                                (".1", Fraction(1, 10)), ("1n", Fraction(1, 10**9)),
                                ("9007199254740993", 9007199254740993)):
            self.assertEqual(quantity(value), expected)
        for bad in ("1e-10", "-1", "1KB", "1.0.0", "Infinity", "1e+99999", "1m ",
                    "NaN", "١", 1.2, True, 0, None, {}):
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                quantity(bad)
        self.usage["requests"]["cpu"] = "10001u"
        self.blocked("unsupported-resource-precision")

    def test_defaults_intersection_and_init_aggregate(self):
        resources = self.main.pop("resources")
        self.limits.append(policy("LimitRange", "defaults", {"limits": [
            {"type": "Container", "default": resources["limits"],
             "defaultRequest": resources["requests"]},
            {"type": "Pod", "max": {"cpu": "24m", "memory": "154Mi"},
             "min": {"memory": "128Mi"}, "maxLimitRequestRatio": {"cpu": "1.2"}}]}))
        self.pod["containers"].append(dict(self.main, name="second"))
        self.pod["initContainers"] = [dict(self.main, name="init", resources={
            "requests": {"cpu": "20m", "memory": "128Mi"},
            "limits": {"cpu": "24m", "memory": "153Mi"}})]
        self.pod["overhead"] = {"memory": "1Mi"}
        result = self.check()
        self.assertEqual(result["pod"]["limits"]["memory"], "154Mi")
        self.assertEqual(result["pod"]["requests"]["memory"], "129Mi")
        self.assertEqual(result["quotas"][0]["requests.cpu"]["probe"], "20m")
        self.limits.append(policy("LimitRange", "stricter", {"limits": [
            {"type": "Pod", "max": {"memory": "153Mi"}},
            {"type": "Container", "min": {"cpu": "11m"}}]}))
        details = self.blocked("resource-violations")
        self.assertEqual([(v["scope"], v["rule"]) for v in details["violations"]],
                         [("Container", "min"), ("Container", "min"), ("Pod", "max")])
        self.limits.append(policy("LimitRange", "ambiguous", {"limits": [
            {"type": "Container", "default": {"cpu": "11m"}}]}))
        self.blocked("ambiguous-default")

    def test_missing_defaults_and_count_aliases(self):
        self.usage["requests"].pop("cpu")
        self.assertEqual(self.check()["pod"]["requests"]["cpu"], "12m")
        self.usage["limits"].pop("cpu")
        self.blocked("missing-quota-resource")
        self.limits.clear()
        self.quotas.clear()
        self.check()
        self.quotas.append(quota("one", {"pods": "2"}, {"pods": "1"}))
        self.blocked("resource-violations")
        self.o["reserve"]["pods"] = "0"
        self.assertEqual(self.check()["quotas"][0]["pods"]["remaining"], "0")
        self.o["reserve"]["count/pods"] = "1"
        self.blocked("duplicate-reserve")

    def test_partial_limits_cannot_hide_an_unbounded_container(self):
        self.limits[0]["spec"]["limits"] = [{"type": "Pod", "max": {"cpu": "500m"}}]
        self.pod["containers"].append(dict(self.main, name="helper", resources={
            "requests": {"cpu": "1", "memory": "5Mi"}}))
        details = self.blocked("resource-violations")
        self.assertEqual(details["violations"][0]["bound"], "500m")
        self.assertNotIn("cpu", details["pod"]["ratios"])

    def test_no_false_pvc_or_unrelated_quota_alerts(self):
        before = self.check()
        self.limits.append(policy("LimitRange", "volumes", {"limits": [
            {"type": "PersistentVolumeClaim", "min": {"storage": "1Gi"}}]}))
        for i, key in enumerate(("services", "count/deployments.apps", "persistentvolumeclaims",
                                 "requests.storage", "secrets")):
            self.quotas.append(quota(f"irrelevant-{i}", {key: "1"}, {key: "1"}))
        self.quotas.append(dict(quota("scoped", {"cpu": "0"}, {"cpu": "0"}),
                                spec={"hard": {"cpu": "0"}, "scopes": ["BestEffort"]}))
        self.quotas.append(dict(quota("deadline", {"pods": "0"}, {"pods": "0"}),
                                spec={"hard": {"pods": "0"}, "scopes": ["Terminating"]}))
        self.quotas[0]["spec"]["hard"]["secrets"] = "10"
        self.quotas[0]["status"]["hard"]["secrets"] = "10"
        self.quotas[0]["status"]["used"]["secrets"] = "10"
        self.quotas.reverse()
        self.assertEqual(self.check(), before)
        self.pod["activeDeadlineSeconds"] = 30
        self.blocked("resource-violations")

    def test_quota_selection_and_missing_capacity(self):
        self.quotas.append(quota("two", {"limits.ephemeral-storage": "100Mi", "cpu": "110m"},
                                 {"limits.ephemeral-storage": "0", "cpu": "0"}))
        self.assertEqual(len(self.check()["quotas"]), 2)
        self.quotas[1]["status"]["used"]["cpu"] = "1m"
        self.blocked("resource-violations")
        spec = self.quotas[1]["spec"]
        expr = {"scopeName": "PriorityClass", "operator": "In", "values": ["batch"]}
        spec["scopeSelector"] = {"matchExpressions": [expr]}
        self.blocked("unknown-priority-class")
        self.pod["priorityClassName"] = "normal"
        self.assertEqual(len(self.check()["quotas"]), 1)
        self.pod["priorityClassName"] = "batch"
        self.blocked("resource-violations")
        expr["scopeName"] = "unknown"
        self.blocked("unknown-quota-scope")

    def test_wrong_incomplete_or_unknown_inputs(self):
        for source in ("limits", "quotas"):
            for path, value in ((["metadata", "continue"], "next"), (["items"], None),
                                (["metadata", "resourceVersion"], ""),
                                (["metadata", "remainingItemCount"], 1),
                                (["kind"], "List"), (["apiVersion"], "not-core/v1"),
                                (["items", 0, "metadata", "namespace"], "wrong"),
                                (["items", 0, "kind"], "Pod"),
                                (["items", 0, "apiVersion"], "wrong")):
                data = copy.deepcopy(self.x)
                node = data[source]
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                with self.subTest(source=source, path=path), self.assertRaises(Blocked):
                    assess(self.o, data)
            self.x[source]["items"].append(copy.deepcopy(self.x[source]["items"][0]))
            self.blocked("duplicate-object")
            self.x[source]["items"].pop()
        self.limits[0].pop("kind")
        self.limits[0].pop("apiVersion")
        self.check()
        self.limits[0]["spec"]["limits"][0]["type"] = "Other"
        self.blocked("unknown-limit-scope")
        self.limits.clear()
        self.quotas[0]["status"]["hard"]["requests.cpu"] = "99"
        self.blocked("unobserved-quota-change")
        self.quotas[0]["status"]["used"].pop("count/pods")
        self.blocked("incomplete-quota")
        self.quotas[0]["spec"]["hard"] = {"services": "10"}
        self.blocked("unobserved-quota-change")
        self.quotas.clear()
        self.quotas.append(quota("unknown", {"requests.some-device": "1"},
                                 {"requests.some-device": "0"}))
        self.blocked("unknown-quota-resource")

    def test_invalid_or_unsupported_pod_is_blocked(self):
        for key, value in (("resources", {}), ("runtimeClassName", "unknown"),
                           ("ephemeralContainers", []), ("restartPolicy", "Always"),
                           ("initContainers", [dict(self.main, name="side", restartPolicy="Always")])):
            with self.subTest(key=key):
                old = self.pod.copy()
                self.pod[key] = value
                self.blocked()
                self.pod.clear()
                self.pod.update(old)
        self.main["image"] = "example.org/app@" + sha("another")
        self.blocked("candidate-probe-mismatch")


class Collector(Sandbox):
    def setUp(self):
        super().setUp()
        self.stub = self.bin / "kubectl"
        self.output = self.root / "calls"
        self.config = self.root / "placeholder"
        self.config.touch()
        self.args = ["--collect", "--context", "sample", "--namespace", "sandbox",
                     "--kubeconfig", str(self.config)]
        self.stub.write_text("""#!/usr/bin/env -S python3 -IBS
import json, pathlib, sys
with open("calls", "a") as stream:
    print(json.dumps(sys.argv[1:]), file=stream)
print("do-not-echo", file=sys.stderr)
name = sys.argv[-1].split("/")[-1]
kind = {"limitranges":"limits", "resourcequotas":"quotas"}[name]
if kind == "quotas" and pathlib.Path("fail").exists():
    print("do-not-echo")
    sys.exit(1)
print(json.dumps(json.load(open("export"))[kind]))
""")
        self.stub.chmod(0o700)
        self.x["limits"]["items"][0]["metadata"]["annotations"] = {"marker": "do-not-echo"}
        self.save()

    def test_only_two_explicit_core_v1_gets_no_discovery_or_raw_output(self):
        self.cli("resources", "--export", "export")
        self.cli("resources", code=2)
        for index, bad in ((2, "other"), (4, "wrong"), (6, "relative")):
            args = self.args.copy()
            args[index] = bad
            self.cli("resources", *args, code=1)
        self.cli("resources", "--export", "export", *self.args, code=2)
        self.o["probe"]["metadata"]["namespace"] = "elsewhere"
        self.save()
        self.cli("resources", *self.args, code=1)
        self.o["probe"]["metadata"]["namespace"] = "sandbox"
        self.save()
        self.assertFalse(self.output.exists())
        report = self.cli("resources", *self.args)
        self.assertNotIn("do-not-echo", json.dumps(report))
        calls = [json.loads(line) for line in self.output.read_text().splitlines()]
        self.assertEqual(calls, [
            ["--context=sample", "--namespace=sandbox", "--kubeconfig=" + str(self.config),
             "--request-timeout=15s", "get", "--raw=/api/v1/namespaces/sandbox/" + name]
            for name in ("limitranges", "resourcequotas")])
        (self.root / "fail").touch()
        error = self.cli("resources", *self.args, code=1)
        self.assertEqual(error["reason"], "collection-failed")
        self.assertNotIn("do-not-echo", json.dumps(error))
        self.assertEqual(len(self.output.read_text().splitlines()), 4)
        self.x["limits"]["metadata"]["continue"] = "more"
        self.save()
        self.assertEqual(self.cli("resources", *self.args, code=1)["reason"], "partial-list")
        self.assertEqual(len(self.output.read_text().splitlines()), 5)

    def test_collect_at_plan_and_recheck(self):
        result = self.cli("plan", "--repo", "app", "--live", "live", *self.args,
                          state="collected")
        self.cli("plan", "--repo", "app", "--live", "live", *self.args,
                 state="collected", code=1)
        # Use an older equivalent export as the baseline of the second plan.
        self.assertEqual(result["baseline"]["resources"], self.plan()["baseline"]["resources"])
        self.finish(self.take())
        self.refresh()
        checked = self.cli("gate", "--repo", "app", "--live", "live", *self.args)
        self.assertEqual(checked["review"], "evidence-consistent")
        self.assertEqual(len(self.output.read_text().splitlines()), 4)
