"""Sensitivity and fail-closed tests for the local software quality command."""
import copy
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import delivery_support as fixtures
from delivery_support import DEPLOY, Sandbox, sha, step
from delivery.assurance import CRITERIA, FIXTURES, validate_criteria
from delivery.common import Blocked, canonical, decode, fingerprint, read, tool_version
from delivery.experiments import Copy, MUTATIONS, experiment
from delivery.journal import locked
from delivery.peers import sha256
from delivery.trials import observe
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
        shutil.copy2(FIXTURES, deploy / "test")
        shutil.copytree(DEPLOY / "delivery", deploy / "delivery",
                        ignore=shutil.ignore_patterns("__pycache__"))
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

    def test_deterministic_check_needs_no_review_files_and_cannot_claim_review(self):
        result = self.run_assure("--offline")
        self.assertEqual(result["quality"], "offline-only")
        self.assertEqual(result["subject"]["scope"], "tool")
        self.assertIsNone(result["application_receipt"])
        self.assertEqual(result["reviews"], {"status": "not-checked"})
        self.assertEqual(result["subject"], self.subject)
        controls = result["trials"]["controls"]
        self.assertEqual(set(controls), {"edge", "cpu-only", "memory-only", "both", "ordered",
                                         "transient"})
        killed = result["trials"]["killed"]
        self.assertEqual(killed.keys(), MUTATIONS.keys())
        for name, samples in killed.items():
            for case, result in samples.items():
                self.assertEqual(result["input"], controls[case]["input"])
                self.assertGreater(result["coverage"]["hits"], 0)
                self.assertNotEqual(result["coverage"]["source"], controls[case]["coverage"]["source"])
                self.assertNotEqual(result["actual"], controls[case]["actual"])
        both = killed["skip-cpu"]["both"]["actual"]
        self.assertEqual(both["reason"], controls["both"]["actual"]["reason"])
        self.assertEqual([v["resource"] for v in both["violations"]], ["memory"])
        self.assertEqual(killed["skip-cpu"]["cpu-only"]["actual"]["violations"], [])
        jump = killed["early-progress"]["ordered"]["actual"]
        self.assertEqual(jump["completed"], controls["ordered"]["actual"]["completed"])
        self.assertEqual(jump["completed_steps"], [2, 2, 3])
        self.assertEqual(controls["ordered"]["actual"]["completed_steps"], [1, 2, 3])
        self.assertEqual(controls["transient"]["actual"]["stop"], "failed")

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
        mapping = bundle / "second.mapping.json"
        original = mapping.read_bytes()
        mapping.write_bytes(original + b" ")
        self.assertEqual(self.run_assure(*opts, code=1)["reason"], "unanchored-original")
        mapping.write_bytes(original)
        (bundle / "first.report.json").write_bytes(canonical({"ok": True}))
        self.assertEqual(self.run_assure(*opts, code=1)["reason"], "unanchored-original")


    def test_separate_application_requires_its_own_frozen_cases_receipts_and_peers(self):
        app = Sandbox()
        self.addCleanup(app.doCleanups)
        app.executable = self.exe
        app.setUp()
        app.start(include_source=True)
        cases = [{"id": "allowed", "steps": [step("read", 200)]},
                 {"id": "denied", "steps": [step("read", 403)]}]
        ac = {"expect": "private content visible only to its owner",
              "positive": ["allowed"], "negative": ["denied"]}
        suite = {"version": 1, "start": app.o["start"], "commit": app.candidate,
                 "tree": app.git("rev-parse", app.candidate + "^{tree}"), "executor": sha("runner"),
                 "requirements": {"visibility": ac}, "cases": cases}
        bundle = self.root / "app-reviews"
        bundle.mkdir(mode=0o700)
        opts = ["--application", app.root / "suite", "--repo", app.repo,
                "--order", app.root / "order", "--state", app.state]

        def run(docs, code=1):
            anchor = seal(bundle, docs)
            return self.run_assure(*opts, "--reviews", bundle, "--round", docs["index"]["round"],
                                   "--anchor", anchor, code=code)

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
        docs = example(subject)
        with locked(app.state) as journal:
            started = journal.events[0]["at"]
        shared = app.observe_after(started + 1)
        docs["index"].update(shared_at=shared, round=sha("business round"))
        for role, source in docs["index"]["sources"].items():
            stamp = started if role == "implementation" else started + 1
            source.update(opened_at=stamp, sealed_at=stamp)
            docs[role + ".report"]["at"] = stamp
        docs["decision"].update(at=shared, round=sha("business round"), resolutions=[],
                                acceptance={"order": app.binding, "head": sha("stale")})
        for role in ("first", "second"):
            docs[role + ".report"].update(round=sha("business round"), findings=[])
        self.assertEqual(run(docs)["reason"], "incomplete-review-coverage")
        for role, observed in (("first", "read returns 200 and 403"), ("second", "deny has no data")):
            docs[role + ".report"]["checks"] = {
                "visibility": {"check": "check both cases", "result": "clear", "observed": observed}}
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
        app.refresh()
        self.assertEqual(run(docs)["reason"], "pre-merge-acceptance-required")
        self.assertEqual(app.gate()["review"], "evidence-consistent")


class CombinedScenarios(Sandbox):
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
