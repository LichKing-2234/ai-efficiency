"""Replay real synthetic issue records after a later precision correction."""
import unittest
from unittest.mock import patch

import test_delivery_goal_handover as fixtures
from delivery import goal_access as access
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire

START, iso = fixtures.START, fixtures.iso


class Attempts(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Handover()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.g = self.f.g
        self.work = self.g.worker(8)
        self.task, self.show = self.g.workers["ctx_8"]
        self.task.update(status="completed", completed_at=iso(START + 500))

    def project(self, ms):
        return access.project(self.f.c, self.work[1], self.task, self.show, START + ms, START + 2900000)

    def refine(self, ms, suffix="001"):
        self.show["dispatch"].update(status="completed", completedAt=iso(START + 500)[:-1] + suffix + "Z")
        return self.project(ms)

    def observe(self, port, raw):
        return port.evidence(raw, kind="observed", by=self.f.c["coordinator"],
                             ref=self.work[0], at=frame(raw)["at"])

    def originate(self, issued=900600, *, unknown=False):
        # Use a separate original foreground with its own journal. Neither
        # the key nor the issue instant comes from the importing fixture.
        port = fixtures.ports.Ports()
        port.setUp()
        try:
            port.delegate()
            g = port.g
            self.assertEqual(g.worker(8), self.work)
            first = self.project(501)
            state = g.check(501, "entrusted", originals=[self.work, self.observe(port, first)])
            self.assertEqual(state["gap_since"], START + 500)
            original = g.native

            def send(ctx, verb, *args, **kwargs):
                result = original(ctx, verb, *args, **kwargs)
                if verb == "send":
                    if unknown:
                        return dict(requestId="req_first")
                    result["messageId"] = "msg_prior_" + str(len(g.sent))
                return result

            with patch.object(g, "native", side_effect=send):
                result = g.check(issued, "before-return")
            levels = ["owner", "origin"] if issued >= 1800500 else ["owner"]
            self.assertEqual(result["issued"], levels)
            attempts = []
            for issue in g.events("issue"):
                notice = result["notices"][issue["key"]]
                outcome = notice["unknown" if unknown else "receipt"]
                data = {k: issue[k] for k in ("goal", "level", "key", "gap_since", "issued_at")}
                data.update(proof=self.f.proof(wire([issue, outcome])), status=notice["status"])
                for key in ("request", "message"):
                    if outcome.get(key):
                        data[key] = outcome[key]
                attempts.append(wire(data))
            later = self.refine(issued + 1)
            if not unknown:
                corrected = g.check(issued + 1, originals=[self.observe(port, later)])
                self.assertEqual((corrected["gap_since"], corrected["issued"]), (START + 501, []))
                if len(levels) == 1:
                    self.assertFalse(g.check(1800500)["issued"])
                    self.assertEqual(g.check(1800501)["issued"], ["origin"])
                self.assertFalse(g.check(1800602)["issued"])
                self.assertEqual(len(g.sent), 2)
            return first, later, attempts
        finally:
            port.doCleanups()

    def test_first_batch_retains_the_issued_key_and_only_sends_the_second_level(self):
        first, later, attempts = self.originate()
        self.f.seal([self.work], [later, first], attempts, at=900602, until=901000)
        original = self.f.accept()
        state = self.g.check(900603, "before-return")
        self.assertEqual((state["gap_since"], state["next_at"], state["issued"], state["missed"]),
                         (START + 501, START + 1800501, [], []))
        notice = state["notices"][frame(attempts[0])["key"]]
        self.assertEqual((notice["gap_since"], notice["issued_at"], notice["due_at"]),
                         (START + 500, START + 900600, START + 900500))
        self.assertTrue(notice["historical"])
        self.assertFalse(self.g.check(1800500)["issued"])
        self.assertEqual(self.g.check(1800501)["issued"], ["origin"])
        self.assertEqual(self.f.accept(), original)
        self.assertFalse(self.g.check(1800502)["issued"])
        self.assertEqual(len(self.g.sent), 1)

    def test_partial_batch_then_refinement_matches_full_transfer(self):
        first, later, attempts = self.originate(900500)
        self.f.seal([self.work], [first], attempts, at=900500, until=901000)
        receipt = self.f.accept()
        old = self.g.check(900500)
        self.assertEqual(old["next_at"], START + 1800500)
        correction = self.observe(self.f.p, later)
        corrected = self.g.check(900501, originals=[correction, correction])
        self.assertEqual(corrected["next_at"], START + 1800501)
        self.assertEqual(corrected["notices"], old["notices"])
        self.assertEqual(self.f.accept(), receipt)
        self.assertFalse(self.g.check(1800500, originals=[correction])["issued"])
        self.assertEqual(self.g.check(1800501)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 1)

    def test_same_tick_revocation_does_not_erase_precision_evidence(self):
        first, _, attempts = self.originate()
        self.show["dispatch"]["capabilityRevokedAt"] = self.show["dispatch"]["completedAt"]
        later = self.project(900602)
        self.f.seal([self.work], [first, later], attempts, at=900610, until=901000)
        self.f.accept()
        self.assertEqual(self.g.check(900610)["next_at"], START + 1800501)
        self.assertEqual(self.g.check(1800501)["issued"], ["origin"])
        self.assertFalse(self.g.check(1800502)["issued"])

    def test_refinement_requires_an_original_index_seen_before_the_attempt(self):
        _, later, attempts = self.originate()
        # The later snapshot includes both clocks but cannot serve as a prior observation.
        self.f.seal([self.work], [later], attempts, at=900602, until=901000)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.f.accept()
        self.assertFalse(self.g.sent)

    def test_already_observed_refinement_does_not_license_an_obsolete_key(self):
        first = self.project(501)
        later = self.refine(502)
        prior = self.f.attempt("rejected", gap_since=START + 500, issued_at=START + 900600,
                               key=fingerprint([self.f.c["goal"], "owner", START + 500]))
        self.f.seal([self.work], [later, first], [prior], at=900602, until=901000)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.f.accept()
        self.assertFalse(self.g.sent)

    def test_split_projection_cannot_hide_a_conflict_at_issue_time(self):
        first = self.project(501)
        correction = self.refine(502)
        prior = self.f.attempt("rejected", gap_since=START + 500, issued_at=START + 900600,
                               key=fingerprint([self.f.c["goal"], "owner", START + 500]))
        self.f.seal([self.work], [first], [prior], at=900601, until=901000)
        receipt = self.f.accept()
        original = self.g.check(900602)
        for ms in (900603, 900604):
            with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
                self.g.check(ms, originals=[self.observe(self.f.p, correction)])
        self.assertEqual(self.f.accept(), receipt)
        self.assertEqual(self.g.check(900605)["notices"], original["notices"])
        self.assertEqual(len(self.g.events("facts")), 1)
        self.assertFalse(self.g.sent)

    def test_corrected_key_is_not_another_level_or_another_attempt(self):
        first, later, attempts = self.originate()
        duplicate = self.f.attempt("rejected", gap_since=START + 501, issued_at=START + 900603,
                                   key=fingerprint([self.f.c["goal"], "owner", START + 501]))
        self.f.seal([self.work], [later, first], [duplicate, *attempts], at=900604, until=901000)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.f.accept()
        self.assertFalse(self.g.sent)

    def test_another_dispatch_seen_late_cannot_explain_the_old_attempt(self):
        first, later, attempts = self.originate()
        other = self.g.worker(9, 500)
        self.g.exit(9, 501)
        extra = access.project(self.f.c, other[1], *self.g.workers["ctx_9"], START + 900602, START + 901000)
        self.f.seal([self.work, other], [first, later, extra], attempts, at=900603, until=901000)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.f.accept()
        self.assertFalse(self.g.sent)

    def test_recovery_starts_a_new_segment_with_its_own_attempt(self):
        first, later, attempts = self.originate()
        other = self.g.worker(9, 900700)
        self.g.exit(9, 901000)
        extra = access.project(self.f.c, other[1], *self.g.workers["ctx_9"], START + 901001, START + 901100)
        self.f.seal([other, self.work], [later, extra, first], attempts, at=901002, until=902000)
        self.f.accept()
        resumed = self.g.check(901003)
        self.assertEqual(resumed["gaps"], [(START + 501, START + 900700)])
        self.assertFalse(resumed["missed"])
        self.assertEqual(resumed["gap_since"], START + 901000)
        for offset, level in ((900000, "owner"), (1800000, "origin")):
            at = 901000 + offset
            self.assertFalse(self.g.check(at - 1)["issued"])
            self.assertEqual(self.g.check(at)["issued"], [level])
            self.assertFalse(self.g.check(at)["issued"])
        self.assertEqual(len(self.g.sent), 2)
        self.assertEqual(len({r["key"] for r in self.g.events("issue")}), 3)

    def test_both_attempts_on_original_deadlines_are_not_reissued(self):
        first, later, attempts = self.originate(1800500)
        self.f.seal([self.work], [first, later], attempts[::-1], at=1800502, until=1800600)
        self.f.accept()
        for ms in (1800502, 1800601):
            state = self.g.check(ms)
            self.assertEqual(set(state["notices"]), {frame(r)["key"] for r in attempts})
            self.assertFalse(state["missed"])
        self.assertFalse(self.g.sent)

    def test_unknown_result_uses_the_original_ref_and_cannot_revive_expired_notices(self):
        first, later, attempts = self.originate(900500, unknown=True)
        self.f.seal([self.work], [first, later], attempts, at=1800501, until=1800600)
        self.f.accept()
        key = frame(attempts[0])["key"]
        state = self.g.check(1800501)
        self.assertEqual((state["unresolved"], state["wake"]), ([key], "read-original"))
        self.assertEqual([m["level"] for m in state["missed"]], ["origin"])
        result = dict(ref=sha256(attempts[0]), status="accepted", request="req_first", message="msg_indexed")
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.g.check(1800502, originals=[self.g.record("notice-result", 1800502,
                                                         **dict(result, request="req_wrong"))])
        proof = self.g.record("notice-result", 1800503, **result)
        for ms in (1800503, 1800504):
            resolved = self.g.check(ms, originals=[proof])
            self.assertEqual(resolved["notices"][key]["status"], "accepted")
            self.assertIn("unknown", resolved["notices"][key])
            self.assertEqual(resolved["missed"], state["missed"])
            self.assertFalse(resolved["unresolved"])
        self.assertFalse(self.g.sent)
        self.assertFalse(any(verb == "request-show" for verb, *_ in self.g.calls))

    def test_resolved_refusal_occupies_only_the_original_level(self):
        first, later, attempts = self.originate(unknown=True)
        self.f.seal([self.work], [later, first], attempts, at=900602, until=901000)
        receipt = self.f.accept()
        key = frame(attempts[0])["key"]
        self.assertEqual(self.g.check(900603)["unresolved"], [key])
        result = self.g.record("notice-result", 900604, ref=sha256(attempts[0]), status="rejected",
                               request="req_first")
        state = self.g.check(900604, originals=[result, result])
        self.assertEqual((state["unresolved"], state["rejected"], state["issued"]), ([], [key], []))
        self.assertIn("unknown", state["notices"][key])
        self.assertEqual(self.f.accept(), receipt)
        self.assertFalse(self.g.check(1800500)["issued"])
        self.assertEqual(self.g.check(1800501)["issued"], ["origin"])
        self.assertEqual(self.g.check(1800502)["rejected"], [key])
        self.assertEqual(len(self.g.sent), 1)

    def test_close_only_audits_the_unspent_level(self):
        first, later, attempts = self.originate()
        close = self.g.record("cancelled", 1800502, target=self.f.c["target"])
        self.f.seal([close, self.work], [later, first], attempts, at=1800600, until=1800700)
        self.f.accept()
        for ms in (1800600, 1800701):
            state = self.g.check(ms)
            self.assertEqual(state["original"], close[0])
            self.assertEqual(state["missed"], [dict(level="origin", gap_since=START + 501,
                                                    due_at=START + 1800501, ended_at=START + 1800502)])
        self.assertFalse(self.g.sent)
