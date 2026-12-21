"""Offline CLI integration, Git graph, durable handoff and aggregate negatives."""
import json
import subprocess
import unittest
from unittest.mock import patch

from delivery_support import CLI, DEPLOY, Sandbox, sha, step
from delivery.journal import locked


class Delivery(Sandbox):
    def test_full_suite_across_equivalent_instances(self):
        cases = [{"id": f"{i:03d}.sample/a+b x={i},ok" if i <= 190 else f"{i:03d}.simple",
                  "steps": [step(expect=sha("page-visible"))]} for i in range(1, 217)]
        checks = [step(f"permission/{n}", 403) for n in range(5)]
        cases[22]["steps"].extend(checks)
        self.o["cases"] = cases
        self.plan()
        self.assertEqual(self.gate(1)["reason"], "merge-required")
        first, second = set(), set()
        for case in cases[:22]:
            claim = self.take()
            self.assertEqual(claim["case"], case["id"])
            self.finish(claim, actual=sha("page-visible"))
            first.add(claim["case"])
        page = self.take()
        self.assertEqual((page["case"], page["step"]), (cases[22]["id"], "page"))
        self.finish(page, actual=sha("page-visible"))
        held = self.take()
        self.finish(held, outcome="withheld", code=1)
        self.take("second", code=1)
        self.cli("merge", code=1)
        proof = {"token": held["token"], "instance": "second", "approval": sha("independent"),
                 "decision": "not-sent", "checks": [
                     {"case": held["case"], "step": c["id"], "evidence": sha(c["id"])}
                     for c in checks]}
        for invalid in (proof["checks"][:-1], proof["checks"][::-1], [proof["checks"][0]] * 5):
            self.put("proof", dict(proof, checks=invalid))
            self.cli("resume", "--instance", "second", "--proof", "proof", code=1)
        self.put("proof", proof)
        self.cli("resume", "--instance", "second", "--proof", "proof")
        for case in cases[22:]:
            for expected in (checks if case is cases[22] else case["steps"]):
                claim = self.take("second")
                self.assertEqual((claim["case"], claim["step"], claim["expect"]),
                                 (case["id"], expected["id"], expected["expect"]))
                self.finish(claim, actual=403 if expected in checks else sha("page-visible"))
                second.add(claim["case"])
        self.assertEqual((len(first), len(second), len(first & second)), (22, 194, 0))
        self.assertEqual(first | second, {c["id"] for c in cases})
        self.take("second", code=1)
        self.refresh()
        result = self.gate()
        self.assertEqual(result["review"], "evidence-consistent")
        summary = result["acceptance"]
        self.assertEqual(summary["by_instance"], {"first": 22, "second": 194})
        self.assertEqual((summary["completed"], summary["completed_steps"]), (216, 221))
        self.assertEqual(self.gate(1)["reason"], "merge-required")

    def test_recheck_binding_and_freshness(self):
        self.plan()
        self.finish(self.take())
        self.cli("merge")
        self.assertEqual(self.gate(1)["reason"], "wrong-challenge")
        self.refresh()
        self.live["evidence"] = sha("initial-live")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.gate()
        reviewed = self.x["evidence"]
        self.refresh()
        self.x["evidence"] = reviewed
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.x["observed_at"] -= 3600
        self.save()
        self.assertEqual(self.gate(1)["reason"], "stale-or-future-evidence")
        self.refresh()
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("different")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "release-drift")
        self.live["managed"]["image"] = self.live["running"][0]["image"] = sha("managed")
        self.refresh()
        self.x["quotas"]["items"][0]["status"]["used"]["requests.cpu"] = "8"
        self.save()
        self.assertEqual(self.gate(1)["reason"], "resource-drift")
        self.refresh()
        self.x["quotas"]["items"][0]["status"]["used"]["requests.cpu"] = "24"
        self.save()
        self.assertEqual(self.gate(1)["reason"], "resource-violations")
        self.refresh()
        self.live["target"]["namespace"] = "elsewhere"
        self.save()
        self.assertEqual(self.gate(1)["reason"], "wrong-target")
        self.live["target"] = self.o["target"]
        self.refresh()
        self.o["suite"] = sha("other-suite")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "order-changed")

    def test_offline_can_practice_but_cannot_gate(self):
        self.plan(offline=True)
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "offline-plan")

    def test_unknown_in_progress_and_racing_claims(self):
        self.plan()
        cmd = [CLI, "claim", "--order", "order", "--state", "state", "--instance", "first"]
        children = [subprocess.Popen(cmd, cwd=self.root, env=self.env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        results = [child.communicate(timeout=15) for child in children]
        self.assertEqual(sorted(p.returncode for p in children), [0, 1])
        self.assertTrue(all(not err for _, err in results))
        pending = self.cli("status")["pending"]
        self.assertIsNone(self.cli("status")["next"])
        self.cli("resume", "--instance", "second", code=1)
        self.cli("merge", code=1)
        self.finish(dict(pending, token=sha("another")), code=1)
        self.finish(pending, outcome="unknown", code=1)
        self.finish(pending, code=1)
        self.take(code=1)
        self.cli("resume", "--instance", "second", code=1)
        self.cli("merge", code=1)

    def test_explicit_failure_retry_retains_history(self):
        self.plan()
        first = self.take()
        self.finish(first, actual=503, code=1)
        self.take(code=1)
        self.cli("resume", "--instance", "first", code=1)
        self.put("proof", {"token": first["token"], "instance": "second",
                           "decision": "retry-failed-read", "approval": sha("approval"),
                           "checks": [{"case": first["case"], "step": first["step"],
                                       "evidence": sha("review")}]})
        self.cli("resume", "--instance", "second", "--proof", "proof")
        self.take(code=1)
        second = self.take("second")
        self.finish(first, code=1)
        self.finish(second)
        self.assertEqual(self.cli("merge")["failed_attempts"], 1)
        self.assertIn(b'"actual":503', (self.state / "events").read_bytes())

    def test_writes_cannot_be_automatically_claimed_or_replayed(self):
        self.o["cases"] = [{"id": "case", "steps": [step(mode="write")]}]
        self.plan()
        self.take(code=1)
        args = ["--instance", "first", "--write-case", "case", "--write-step", "page"]
        write = self.cli("claim", *args)
        self.finish(write, outcome="withheld", code=1)
        self.cli("claim", *args, code=1)
        self.cli("resume", "--instance", "second", code=1)
        self.cli("merge", code=1)

    def test_proof_binds_the_replacement_even_at_a_case_boundary(self):
        self.o["cases"].append({"id": "second-case", "steps": [step("check", 403)]})
        self.plan()
        self.finish(self.take())
        claim = self.take()
        self.finish(claim, outcome="withheld", code=1)
        check = {"case": claim["case"], "step": claim["step"], "evidence": sha("unsent")}
        proof = {"token": claim["token"], "instance": "second", "approval": sha("review"),
                 "decision": "not-sent", "checks": [check]}
        self.put("proof", proof)
        self.cli("resume", "--instance", "second", "--proof", "proof")
        self.cli("resume", "--instance", "first", code=1)
        self.take("first", code=1)
        self.finish(self.take("second"), actual=403)
        self.assertEqual(self.cli("merge")["completed"], 2)

    def test_equivalence_and_order_are_frozen(self):
        self.o["cases"].append({"id": "example/ok + v=2 b", "steps": [step()]})
        self.plan()
        claim = self.take()
        self.assertEqual(claim["case"], "example/ok + v=2,b")
        self.finish(claim)
        for key in ("image", "order", "suite", "fixture", "environment"):
            self.put("bad", dict(self.instance("second"), **{key: sha("mismatch")}))
            self.cli("resume", "--instance", "bad", code=1)
        self.cli("resume", "--instance", "second")
        second = self.take("second")
        self.assertEqual(second["case"], "example/ok + v=2 b")
        self.finish(second)
        self.assertEqual(set(p.name for p in self.state.iterdir()), {"head", "events"})
        self.o["cases"].reverse()
        self.save()
        self.cli("merge", code=1)
        self.o["cases"].append(self.o["cases"][0])
        self.save()
        self.assertEqual(self.cli("merge", code=1)["reason"], "duplicate-case")
        self.o["cases"].pop()
        self.o["cases"][0]["steps"].append(step())
        self.save()
        self.assertEqual(self.cli("merge", code=1)["reason"], "duplicate-step")

    def test_journal_tail_rename_and_crash_are_not_recoverable_by_claim(self):
        self.plan()
        self.finish(self.take())
        events = self.state / "events"
        data = events.read_bytes()
        for bad in (data[:-7], data.rsplit(b"\n", 2)[0] + b"\n", data + data,
                    data.replace(b'"actual":200', b'"actual":403')):
            events.write_bytes(bad)
            self.cli("merge", code=1)
            self.take(code=1)
        events.write_bytes(data)
        renamed = self.root / "renamed"
        self.state.rename(renamed)
        self.cli("merge", state="renamed", code=1)
        renamed.rename(self.state)
        with locked(self.state):
            self.cli("merge", code=1)
        with locked(self.state) as journal:
            with patch("delivery.journal.os.replace", side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    journal.append("merge", {"challenge": sha("interrupted")})
        self.cli("merge", code=1)
        self.take(code=1)
        self.gate(1)

    def test_cross_plan_and_wrong_claim_never_advance(self):
        self.plan()
        one = self.take()
        self.state.rename(self.root / "a")
        self.plan()
        two = self.take()
        self.finish(one, code=1)
        self.finish(dict(two, case="other"), code=1)
        self.finish(dict(two, step="other"), code=1)
        self.finish(dict(two, instance="second"), code=1)
        for marker in (two["token"], self.o["tool"], self.o["image"], self.binding):
            self.put("bad", {**{k: two[k] for k in ("token", "case", "step", "instance")},
                             "evidence": marker, "outcome": "observed", "actual": 200})
            self.assertEqual(self.cli("finish", "--result", "bad", code=1)["reason"],
                             "reused-evidence")
        self.assertEqual(self.cli("status")["completed"], 0)
        self.finish(two)
        self.finish(two, code=1)
        for name in ("events", "head"):
            (self.state / name).write_bytes((self.root / "a" / name).read_bytes())
        self.cli("merge", code=1)

    def test_valid_chain_with_a_skipped_step_or_conflicting_finish_is_rejected(self):
        self.o["cases"][0]["steps"].append(step("other"))
        self.plan()
        with locked(self.state) as journal:
            journal.append("claim", {"token": sha("claim"), "instance": self.instance("first"),
                                     "case": self.o["cases"][0]["id"], "step": "other",
                                     "write": False})
        self.assertEqual(self.cli("merge", code=1)["reason"], "out-of-order")
        self.state.rename(self.root / "original")
        self.plan()
        self.finish(self.take())
        with locked(self.state) as journal:
            journal.append("finish", dict(journal.events[-1]["data"], actual=500))
        self.assertEqual(self.cli("merge", code=1)["reason"], "wrong-or-finished-claim")

    def compare(self, code=1):
        self.save()
        return self.cli("compare", "--repo", "app", "--live", "live", code=code)

    def test_real_graph_counts_and_no_path_shortcut(self):
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("right-two")
        self.git("checkout", "-qb", "other", self.base)
        for n in range(1, 18):
            other = self.commit(f"left-{n}")
            if n >= 16:
                self.live["managed"]["commit"] = self.live["running"][0]["commit"] = other
                result = self.compare()
                self.assertEqual((result["left"], result["right"], result["covered"]), (n, 2, False))
        self.o["candidate"] = self.live["build"]["commit"] = self.base
        self.assertEqual(self.compare()["reason"], "behind-live")
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("covered")
        self.assertEqual(self.compare(0)["left"], 0)

    def test_graph_must_be_complete_unmodified_and_explicit(self):
        self.compare(0)
        self.cli("compare", "--live", "live", code=2)
        self.cli("compare", "--repo", DEPLOY.parent, "--live", "live", code=1)
        self.cli("compare", "--repo", "app/.git/objects", "--live", "live", code=1)
        self.git("replace", self.candidate, self.base)
        self.assertEqual(self.compare()["reason"], "rewritten-graph")
        self.git("replace", "-d", self.candidate)
        gitdir = self.repo / ".git"
        grafts = gitdir / "info/grafts"
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(self.candidate + "\n")
        self.assertEqual(self.compare()["reason"], "rewritten-graph")
        grafts.unlink()
        shallow = gitdir / "shallow"
        shallow.write_text(self.base + "\n")
        self.assertEqual(self.compare()["reason"], "shallow-graph")
        shallow.unlink()
        self.live["managed"]["commit"] = self.live["running"][0]["commit"] = self.candidate
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("third")
        self.partial_clone()
        (gitdir / "objects" / self.base[:2] / self.base[2:]).unlink()
        result = self.compare()
        self.assertEqual(result["reason"], "unavailable-commit-graph")
        self.assertEqual(result["commit_graph"], "unverified")
        self.assertIsNone(result["left"])
        self.assertIsNone(result["covered"])
        self.assertFalse((self.root / "invoked").exists())

    def partial_clone(self):
        self.git("config", "remote.origin.promisor", "true")
        self.git("config", "remote.origin.partialclonefilter", "blob:none")
        self.git("config", "remote.origin.url", "fake::must-never-run")
        trap = self.bin / "git-remote-fake"
        trap.write_text('#!/bin/sh\n: > "${0%/*}/../invoked"\nexit 1\n')
        trap.chmod(0o700)

    def test_partial_clone_no_transport_commit_graph_vs_snapshot(self):
        (self.repo / "file").write_text("historical")
        self.git("add", "file")
        old = self.commit("historical")
        (self.repo / "file").write_text("current")
        self.git("add", "file")
        live = self.commit("live")
        self.live["managed"]["commit"] = self.live["running"][0]["commit"] = live
        (self.repo / "nested").mkdir()
        (self.repo / "nested/file").write_text("new")
        self.git("add", "nested/file")
        self.o["candidate"] = self.live["build"]["commit"] = self.commit("candidate")

        def object_path(ref):
            oid = self.git("rev-parse", ref)
            return self.repo / ".git" / "objects" / oid[:2] / oid[2:]

        blob, tree = object_path("HEAD:nested/file"), object_path("HEAD:nested")
        obsolete = object_path(old + ":file")
        self.partial_clone()
        obsolete.unlink()
        self.assertEqual(self.compare(0)["snapshots"], "complete")
        self.plan()
        self.finish(self.take())
        blob.unlink()
        comparison = self.compare()
        tree.unlink()
        self.assertEqual(self.compare()["reason"], "missing-tree")
        self.refresh()
        for result, reason in ((comparison, "missing-blob"), (self.gate(1), "missing-tree")):
            self.assertEqual(result["reason"], reason)
            self.assertEqual(result["commit_graph"], "complete")
            self.assertEqual((result["left"], result["right"]), (0, 1))
        self.assertFalse((self.root / "invoked").exists())

    def test_malformed_or_mixed_observations(self):
        for wrong in ("HEAD", "main", self.base[:8], "a" * 40):
            self.o["candidate"] = self.live["build"]["commit"] = wrong
            self.compare()
        self.o["candidate"] = self.live["build"]["commit"] = self.candidate
        self.live["build"]["image"] = sha("wrong")
        self.assertEqual(self.compare()["reason"], "candidate-build-mismatch")
        self.live["build"]["image"] = self.o["image"]
        self.live["replicas"] = 2
        self.assertEqual(self.compare()["reason"], "incomplete-replicas")
        self.live["running"].append(dict(self.live["running"][0]))
        self.assertEqual(self.compare()["reason"], "duplicate-replica")
        self.live["running"][1].update(id="two", image=sha("drift"))
        self.assertEqual(self.compare()["reason"], "runtime-mismatch")
        self.live["running"][1].update(image=sha("managed"), commit=self.base[:8])
        self.assertEqual(self.compare()["reason"], "runtime-mismatch")
        self.o["tool"] = sha("another-version")
        self.assertEqual(self.compare()["reason"], "tool-mismatch")

    def test_no_input_or_child_error_echo(self):
        self.cli("plan", "--state", "conflict", "--offline", code=2)
        (self.root / "order").write_text('{"not-for-output":1,"not-for-output":2}')
        self.assertEqual(self.cli("status", code=1)["reason"], "duplicate-json-key")
        result = self.cli("resources", "--bad", "not-for-output", code=2)
        self.assertNotIn("not-for-output", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
