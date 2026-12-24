"""Sensitivity and fail-closed tests for the local software quality command."""
import copy
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import delivery_support as fixtures
from delivery_support import DEPLOY, Sandbox, sha, step
from delivery.acceptance import Progress
from delivery.assurance import (CRITERIA, FIXTURES, application_references, check_trial_reuse,
                                validate_criteria)
from delivery.common import Blocked, canonical, decode, fingerprint, read, tool_version
from delivery.experiments import (MUTATIONS, TRACE, Copy, Mutation, ResponseIndex, experiment,
                                  fixed_rejections)
from delivery.journal import locked
from delivery.peers import sha256
from delivery.trials import Trial, observe
from test_delivery_peers import example, seal, structured


class Sensitivity(unittest.TestCase):
    def setUp(self):
        self.spec = read(CRITERIA)
        self.subject = {"version": 1, "scope": "tool", "tool": tool_version(),
                        "criteria": sha256(CRITERIA.read_bytes()),
                        "commit": "a" * 40, "tree": "b" * 40}
        order = fixtures.order(self.subject["tool"], self.subject["commit"])
        self.inputs = (order, fixtures.snapshot(order["target"]))

    def test_independent_denominator_and_non_conflicting_observations(self):
        validate_criteria(self.spec)
        for damage in (
            lambda s: s.update(version=True),
            lambda s: s["requirements"].pop("ordered-views"),
            lambda s: s["requirements"]["probe-ratio"].update(negative=[]),
            lambda s: s["requirements"]["probe-ratio"]["negative"].append("edge"),
            lambda s: s["probe"]["cases"].pop("cpu-only"),
            lambda s: s["probe"]["cases"].update(extra=s["probe"]["cases"]["both"]),
            lambda s: s["probe"]["cases"]["cpu-only"].update(violations=[]),
            lambda s: s["probe"]["cases"]["strict-second"].update(rules={}),
            lambda s: s["probe"]["cases"]["strict-second"].update(rules={"example": {"cpu": "1/0"}}),
            lambda s: s["probe"]["cases"]["multi-cpu"]["violations"].pop(),
            lambda s: s["probe"]["cases"]["multi-memory"]["violations"].reverse(),
            lambda s: s["probe"]["cases"]["same-bound"]["violations"].remove("memory"),
            lambda s: s["probe"]["cases"]["multi-cpu"]["violations"][0].pop(),
            lambda s: s["probe"]["cases"]["strict-first"].update(
                rules=s["probe"]["cases"]["strict-second"]["rules"]),
            lambda s: s["views"]["cases"]["ordered"].pop("observed"),
            lambda s: s["views"]["cases"]["transient"].update(
                observed=s["views"]["cases"]["ordered"]["observed"]),
            lambda s: s["views"]["cases"]["transient"]["observed"].pop(),
            lambda s: s["mutations"].pop("last-only"),
            lambda s: s["mutations"]["skip-cpu"].update(both={"limits": {}}),
            lambda s: s["mutations"]["skip-cpu"].update(both={"violations": ["cpu", "memory"]}),
        ):
            spec = copy.deepcopy(self.spec)
            damage(spec)
            with self.subTest(line=damage.__code__.co_firstlineno), self.assertRaises(Blocked):
                validate_criteria(spec)

    def test_trial_material_is_captured_before_projection_for_every_copy(self):
        material, expected = set(), set()
        responses = ResponseIndex(self.subject["tool"])
        lines = {}
        invoke, call = subprocess.run, Trial.call

        def capture(*args, **kwargs):
            result = invoke(*args, **kwargs)
            response = decode(result.stdout)
            expected.update((sha256(result.stdout), fingerprint(response)))
            lines[sha256(result.stdout)] = fingerprint(response)
            return result

        def inspect(trial, *args, **kwargs):
            data = call(trial, *args, **kwargs)
            expected.update((fingerprint(trial.commands[-1]), fingerprint(trial.commands)))
            for path in trial.root.iterdir():
                if path.is_file():
                    expected.add(sha256(path.read_bytes()))
                    if path.name in ("result", "instance"):
                        expected.add(read(path)["evidence"])
            if trial.events:
                expected.update((fingerprint(trial.events), fingerprint(trial.events[-1]["data"])))
                expected.update(sha256(p.read_bytes()) for p in (trial.root / "state").iterdir())
            if args[0] == "resources":
                limits = read(trial.root / "export")["limits"]
                expected.update((data["order"], data["snapshot"], fingerprint(limits),
                                 fingerprint(limits["items"][0]["spec"]["limits"][0])))
                report = {k: v for k, v in data.items() if k not in ("reason", "ok", "deployment_authorized")}
                expected.add(fingerprint(report))
            return data

        with patch("delivery.experiments.subprocess.run", capture), patch.object(Trial, "call", inspect):
            experiment(self.subject, self.spec, fixtures, material=material, responses=responses)
        for line, body in lines.items():
            self.assertEqual(responses.identities([line, body]), {body})
        # These whole wire replies are reproducible even outside a captured trial.
        replies = [{"ok": True, "version": 1, "tool": self.subject["tool"]}]
        replies.extend({"ok": False, "reason": reason} for reason in
                       ("plan-required", "merge-required", "usage", "invalid-input-or-unavailable"))
        replies.extend({"ok": False, "reason": "invalid-fields", "required": keys.split()}
                       for keys in ("expect positive negative", "check observed", "check observed result",
                                    "implementation first second", "annotations scheduling security",
                                    "subject round reports at verdict evidence resolutions acceptance",
                                    "target observed_at evidence challenge managed replicas running build",
                                    "challenge reason snapshot", "violations", "stop effects completed_steps",
                                    "id order suite environment fixture evidence platform image commit index build"))
        for reply in replies:
            full = dict(reply, deployment_authorized=False)
            expected.update((fingerprint(full), sha256(canonical(full) + b"\n")))
            self.assertNotIn(fingerprint(reply), material)
        self.assertNotIn(fingerprint("plan-required"), material)
        self.assertTrue(expected)
        self.assertFalse(expected - material)
        self.assertTrue(material.isdisjoint({fingerprint([]), fingerprint([1, 2, 3]), fingerprint(403),
                                             fingerprint(self.spec["probe"]["requests"]), sha("candidate"),
                                             sha("initial-export")}))

    def test_failed_control_never_launches_a_mutant(self):
        self.spec["probe"]["cases"]["edge"]["ratios"]["cpu"] = "7/5"
        with patch("delivery.experiments.Copy", wraps=Copy) as staged:
            with self.assertRaisesRegex(Blocked, "unexpected-resources"):
                experiment(self.subject, self.spec, fixtures)
            self.assertEqual(staged.call_count, 1)
            self.assertEqual(len(staged.call_args.args), 1)

    def test_invalid_sites_non_changes_and_syntax_are_blockers(self):
        change = MUTATIONS["skip-cpu"]
        source = (DEPLOY / "delivery/resources.py").read_text()
        for invalid, text in (
            (change, ""), (change, source + source), (replace(change, function="assess"), source),
            (replace(change, after=change.before), source),
            (replace(change, after="(" + change.before + ")"), source),
            (replace(change, after="("), source),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(Blocked):
                invalid.locate(text)

    def test_executed_survivor_wrong_resource_and_crash_do_not_prove_a_kill(self):
        change = MUTATIONS["skip-cpu"]
        delta = self.spec["mutations"]["skip-cpu"]["both"]
        # The first is algebraically equivalent on this input, the second
        # suppresses the wrong resource but still returns resource-violations.
        for after, reason in (("limit / req > ratio", "mutant-survived"),
                              ('(key != "memory" and limit > req * ratio)', "unexpected-resources"),
                              ("1 / 0", "trial-execution-error")):
            with self.subTest(after=after), tempfile.TemporaryDirectory() as temp:
                variant = replace(change, after=after)
                program = Copy(Path(temp).resolve(), variant)
                if after == "limit / req > ratio":
                    result = observe(program, self.inputs, self.subject, self.spec, "both", variant)
                    self.assertGreater(result["coverage"]["hits"], 0)
                    self.assertEqual(len(result["actual"]["violations"]), 2)
                with self.assertRaisesRegex(Blocked, reason):
                    observe(program, self.inputs, self.subject, self.spec, "both", variant, delta)

    def test_resource_coverage_counts_decisions_under_repeated_line_events(self):
        # Deliver every event on the selected line twice, even on interpreters
        # that do not loop back to the line for any(generator).
        repeat = """
def twice(frame, event, arg):
    if trace(frame, event, arg):
        if event == "line" and frame.f_lineno == int(line):
            trace(frame, event, arg)
        return twice
sys.settrace(twice)
"""
        changed = TRACE.replace("sys.settrace(trace)", repeat)
        self.assertNotEqual(changed, TRACE)
        change = MUTATIONS["one-per-resource"]
        with patch("delivery.experiments.TRACE", changed), tempfile.TemporaryDirectory() as temp:
            program = Copy(Path(temp).resolve(), change)
            for name, cpu, memory in (("multi-cpu", 2, 1), ("multi-memory", 1, 2), ("same-bound", 2, 2)):
                with self.subTest(name=name):
                    delta = self.spec["mutations"]["one-per-resource"][name]
                    result = observe(program, self.inputs, self.subject, self.spec, name, change, delta)
                    self.assertEqual(result["coverage"]["hits"], cpu + memory)
                    self.assertEqual(result["coverage"]["by_resource"], {"cpu": cpu, "memory": memory})

    def test_resource_coverage_cannot_substitute_rules_or_count_skipped_comparisons(self):
        # Each broken copy still produces the entire expected control response.
        lookup = 'rule.get("maxLimitRequestRatio", {}).get(key)'
        for name, site, replacement in (
            ("same-bound", "for rule in rules:", "for rule in rules[:1] * 2:"),
            ("same-bound", "not req or not limit or", "rule is rules[0] or not req or not limit or"),
            ("overlap-edge", lookup, lookup.replace("rule.", "rules[1 if rule is rules[0] else 0].")),
            ("overlap-edge", lookup, '3 if key in rule["maxLimitRequestRatio"] else None'),
        ):
            with self.subTest(replacement=replacement), tempfile.TemporaryDirectory() as temp:
                broken = Mutation("resources", "evaluate_limits", site, replacement, "violations")
                program = Copy(Path(temp).resolve(), broken)
                with self.assertRaisesRegex(Blocked, "mutation-not-exercised"):
                    observe(program, self.inputs, self.subject, self.spec, name, MUTATIONS["one-per-resource"])

    def test_wrong_or_absent_coverage_errors_and_timeouts_are_blockers(self):
        change = MUTATIONS["skip-cpu"]
        with tempfile.TemporaryDirectory() as temp:
            program = Copy(Path(temp).resolve())
            # The selected expression exists but is not executed by resources.
            with self.assertRaisesRegex(Blocked, "mutation-not-exercised"):
                observe(program, self.inputs, self.subject, self.spec, "edge", MUTATIONS["last-only"])
            with patch("delivery.experiments.subprocess.run",
                       side_effect=subprocess.TimeoutExpired("trial", 10)):
                with self.assertRaisesRegex(Blocked, "trial-timeout"):
                    observe(program, self.inputs, self.subject, self.spec, "both", change)
            for code, out, err in ((2, b"", b""), (1, b"{}", b"traceback"), (0, b"{}\n", b"")):
                with patch("delivery.experiments.subprocess.run",
                           return_value=subprocess.CompletedProcess([], code, out, err)):
                    with self.assertRaises(Blocked):
                        observe(program, self.inputs, self.subject, self.spec, "edge", change)

    def test_missing_module_fake_success_or_an_extra_write_cannot_count(self):
        change = MUTATIONS["skip-cpu"]
        with tempfile.TemporaryDirectory() as temp:
            program = Copy(Path(temp).resolve())
            fake = canonical({"ok": True, "deployment_authorized": False}) + b"\n"
            with patch("delivery.experiments.subprocess.run",
                       return_value=subprocess.CompletedProcess([], 0, fake, b"")):
                with self.assertRaisesRegex(Blocked, "mutation-not-exercised"):
                    observe(program, self.inputs, self.subject, self.spec, "edge", change)
            invoke = program.invoke

            def extra_write(root, args, watch):
                (root / "unexpected").write_text("write")
                return invoke(root, args, watch)

            with patch.object(program, "invoke", extra_write):
                with self.assertRaisesRegex(Blocked, "unexpected-side-effect"):
                    observe(program, self.inputs, self.subject, self.spec, "edge", change)
            (program.root / "quantities.py").unlink()
            with self.assertRaisesRegex(Blocked, "trial-execution-error"):
                observe(program, self.inputs, self.subject, self.spec, "edge", change)
            (program.root / "resources.py").unlink()
            with self.assertRaisesRegex(Blocked, "mutation-not-loaded"):
                observe(program, self.inputs, self.subject, self.spec, "edge", change)

    def test_exact_cpu_difference_with_any_extra_write_is_blocked(self):
        skip = MUTATIONS["skip-cpu"]
        for name in ("cpu-only", "both"):
            delta = self.spec["mutations"]["skip-cpu"][name]
            with tempfile.TemporaryDirectory() as temp:
                observe(Copy(Path(temp).resolve()), self.inputs, self.subject, self.spec, name, skip)
            for effect in (
                "(__import__('pathlib').Path(__file__).parent / 'extra-result.json').write_text('{}')",
                "__import__('os').chmod('order', 0o644)",
            ):
                variant = replace(skip, after=f"({effect}, {skip.after})[1]")
                with self.subTest(name=name, effect=effect), tempfile.TemporaryDirectory() as temp:
                    program = Copy(Path(temp).resolve(), variant)
                    with self.assertRaisesRegex(Blocked, "unexpected-side-effect"):
                        observe(program, self.inputs, self.subject, self.spec, name, variant, delta)

    def test_trial_root_and_journal_only_allow_the_declared_changes(self):
        def replace_file(path):
            replacement = path.with_name("replacement")
            shutil.copy2(path, replacement)
            replacement.replace(path)

        for command, damage in (
            ("resources", lambda root, exe: (root.parent / "extra").mkdir()),
            ("resources", lambda root, exe: (exe.cli.parent / "extra").write_bytes(b"")),
            ("resources", lambda root, exe: exe.root.chmod(0o711)),
            ("resources", lambda root, exe: replace_file(root / "order")),
            ("resources", lambda root, exe: (root / "out").symlink_to("order")),
            ("resources", lambda root, exe: os.link(root / "order", root / "alias")),
            ("resources", lambda root, exe: replace_file(exe.cli)),
            ("claim", lambda root, exe: replace_file(root / "state/events")),
            ("claim", lambda root, exe: (root / "state/head").chmod(0o644)),
            ("status", lambda root, exe: replace_file(root / "state/head")),
        ):
            with self.subTest(line=damage.__code__.co_firstlineno), tempfile.TemporaryDirectory() as temp:
                program = Copy(Path(temp).resolve())
                invoke = program.invoke

                def disturbed(root, args, watch):
                    result = invoke(root, args, watch)
                    if args[0] == command:
                        damage(root, program)
                    return result

                case = "edge" if command == "resources" else "ordered"
                with patch.object(program, "invoke", disturbed), self.assertRaisesRegex(
                        Blocked, "unexpected-side-effect"):
                    observe(program, self.inputs, self.subject, self.spec, case, None)

    def test_forged_event_times_cannot_hide_behind_correct_progress(self):
        clock = "int(time.time()) if at is None else at"
        for value in ("-1", "int(time.time()) - 3600", "int(time.time()) + 3600"):
            changed = f"({value} if action == 'finish' else ({clock}))"
            mutation = Mutation("journal", "append", clock, changed, "completed_steps")
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                program = Copy(Path(temp).resolve(), mutation)
                with self.assertRaisesRegex(Blocked, "wrong-event-time"):
                    observe(program, self.inputs, self.subject, self.spec, "ordered", None)

    def test_wrong_reason_detail_effect_or_intermediate_report_is_not_a_match(self):
        with tempfile.TemporaryDirectory() as temp:
            program = Copy(Path(temp).resolve())
            for field, wrong in (("reason", "invalid-input-or-unavailable"), ("effects", ["plan"]),
                                 ("violation", {"scope": "Pod", "index": 0, "rule": "ratio",
                                                "bound": "6/5"})):
                spec = copy.deepcopy(self.spec)
                spec["probe"][field] = wrong
                with self.subTest(field=field), self.assertRaises(Blocked):
                    observe(program, self.inputs, self.subject, spec, "both", MUTATIONS["skip-cpu"])
        for name, case in (("early-progress", "ordered"), ("last-only", "transient")):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                change = MUTATIONS[name]
                program = Copy(Path(temp).resolve(), change)
                with self.assertRaisesRegex(Blocked, "unexpected-finish"):
                    observe(program, self.inputs, self.subject, self.spec, case, change)


class AssuranceCLI(Sandbox):
    def setUp(self):
        super().setUp()
        # A synthetic, hook-isolated revision. No access to the real checkout's Git metadata.
        deploy = self.repo / "deploy"
        (deploy / "test").mkdir(parents=True)
        self.exe = deploy / "ae-delivery"
        shutil.copy2(DEPLOY / "ae-delivery", self.exe)
        for original in (FIXTURES, *FIXTURES.parent.glob("test_delivery*.py")):
            shutil.copy2(original, deploy / "test")
        shutil.copytree(DEPLOY / "delivery", deploy / "delivery",
                        ignore=shutil.ignore_patterns("__pycache__"))
        if (DEPLOY / "isolated").exists():
            shutil.copytree(DEPLOY / "isolated", deploy / "isolated")
        self.git("add", "deploy")
        self.subject = {"version": 1, "scope": "tool", "commit": self.commit("fixture"),
                        "tree": self.git("rev-parse", "HEAD^{tree}"), "tool": tool_version(),
                        "criteria": sha256(CRITERIA.read_bytes())}

    def run_assure(self, *args, code=0, **changes):
        subject = dict(self.subject, **changes)
        opts = [word for k in ("commit", "tree", "tool", "criteria")
                for word in ("--" + k, subject[k])]
        result = subprocess.run([self.exe, "assure", *opts, *args], cwd=self.root, env=self.env,
                                capture_output=True, timeout=120)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.returncode, code, result.stdout)
        body = decode(result.stdout)
        self.assertIs(body["deployment_authorized"], False)
        self.assertIs(body["ok"], code == 0)
        return body

    def assert_ratio_matrix(self, controls):
        # The matrix and arithmetic here do not import the delivery quantity parser.
        probe = read(CRITERIA)["probe"]
        self.assertEqual(probe["requests"], {"cpu": "10m", "memory": "64Mi"})
        by_input = {canonical([case["limits"], case["rules"]]): controls[key]["actual"]
                    for key, case in probe["cases"].items() if "rules" in case}
        for key, other in (("cpu", "memory"), ("memory", "cpu")):
            loose, strict = {key: "2", other: "1.2"}, {key: "1.2"}
            for a, b in ((loose, strict), (strict, loose)):
                for cpu, memory in ((12, 76), (13, 76), (12, 77), (20, 128), (100, 256)):
                    limits = {"cpu": f"{cpu}m", "memory": f"{memory}Mi"}
                    rules = {"bounds-a": a, "bounds-b": b}
                    sample = by_input[canonical([limits, rules])]
                    ratios = {"cpu": Fraction(cpu, 10), "memory": Fraction(memory, 64)}
                    violations = [
                        {"scope": "Container", "index": 0, "resource": resource, "rule": "ratio",
                         "bound": str(Fraction(rule[resource]))}
                        for resource, value in ratios.items() for rule in (a, b)
                        if resource in rule and value > Fraction(rule[resource])]
                    with self.subTest(limits=limits, rules=rules):
                        self.assertEqual(sample, {
                            "violations": violations, "ratios": {k: str(v) for k, v in ratios.items()},
                            "reason": "resource-violations" if violations else None, "effects": []})
        self.assertEqual(controls["same-bound"]["actual"]["violations"],
                         [dict(probe["violation"], resource=k) for k in ("cpu", "cpu", "memory", "memory")])

    def test_deterministic_check_needs_no_review_files_and_cannot_claim_review(self):
        result = self.run_assure("--offline")
        self.assertEqual(result["quality"], "offline-only")
        self.assertEqual(result["subject"]["scope"], "tool")
        self.assertIsNone(result["application_receipt"])
        self.assertEqual(result["reviews"], {"status": "not-checked"})
        self.assertEqual(result["subject"], self.subject)
        controls = result["trials"]["controls"]
        spec = read(CRITERIA)
        self.assertEqual(set(controls), spec["probe"]["cases"].keys() | spec["views"]["cases"].keys())
        self.assertTrue({"edge", "cpu-only", "memory-only", "both", "ordered", "transient",
                         "overlap-edge", "strict-first", "strict-second"} <= controls.keys())
        self.assert_ratio_matrix(controls)
        self.assertEqual(controls["overlap-edge"]["actual"]["violations"], [])
        for name in ("strict-first", "strict-second"):
            self.assertEqual(controls[name]["actual"]["violations"], [
                {"scope": "Container", "index": 0, "resource": "cpu", "rule": "ratio", "bound": "6/5"}])
        self.assertEqual(controls["strict-second"]["coverage"]["by_resource"], {"cpu": 2, "memory": 1})
        killed = result["trials"]["killed"]
        self.assertEqual(killed.keys(), MUTATIONS.keys())
        for name, samples in killed.items():
            for case, result in samples.items():
                self.assertEqual(result["input"], controls[case]["input"])
                self.assertGreater(result["coverage"]["hits"], 0)
                self.assertNotEqual(result["coverage"]["source"], controls[case]["coverage"]["source"])
                self.assertNotEqual(result["actual"], controls[case]["actual"])
        first = killed["first-ratio-only"]["strict-second"]
        self.assertEqual(first["coverage"]["by_resource"], {"cpu": 2, "memory": 1})
        for name in ("late-memory", "late-cpu"):
            missed = killed["first-keys-only"][name]
            self.assertEqual(missed["actual"]["violations"], [])
            self.assertEqual(missed["coverage"]["by_resource"], controls[name]["coverage"]["by_resource"])
            self.assertEqual(missed["coverage"]["hits"], 3)
        for name in ("multi-cpu", "multi-memory", "same-bound"):
            lost = killed["one-per-resource"][name]["actual"]
            self.assertEqual(lost["reason"], "resource-violations")
            self.assertEqual(len(lost["violations"]), 2)
            self.assertGreater(len(controls[name]["actual"]["violations"]), 2)
        self.assertEqual(first["actual"]["violations"], [])
        both = killed["skip-cpu"]["both"]["actual"]
        self.assertEqual(both["reason"], controls["both"]["actual"]["reason"])
        self.assertEqual([v["resource"] for v in both["violations"]], ["memory"])
        self.assertEqual(killed["skip-cpu"]["cpu-only"]["actual"]["violations"], [])
        jump = killed["early-progress"]["ordered"]["actual"]
        self.assertEqual(jump["completed"], controls["ordered"]["actual"]["completed"])
        self.assertEqual(jump["completed_steps"], [2, 2, 3])
        self.assertEqual(controls["ordered"]["actual"]["completed_steps"], [1, 2, 3])
        self.assertEqual(controls["transient"]["actual"]["stop"], "failed")

    def test_tool_which_ignores_later_ratios_fails_its_own_control(self):
        site = 'ratio = rule.get("maxLimitRequestRatio", {}).get(key)'
        self.assert_wrong_ratio_tool(site, site + " if rule is rules[0] else None", "strict-second")

    def test_tools_that_drop_later_keys_or_duplicate_resources_fail_their_own_controls(self):
        site = 'ratio = rule.get("maxLimitRequestRatio", {}).get(key)'
        self.assert_wrong_ratio_tool(site, site + ' if key in rules[0].get("maxLimitRequestRatio", {})'
                                     ' else None', "late-memory")
        self.assert_wrong_ratio_tool("if violated:", 'if violated and not any(v["resource"] == key'
                                     ' for v in violations):', "multi-cpu")

    def assert_wrong_ratio_tool(self, site, replacement, sample):
        module = self.exe.parent / "delivery/resources.py"
        source = (DEPLOY / "delivery/resources.py").read_text()
        self.assertEqual(source.count(site), 1)
        module.write_text(source.replace(site, replacement))
        self.git("add", "deploy/delivery/resources.py")
        wrong = self.commit("test: omit ratio evidence for " + sample)
        result = self.run_assure("--offline", code=1, commit=wrong, tree=self.git("rev-parse", "HEAD^{tree}"),
                                 tool=tool_version(module.parent))
        self.assertEqual(result, {"reason": "unexpected-resources", "sample": sample,
                                  "mutation": False, "executed": 1, "ok": False,
                                  "deployment_authorized": False})

    def test_no_v1_order_replay_wrong_source_or_cross_version_inputs(self):
        for args in ((), ("--reviews", "dir"), ("--offline", "--order", "order"),
                     ("--offline", "--reviews", "dir"), ("--offline", "--round", sha("r")),
                     ("--offline", "--results", "old")):
            self.assertEqual(self.run_assure(*args, code=2)["reason"], "usage")
        for k, v, reason in (("tree", "1" * 40, "wrong-assurance-revision"),
                             ("commit", self.base, "wrong-assurance-revision"),
                             ("tool", sha("old"), "tool-mismatch"),
                             ("criteria", sha("old"), "criteria-mismatch")):
            self.assertEqual(self.run_assure("--offline", code=1, **{k: v})["reason"], reason)
        (self.repo / "deploy/test/delivery_support.py").write_text("raise SystemExit(0)")
        self.assertEqual(self.run_assure("--offline", code=1)["reason"], "changed-assurance-source")

    def test_ci_test_sources_are_pinned_even_if_they_are_not_imported(self):
        directory = self.exe.parent / "test"
        for path in sorted(directory.glob("test_delivery*.py")):
            original = path.read_bytes()
            with self.subTest(name=path.name):
                path.write_bytes(original + b"\n")
                self.assertEqual(self.run_assure("--offline", code=1)["reason"], "changed-assurance-source")
                path.write_bytes(original)
        (directory / "test_delivery_peers.py").unlink()
        self.assertEqual(self.run_assure("--offline", code=1)["reason"], "missing-assurance-source")

    def assert_trial_material_excluded(self, trials):
        # Isolate every identity, including outputs from the changed copies.
        known = {trials["binding"], fingerprint(trials["controls"]), fingerprint(trials["killed"])}
        for samples in (trials["controls"], *trials["killed"].values()):
            for record in samples.values():
                actual = record["actual"]
                known.update((record["tool"], record["evidence"], record["input"],
                              fingerprint(record["calls"]), fingerprint(actual)))
                if record["coverage"]:
                    known.update((record["coverage"]["source"], fingerprint(record["coverage"])))
                for field in ("violations", "observations", "effects"):
                    if actual.get(field):
                        known.add(fingerprint(actual[field]))
        for ref in known:
            with self.subTest(identity=ref), self.assertRaisesRegex(Blocked, "tool-observation-in-application"):
                check_trial_reuse({ref}, trials)
        check_trial_reuse({200, 403, fingerprint([]), fingerprint([1, 2, 3]),
                           fingerprint({"cpu": "6/5", "memory": "19/16"})}, trials)

    def test_synthetic_full_gate_also_runs_every_fresh_deterministic_check(self):
        bundle = self.root / "bundle"
        bundle.mkdir(mode=0o700)
        docs = structured(example(self.subject))
        anchor = seal(bundle, docs)
        opts = ["--reviews", bundle, "--round", docs["index"]["round"], "--anchor", anchor]
        result = self.run_assure(*opts)
        self.assertEqual(result["reviews"]["status"], "originals-consistent")
        self.assertIs(result["issuer_authenticated"], False)
        self.assertEqual(result["subject"]["scope"], "tool")
        self.assertIsNone(result["application_receipt"])
        self.assertEqual(result["trials"]["killed"].keys(), MUTATIONS.keys())
        # Both digests alone are opaque until the current trials measure this response.
        edge, _ = self.resource_identities(result["trials"], read(CRITERIA), int(time.time()) - 5)
        duplicate = copy.deepcopy(docs)
        duplicate["first.report"]["findings"][0]["evidence"]["observed"] = edge[1]
        duplicate["decision"]["resolutions"][0]["evidence"]["observed"] = edge[0]
        copied = seal(bundle, duplicate)
        self.assertEqual(self.run_assure(*opts[:-1], copied, code=1)["reason"], "reused-finding-evidence")
        self.assertEqual(seal(bundle, docs), anchor)
        mapping = bundle / "second.mapping.json"
        original = mapping.read_bytes()
        mapping.write_bytes(original + b" ")
        self.assertEqual(self.run_assure(*opts, code=1)["reason"], "unanchored-original")
        mapping.write_bytes(original)
        (bundle / "first.report.json").write_bytes(canonical({"ok": True}))
        self.assertEqual(self.run_assure(*opts, code=1)["reason"], "unanchored-original")

    def separate_application(self):
        app = Sandbox()
        self.addCleanup(app.doCleanups)
        app.executable = self.exe
        app.setUp()
        app.start(include_source=True)
        (app.repo / "sample").write_text("synthetic application candidate")
        app.git("add", "sample")
        app.candidate = app.o["candidate"] = app.live["build"]["commit"] = app.commit("fixture")
        bundle = app.root / "app-reviews"
        bundle.mkdir(mode=0o700)
        opts = ["--application", app.root / "suite", "--repo", app.repo,
                "--order", app.root / "order", "--state", app.state]

        def run(docs, code=1):
            before = {p: p.read_bytes() for p in app.state.iterdir()}
            anchor = seal(bundle, docs)
            result = self.run_assure(*opts, "--reviews", bundle, "--round", docs["index"]["round"],
                                     "--anchor", anchor, code=code)
            self.assertEqual(before, {p: p.read_bytes() for p in app.state.iterdir()})
            return result

        return app, opts, run

    def application_reports(self, app, suite, renewal=0):
        subject = dict(self.subject, scope="application", commit=app.candidate,
                       tree=suite["tree"], criteria=app.o["suite"])
        docs = example(subject, review_offset=renewal * 10)
        with locked(app.state) as journal:
            started = journal.events[0]["at"]
            receipt = {"order": app.binding, "head": journal.head}
            opened = app.observe_after(journal.events[-1]["at"]) if renewal else started + 1
        shared = app.observe_after(opened)
        challenge = sha("synthetic review " + receipt["head"])
        docs["index"].update(shared_at=shared, round=challenge)
        docs["decision"].update(at=shared, round=challenge, resolutions=[], acceptance=receipt.copy())
        for role, source in docs["index"]["sources"].items():
            stamp = started if role == "implementation" else opened
            source.update(opened_at=stamp, sealed_at=stamp)
            report = docs[role + ".report"]
            report["at"] = stamp
            if role != "implementation":
                observation = "checked both results" if role == "first" else "inspected the negative case"
                checks = {ac: {"check": "inspect recorded steps", "result": "clear", "observed": observation}
                          for ac in suite["requirements"]}
                report.update(round=challenge, checks=checks, findings=[])
                if renewal:
                    report["acceptance"] = receipt.copy()
        return docs

    def set_application_artifacts(self, app, source):
        target, other = app.o["target"]["platform"], "linux/amd64"
        if source == "target":
            app.o["image"] = app.live["build"]["image"] = self.subject["tool"]
            container = app.o["probe"]["spec"]["containers"][0]
            container["image"] = app.o["target"]["repository"] + "@" + app.o["image"]
        child = self.subject["tool"] if source == "acceptance" else sha("business child")
        mapping = {"index": sha("index"), "build": sha("build"), "evidence": sha("mapping"),
                   "commit": app.candidate, "repository": app.o["target"]["repository"],
                   "images": {target: app.o["image"], other: child}}
        app.o["distribution"] = {"acceptance_platform": other, "mapping": mapping}
        app.live["build"]["mapping"] = copy.deepcopy(mapping)

    def resource_identities(self, trials, spec, observed_at):
        # Use the real resources entrypoint and independently reconstruct the command binding.
        order = fixtures.order(self.subject["tool"], self.subject["commit"])
        order.update(suite=self.subject["criteria"], fixture=spec["fixtures"],
                     environment=fingerprint(self.subject), reserve={})
        export = fixtures.snapshot(order["target"])
        export["observed_at"] = observed_at
        export["quotas"]["items"] = []
        probe = spec["probe"]
        rule = {"type": "Container", "maxLimitRequestRatio": probe["maximum"]}
        export["limits"]["items"][0]["spec"]["limits"] = [rule]
        self.put("export", export)
        identities = []
        for name in ("edge", "cpu-only"):
            amounts = {"requests": probe["requests"], "limits": probe["cases"][name]["limits"]}
            order["probe"]["spec"]["containers"][0]["resources"] = amounts
            self.put("order", order)
            result = subprocess.run([self.exe, "resources", "--order", "order", "--export", "export"],
                                    cwd=self.root, env=self.env, capture_output=True, timeout=30)
            data = decode(result.stdout)
            self.assertEqual(result.stdout, canonical(data) + b"\n")
            command = {"command": "resources", "rc": result.returncode, "reason": data.get("reason"),
                       "response": fingerprint(data), "head": None}
            binding = fingerprint([self.subject, self.subject["tool"], name, [command]])
            self.assertEqual(binding, trials["controls"][name]["evidence"])
            identities.append((command["response"], sha256(result.stdout)))
        return identities

    def test_tool_observations_do_not_become_application_acceptance(self):
        before, after = [self.run_assure("--offline")["trials"] for _ in range(2)]
        self.assertNotEqual(before["binding"], after["binding"])
        self.assert_trial_material_excluded(after)
        spec = read(CRITERIA)

        now = int(time.time())
        previous = self.resource_identities(before, spec, now - 6)
        current = self.resource_identities(after, spec, now - 5)
        self.assertEqual(previous, current)

        def observations(source, index, name):
            if source in ("response", "stdout"):
                field = int(source == "stdout")
                return [(previous[index][field], current[index][field], sha("independent " + name))]
            if source == "external":
                value = (200, 403)[index]
                return [(value, value, current[index][1])]
            if source == "vectors":
                return [(fingerprint(v), fingerprint(v), sha(name + str(i)))
                        for i, v in enumerate(spec["views"]["cases"][name]["observed"])]
            if source == "violations":
                name = ("cpu-only", "both")[index]
            first, second = before["controls"][name], after["controls"][name]
            if source in ("summaries", "renamed"):
                return [(fingerprint(first["actual"]), fingerprint(second["actual"]), second["evidence"])]
            evidence = sha("sample report " + name)
            if source == "calls":
                return [(fingerprint(first["calls"]), fingerprint(second["calls"]), evidence)]
            if source == "violations":
                return [(fingerprint(first["actual"]["violations"]),
                         fingerprint(second["actual"]["violations"]), evidence)]
            value = (200, 403)[index]
            if source == "ordinary":
                value = fingerprint(([], {"cpu": "10m", "memory": "64Mi"})[index])
            return [(value, value, evidence)]

        reused = ("response", "stdout", "external", "renamed", "calls", "violations")
        for source in ("summaries", "vectors", "application", "executor", "fixture",
                       "target", "acceptance", "ordinary", *reused):
            with self.subTest(source=source):
                app, _, run = self.separate_application()
                executor = sha("independent application runner")
                if source == "summaries":
                    executor = self.subject["tool"]
                    app.o["fixture"] = spec["fixtures"]
                elif source == "vectors":
                    executor = sha256((DEPLOY / "delivery/trials.py").read_bytes())
                elif source == "executor":
                    executor = sha256((DEPLOY / "test/test_delivery_assurance.py").read_bytes())
                elif source == "fixture":
                    app.o["fixture"] = sha256((DEPLOY / "test/test_delivery_peers.py").read_bytes())
                elif source in ("target", "acceptance", "ordinary"):
                    self.set_application_artifacts(app, source)
                cases, results = [], []
                for i, name in enumerate(("ordered", "transient")):
                    records = observations(source, i, name)
                    steps = [step(str(j), record[0]) for j, record in enumerate(records)]
                    results.extend((actual, evidence) for _, actual, evidence in records)
                    cases.append({"id": str(i) if source in reused else name, "steps": steps})
                key = "access" if source in reused else "ordered-views"
                suite = self.install_application(app, cases, results, executor, key)
                docs = self.application_reports(app, suite)
                if source in ("application", "ordinary"):
                    self.assertEqual(run(docs, code=0)["subject"]["scope"], "application")
                else:
                    reason = ("tool-observation-in-application" if source in reused
                              else "tool-input-in-application")
                    self.assertEqual(run(docs)["reason"], reason)

    def install_application(self, app, cases, results, executor, key, text="private rows stay private"):
        ac = {"expect": text, "positive": [cases[0]["id"]],
              "negative": [cases[1]["id"]]}
        suite = {"version": 1, "start": app.o["start"], "commit": app.candidate,
                 "tree": app.git("rev-parse", app.candidate + "^{tree}"), "executor": executor,
                 "requirements": {key: ac}, "cases": cases}
        app.put("suite", suite)
        app.o.update(cases=cases, suite=sha256((app.root / "suite").read_bytes()))
        app.install_instances(app.formal())
        for actual, evidence in results:
            claim = app.take()
            data = {k: claim[k] for k in ("token", "instance", "case", "step")}
            app.put("result", dict(data, outcome="observed", actual=actual, evidence=evidence))
            app.cli("finish", "--result", "result")
        return suite

    def completed_application(self, values=(200, 403), proofs=None, *, text="private rows stay private",
                              executor=sha("business executor")):
        app, _, run = self.separate_application()
        names = ("allowed", "denied")
        cases = [{"id": name, "steps": [step("read", v)]} for name, v in zip(names, values)]
        results = zip(values, proofs or [sha("receipt " + name) for name in names])
        suite = self.install_application(app, cases, results, executor, "access", text)
        return app, suite, run

    def test_application_reviews_cannot_borrow_tool_observations(self):
        app, suite, run = self.completed_application()
        docs = self.application_reports(app, suite)
        first, second = (docs[k + ".report"] for k in ("first", "second"))
        first["checks"]["access"]["result"] = "finding"
        first["findings"] = [{"id": "denial", "ac": "access", "detail": "check the private read",
                              "evidence": {"check": "inspect denial", "observed": "owner row missing"}}]
        top = docs["decision"]
        top["resolutions"] = [{"role": "first", "finding": "denial", "decision": "dismissed",
                               "reason": "no private data expected", "rechecked_at": top["at"],
                               "evidence": {"check": "repeat read", "observed": sha("new business observation")}}]
        # The real tool binding and prose mentioning a digest are not observations of tool output.
        first["findings"][0]["detail"] += " " + self.subject["tool"]
        verified = run(docs, code=0)
        self.assertEqual(verified["reviews"]["resolved"], 1)
        for pair, proof in ((first["checks"]["access"], sha("receipt allowed")),
                            (second["checks"]["access"], sha("receipt denied")),
                            (first["findings"][0]["evidence"], sha("instance-first")),
                            (top["evidence"], app.receipt["evidence"]),
                            (top["resolutions"][0]["evidence"], sha("receipt denied")[7:].upper())):
            with self.subTest(proof=proof), patch.dict(pair, observed=proof):
                self.assertEqual(run(docs)["reason"], "reused-evidence")
        spec = read(CRITERIA)
        edge, cpu = self.resource_identities(verified["trials"], spec, int(time.time()) - 5)
        for pair, value, static in (
            (first["checks"]["access"], cpu[1], False),
            (second["checks"]["access"], self.subject["tool"], True),
            (first["findings"][0]["evidence"], fingerprint(spec["views"]["cases"]), True),
            (top["evidence"], edge[0], False),
            (first["findings"][0]["evidence"], canonical(spec["probe"]["cases"]["edge"]).decode(), True),
            (top["resolutions"][0]["evidence"], canonical(spec["views"]["cases"]["ordered"]).decode(), True),
            (top["resolutions"][0]["evidence"], cpu[0], False),
            (top["resolutions"][0]["evidence"], self.subject["criteria"], True),
        ):
            with self.subTest(value=value), patch.dict(pair, observed="  " + value + " "):
                reason = "tool-input-in-application" if static else "tool-observation-in-application"
                self.assertEqual(run(docs)["reason"], reason)

    def test_fixed_wire_responses_are_not_business_steps_or_originals(self):
        denied, _, _ = self.separate_application()
        denied.o["probe"]["spec"]["containers"][0]["resources"]["limits"].update(
            cpu="100m", memory="256Mi")
        self.assertEqual(denied.formal(code=1)["reason"], "resource-violations")

        def identity(code, response, *args):
            result = subprocess.run([self.exe, *args], cwd=denied.root, env=denied.env,
                                    capture_output=True, timeout=30)
            expected = dict(response, ok=code == 0, deployment_authorized=False)
            self.assertEqual((result.returncode, result.stderr), (code, b""))
            self.assertEqual(result.stdout, canonical(expected) + b"\n")
            return fingerprint(expected), sha256(result.stdout)

        version = identity(0, {"version": 1, "tool": self.subject["tool"]}, "version")
        missing = identity(1, {"reason": "plan-required"}, "merge", "--order", "order", "--state", "state")
        for value in (version[0], version[1], missing[1]):
            with self.subTest(text=value):
                app, suite, run = self.completed_application(text="  " + value + " ")
                self.assertEqual(run(self.application_reports(app, suite))["reason"],
                                 "tool-observation-in-application")
        for values, proofs in (((version[0], missing[0]), (version[1], missing[1])),
                               ((200, 403), version), ((200, missing[1]), None)):
            with self.subTest(values=values):
                app, suite, run = self.completed_application(values, proofs)
                self.assertEqual(run(self.application_reports(app, suite))["reason"],
                                 "tool-observation-in-application")

    def graph_failure(self, reason, repo, oid=None):
        self.before_build(oid)
        self.o["candidate"] = self.live["build"]["commit"] = oid or self.candidate
        self.save()
        expected = canonical(dict(ok=False, deployment_authorized=False, reason=reason, left=None,
                                  right=None, covered=None, commit_graph="unverified")) + b"\n"
        for command in (["start", "--order", "intent", "--live", "before", "--state", "state"],
                        ["compare", "--order", "order", "--live", "live"]):
            result = subprocess.run([self.executable, *command, "--repo", repo], cwd=self.root, env=self.env,
                                    capture_output=True, timeout=30)
            self.assertEqual((result.returncode, result.stderr, result.stdout), (1, b"", expected))
            self.assertFalse(self.state.exists())
        return result.stdout

    def test_fixed_graph_responses_match_start_and_compare(self):
        # Valid graphs and refusals with counts belong only to the measured run.
        index = ResponseIndex(self.subject["tool"])
        for code, oid in ((0, self.candidate), (1, self.base)):
            self.o["candidate"] = self.live["build"]["commit"] = oid
            self.live["managed"]["commit"] = self.live["running"][0]["commit"] = self.candidate
            self.save()
            actual = self.cli("compare", "--repo", "app", "--live", "live", code=code)
            self.assertEqual((actual["commit_graph"], actual["left"]), ("complete", code))
            self.assertNotIn(fingerprint(actual), index.fixed)
        sub = self.repo / "subdir"
        sub.mkdir()
        tag = self.root / "example"
        tag.write_text(f"object {self.base}\ntype commit\ntag example\n"
                       "tagger alice <alice@example.com> 1700000000 +0000\n\nexample\n")
        # A tag peels to a different commit ID. A tree cannot be peeled at all.
        oid = self.git("hash-object", "-w", "-t", "tag", str(tag))
        gitdir = self.repo / ".git"
        observed = {
            self.graph_failure("explicit-application-checkout-required", self.root / "order"),
            self.graph_failure("invalid-repo-root", sub),
            self.graph_failure("unavailable-commit-graph", self.root),
            self.graph_failure("unavailable-commit-graph", self.repo, self.git("rev-parse", "HEAD^{tree}")),
            self.graph_failure("not-a-commit", self.repo, oid),
        }
        (gitdir / "shallow").write_text(self.base + "\n")
        observed.add(self.graph_failure("shallow-graph", self.repo))
        (gitdir / "shallow").unlink()
        (gitdir / "info").mkdir(exist_ok=True)
        (gitdir / "info/grafts").touch()
        observed.add(self.graph_failure("rewritten-graph", self.repo))
        self.assertEqual(observed, {raw for raw in fixed_rejections() if "commit_graph" in decode(raw)})
        for raw in observed:
            digests = {sha256(raw[:-1]), sha256(raw)}
            self.assertTrue(digests <= index.fixed)
            self.assertEqual(index.identities(digests), {sha256(raw[:-1])})

    def test_graph_rejections_cannot_supply_independence_or_a_new_observation(self):
        # Two digests alone, without an original body in either review.
        raw = self.graph_failure("unavailable-commit-graph", self.root)
        body, line = sha256(raw[:-1]), sha256(raw)
        bundle = self.root / "graph-reviews"
        bundle.mkdir(mode=0o700)

        def reject(docs, reason):
            result = self.run_assure("--reviews", bundle, "--round", docs["index"]["round"],
                                     "--anchor", seal(bundle, docs), code=1)
            self.assertEqual(result["reason"], reason)

        docs = structured(example(self.subject))
        first, second = docs["first.report"], docs["second.report"]
        first["checks"]["AC1"]["observed"] = body
        second["checks"]["AC1"] = dict(first["checks"]["AC1"], observed=line)
        reject(docs, "non-independent-review")
        docs = structured(example(self.subject))
        docs["first.report"]["findings"][0]["evidence"]["observed"] = line
        docs["decision"]["resolutions"][0]["evidence"]["observed"] = body
        reject(docs, "reused-finding-evidence")
        docs = structured(example(self.subject))
        docs["second.report"]["checks"]["AC3"]["check"] = body
        docs["decision"]["evidence"]["observed"] = line
        reject(docs, "reused-finding-evidence")

    def test_fixed_graph_responses_are_not_application_evidence(self):
        raw = self.graph_failure("explicit-application-checkout-required", self.root / "order")
        body, line = sha256(raw[:-1]), sha256(raw)
        app, suite, run = self.completed_application()
        docs = self.application_reports(app, suite)
        for value in (raw[:-1].decode(), body, line):
            with self.subTest(value=value), patch.dict(docs["decision"]["evidence"], observed=value):
                self.assertEqual(run(docs)["reason"], "tool-observation-in-application")
        docs["decision"]["evidence"]["observed"] = "different evidence for " + raw[:-1].decode()
        self.assertEqual(run(docs, code=0)["quality"], "evidence-consistent")
        for kwargs in (dict(executor=body), dict(text=raw[:-1].decode()),
                       dict(values=(body, line)), dict(proofs=(line, body))):
            with self.subTest(kwargs=kwargs):
                app, suite, run = self.completed_application(**kwargs)
                self.assertEqual(run(self.application_reports(app, suite))["reason"],
                                 "tool-observation-in-application")

    def test_indirect_rejections_use_only_closed_protocol_fields(self):
        index = ResponseIndex(self.subject["tool"])

        def registered(reason, **details):
            raw = canonical(dict(details, reason=reason, ok=False, deployment_authorized=False))
            body, line = sha256(raw), sha256(raw + b"\n")
            self.assertEqual(index.identities((line, body)), {body})
            self.assertTrue({line, body} <= index.fixed)

        for reason in ("duplicate-claim", "duplicate-challenge"):
            registered(reason)
        for key in ("repo", "tool", "target", "base", "live", "managed_image", "inventory"):
            registered("release-drift", field=key)
        for key in ("annotations", "scheduling", "security"):
            registered("unverified-projection", projection=key)
        for key in ("cpu", "memory", "ephemeral-storage"):
            registered("ambiguous-default", resource=key)
            registered("request-exceeds-limit", resource=key)
            for side in ("requests", "limits"):
                registered("missing-quota-resource", resource=key, side=side)
        for other in (dict(reason="missing-quota-resource", resource="pods", side="count"),
                      dict(reason="release-drift", field="row_id"),
                      dict(reason="resource-violations", violations=[])):
            self.assertNotIn(fingerprint(dict(other, ok=False, deployment_authorized=False)), index.fixed)

    def test_required_field_responses_are_tool_material_in_both_encodings(self):
        app, _, run = self.separate_application()
        app.put("suite", {})
        app.o["suite"] = sha256((app.root / "suite").read_bytes())
        app.save()
        reply = run(example(self.subject))
        self.assertEqual(reply, {"reason": "invalid-fields", "ok": False, "deployment_authorized": False,
                                 "required": "version start commit tree executor requirements cases".split()})
        raw = canonical(reply)
        line, wire = sha256(raw), sha256(raw + b"\n")
        app, suite, run = self.completed_application()
        docs = self.application_reports(app, suite)
        for value in (raw.decode(), line, wire):
            with self.subTest(value=value), patch.dict(docs["decision"]["evidence"], observed=value):
                self.assertEqual(run(docs)["reason"], "tool-observation-in-application")
        docs["decision"]["evidence"]["observed"] = canonical(dict(reply, required=["row_id"])).decode()
        self.assertEqual(run(docs, code=0)["quality"], "evidence-consistent")
        app, suite, run = self.completed_application((line, wire))
        self.assertEqual(run(self.application_reports(app, suite))["reason"],
                         "tool-observation-in-application")

    def test_business_records_resolve_both_proof_and_inspection_identities(self):
        raw = canonical({"selected": ["public row"]})
        body, wire = sha256(raw), sha256(raw + b"\n")
        app, suite, run = self.completed_application(proofs=(wire, sha("other")), text=raw.decode())
        self.assertEqual(run(self.application_reports(app, suite))["reason"], "reused-evidence")
        app, suite, run = self.completed_application((body, 403), text=raw.decode())
        docs = self.application_reports(app, suite)
        for role, value in (("first", body), ("second", wire)):
            docs[role + ".report"]["checks"]["access"]["observed"] = value
        self.assertEqual(run(docs)["reason"], "non-independent-review")
        docs["second.report"]["checks"]["access"]["check"] = "inspect another access log"
        self.assertEqual(run(docs, code=0)["quality"], "evidence-consistent")

    def test_application_gitdir_alias_is_not_a_separate_checkout(self):
        self.assert_checkout_separation(linked=False)

    def test_linked_application_checkout_may_share_objects_and_point_elsewhere(self):
        self.assert_checkout_separation(linked=True)

    def assert_checkout_separation(self, *, linked):
        tool = self.repo.rename(self.root / "tool")
        self.executable = self.exe = tool / "deploy" / "ae-delivery"
        self.repo.mkdir()
        if linked:
            self.git("-C", str(tool), "worktree", "add", "-q", "--detach", str(self.repo), self.base)
        else:
            (self.root / "alias").symlink_to(tool / ".git", target_is_directory=True)
            (self.repo / ".git").write_text("gitdir: ../alias\n")
        directory = Path(self.git("rev-parse", "--absolute-git-dir"))
        self.assertEqual(directory.samefile(tool / ".git"), not linked)
        self.assertTrue((self.repo / self.git("rev-parse", "--git-common-dir")).samefile(tool / ".git"))
        self.assertNotEqual(self.git("rev-parse", "HEAD"), self.candidate)
        self.start(include_source=True)
        cases = [{"id": name, "steps": [step("read", v)]} for name, v in (("allow", 200), ("deny", 403))]
        proofs = [(200, sha("accepted")), (403, sha("denied"))]
        suite = self.install_application(self, cases, proofs, sha("runner"), "visibility")
        docs = self.application_reports(self, suite)
        bundle = self.root / "reviews"
        bundle.mkdir(mode=0o700)
        result = self.run_assure("--application", "suite", "--repo", "app", "--order", "order",
                                 "--state", "state", "--reviews", bundle, "--round", docs["index"]["round"],
                                 "--anchor", seal(bundle, docs), code=0 if linked else 1)
        if linked:
            self.assertEqual(result["quality"], "evidence-consistent")
        else:
            self.assertEqual(result["reason"], "wrong-application-repo")

    def test_complete_tool_responses_and_their_digests_have_one_source(self):
        # Obtain the same whole responses as the ordered and transient trials.
        self.plan(offline=True)
        self.finish(self.take())
        self.cli("merge")
        gate = self.cli("gate", "--repo", "unused", "--live", "unused", "--export", "unused", code=1)
        stopped = Sandbox()
        self.addCleanup(stopped.doCleanups)
        stopped.executable = self.exe
        stopped.setUp()
        stopped.plan(offline=True)
        stopped.finish(stopped.take(), actual=403, code=1)
        claim, merge = stopped.take(code=1), stopped.cli("merge", code=1)
        self.assertEqual([r["reason"] for r in (gate, claim, merge)],
                         ["offline-plan", "unsettled-step", "incomplete-suite"])

        app, suite, run = self.completed_application()
        docs = self.application_reports(app, suite)
        top = docs["decision"]["evidence"]
        text = canonical(gate).decode()
        with patch.dict(top, observed="compared against " + text):
            self.assertEqual(run(docs, code=0)["quality"], "evidence-consistent")
        for value in (fingerprint(gate), text, ' { "reason":"offline-plan", "ok":false, '
                      '"deployment_authorized":false } '):
            with self.subTest(value=value), patch.dict(top, observed=value):
                self.assertEqual(run(docs)["reason"], "tool-observation-in-application")
        for role, response in (("first", claim), ("second", merge)):
            docs[role + ".report"]["checks"]["access"]["observed"] = canonical(response).decode()
        self.assertEqual(run(docs)["reason"], "tool-observation-in-application")
        app, suite, run = self.completed_application(text="  " + text + "  ")
        self.assertEqual(run(self.application_reports(app, suite))["reason"],
                         "tool-observation-in-application")

    def test_frozen_application_facts_are_separate_from_retained_proofs(self):
        executor = sha("business executor")
        app, suite, run = self.completed_application(proofs=(executor, sha("separate denial")))
        self.assertEqual(run(self.application_reports(app, suite))["reason"], "reused-evidence")
        # The v1 gate has no application suite input.
        app.refresh()
        self.assertEqual(app.gate()["review"], "evidence-consistent")

        app, suite, run = self.completed_application()
        app.admit(dict(app.receipt, evidence=executor))
        self.assertEqual(run(self.application_reports(app, suite))["reason"], "reused-evidence")
        self.renew_application(app)
        self.assertEqual(run(self.application_reports(app, suite), code=0)["subject"]["scope"], "application")
        with locked(app.state) as journal:
            progress = Progress(app.o, journal)
        self.assertEqual(len(progress.results), 2)
        self.assertIn(executor, progress.spent)
        self.assertNotIn(executor, progress.originals)
        spec = read(CRITERIA)
        ac = suite["requirements"]["access"]
        for proof in progress.originals | {progress.admission["evidence"]}:
            for role in ("executor", "expect", "observed"):
                with self.subTest(proof=proof, role=role), patch.dict(suite), patch.dict(ac):
                    if role == "executor":
                        suite["executor"] = proof
                    elif role == "expect":
                        ac["expect"] = "  " + proof + " "
                    observations = {proof} if role == "observed" else set()
                    with self.assertRaisesRegex(Blocked, "reused-evidence"):
                        application_references(self.subject, spec, suite, progress, observations)

    def test_business_text_matches_only_whole_digest_identities(self):
        cases = fingerprint(read(CRITERIA)["probe"]["cases"])
        for text, reason in ((" " + cases + " ", "tool-input-in-application"),
                             (cases[7:].upper(), "tool-input-in-application"),
                             (" SHA256: " + sha("receipt allowed")[7:], "reused-evidence"),
                             (sha("admission"), "reused-evidence")):
            with self.subTest(text=text):
                app, suite, run = self.completed_application(text=text)
                self.assertEqual(run(self.application_reports(app, suite))["reason"], reason)

        vector = sha("application result")
        app, suite, run = self.completed_application((vector, 403), text="  " + vector + " ")
        docs = self.application_reports(app, suite)
        docs["first.report"]["checks"]["access"]["observed"] = vector
        docs["decision"]["evidence"]["observed"] = vector
        docs["second.report"]["checks"]["access"]["observed"] = "compared against " + cases
        self.assertEqual(run(docs, code=0)["quality"], "evidence-consistent")
        # A typed step still requires the canonical wire representation.
        app.o["cases"][0]["steps"][0]["expect"] = " " + vector
        app.save()
        self.assertEqual(app.cli("status", code=1)["reason"], "invalid-digest")

    @staticmethod
    def renew_application(app):
        with locked(app.state) as journal:
            cutoff = journal.events[-1]["at"]
            previous = journal.head
        return app.admit(dict(app.receipt, observed_at=app.observe_after(cutoff),
                              evidence=sha("renewed " + previous)))

    def test_only_verified_rounds_retain_their_supporting_originals(self):
        for side, verified in (("live", True), ("export", True), ("admission", True),
                               ("live", False), ("export", False)):
            with self.subTest(side=side, verified=verified):
                app, suite, run = self.completed_application()
                app.refresh()
                old = {"live": app.live, "export": app.x, "admission": app.receipt}[side]["evidence"]
                if verified:
                    app.gate()
                    if side == "export":
                        app.refresh()
                        app.gate()
                else:
                    app.x["observed_at"] = int(time.time()) - 360
                    app.save()
                    self.assertEqual(app.gate(code=1)["reason"], "stale-or-future-evidence")
                wrong = copy.deepcopy(app.receipt)
                wrong.update(evidence=sha("rejected"), observed_at=int(time.time()))
                wrong["checks"]["security"]["actual"] = old
                self.assertEqual(app.admit(wrong, code=1)["reason"], "unverified-projection")
                self.renew_application(app)
                with locked(app.state) as journal:
                    p = Progress(app.o, journal)
                self.assertEqual(len(p.results), 2)
                self.assertIn(old, p.facts & p.spent)
                self.assertEqual(old in p.originals, verified)
                result = run(self.application_reports(app, suite, renewal=1), code=int(verified))
                app.refresh()
                gate = app.gate(code=int(verified))
                if verified:
                    self.assertEqual(result["reason"], "reused-evidence")
                    self.assertEqual(gate["reason"], result["reason"])
                else:
                    self.assertEqual(result["quality"], "evidence-consistent")
                    self.assertEqual(gate["review"], result["quality"])

    def test_used_proofs_still_have_a_source_after_admission_renewal(self):
        version = subprocess.check_output([self.exe, "version"], cwd=self.root, env=self.env, timeout=30)
        for side, marker, reason in (("live", sha256(version), "tool-observation-in-application"),
                                     ("export", self.subject["criteria"], "tool-input-in-application"),
                                     ("live", sha("business executor"), "reused-evidence")):
            with self.subTest(side=side):
                app, suite, run = self.completed_application()
                app.refresh()
                source = app.live if side == "live" else app.x
                source["evidence"] = marker
                app.save()
                app.gate()
                self.renew_application(app)
                docs = self.application_reports(app, suite, renewal=1)
                self.assertEqual(run(docs)["reason"], reason)
                self.assertEqual(app.cli("status")["completed_steps"], 2)

    def test_pre_merge_checks_retained_origins_against_facts_even_after_recovery(self):
        for collision in ("retained", "unrelated", "spent-only"):
            with self.subTest(collision=collision):
                app, suite, run = self.completed_application()
                wrong = copy.deepcopy(app.receipt)
                wrong["evidence"] = sha("discarded admission")
                fact = {"retained": sha("receipt allowed"), "unrelated": sha("independent fact"),
                        "spent-only": wrong["evidence"]}[collision]
                wrong["checks"]["security"]["actual"] = fact
                self.assertEqual(app.admit(wrong, code=1)["reason"], "unverified-projection")
                app.fresh_admission()
                code = int(collision == "retained")
                result = run(self.application_reports(app, suite), code=code)
                app.refresh()
                gate = app.gate(code=code)
                if code:
                    self.assertEqual(result["reason"], "reused-evidence")
                    self.assertEqual(gate["reason"], result["reason"])
                else:
                    self.assertEqual(result["quality"], "evidence-consistent")
                    self.assertEqual(gate["review"], result["quality"])

    def test_separate_application_requires_its_own_frozen_cases_receipts_and_peers(self):
        app, opts, run = self.separate_application()
        cases = [{"id": "allowed", "steps": [step("read", 200)]},
                 {"id": "denied", "steps": [step("read", 403)]}]
        ac = {"expect": "private content visible only to its owner",
              "positive": ["allowed"], "negative": ["denied"]}
        suite = {"version": 1, "start": app.o["start"], "commit": app.candidate,
                 "tree": app.git("rev-parse", app.candidate + "^{tree}"), "executor": sha("runner"),
                 "requirements": {"visibility": ac}, "cases": cases}

        def freeze(source):
            app.put("suite", source)
            app.o.update(cases=cases, suite=sha256((app.root / "suite").read_bytes()))
            app.save()

        tool = example(self.subject)
        self.assertEqual(self.run_assure("--offline", *opts, code=1)["reason"],
                         "application-reviews-required")
        (app.root / "suite").write_bytes(CRITERIA.read_bytes())
        app.o.update(cases=cases, suite=self.subject["criteria"])
        app.save()
        self.assertEqual(run(tool)["reason"], "wrong-application-suite")
        freeze(read(CRITERIA))
        self.assertEqual(run(tool)["reason"], "invalid-fields")
        for field, value, reason in (
            ("start", sha("other"), "wrong-application-order"),
            ("commit", app.base, "wrong-application-order"),
            ("tree", self.subject["tree"], "wrong-application-tree"),
            ("cases", cases[::-1], "wrong-application-order"),
            ("requirements", {"x": dict(ac, negative=[])}, "missing-polarity"),
            ("requirements", {"x": dict(ac, negative=["allowed"])}, "conflicting-coverage"),
            ("requirements", {"x": dict(ac, positive=["other"])}, "unmapped-sample"),
        ):
            freeze(dict(suite, **{field: value}))
            self.assertEqual(run(tool)["reason"], reason)
        freeze(suite)
        app.install_instances(app.formal())
        app.finish(app.take(), actual=200)
        self.assertEqual(run(tool)["reason"], "incomplete-suite")
        app.finish(app.take(), actual=403)
        head = app.cli("status")["head"]
        # Isolate each identity on an otherwise genuine, complete synthetic run.
        spec = read(CRITERIA)
        with locked(app.state) as journal:
            progress = Progress(app.o, journal)
        recorded = next(iter(progress.results.values()))
        for container, key, identity in (
            (suite, "executor", self.subject["tool"]),
            (suite, "executor", sha256((DEPLOY / "delivery/trials.py").read_bytes())),
            (app.o, "fixture", spec["fixtures"]),
            (app.o, "fixture", self.subject["criteria"]),
            (app.o, "environment", fingerprint(spec["views"]["cases"])),
            (suite, "executor", fingerprint(spec["probe"]["cases"])),
            (ac, "expect", fingerprint(spec["probe"]["cases"])),
            (app.o, "fixture", fingerprint(spec["probe"]["cases"]["both"])),
            (progress.artifact, "image", self.subject["tool"]),
            (progress.admission, "evidence", sha256((DEPLOY / "test/test_delivery_resources.py").read_bytes())),
            (app.o["admission"], "security", sha256((DEPLOY / "test/test_delivery.py").read_bytes())),
            (progress.steps[0][1], "expect", fingerprint(spec["views"]["steps"][0]["expect"])),
            (recorded, "actual", fingerprint(spec["views"]["steps"][1]["expect"])),
        ):
            with self.subTest(key=key, value=identity), patch.dict(container, {key: identity}):
                with self.assertRaisesRegex(Blocked, "tool-input-in-application"):
                    application_references(self.subject, spec, suite, progress)
        self.assertEqual(run(tool)["reason"], "wrong-review-round")
        opts[3] = self.repo
        self.assertEqual(run(tool)["reason"], "wrong-application-repo")
        opts[3] = app.repo
        # The candidate is explicit, distinct from both tool HEAD and current app HEAD.
        (app.repo / "later").write_text("unrelated")
        app.git("add", "later")
        app.commit("later")
        subject = dict(self.subject, scope="application", commit=app.candidate,
                       tree=suite["tree"], criteria=app.o["suite"])
        docs = self.application_reports(app, suite)
        missing = copy.deepcopy(docs)
        missing["first.report"]["checks"].clear()
        self.assertEqual(run(missing)["reason"], "incomplete-review-coverage")
        docs["decision"]["acceptance"]["head"] = sha("stale")
        self.assertEqual(run(docs)["reason"], "wrong-acceptance-receipt")
        docs["decision"]["acceptance"]["head"] = head
        result = run(docs, code=0)
        self.assertEqual(result["subject"], subject)
        self.assertEqual(result["tool_source"], self.subject)
        self.assertEqual(result["reviews"]["criteria_count"], 1)
        self.assertEqual(result["trials"]["scope"], "tool")
        self.assertIs(result["application_executed"], False)
        self.assertEqual(result["application_receipt"], {"head": head, "order": app.binding})
        self.assertEqual(app.cli("status")["head"], head)
        self.assertEqual(app.gate(1)["reason"], "merge-required")
        for renewal in (1, 2):
            app.refresh()
            self.assertEqual(run(docs)["reason"], "pre-merge-acceptance-required")
            if renewal == 2:
                self.assertEqual(app.gate()["review"], "evidence-consistent")
                self.assertEqual(run(docs)["reason"], "pre-merge-acceptance-required")
            with locked(app.state) as journal:
                cutoff = journal.events[-1]["at"]
            app.admit(dict(app.receipt, evidence=sha("late " + head), observed_at=cutoff))
            self.assertEqual(run(docs)["reason"], "fresh-admission-required")
            new = app.admit(dict(app.receipt, evidence=sha("fresh " + head),
                                 observed_at=app.observe_after(cutoff)))
            self.assertNotEqual(new["head"], head)
            # Even a resealed decision cannot carry the last round's reports forward.
            docs["decision"]["acceptance"]["head"] = new["head"]
            self.assertEqual(run(docs)["reason"], "stale-acceptance-review")
            for role in ("first", "second"):
                docs[role + ".report"]["acceptance"] = docs["decision"]["acceptance"].copy()
            self.assertEqual(run(docs)["reason"], "stale-acceptance-review")
            docs = self.application_reports(app, suite, renewal)
            docs["first.report"]["acceptance"]["head"] = head
            self.assertEqual(run(docs)["reason"], "stale-acceptance-review")
            docs["first.report"]["acceptance"]["head"] = new["head"]
            docs["decision"]["acceptance"]["head"] = head
            self.assertEqual(run(docs)["reason"], "wrong-acceptance-receipt")
            head = docs["decision"]["acceptance"]["head"] = new["head"]
            self.assertEqual(run(docs, code=0)["application_receipt"], {"head": head, "order": app.binding})
            self.assertEqual(app.gate(1)["reason"], "merge-required")


class CombinedScenarios(Sandbox):
    def test_formal_plan_spends_both_inputs_and_rejects_a_later_stricter_ratio(self):
        self.assert_formal_denial("strict-second", [("cpu", "6/5")])

    def test_formal_plan_detects_the_memory_key_introduced_later(self):
        self.assert_formal_denial("late-memory", [("memory", "6/5")])

    def test_formal_plan_detects_the_cpu_key_introduced_later(self):
        self.assert_formal_denial("late-cpu", [("cpu", "6/5")])

    def test_formal_plan_keeps_both_bounds_for_the_same_resource(self):
        self.assert_formal_denial("multi-cpu", [("cpu", "2"), ("cpu", "6/5"), ("memory", "6/5")])

    def test_formal_plan_keeps_repeated_identical_bounds(self):
        self.assert_formal_denial("same-bound", [("cpu", "6/5")] * 2 + [("memory", "6/5")] * 2)

    def assert_formal_denial(self, name, expected):
        case = read(CRITERIA)["probe"]["cases"][name]
        self.o["reserve"] = {}
        self.o["probe"]["spec"]["containers"][0]["resources"] = {
            "requests": {"cpu": "10m", "memory": "64Mi"}, "limits": case["limits"]}
        rules = [[label, None, {"type": "Container", "maxLimitRequestRatio": bound}]
                 for label, bound in sorted(case["rules"].items())]
        self.x["limits"]["items"] = [fixtures.policy("LimitRange", name, {"limits": [rule]})
                                      for name, _, rule in rules]
        self.x["quotas"]["items"] = []
        before = int(time.time())
        challenge = self.start(include_source=True)["head"]
        started = int(time.time())
        single = self.cli("resources", "--export", "export", code=1)
        self.assertEqual(single["reason"], "resource-violations")
        self.assertEqual(single["snapshot"], fingerprint(rules))
        self.assertEqual(single["violations"], [
            {"scope": "Container", "index": 0, "resource": resource, "rule": "ratio", "bound": bound}
            for resource, bound in expected])
        with locked(self.state) as journal:
            self.assertEqual(journal.head, challenge)
        planning = int(time.time())
        denial = self.formal(code=1)
        ended = int(time.time())
        with locked(self.state) as journal:
            self.assertNotEqual(journal.head, challenge)
            self.assertEqual(denial, dict(single, head=journal.head))
            self.assertEqual([e["action"] for e in journal.events], ["start", "consume", "rejected"])
            start_at, consumed_at, rejected_at = (e["at"] for e in journal.events)
            self.assertTrue(before <= start_at <= started <= planning <= consumed_at <= rejected_at <= ended)
            consume = journal.events[1]["data"]
            self.assertEqual(consume["challenge"], challenge)
            for key, data in (("live", self.live), ("export", self.x)):
                self.assertEqual(consume[key], data["evidence"])
            self.assertEqual(journal.events[2]["data"], {
                "challenge": challenge, "reason": "resource-violations", "snapshot": fingerprint(rules)})
        self.assertEqual(self.cli("merge", code=1)["reason"], "plan-required")

    def test_denied_probe_spends_inputs_before_any_plan_is_installed(self):
        self.o["probe"]["spec"]["containers"][0]["resources"]["limits"].update(
            cpu="100m", memory="256Mi")
        self.start(include_source=True)
        denial = self.formal(code=1)
        self.assertEqual(denial["reason"], "resource-violations")
        self.assertEqual(denial["violations"], [dict(resource=k, **read(CRITERIA)["probe"]["violation"])
                                                for k in ("cpu", "memory")])
        with locked(self.state) as journal:
            self.assertEqual([e["action"] for e in journal.events], ["start", "consume", "rejected"])
            self.assertEqual(journal.head, denial["head"])
        self.assertEqual(self.cli("merge", code=1)["reason"], "plan-required")

    def test_formal_chain_stops_at_transient_and_needs_an_independently_bound_retry(self):
        views = read(CRITERIA)["views"]
        steps = [step(item["id"], fingerprint(item["expect"])) for item in views["steps"]]
        good, bad = (views["cases"][k]["observed"] for k in ("ordered", "transient"))
        self.assertEqual(good[-1], bad[-1])
        self.o["cases"] = [{"id": "view", "steps": steps}]
        self.plan()
        self.finish(self.take(), actual=fingerprint(bad[0]))
        held = self.take()
        stopped = self.finish(held, actual=fingerprint(bad[1]), code=1)
        self.assertEqual(stopped["stopped"]["outcome"], "failed")
        self.assertEqual(stopped["completed_steps"], 1)
        self.assertEqual(self.cli("merge", code=1)["reason"], "incomplete-suite")
        self.put("proof", self.approval(held, "second", steps[1:2], "retry-failed-read"))
        self.cli("resume", "--instance", "second", "--proof", "proof")
        self.finish(self.take("second"), actual=fingerprint(good[1]))
        self.cli("resume", "--instance", "first")
        self.finish(self.take(), actual=fingerprint(good[2]))
        self.refresh()
        status = self.gate()["acceptance"]
        self.assertEqual((status["completed"], status["completed_steps"], status["failed_attempts"]),
                         (1, 3, 1))
