"""Denials must survive a new CLI invocation and a later review challenge."""
import copy
import json
import time

from delivery_support import Sandbox, sha, step
from delivery.common import fingerprint
from delivery.journal import locked


class Review(Sandbox):
    def duplicate(self, name, data, key, extra):
        raw, label = json.dumps(data), json.dumps(key) + ":"
        self.assertEqual(raw.count(label), 1)
        (self.root / name).write_text(raw.replace(label, label + json.dumps(extra) + "," + label))

    def reject_duplicate_live(self, command, key, extra, marker, target=None):
        self.save()
        wrong = copy.deepcopy(self.live)
        if target is not None:
            wrong["target"] = target
        wrong["managed"]["image"] = wrong["running"][0]["image"] = marker
        self.duplicate("live", wrong, key, extra)
        refused = self.cli(command, "--repo", "app", "--live", "live", "--export", "export", code=1)
        self.assertEqual(refused["reason"], "invalid-fields")

    def test_duplicate_plan_target_and_namespace_retain_the_drifted_image(self):
        self.start()
        target = self.live["target"]
        for key, extra in (("namespace", target["namespace"]), ("target", target)):
            marker = sha("changed-" + key)
            self.fresh_plan_inputs(key)
            self.reject_duplicate_live("plan", key, extra, marker)
            self.fresh_plan_inputs("alias-" + key)
            self.x["evidence"] = marker
            self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("new")
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_plans"], 4)

    def test_duplicate_admission_plan_retains_the_actual_projection(self):
        cutoff = self.plan(admit=False)["admission_after"]
        ignored, marker = sha("other-projection"), sha("changed-projection")
        for extra, actual in ((sha("other-plan"), ignored), (self.receipt["plan"], marker)):
            wrong = copy.deepcopy(self.receipt)
            wrong.update(observed_at=self.observe_after(cutoff), evidence=sha("receipt-" + actual))
            wrong["checks"]["security"]["actual"] = actual
            self.duplicate("receipt", wrong, "plan", extra)
            refused = self.cli("admission", "--receipt", "receipt", code=1)
            self.assertEqual(refused["reason"], "invalid-fields")
            cutoff = refused["admission_after"]
        self.assertNotIn(ignored.encode(), (self.state / "events").read_bytes())
        corrected = dict(self.receipt, evidence=marker, observed_at=self.observe_after(cutoff))
        self.assertEqual(self.admit(corrected, 1)["reason"], "reused-evidence")
        self.fresh_admission()
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_admissions"], 3)

    def test_duplicate_gate_challenge_retains_the_drifted_image(self):
        self.plan()
        self.finish(self.take())
        self.refresh()
        ignored = sha("other-release")
        self.reject_duplicate_live("gate", "challenge", sha("other-challenge"), ignored)
        self.assertNotIn(ignored.encode(), (self.state / "events").read_bytes())
        self.refresh()
        marker = sha("changed-release")
        self.reject_duplicate_live("gate", "challenge", self.live["challenge"], marker)
        self.refresh()
        self.x["evidence"] = marker
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 3)

    def test_conflicting_or_partial_scope_copies_do_not_supply_facts(self):
        self.start()
        target = self.live["target"]
        partial = target.copy()
        namespace = {"namespace": partial.pop("namespace")}
        ignored = sha("ambiguous-scope")
        for n, (key, extra, original) in enumerate((
            ("namespace", "other", target),
            ("target", dict(target, namespace="other"), target),
            ("target", dict(target, unknown="other"), target),
            ("target", target, partial),
            ("target", namespace, partial),
        )):
            self.fresh_plan_inputs(n)
            self.reject_duplicate_live("plan", key, extra, ignored, original)
        self.assertNotIn(ignored.encode(), (self.state / "events").read_bytes())
        self.fresh_plan_inputs("separate")
        self.live["evidence"] = ignored
        self.assertEqual(self.formal()["rejected_plans"], 5)

    def test_rejected_image_is_not_an_export_after_restoring_the_release(self):
        self.plan()
        self.finish(self.take())
        self.refresh()
        drift = sha("drifted-release")
        self.live["managed"]["image"] = self.live["running"][0]["image"] = drift
        self.save()
        self.assertEqual(self.gate(1)["reason"], "release-drift")
        self.live["managed"]["image"] = self.live["running"][0]["image"] = self.previous["image"]
        self.refresh()
        self.x["evidence"] = drift
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 2)

    def test_later_running_image_disqualifies_an_earlier_admission_until_replaced(self):
        self.plan()
        self.finish(self.take())
        self.live["running"][0]["image"] = self.receipt["evidence"]
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "runtime-mismatch")
        self.live["running"][0]["image"] = self.previous["image"]
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.fresh_admission()
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 2)

    def test_bound_original_cannot_double_as_rejected_build_image(self):
        self.start()
        self.live["build"]["image"] = self.previous["evidence"]
        self.assertEqual(self.formal(code=1)["reason"], "candidate-build-mismatch")
        self.live["build"]["image"] = self.o["image"]
        self.fresh_plan_inputs("new")
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.cli("merge", code=1)

    def test_unrelated_target_and_non_artifact_fields_are_not_facts(self):
        self.start()
        marker = sha("other-scope")
        self.live["target"]["namespace"] = "other"
        self.live["managed"]["image"] = marker
        self.assertEqual(self.formal(code=1)["reason"], "wrong-target")
        self.live["target"] = self.o["target"].copy()
        self.live["managed"]["image"] = self.previous["image"]
        self.live["running"][0]["note"] = {"image": marker}
        self.fresh_plan_inputs("extra")
        self.formal(code=1)
        del self.live["running"][0]["note"]
        self.assertNotIn(marker.encode(), (self.state / "events").read_bytes())
        self.fresh_plan_inputs("new")
        self.live["evidence"] = marker
        self.install_instances(self.formal())
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate()["review"], "evidence-consistent")

    def test_heads_cannot_be_results_approvals_admission_or_live_evidence(self):
        plan = self.plan(admit=False)
        claim = self.take()
        result = {k: claim[k] for k in ("token", "instance", "case", "step")}
        result.update(actual=200, outcome="observed")
        with locked(self.state) as journal:
            runs = [e["data"]["run"] for e in journal.events if e["action"] in ("start", "plan")]
        for ref in (claim["head"], plan["head"], plan["baseline"]["comparison"]["repo"],
                    plan["baseline"]["resources"]["snapshot"], *runs):
            self.put("bad", dict(result, evidence=ref))
            self.assertEqual(self.cli("finish", "--result", "bad", code=1)["reason"], "reused-evidence")
        held = self.finish(claim, outcome="withheld", code=1)
        for key in ("approval", "check", "instance"):
            proof = self.approval(claim, "second", [step()])
            instance = self.instance("second")
            source = {"approval": proof, "check": proof["checks"][0], "instance": instance}[key]
            source["evidence"] = held["head"]
            self.put("proof", proof)
            self.put("next", instance)
            denied = self.cli("resume", "--instance", "next", "--proof", "proof", code=1)
            self.assertEqual(denied["reason"], "reused-evidence")
        resumed = self.resume(claim, "second", [step()])
        second = self.take("second")
        done = self.finish(second)
        for ref in (done["head"], resumed["head"], held["head"], claim["token"], done["coverage"]):
            self.assertEqual(self.admit(dict(self.receipt, evidence=ref), 1)["reason"], "reused-evidence")
        self.fresh_admission()
        self.refresh()
        self.live["evidence"] = self.cli("status")["head"]
        self.save()
        rejected = self.gate(1)
        self.assertEqual(rejected["reason"], "reused-evidence")
        self.refresh()
        self.x["evidence"] = rejected["head"]
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        accepted = self.gate()
        self.refresh()
        self.live["evidence"] = accepted["head"]
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")

    def test_replay_rejects_a_validly_chained_head_as_finish_evidence(self):
        self.plan()
        claim = self.take()
        data = {k: claim[k] for k in ("token", "case", "step", "instance")}
        with locked(self.state) as journal:
            journal.append("finish", dict(data, outcome="observed", actual=200, evidence=claim["head"]))
        self.assertEqual(self.cli("merge", code=1)["reason"], "reused-evidence")
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")

    def test_interrupted_admission_retires_the_previous_success_and_challenge(self):
        self.plan()
        self.finish(self.take())
        self.refresh()
        with locked(self.state) as journal:
            journal.append("admission-submitted", {"evidence": sha("interrupted"),
                                                   "facts": [sha("interrupted-projection")]})
        status = self.cli("status")
        self.assertIsNone(status["admission"])
        self.assertEqual(status["rejected_admissions"], 1)
        self.assertEqual(self.gate(1)["reason"], "merge-required")
        self.assertEqual(self.admit(dict(self.receipt, evidence=sha("unused")), 1)["reason"],
                         "admission-not-newer")
        self.fresh_admission()
        for ref in (sha("interrupted"), sha("interrupted-projection")):
            self.refresh()
            self.x["evidence"] = ref
            self.save()
            self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_admissions"], 2)

    def contradict(self, claim):
        result = {k: claim[k] for k in ("token", "instance", "case", "step")}
        self.put("other", dict(result, outcome="observed", actual=503, evidence=sha("other")))
        rejected = self.cli("finish", "--result", "other", code=1)
        self.assertEqual(rejected["reason"], "receipt-conflict")

    def test_duplicate_is_rejected_but_conflict_revokes_an_issued_challenge(self):
        self.plan()
        first = self.take()
        self.finish(first, actual=200)
        self.assertEqual(self.cli("finish", "--result", "result", code=1)["reason"],
                         "duplicate-finish")
        self.refresh()
        self.contradict(first)
        status = self.cli("status")
        self.assertTrue(status["conflict"])
        self.assertIsNone(status["next"])
        self.assertEqual(self.gate(1)["reason"], "receipt-conflict")
        self.cli("resume", "--instance", "second", code=1)
        self.cli("merge", code=1)
        self.take(code=1)
        with locked(self.state) as journal:
            facts = [e["data"] for e in journal.events if e["action"] in ("finish", "conflict")]
        self.assertEqual([(f["actual"], f["evidence"]) for f in facts],
                         [(200, sha(first["token"])), (503, sha("other"))])

    def test_late_conflict_blocks_already_pending_and_subsequent_steps(self):
        self.o["cases"][0]["steps"].extend([step("second"), step("third")])
        self.plan()
        first = self.take()
        self.finish(first)
        pending = self.take()
        self.contradict(first)
        self.finish(pending, code=1)
        self.take(code=1)
        self.assertEqual(self.cli("status")["completed_steps"], 1)
        self.cli("merge", code=1)

    def resume(self, held, actor, steps, decision="not-sent", code=0):
        self.put("proof", self.approval(held, actor, steps, decision))
        return self.cli("resume", "--instance", actor, "--proof", "proof", code=code)

    def test_only_independent_approval_for_this_order_stop_and_checks_can_resume(self):
        checks = [step(f"deny/{n}", 403) for n in range(5)]
        self.o["cases"][0]["steps"].extend(checks)
        self.plan()
        self.finish(self.take())
        held = self.take()
        stopped = self.finish(held, outcome="withheld", code=1)
        proof = self.approval(held, "second", checks)
        legacy = {k: proof[k] for k in ("token", "instance", "decision", "checks")}
        for invalid, reason in (
            (dict(legacy, approval=sha("bare")), "invalid-fields"),
            (dict(proof, order=fingerprint(dict(self.o, suite=sha("other")))), "wrong-approval-order"),
            (dict(proof, order=fingerprint(dict(self.o, candidate=self.base))), "wrong-approval-order"),
            (dict(proof, source="self"), "independent-proof-required"),
            (dict(proof, evidence=sha(held["token"])), "reused-evidence"),
            (dict(proof, token=sha("other-stop")), "wrong-resume-proof"),
            (dict(proof, instance="first"), "wrong-resume-proof"),
            (dict(proof, decision="retry-failed-read"), "wrong-decision"),
            (dict(proof, checks=proof["checks"][::-1]), "wrong-check"),
        ):
            self.put("proof", invalid)
            refused = self.cli("resume", "--instance", "second", "--proof", "proof", code=1)
            self.assertEqual(refused["reason"], reason)
        self.assertEqual(self.cli("status")["head"], stopped["head"])
        self.take("second", code=1)
        self.resume(held, "second", checks)
        self.assertEqual(self.take("second")["step"], checks[0]["id"])

    def test_retry_of_one_read_does_not_transfer_the_other_four_approvals(self):
        checks = [step(f"deny/{n}", 403) for n in range(5)]
        self.o["cases"][0]["steps"].extend(checks)
        self.plan()
        self.put("third", self.instance("third"))
        self.finish(self.take())
        held = self.take()
        self.finish(held, outcome="withheld", code=1)
        self.resume(held, "second", checks)
        failed = self.take("second")
        self.finish(failed, actual=500, code=1)
        self.resume(failed, "third", checks[:1], "retry-failed-read")
        self.finish(self.take("third"), actual=403)
        self.assertEqual(self.take("third", code=1)["reason"], "wrong-step-instance")
        self.assertEqual(self.cli("status")["next"]["approved_instance"], "second")
        self.cli("resume", "--instance", "first", code=1)
        self.cli("merge", code=1)
        self.cli("resume", "--instance", "second")
        for check in checks[1:]:
            current = self.take("second")
            self.assertEqual(current["step"], check["id"])
            self.finish(current, actual=403)
        self.refresh()
        result = self.gate()["acceptance"]
        self.assertEqual((result["completed_steps"], result["failed_attempts"]), (6, 1))

    def test_write_then_read_stays_on_the_writing_instance(self):
        check = step("read", 403)
        self.o["cases"] = [{"id": "local", "steps": [step("save", mode="write"), check]}]
        self.plan()
        write = self.cli("claim", "--instance", "first", "--write-case", "local",
                         "--write-step", "save")
        self.finish(write, actual=200)
        held = self.take()
        self.finish(held, outcome="withheld", code=1)
        self.assertEqual(self.resume(held, "second", [check], code=1)["reason"],
                         "write-state-not-transferable")
        self.take("second", code=1)
        self.cli("merge", code=1)
        self.resume(held, "first", [check])
        self.finish(self.take(), actual=403)
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["by_instance"], {"first": 1})

    def test_one_failure_retry_does_not_delegate_the_rest_of_the_case(self):
        steps = [step("one"), step("two")]
        self.o["cases"][0]["steps"] = steps
        self.plan()
        failed = self.take()
        self.finish(failed, actual=500, code=1)
        self.resume(failed, "second", steps[:1], "retry-failed-read")
        self.finish(self.take("second"), actual=200)
        self.assertEqual(self.take("second", code=1)["reason"], "wrong-step-instance")
        self.cli("resume", "--instance", "first")
        self.finish(self.take(), actual=200)
        self.assertEqual(self.cli("merge")["failed_attempts"], 1)

    def test_rejected_review_spends_both_references_and_rejects_image_aliases(self):
        self.plan()
        self.finish(self.take())
        self.refresh()
        used = self.x["quotas"]["items"][0]["status"]["used"]
        used["requests.cpu"] = "8"
        self.save()
        self.assertEqual(self.gate(1)["reason"], "resource-drift")
        self.assertEqual(self.gate(1)["reason"], "merge-required")
        used["requests.cpu"] = "7700m"
        rejected = [self.live["evidence"], self.x["evidence"]]
        for i, data in enumerate((self.live, self.x)):
            for marker in (rejected[i], self.live["managed"]["image"], sha("before")):
                self.refresh()
                data["evidence"] = marker
                self.save()
                self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 7)
        with locked(self.state) as journal:
            self.assertEqual([event["data"]["reason"] for event in journal.events
                              if event["action"] == "rejected"][0], "resource-drift")

    def test_denied_policy_snapshots_cannot_be_reused_as_external_receipts(self):
        self.start()
        minimum = self.x["limits"]["items"][0]["spec"]["limits"][0]["min"]
        minimum["cpu"] = "11m"
        denied = self.formal(code=1)
        self.assertEqual(denied["reason"], "resource-violations")
        minimum["cpu"] = "10m"
        self.fresh_plan_inputs("swap-snapshot")
        self.live["evidence"] = denied["snapshot"]
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.fresh_plan_inputs("good")
        self.install_instances(self.formal())
        self.finish(self.take())
        for bound, reason in (("13m", "resource-violations"), ("9m", "resource-drift")):
            minimum["cpu"] = bound
            self.refresh()
            self.assertEqual(self.gate(1)["reason"], reason)
            with locked(self.state) as journal:
                snapshot = journal.events[-1]["data"]["snapshot"]
            minimum["cpu"] = "10m"
            self.refresh()
            self.x["evidence"] = snapshot
            self.save()
            self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 4)

    def test_later_policy_fingerprint_exposes_a_falsely_bound_original(self):
        minimum = self.x["limits"]["items"][0]["spec"]["limits"][0]["min"]
        minimum["cpu"] = "11m"
        self.save()
        blocked = self.cli("resources", "--export", "export", code=1)
        self.previous["evidence"] = blocked["snapshot"]
        self.start()
        self.assertEqual(self.formal(code=1)["reason"], "resource-violations")
        minimum["cpu"] = "10m"
        self.fresh_plan_inputs("new")
        self.assertEqual(self.formal(code=1)["reason"], "reused-evidence")
        self.cli("merge", code=1)

    def test_replacing_an_aliased_admission_keeps_the_review_history(self):
        self.plan(admit=False)
        minimum = self.x["limits"]["items"][0]["spec"]["limits"][0]["min"]
        minimum["cpu"] = "9m"
        self.save()
        ref = self.cli("resources", "--export", "export")["snapshot"]
        self.admit(dict(self.receipt, evidence=ref))
        self.finish(self.take())
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        minimum["cpu"] = "10m"
        self.refresh()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.fresh_admission()
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 2)

    def test_expired_and_invalid_reviews_reserve_every_available_reference(self):
        self.plan()
        self.finish(self.take())
        challenge = sha("expired")
        with locked(self.state) as journal:
            journal.append("merge", {"challenge": challenge}, at=int(time.time()) - 3600)
        for data, tag in [(self.live, "live"), (self.x, "export")]:
            data.update(challenge=challenge, evidence=sha("old-" + tag))
        self.save()
        self.assertEqual(self.gate(1)["reason"], "expired-challenge")
        self.assertEqual(self.gate(1)["reason"], "merge-required")
        self.refresh()
        self.live["evidence"] = sha("old-live")
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        # The second, valid digest of this rejected pair is still consumed.
        other = self.x["evidence"]
        self.refresh()
        self.x["evidence"] = other
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        for malformed, survivor in (("live", self.x), ("export", self.live)):
            self.refresh()
            ref = survivor["evidence"]
            (self.root / malformed).write_text("{")
            self.gate(1)
            self.refresh()
            survivor["evidence"] = ref
            self.save()
            self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.live["challenge"] = "wrong"
        self.save()
        self.assertEqual(self.gate(1)["reason"], "wrong-challenge")
        ref = self.live["evidence"]
        self.refresh()
        self.x["evidence"] = ref
        self.save()
        self.assertEqual(self.gate(1)["reason"], "reused-evidence")

    def test_early_release_or_resource_failure_cannot_spare_the_peer_or_swap_roles(self):
        self.plan()
        self.finish(self.take())
        used = self.x["quotas"]["items"][0]["status"]["used"]
        for reason in ("release-drift", "resource-violations"):
            self.refresh()
            if reason == "release-drift":
                self.live["running"][0]["id"] = "changed"
            else:
                used["requests.cpu"] = "24"
            self.save()
            self.assertEqual(self.gate(1)["reason"], reason)
            pair = [self.live["evidence"], self.x["evidence"]]
            self.live["running"][0]["id"] = "one"
            used["requests.cpu"] = "7700m"
            for source in (self.live, self.x):
                for old in pair:
                    self.refresh()
                    source["evidence"] = old
                    self.save()
                    self.assertEqual(self.gate(1)["reason"], "reused-evidence")
        self.refresh()
        self.assertEqual(self.gate()["acceptance"]["rejected_reviews"], 10)
