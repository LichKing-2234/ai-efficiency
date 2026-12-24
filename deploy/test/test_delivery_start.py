"""Pre-build receipts, installed command and local endpoint integrity."""
import json
import shutil
import time

from delivery_support import CLI, DEPLOY, Sandbox, sha
from delivery.common import canonical, fingerprint
from delivery.journal import locked


class Start(Sandbox):
    def denied(self):
        return self.cli("start", "--repo", "app", "--live", "before", code=1)

    def test_known_previous_release_disproves_matching_but_wrong_observations(self):
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("wrong-current")
        self.before_build(include_source=True)
        self.assertEqual(self.denied()["field"], "managed_image")
        self.assertFalse(self.state.exists())
        start = self.start()  # The graph can be checked without a source receipt.
        self.assertFalse(start["comparison"]["source_checked"])
        self.assertIsNone(start["comparison"]["previous_release"])
        self.assertEqual(self.formal(code=1)["field"], "managed_image")
        self.cli("merge", code=1)
        self.gate(1)

    def test_source_at_start_is_frozen_without_future_artifacts(self):
        self.previous["commit"] = self.candidate
        self.before_build(include_source=True)
        self.assertEqual(self.denied()["field"], "live")
        self.previous["commit"] = self.base
        self.previous["evidence"] = sha("before")
        self.before_build(include_source=True)
        self.assertEqual(self.denied()["reason"], "reused-evidence")
        self.previous["evidence"] = sha("previous")
        start = self.start(include_source=True)
        self.assertTrue(start["comparison"]["source_checked"])
        self.assertEqual(set(json.loads((self.root / "intent").read_text())),
                         {"version", "tool", "base", "target", "previous_release"})
        self.assertNotIn("build", json.loads((self.root / "before").read_text()))
        self.o["previous_release"] = dict(self.previous, evidence=sha("rebound"))
        self.assertEqual(self.formal(code=1)["reason"], "start-scope-changed")
        self.o["previous_release"] = self.previous
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.x["evidence"] = self.previous["evidence"]
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertTrue(self.gate()["observations"]["comparison"]["source_checked"])

    def test_formal_plan_requires_an_independent_scoped_original_and_rechecks_it(self):
        self.start()
        del self.o["previous_release"]
        self.assertEqual(self.formal(code=1)["reason"], "previous-release-required")
        compared = self.cli("compare", "--repo", "app", "--live", "live")
        self.assertFalse(compared["source_checked"])
        for target in (dict(self.o["target"], platform="linux/amd64"),
                       dict(self.o["target"], namespace="other")):
            self.o["previous_release"] = dict(self.previous, target=target)
            self.assertEqual(self.formal(code=1)["reason"], "wrong-release-target")
        for ref in (sha("before"), self.previous["image"], self.o["image"], self.o["admission"]["security"]):
            self.o["previous_release"] = dict(self.previous, evidence=ref)
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.o["previous_release"] = self.previous
        self.live["evidence"] = self.previous["evidence"]
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("independent")
        plan = self.install_instances(self.formal())
        self.assertTrue(plan["baseline"]["comparison"]["source_checked"])
        self.finish(self.take())
        self.refresh()
        self.o["previous_release"] = dict(self.previous, evidence=sha("another"))
        self.save()
        self.assertEqual(self.gate(1)["reason"], "order-changed")
        self.o["previous_release"] = self.previous
        self.live["managed"]["commit"] = self.live["running"][0]["commit"] = self.candidate
        self.save()
        self.assertEqual(self.gate(1)["field"], "live")
        self.live["managed"]["commit"] = self.live["running"][0]["commit"] = self.base
        self.refresh()
        report = self.gate()["observations"]["comparison"]
        self.assertEqual(report["previous_release"], fingerprint(self.previous))

    def test_installed_tool_starts_without_a_build_then_checks_the_real_candidate(self):
        install = self.root / "tools"
        install.mkdir()
        self.executable = install / "ae-delivery"
        shutil.copy2(CLI, self.executable)
        shutil.copytree(DEPLOY / "delivery", install / "delivery",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.assertEqual(self.cli("version", code=1)["reason"], "missing-isolated-inventory")
        shutil.copytree(DEPLOY / "isolated", install / "isolated")
        self.assertEqual(self.o["tool"], self.cli("version")["tool"])
        for name in ("order", "live", "export"):
            (self.root / name).unlink()
        result = self.start(self.candidate)
        self.assertEqual(result["stage"], "development-only")
        self.assertEqual((result["comparison"]["left"], result["comparison"]["right"]), (0, 1))
        self.assertNotIn("image", result["comparison"])
        self.assertNotIn("build", json.loads((self.root / "before").read_text()))
        self.assertEqual(set(json.loads((self.root / "intent").read_text())),
                         {"tool", "version", "target", "base"})
        self.cli("merge", code=1)
        self.gate(1)
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("implementation")
        result = self.install_instances(self.formal())
        self.assertEqual(result["baseline"]["comparison"]["base_right"], 1)
        self.finish(self.take(), actual=200)
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_start_rejects_both_divergences_before_any_artifact(self):
        base = self.commit("second")
        self.git("checkout", "-qb", "running", self.base)
        for n in range(1, 18):
            current = self.commit(f"live-{n}")
            if n >= 16:
                self.live["managed"]["commit"] = self.live["running"][0]["commit"] = current
                self.before_build(base)
                result = self.denied()
                self.assertEqual((result["reason"], result["left"], result["right"]),
                                 ("diverged", n, 2))
                self.assertFalse(self.state.exists())
        report = self.start(current)["comparison"]
        self.assertEqual((report["left"], report["right"]), (0, 0))

    def test_start_rejects_incomplete_or_repurposed_inputs(self):
        self.before_build()
        intent = json.loads((self.root / "intent").read_text())
        before = json.loads((self.root / "before").read_text())
        for change in ({"base": self.base[:8]}, {"base": "HEAD"}, {"tool": sha("different")},
                       {"version": 2}, {"candidate": self.candidate}):
            self.put("intent", dict(intent, **change))
            self.denied()
        self.put("intent", intent)
        for change in ({"running": []}, {"replicas": 2}, {"observed_at": int(time.time()) - 3600},
                       {"build": self.live["build"]}, {"target": dict(before["target"], context="bad")},
                       {"evidence": before["managed"]["image"]},
                       {"running": [dict(before["running"][0], image=sha("other"))]}):
            self.put("before", dict(before, **change))
            self.denied()
        self.assertFalse(self.state.exists())
        self.assertEqual(self.formal(code=1)["reason"], "start-required")

    def test_plan_must_extend_the_start_even_when_live_is_covered(self):
        self.start(self.candidate)
        self.git("checkout", "-qb", "sibling", self.base)
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("sibling")
        result = self.formal(code=1)
        self.assertEqual(result["reason"], "candidate-does-not-extend-base")
        self.assertTrue(result["covered"])
        self.assertEqual((result["base_left"], result["base_right"]), (1, 1))
        self.cli("merge", code=1)

    def test_plan_must_match_the_original_order_scope_inventory_and_checkout(self):
        head = self.start()["head"]
        self.o["start"] = sha("other")
        self.assertEqual(self.formal(code=1)["reason"], "wrong-start-receipt")
        self.o["start"] = head
        for key, replacement in (("tool", sha("wrong")),
                                 ("target", dict(self.o["target"], namespace="wrong"))):
            original = self.o[key]
            self.o[key] = replacement
            self.formal(code=1)
            self.o[key] = original
        self.live["running"][0]["id"] = "replacement"
        self.assertEqual(self.formal(code=1)["field"], "inventory")
        self.live["running"][0]["id"] = "one"
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("changed")
        self.assertEqual(self.formal(code=1)["field"], "managed_image")
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("managed")
        self.live["evidence"] = sha("before")
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.live["evidence"] = sha("new-live")
        self.live["challenge"] = "initial"
        self.assertEqual(self.formal(code=1)["reason"], "wrong-challenge")
        self.live["challenge"] = head
        self.repo.rename(self.root / "moved")
        self.assertEqual(self.formal(repo="moved", code=1)["field"], "repo")

    def test_old_valid_freeze_and_fresh_plan_and_recheck(self):
        self.start()
        # Age a synthetic receipt and its observation together. The external
        # order pins the resulting original head, just as after a long build.
        event = json.loads((self.state / "events").read_text())
        event["at"] -= 7200
        event["data"]["observed_at"] -= 7200
        head = self.o["start"] = fingerprint(event)
        (self.state / "events").write_bytes(canonical(event) + b"\n")
        (self.state / "head").write_text(head)
        self.live["challenge"] = self.x["challenge"] = head
        self.live["observed_at"] = event["data"]["observed_at"]
        self.assertEqual(self.formal(code=1)["reason"], "stale-or-future-evidence")
        self.fresh_plan_inputs("after-old-observation")
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_failed_plan_spends_both_roles_before_validation_and_through_gate(self):
        self.start()
        used = self.x["quotas"]["items"][0]["status"]["used"]
        used["requests.cpu"] = "24"
        blocked = self.formal(code=1)
        self.assertEqual(blocked["reason"], "resource-violations")
        self.cli("merge", code=1)
        used["requests.cpu"] = "7700m"
        pair = self.live["evidence"], self.x["evidence"]
        self.live["evidence"], self.x["evidence"] = pair[::-1]
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("half")
        other = self.x["evidence"]
        self.live["evidence"] = pair[0]
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("other")
        self.live["evidence"] = other
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("early")
        self.live["running"][0]["id"] = "drift"
        self.assertEqual(self.formal(code=1)["reason"], "release-drift")
        previous = self.x["evidence"]
        self.live["running"][0]["id"] = "one"
        self.fresh_plan_inputs("rejected-head")
        self.x["evidence"] = blocked["head"]
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("new")
        self.assertEqual(self.install_instances(self.formal())["rejected_plans"], 6)
        self.finish(self.take())
        self.refresh()
        self.live["evidence"] = previous
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_plans"], 6)

    def test_incomplete_or_interrupted_plan_cannot_forget_a_reference(self):
        self.start()
        for malformed, survivor in (("live", self.x), ("export", self.live)):
            self.fresh_plan_inputs(malformed)
            self.save()
            (self.root / malformed).write_text("{")
            self.cli("plan", "--repo", "app", "--live", "live", "--export", "export", code=1)
            ref = survivor["evidence"]
            self.fresh_plan_inputs("swap-" + malformed)
            (self.live if malformed == "live" else self.x)["evidence"] = ref
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        with locked(self.state) as journal:
            journal.append("consume", {"challenge": self.o["start"], "order": fingerprint(self.o),
                                       "live": sha("interrupted"), "export": None,
                                       "facts": [sha("image")], "sources": [sha("mapping")]})
        for marker in ("interrupted", "image", "mapping"):
            self.fresh_plan_inputs("after-" + marker)
            self.x["evidence"] = sha(marker)
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("third")
        self.assertEqual(self.formal()["rejected_plans"], 8)

    def test_policy_fingerprint_and_coverage_cannot_replace_plan_evidence(self):
        self.start()
        snapshot = self.cli("resources", "--export", "export")["snapshot"]
        coverage = fingerprint([case["id"] for case in self.o["cases"]])
        for index, value in enumerate((snapshot, coverage)):
            self.fresh_plan_inputs(index)
            self.live["evidence"] = value
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("good")
        self.assertEqual(self.formal()["rejected_plans"], 2)

    def test_invalid_number_and_duplicate_keys_do_not_release_parseable_references(self):
        self.start()
        used = self.x["quotas"]["items"][0]["status"]["used"]
        used["requests.cpu"] = 24.5
        refs = [self.x["evidence"], sha("duplicate-a"), sha("duplicate-b")]
        self.formal(code=1)
        used["requests.cpu"] = "7700m"
        self.fresh_plan_inputs("duplicate")
        self.save()
        (self.root / "live").write_text('{"evidence":"%s","evidence":"%s"}' % tuple(refs[1:]))
        self.cli("plan", "--repo", "app", "--live", "live", "--export", "export", code=1)
        for i, ref in enumerate(refs):
            self.fresh_plan_inputs(i)
            (self.live if i == 0 else self.x)["evidence"] = ref
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("ready")
        self.assertEqual(self.formal()["rejected_plans"], 5)

    def test_duplicate_image_fields_are_quarantined_without_accepting_the_payload(self):
        self.start()
        images = (sha("first-image"), sha("second-image"))
        raw = json.dumps(self.live).replace(json.dumps(self.live["build"]["image"]),
                                            '"%s","image":"%s"' % images)
        (self.root / "live").write_text(raw)
        self.cli("plan", "--repo", "app", "--live", "live", "--export", "export", code=1)
        for n, marker in enumerate(images):
            self.fresh_plan_inputs(n)
            self.x["evidence"] = marker
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("ready")
        self.assertEqual(self.formal()["rejected_plans"], 3)


class Snapshots(Sandbox):
    def loose(self, ref):
        oid = self.git("rev-parse", ref)
        return self.repo / ".git" / "objects" / oid[:2] / oid[2:]

    def test_truncated_blob_after_plan_fails_review_without_echo(self):
        (self.repo / "file").write_bytes(b"x" * 500)
        self.git("add", "file")
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("payload")
        blob = self.loose("HEAD:file")
        self.plan()
        self.finish(self.take())
        self.refresh()
        damaged = blob.read_bytes()[:-6]
        blob.unlink()
        blob.write_bytes(damaged)
        result = self.gate(1)
        self.assertEqual((result["reason"], result["endpoint"]), ("corrupt-blob", "candidate"))
        self.assertEqual((result["left"], result["right"]), (0, 2))
        self.assertNotIn("x" * 8, json.dumps(result))

    def test_wrong_bytes_under_existing_id_and_multiple_stream_chunks(self):
        for name, value in (("a", b"a"), ("b", b"b"), ("duplicate", b"a"), ("empty", b"")):
            (self.repo / name).write_bytes(value * 200000)
        self.git("add", ".")
        live = self.commit("several blobs")
        self.previous["commit"] = live
        self.live["managed"]["commit"] = self.live["running"][0]["commit"] = live
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("same snapshot")
        self.plan()
        self.finish(self.take())
        self.refresh()
        first, second = self.loose("HEAD:a"), self.loose("HEAD:b")
        first.unlink()
        shutil.copyfile(second, first)
        result = self.gate(1)
        self.assertEqual((result["reason"], result["endpoint"]), ("corrupt-blob", "live"))
        self.assertNotIn("b" * 20, json.dumps(result))
