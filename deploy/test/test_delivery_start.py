"""Pre-build receipts, installed command and local endpoint integrity."""
import json
import shutil
import time

from delivery_support import CLI, DEPLOY, Sandbox, sha
from delivery.common import canonical, fingerprint


class Start(Sandbox):
    def denied(self):
        return self.cli("start", "--repo", "app", "--live", "before", code=1)

    def test_installed_tool_starts_without_a_build_then_checks_the_real_candidate(self):
        install = self.root / "tools"
        install.mkdir()
        self.executable = install / "ae-delivery"
        shutil.copy2(CLI, self.executable)
        shutil.copytree(DEPLOY / "delivery", install / "delivery",
                        ignore=shutil.ignore_patterns("__pycache__"))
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
        self.live["observed_at"] = int(time.time())
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")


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
