"""Sensitivity and fail-closed tests for the local software quality command."""
import copy
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import delivery_support as fixtures
from delivery_support import DEPLOY, Sandbox, sha, step
from delivery.acceptance import Progress
from delivery.assurance import CRITERIA, FIXTURES, application_references, validate_criteria
from delivery.common import Blocked, canonical, decode, fingerprint, read, tool_version
from delivery.experiments import Copy, MUTATIONS, Mutation, experiment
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
            lambda s: s["probe"]["cases"]["strict-second"].update(rules={}),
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
                                         "transient", "overlap-edge", "strict-first", "strict-second"})
        self.assertEqual(controls["overlap-edge"]["actual"]["violations"], [])
        for name in ("strict-first", "strict-second"):
            self.assertEqual(controls[name]["actual"]["violations"], [
                {"scope": "Container", "index": 0, "resource": "cpu", "rule": "ratio", "bound": "6/5"}])
        self.assertEqual(controls["strict-second"]["coverage"]["hits"], 2)
        killed = result["trials"]["killed"]
        self.assertEqual(killed.keys(), MUTATIONS.keys())
        for name, samples in killed.items():
            for case, result in samples.items():
                self.assertEqual(result["input"], controls[case]["input"])
                self.assertGreater(result["coverage"]["hits"], 0)
                self.assertNotEqual(result["coverage"]["source"], controls[case]["coverage"]["source"])
                self.assertNotEqual(result["actual"], controls[case]["actual"])
        first = killed["first-ratio-only"]["strict-second"]
        self.assertEqual(first["coverage"]["hits"], 2)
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
        module = self.exe.parent / "delivery/resources.py"
        source = module.read_text()
        site = 'ratio = rule.get("maxLimitRequestRatio", {}).get(key)'
        self.assertEqual(source.count(site), 1)
        module.write_text(source.replace(site, site + " if rule is rules[0] else None"))
        self.git("add", "deploy/delivery/resources.py")
        wrong = self.commit("test: ignore subsequent ratio rules")
        result = self.run_assure("--offline", code=1, commit=wrong, tree=self.git("rev-parse", "HEAD^{tree}"),
                                 tool=tool_version(module.parent))
        self.assertEqual(result, {"reason": "unexpected-resources", "sample": "strict-second",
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

    def test_tool_observations_do_not_become_application_acceptance(self):
        before, after = [self.run_assure("--offline")["trials"] for _ in range(2)]
        self.assertNotEqual(before["binding"], after["binding"])
        spec = read(CRITERIA)
        for source in ("summaries", "vectors", "renamed", "application"):
            with self.subTest(source=source):
                app, _, run = self.separate_application()
                executor = sha("independent application runner")
                if source == "summaries":
                    executor = self.subject["tool"]
                    app.o["fixture"] = spec["fixtures"]
                elif source == "vectors":
                    executor = sha256((DEPLOY / "delivery/trials.py").read_bytes())
                cases, results = [], []
                for i, name in enumerate(("ordered", "transient")):
                    if source == "vectors":
                        values = spec["views"]["cases"][name]["observed"]
                        steps = [step(str(j), fingerprint(v)) for j, v in enumerate(values)]
                        results.extend((fingerprint(v), sha(name + str(j))) for j, v in enumerate(values))
                    elif source == "application":
                        steps = [step("read", (200, 403)[i])]
                        results.append(((200, 403)[i], sha("sample report " + name)))
                    else:
                        steps = [step("summary", fingerprint(before["controls"][name]["actual"]))]
                        actual = after["controls"][name]
                        results.append((fingerprint(actual["actual"]), actual["evidence"]))
                    cases.append({"id": str(i) if source == "renamed" else name, "steps": steps})
                key = "access" if source == "renamed" else "ordered-views"
                ac = {"expect": "private rows stay private", "positive": [cases[0]["id"]],
                      "negative": [cases[1]["id"]]}
                suite = {"version": 1, "start": app.o["start"], "commit": app.candidate,
                         "tree": app.git("rev-parse", "HEAD^{tree}"), "executor": executor,
                         "requirements": {key: ac}, "cases": cases}
                app.put("suite", suite)
                app.o.update(cases=cases, suite=sha256((app.root / "suite").read_bytes()))
                app.install_instances(app.formal())
                for actual, evidence in results:
                    claim = app.take()
                    data = {k: claim[k] for k in ("token", "instance", "case", "step")}
                    app.put("result", dict(data, outcome="observed", actual=actual, evidence=evidence))
                    app.cli("finish", "--result", "result")
                docs = self.application_reports(app, suite)
                if source == "application":
                    self.assertEqual(run(docs, code=0)["subject"]["scope"], "application")
                else:
                    reason = ("tool-observation-in-application" if source == "renamed"
                              else "tool-input-in-application")
                    self.assertEqual(run(docs)["reason"], reason)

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
        self.o["reserve"] = {}
        self.o["probe"]["spec"]["containers"][0]["resources"] = {
            "requests": {"cpu": "10m", "memory": "64Mi"}, "limits": {"cpu": "13m", "memory": "76Mi"}}
        loose = {"type": "Container", "maxLimitRequestRatio": {"cpu": "2", "memory": "1.2"}}
        strict = {"type": "Container", "maxLimitRequestRatio": {"cpu": "1.2"}}
        rules = [["bounds-a", None, loose], ["bounds-b", None, strict]]
        self.x["limits"]["items"] = [fixtures.policy("LimitRange", name, {"limits": [rule]})
                                      for name, _, rule in rules]
        self.x["quotas"]["items"] = []
        before = int(time.time())
        challenge = self.start(include_source=True)["head"]
        started = int(time.time())
        single = self.cli("resources", "--export", "export", code=1)
        self.assertEqual(single["reason"], "resource-violations")
        self.assertEqual(single["snapshot"], fingerprint(rules))
        self.assertEqual(single["violations"], [{"scope": "Container", "index": 0, "resource": "cpu",
                                                 "rule": "ratio", "bound": "6/5"}])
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
