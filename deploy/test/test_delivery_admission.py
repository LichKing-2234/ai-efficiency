"""Retain one frozen build and require a separately reviewed server dry-run."""
import copy
import time

from delivery_support import Sandbox, sha, step
from delivery.journal import locked


class Distribution(Sandbox):
    def setUp(self):
        super().setUp()
        self.target = self.o["target"]["platform"]
        self.other = "linux/amd64"
        self.mapping = {"commit": self.candidate, "repository": self.o["target"]["repository"],
                        "index": sha("index"), "build": sha("build"), "evidence": sha("mapping"),
                        "images": {self.target: self.o["image"], self.other: sha("other")}}
        self.o["distribution"] = {"acceptance_platform": self.other, "mapping": self.mapping}
        self.live["build"]["mapping"] = copy.deepcopy(self.mapping)

    def test_failed_plan_retains_all_scoped_build_and_replica_digests(self):
        self.start()
        original = copy.deepcopy(self.live)
        wrong = [sha(f"changed-{i}") for i in range(8)]
        self.live["managed"]["image"] = wrong[0]
        self.live["running"][0]["image"] = wrong[1]
        self.live["build"]["image"] = wrong[2]
        self.live["build"]["mapping"].update(build=wrong[3], index=wrong[4], evidence=wrong[7],
                                             images={self.target: wrong[5], self.other: wrong[6]})
        self.assertEqual(self.formal(code=1)["reason"], "candidate-build-mismatch")
        with locked(self.state) as journal:
            submitted = journal.events[-2]["data"]
        self.assertEqual(set(submitted["facts"]), set(wrong[:7]))
        self.assertEqual(submitted["sources"], [wrong[7]])
        self.live = original
        for i, marker in enumerate((wrong[1], wrong[2], wrong[6], wrong[7])):
            self.fresh_plan_inputs(i)
            (self.x if i % 2 else self.live)["evidence"] = marker
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("independent")
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_cross_platform_handoff_checks_the_actual_acceptance_child(self):
        self.o["cases"].append({"id": "later", "steps": [step()]})
        plan = self.plan()
        self.assertEqual(plan["baseline"]["comparison"]["image"], self.mapping["images"][self.target])
        wrong = [
            {"image": self.o["image"]}, {"image": self.mapping["index"]},
            {"platform": self.target}, {"build": sha("other-build")}, {"index": sha("other-index")},
            {"commit": self.base}, {"image": "tag"}, {"evidence": self.mapping["images"][self.other]},
        ]
        for change in wrong:
            self.put("bad", dict(self.instance("first"), **change))
            self.take("bad", code=1)
        self.finish(self.take())
        for change in wrong:
            self.put("bad", dict(self.instance("second"), **change))
            self.cli("resume", "--instance", "bad", code=1)
        self.cli("resume", "--instance", "second")
        self.finish(self.take("second"))
        self.refresh()
        summary = self.gate()["acceptance"]
        self.assertEqual(summary["target_platform"], self.target)
        self.assertEqual(summary["acceptance_platform"], self.other)
        self.assertEqual(summary["acceptance_image"], self.mapping["images"][self.other])
        self.assertIs(summary["target_business_verified"], False)
        self.assertEqual(summary["by_instance"], {"first": 1, "second": 1})

    def test_mapping_is_unique_and_pinned_in_each_build_observation(self):
        self.start()
        original = copy.deepcopy(self.mapping)
        for patch in ({"images": {self.target: self.o["image"]}},
                      {"images": {self.target: self.o["image"], self.other: self.o["image"]}},
                      {"images": {self.target: sha("other"), self.other: self.o["image"]}},
                      {"repository": "example.org/wrong"}, {"commit": self.base},
                      {"index": self.o["image"]}, {"evidence": self.mapping["build"]},
                      {"evidence": self.live["managed"]["image"]}, {"evidence": self.o["suite"]},
                      {"build": "tag"}):
            self.mapping.update(patch)
            self.live["build"]["mapping"] = copy.deepcopy(self.mapping)
            self.formal(code=1)
            self.mapping.update(original)
        self.o["distribution"]["acceptance_platform"] = self.target
        self.formal(code=1)
        self.o["distribution"]["acceptance_platform"] = self.other
        self.live["build"].pop("mapping")
        self.assertEqual(self.formal(code=1)["reason"], "candidate-build-mismatch")
        self.live["build"]["mapping"] = original
        for bad in (original["index"], original["images"][self.other]):
            self.live["managed"]["image"] = self.live["running"][0]["image"] = bad
            self.assertEqual(self.formal(code=1)["reason"], "wrong-target-image")
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("managed")
        self.fresh_plan_inputs("valid-mapping")
        self.install_instances(self.formal())
        self.finish(self.take())
        for key in ("index", "build", "evidence", "images"):
            bad = dict(original, **{key: sha("new")})
            if key == "images":
                bad[key] = {self.target: self.o["image"], self.other: sha("different-child")}
            self.live["build"]["mapping"] = bad
            self.refresh()
            self.assertEqual(self.gate(1)["reason"], "candidate-build-mismatch")
        self.live["build"]["mapping"] = original
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_target_amd64_and_acceptance_arm64_use_distinct_children(self):
        self.o["target"]["platform"] = self.live["target"]["platform"] = self.other
        self.x["target"]["platform"] = self.other
        self.previous["target"]["platform"] = self.other
        self.o["distribution"]["acceptance_platform"] = self.target
        self.mapping["images"] = {self.target: sha("other"), self.other: self.o["image"]}
        self.live["build"]["mapping"] = copy.deepcopy(self.mapping)
        self.plan()
        self.finish(self.take())
        self.refresh()
        report = self.gate()
        self.assertEqual(report["acceptance"]["acceptance_platform"], self.target)
        self.assertEqual(report["acceptance"]["acceptance_image"], sha("other"))
        self.assertEqual(report["observations"]["comparison"]["image"], self.o["image"])

    def test_mapping_cannot_use_probe_images_projections_or_case_expectations(self):
        pod = self.o["probe"]["spec"]
        main = pod["containers"][0]
        pod["initContainers"] = [dict(main, name="init", image="example.org/init@" + sha("init"))]
        pod["containers"].append(dict(main, name="side", image="example.org/side@" + sha("side")))
        self.o["cases"][0]["steps"][0]["expect"] = sha("expected")
        start = self.start()
        for ref in (sha("init"), sha("side"), sha("expected"), self.o["admission"]["security"],
                    start["comparison"]["inventory"], start["comparison"]["order"],
                    self.previous["evidence"]):
            self.mapping["evidence"] = self.live["build"]["mapping"]["evidence"] = ref
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.mapping["evidence"] = self.live["build"]["mapping"]["evidence"] = sha("verified-map")
        self.fresh_plan_inputs("independent")
        self.install_instances(self.formal())
        self.finish(self.take(), actual=sha("expected"))
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_probe_and_admission_never_take_the_index_or_acceptance_image(self):
        container = self.o["probe"]["spec"]["containers"][0]
        pin = container["image"]
        wrong = (self.mapping["index"], self.mapping["images"][self.other])
        for i, image in enumerate(wrong):
            # Each distinct probe is a separate synthetic order.
            state = f"wrong-probe-{i}"
            self.start(state=state)
            container["image"] = self.o["target"]["repository"] + "@" + image
            self.fresh_plan_inputs(i)
            self.save()
            result = self.cli("plan", "--repo", "app", "--live", "live", "--export", "export",
                              state=state, code=1)
            self.assertEqual(result["reason"], "candidate-probe-mismatch")
        container["image"] = pin
        self.fresh_plan_inputs("correct-probe")
        self.plan(admit=False)
        for image in wrong:
            invalid = dict(self.receipt, image=image, evidence=sha("dry-" + image))
            self.assertEqual(self.admit(invalid, 1)["reason"], "wrong-admission-scope")
        self.fresh_admission()
        self.finish(self.take())
        for image in (*wrong, self.mapping["build"], self.mapping["evidence"]):
            self.refresh()
            self.x["evidence"] = image
            self.save()
            self.assertEqual(self.gate(1)["reason"], "reused-evidence")


class Admission(Sandbox):
    def first_receipt(self, offset=None):
        plan = self.plan(admit=False)
        with locked(self.state) as journal:
            at = journal.events[-1]["at"]
        self.assertEqual(plan["admission_after"], at)
        self.assertEqual(self.cli("status")["admission_after"], at)
        self.assertGreater(self.receipt["observed_at"], at)
        return self.receipt if offset is None else dict(self.receipt, observed_at=at + offset)

    def test_first_observation_before_plan_is_rejected(self):
        self.assertEqual(self.admit(self.first_receipt(-1), 1)["reason"], "admission-not-newer")

    def test_first_observation_in_plan_second_is_rejected_even_with_the_right_head(self):
        self.assertEqual(self.admit(self.first_receipt(0), 1)["reason"], "admission-not-newer")

    def test_first_observation_after_plan_still_requires_the_right_head(self):
        first = self.first_receipt()
        self.assertEqual(self.admit(first)["admission"]["observed_at"], first["observed_at"])
        other = dict(first, plan=sha("different-plan"), evidence=sha("different-receipt"))
        self.assertEqual(self.admit(other, 1)["reason"], "wrong-admission-scope")

    def test_denied_projection_cannot_be_the_next_receipt_or_export(self):
        self.plan(admit=False)
        refused = copy.deepcopy(self.receipt)
        marker = sha("unexpected-security")
        refused["checks"]["security"]["actual"] = marker
        result = self.admit(refused, 1)
        self.assertEqual(result["reason"], "unverified-projection")
        corrected = dict(self.receipt, evidence=marker,
                         observed_at=self.observe_after(result["admission_after"]))
        self.assertEqual(self.admit(corrected, 1)["reason"], "reused-evidence")
        self.fresh_admission()
        self.finish(self.take())
        self.refresh()
        self.x["evidence"] = marker
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_admissions"], 2)

    def test_only_known_fields_of_the_bound_receipt_are_quarantined(self):
        self.plan(admit=False)
        ignored = sha("not-a-bound-fact")
        other = copy.deepcopy(self.receipt)
        other.update(plan=sha("elsewhere"), evidence=sha("other-receipt"))
        other["checks"]["annotations"]["actual"] = ignored
        self.assertEqual(self.admit(other, 1)["reason"], "wrong-admission-scope")
        refused = copy.deepcopy(self.receipt)
        markers = [sha(k + "-changed") for k in ("annotations", "scheduling", "security")]
        for name, marker in zip(("annotations", "scheduling", "security"), markers):
            refused["checks"][name]["actual"] = marker
        refused["checks"]["private"] = {"actual": ignored, "note": "never-store-this"}
        refused.update(status=403, image=sha("unexpected-image"))
        self.assertEqual(self.admit(refused, 1)["reason"], "wrong-admission-scope")
        events = (self.state / "events").read_bytes()
        self.assertNotIn(ignored.encode(), events)
        self.assertNotIn(b"never-store-this", events)
        self.fresh_admission()
        self.finish(self.take())
        for marker in [*markers, refused["image"]]:
            self.refresh()
            self.live["evidence"] = marker
            self.save()
            self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.live["evidence"] = ignored
        self.save()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_unused_older_and_same_second_success_cannot_revive_a_denial(self):
        self.plan(admit=False)
        earlier = self.receipt.copy()
        denial = dict(earlier, observed_at=self.observe_after(earlier["observed_at"]),
                      status=403, evidence=sha("denial"))
        stopped = self.admit(denial, 1)
        self.assertGreater(stopped["admission_after"], earlier["observed_at"])
        self.assertEqual(self.admit(earlier, 1)["reason"], "admission-not-newer")
        cutoff = self.cli("status")["admission_after"]
        same = dict(earlier, observed_at=cutoff, evidence=sha("same-second"))
        self.assertEqual(self.admit(same, 1)["reason"], "admission-not-newer")
        future = dict(earlier, observed_at=cutoff + 3600, evidence=sha("future"))
        self.assertEqual(self.admit(future, 1)["reason"], "stale-or-future-evidence")
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "admission-required")
        self.fresh_admission()
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_admissions"], 4)

    def test_known_probe_artifacts_are_not_admission_or_review_evidence(self):
        main = self.o["probe"]["spec"]["containers"][0]
        helper = dict(main, name="helper", image="example.org/helper@" + sha("helper"))
        self.o["probe"]["spec"]["initContainers"] = [helper]
        self.plan(admit=False)
        for value in (sha("helper"), self.receipt["probe"], self.receipt["target"],
                      self.receipt["plan"], self.o["admission"]["scheduling"]):
            self.assertEqual(self.admit(dict(self.receipt, evidence=value), 1)["reason"],
                             "reused-evidence")
        self.fresh_admission()
        self.finish(self.take())
        self.refresh()
        self.live["evidence"] = sha("helper")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")

    def test_complete_suite_and_budget_without_admission_do_not_pass(self):
        self.plan(admit=False)
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "admission-required")
        self.admit()
        self.refresh()
        accepted = self.gate()["acceptance"]
        self.assertEqual(accepted["admission"]["review"], "dry-run-only")
        self.assertIs(accepted["admission"]["pull_verified"], False)
        self.assertIs(accepted["admission"]["readiness_verified"], False)
        self.assertIs(accepted["target_business_verified"], False)

    def test_wrong_scope_status_or_unverified_mutations_do_not_pass(self):
        self.plan(admit=False)
        changes = [{key: sha("wrong")} for key in ("order", "target", "probe", "image", "plan")]
        changes += [{"status": 403}, {"status": 200}, {"status": "201"},
                    {"dryRun": "none"}, {"source": "client"}, {"checks": {}},
                    {"observed_at": int(time.time()) - 3600}, {"observed_at": int(time.time()) + 3600}]
        for key in self.receipt["checks"]:
            for replacement in (None, {"verified": False}, {"verified": 1}, {"actual": sha("other")}):
                checks = copy.deepcopy(self.receipt["checks"])
                if replacement is None:
                    del checks[key]
                else:
                    checks[key].update(replacement)
                changes.append({"checks": checks})
        for i, change in enumerate(changes):
            bad = dict(self.receipt, **change, evidence=sha("bad-" + str(i)))
            self.admit(bad, 1)
        self.admit({"status": 201, "annotation": "do-not-echo"}, 1)
        self.assertNotIn(b"do-not-echo", (self.state / "events").read_bytes())
        self.assertEqual(self.cli("status")["rejected_admissions"], len(changes) + 1)
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "admission-required")
        self.assertEqual(self.admit(dict(self.receipt, evidence=sha("bad-0")), 1)["reason"],
                         "reused-evidence")
        self.fresh_admission()
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_later_denial_invalidates_receipt_and_pending_review(self):
        self.plan()
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.admit(dict(self.receipt, status=403, evidence=sha("deny")), 1)["reason"],
                         "admission-denied")
        self.assertEqual(self.gate(1)["reason"], "merge-required")
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "admission-required")
        self.fresh_admission()
        self.refresh()
        self.live["evidence"] = sha("deny")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_admissions"], 1)

    def test_legacy_static_use_and_offline_exercise_cannot_create_admission(self):
        self.o.pop("admission")
        self.save()
        self.cli("resources", "--export", "export")
        self.cli("compare", "--repo", "app", "--live", "live")
        self.plan(offline=True)
        self.assertEqual(self.admit({}, 1)["reason"], "offline-plan")
        self.state.rename(self.root / "practice")
        self.assertFalse(self.plan(admit=False)["projections_frozen"])
        self.assertEqual(self.admit(code=1)["reason"], "missing-projections")
        self.put("wrong", dict(self.instance("first"), platform="linux/amd64"))
        self.take("wrong", code=1)
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "admission-required")
