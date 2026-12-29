"""Fictional owner instructions. No live mailbox, signing, enrollment or notifications."""
import os
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_supervised
from samples import Simulated
from test_handoff import Mail
from delivery import goal_handover, orca
from delivery.common import Blocked, canonical, fingerprint as h, sha256
from delivery.flow import frame, wire
from delivery.private_order import put
from intake import issuer, oneshot, origin, peer, policy, seed, sources
from intake.sources import Sources

sample = test_supervised.sample


class NativeLocator(unittest.TestCase):
    def test_explicit_instruction_never_falls_back_to_a_question(self):
        m = Mail()
        env = dict(ORCA_AGENT_SESSION_ID=m.route["session"], AE_INTAKE_ORIGIN_RUN=m.request["run"],
                   AE_INTAKE_ORIGIN_GENERATION=str(m.request["generation"]),
                   AE_INTAKE_ORIGIN_SENDER=m.request["sender"],
                   AE_INTAKE_HANDOFF=m.row["id"], AE_INTAKE_TENANT=m.route["tenant"], AE_INTAKE_ITEM="23",
                   AE_INTAKE_DIRECTIVE=h("external record"), AE_INTAKE_ORCA_DIGEST=m.route["orca"])
        with patch.dict(os.environ, env, clear=True):
            route = dict(m.route, directive=env["AE_INTAKE_DIRECTIVE"])
            del route["question"]
            self.assertEqual(peer.runtime_locator(), route)
            for key, value in (("QUESTION", "e51"), ("QUESTION", ""), ("UPDATES", "msg_other"),
                               ("MADE_LINK", "description"), ("DIRECTIVE", "pasted instruction")):
                with self.subTest(key=key), patch.dict(os.environ, {"AE_INTAKE_" + key: value}), \
                        self.assertRaises(Blocked):
                    peer.runtime_locator()
            del os.environ["AE_INTAKE_HANDOFF"]
            os.environ["AE_INTAKE_REQUEST_EVENT"] = "e1"
            with self.assertRaises(Blocked):
                peer.runtime_locator()


class Instruction(unittest.TestCase):
    fixture = test_supervised.Delegated
    setup_target, record, worker = fixture.setup_target, fixture.record, fixture.worker
    local, native, dispatch = fixture.local, fixture.native, fixture.dispatch
    read, observer, stage = fixture.read, fixture.observer, fixture.stage
    accept, gate, tick = fixture.accept, fixture.gate, fixture.tick
    display = "someone Orca cannot name"
    alter = None

    def setup_seat(self, t):
        self.fixture.setup_seat(self, t)
        c, m = t.config, t.mail
        first = dict(m.request, run="run_delivery", generation=1)
        self.route = dict(m.route, request=first)
        del self.route["question"]
        m.page_change = lambda _, p: p["item"].update(uid="example-item")
        del m.rows[1:]
        m.recent["payload"]["botRequest"]["for"] = self.display
        m.row.update(run_id=first["run"], to_handle="run:" + first["run"],
                     payload=canonical(m.recent["payload"]).decode())
        address = {k: m.row[k] for k in ("id", "type", "run_id", "to_handle", "from_handle",
                                         "created_at", "delivered_at")}
        self.envelope = h([address, sha256(m.row["payload"].encode()), m.row["subject"], m.row["body"]])
        owner = dict(id="input-example", kind="owner-input", session=first["sender"], tenant=m.route["tenant"],
                     actor=dict(kind="owner", id="example-owner"), text="One fictional exercise only.",
                     at=sample.iso(sample.START-3000))
        grant = dict(kind="handoff", event=h(owner), key=self.holder["key"], sender=first["sender"],
                     recipient=t.caller, envelope=self.envelope, goal=c["goal"], target=c["target"],
                     at=sample.iso(sample.START-4000), until=sample.iso(sample.START+1000))
        receipt = dict(session=t.caller, run=first["run"], generation=first["generation"])
        self.active = dict(session=t.caller, run=c["run"], generation=c["generation"])
        cut = sample.iso(sample.START-100)
        tenure = [dict(receipt, at=m.row["delivered_at"], until=cut),
                  dict(self.active, at=cut, until=sample.iso(self.holder["until"]))]
        check = dict(receipt, messages=[m.recent], consumed=[],
                     query=["check", "--run", first["run"], "--all", "--types", "handoff"])
        self.evidence = dict(owner=owner, grant=grant, sent=dict(session=first["sender"], messages=[m.row]),
                             inbox=dict(receipt, messages=[m.row]), check=check, tenure=tenure)
        self.index = dict(version=1, key=self.holder["key"], goal=c["goal"], target=c["target"], stage="intake",
                          subject=h(["origin", "principal"]), tenant=m.route["tenant"], item=m.route["item"],
                          identity=h(dict(uid="example-item")), made=h(m.rows[0]), decisions=h([]), records={})
        parts = {name: dict(principal=h(["authority", name]), domain=h(["domain", name]),
                            original=h(["native record", name]), data=deepcopy(data))
                 for name, data in self.evidence.items()}
        if self.alter:
            self.alter(parts)
        for name, part in parts.items():
            raw = wire(part)
            t.fragments["directive-" + name] = raw
            self.index["records"][name] = sha256(raw)
        t.fragments["directive"] = wire(self.index)
        self.holder["directive"] = self.route["directive"] = sha256(t.fragments["directive"])
        c["handover"]["holder"] = h(self.holder)

    def pin(self):
        t = self.t
        t.source.update(request=self.route["request"], directive=self.route["directive"], envelope=self.envelope)
        self.batch["series"][0].update(envelope=self.envelope)
        self.fixture.pin(self)
        self.live = dict(link=t.link, original=h("current host"), since=t.mail.row["delivered_at"],
                         at=t.now-1, through=t.now+8000, active=[self.active],
                         messages=[t.mail.row["id"]], pending=[], revocations=[], amendments=[])
        t.fragments["directive-current"] = wire(self.live)

    def setUp(self):
        self.fixture.setUp(self)

    def resolve(self, route=None):
        return origin.resolve(route or self.route, seed.CONTROL, trust=self.t.trust,
                              subject=self.ports.identity.return_value["subject"])

    def test_pinned_owner_input_uses_the_original_mail_key_and_only_the_live_run(self):
        t, m = self.t, self.t.mail
        proof = self.resolve()
        self.assertEqual(proof["key"], h(["ae-orca-owner-handoff-v1", m.row["id"]]))
        self.assertEqual(proof["directive"], self.route["directive"])
        self.assertEqual(proof["goal"], t.link)
        self.assertEqual(proof["count"], 1)
        self.assertNotIn("question", proof)
        self.assertNotIn("answer", proof)
        self.assertNotIn(b"example", wire(proof))
        self.assertEqual(origin.binding(proof), proof)
        self.assertEqual([a[1] for a in m.calls if a[0] == "orchestration"],
                         ["run-current", "run-show"] * 2)
        self.assertEqual(self.resolve(), proof)

    def authorize(self):
        self.batch["decision"] = dict(route=self.route, expected=issuer.mandate(self.resolve()))

    def test_same_first_receipt_through_initial_batch_and_reopen(self):
        self.authorize()
        prepared = self.stage()
        self.assertEqual(prepared.received, self.t.mail.row["delivered_at"])
        self.assertEqual(prepared.deliveries, (wire(dict(created=self.t.mail.row["created_at"],
            delivered=self.t.mail.row["delivered_at"], envelope=self.envelope)),))
        self.assertEqual(prepared.through, self.live["through"])
        self.accept()
        self.tick("resume")
        self.assertTrue(self.gate("resume")["available"])
        self.assertFalse(any(a[1] in ("inbox", "check") for a in self.t.mail.calls))

    def test_reopen_compares_the_actual_clock_not_just_its_millisecond(self):
        self.authorize()
        prepared = self.stage(commit=False)
        altered = wire(dict(frame(prepared.manifest), received=sample.iso(self.config["received_at"])))
        self.assertNotEqual(altered, prepared.manifest)
        _, commitment = goal_handover.commitment(self.config, altered)
        put(self.path, commitment)
        t = self.t
        t.fragments["goal-manifest"] = altered
        t.fragments["goal-import"] = wire(dict(frame(t.fragments["goal-import"]), expected=sha256(altered)))
        self.accept()
        self.tick("resume")
        with self.assertRaises(Blocked):
            self.gate("resume")

    def test_initial_batch_needs_the_exact_decision_and_a_local_active_step(self):
        self.authorize()
        for change in (dict(pending=[h("unknown")]), dict(decision=None), dict(segment={}),
                       dict(decision=dict(self.batch["decision"], expected=h("other approval"))),
                       dict(series=self.batch["series"] * 2), dict(holder=dict(self.holder, directive=h("other")))):
            with self.subTest(change=change), patch.dict(self.batch, change), self.assertRaises(Blocked):
                self.read()
        self.worker(2, ms=1_900_009, stage="other")
        self.batch["originals"].remove(self.ref)
        with self.assertRaisesRegex(Blocked, "goal-not-available"):
            self.read()

    def test_unknown_attempt_cannot_be_declared_clear_by_the_live_view(self):
        self.authorize()
        t, gap = self.t, self.config["received_at"] + 999
        goal = self.config["goal"]
        proof = b"unsettled synthetic attempt"
        put(t.proofs / sha256(proof)[7:], proof)
        attempt = wire(dict(key=h([goal, "owner", gap]), goal=goal, level="owner", request="req_example",
                            gap_since=gap, issued_at=gap+900000, status="unknown", proof=sha256(proof)))
        self.batch["attempts"] = [sha256(attempt)]
        t.fragments["goal-attempt-" + sha256(attempt)[7:]] = attempt
        with self.assertRaisesRegex(Blocked, "unresolved-goal-write"):
            self.read()
        self.assertFalse((t.home / "continuity").exists())

    def test_successor_cannot_retroactively_claim_work_before_the_cut(self):
        self.authorize()
        self.worker(2, ms=-101)
        with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
            self.read()

    def test_historical_run_stays_reserved_after_admission(self):
        self.authorize()
        self.stage()
        self.accept()
        t = self.t
        order, ready = h("order"), h("opening")
        t.approved(self.holder["key"], order, ready)
        raw = t.fragments["goal-admitted"]
        self.tick("admitted", [(sha256(raw), raw)])
        self.assertEqual(t.watch().observe("admitted")["order"], order)
        t.now += 1
        original = self.route["request"]
        bound = t.record("execution-bound", order=order, coordinator=sample.actor(5),
                         run=original["run"], generation=original["generation"])
        self.tick("resume", [bound])
        with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
            t.watch().observe("resume")

    def test_late_withdrawal_during_the_current_step_check_stops_reopen(self):
        self.authorize()
        self.stage()
        self.accept()
        self.tick("resume")
        m = self.t.mail

        def revoke(ctx, verb, *args, **options):
            reply = self.native(ctx, verb, *args, **options)
            if verb == "worker-show" and args[-1] == "ctx_1":
                m.rows.append(dict(id="e2", kind="withdrawn", actor=m.bot, data={}, at=self.t.now))
            return reply

        with patch.object(orca, "call", side_effect=revoke), self.assertRaisesRegex(Blocked, "revoked-or-changed"):
            self.gate("resume")
        self.assertEqual(len(m.rows), 2)

    def test_no_fallback_for_mixed_routes_stale_live_heads_or_competing_consumers(self):
        t = self.t
        for route in (dict(self.route, question="e51"), dict(self.route, directive=h("substitute")),
                      dict(self.route, request=t.mail.request), dict(self.route, item=42),
                      dict(self.route, request=dict(self.route["request"], updates=[]))):
            with self.subTest(route=route), self.assertRaises(Blocked):
                self.resolve(route)
        for change in (dict(through=t.now), dict(at=t.now+1), dict(through=t.now+1_000_000),
                       dict(messages=[]), dict(messages=self.live["messages"] * 2),
                       dict(pending=[h("unknown")]), dict(amendments=[h("edit")]),
                       dict(revocations=[h("withdrawn")]), dict(active=self.live["active"] * 2),
                       dict(active=[dict(self.active, generation=True)]), dict(since=sample.iso(1700000000000)),
                       dict(original=h(["native record", "tenure"]))):
            with self.subTest(change=change), patch.dict(t.fragments, {
                    "directive-current": wire(dict(self.live, **change))}), self.assertRaises(Blocked):
                self.resolve()
        with patch.dict(t.mail.run, consumer_generation=1), self.assertRaisesRegex(Blocked, "wrong-origin-run"):
            self.resolve()

    def test_made_is_unique_and_full_history_is_rechecked_before_use(self):
        t = self.t
        m, now = t.mail, t.now
        t.fragments["route"] = wire(dict(scope=h(self.route), route=self.route))
        identity = dict(session=t.caller, scope=h(self.route), subject=t.source["subject"], through=now//1000+60)
        server = peer.Peer("origin", SimpleNamespace(identity=lambda *_: identity), t.trust)
        caller = dict(role=sources.POLICY, through=identity["through"])
        client = SimpleNamespace(ask=lambda action, query: server.handle(action, query, caller))
        # The real last check, with only the IPC transport replaced. No device or signing operation.
        client.current = lambda expected: Sources.current(client, expected)
        proof = server.handle("resolve", {}, caller)
        last = issuer.Holder(client, t.trust, t.home, None, dict(origin=proof))
        m.rows.extend(dict(id=f"e{n}", at=1700000000000+n, kind="commented", actor=m.bot,
                           data=dict(text="progress")) for n in range(2, 53))
        client.current(proof)
        for row in (dict(kind="made"), dict(kind="edited"), dict(kind="revoked"),
                    dict(kind="reassigned"), dict(deletedAt=now),
                    dict(actor=self.evidence["owner"]["actor"], data=dict(text="scope change"))):
            with self.subTest(row=row), patch.dict(m.rows[-1], row), self.assertRaisesRegex(
                    Blocked, "revoked-or-changed|unlinked-native-item"):
                last.before_use({}, next_at=now+500)
        self.authorize()
        self.stage()
        self.accept()
        self.tick("entrusted")
        self.assertTrue(self.gate("entrusted")["available"])
        with patch.dict(t.fragments, {"directive-current": wire(dict(self.live, revocations=[h("revoked")]))}):
            with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
                self.gate("entrusted")
            with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
                last.before_use({}, next_at=now+500)

    def test_policy_cannot_lend_the_goal_or_an_existing_role_to_execution(self):
        proof = self.resolve()
        permit = Simulated(self.t.home, h("tool"), h("recipe")).permit
        permit.update(origin=proof, goal=self.t.link, coordinator=sample.actor(5),
                      binding=dict(id="run_execution", consumer_generation=1))

        def verify(**replace):
            return policy.verify_admission(dict(permit, **replace), proof, permit["location"], permit["pin"])

        self.assertEqual(verify(), permit)
        for run in (self.config["run"], self.route["request"]["run"]):
            with self.subTest(run=run), self.assertRaises(Blocked):
                verify(binding=dict(permit["binding"], id=run))
        for who in (self.t.caller, self.config["origin"], self.seat["session"]):
            with self.subTest(who=who), self.assertRaises(Blocked):
                verify(coordinator=who)
        for changed in (dict(goal=h("another goal")), dict(binding=None),
                        dict(binaries=dict(permit["binaries"], orca=h("another reader")))):
            with self.subTest(change=changed), self.assertRaises(Blocked):
                verify(**changed)
        del permit["goal"]
        with self.assertRaises(Blocked):
            verify()

    def test_same_anchor_cannot_be_repointed_during_a_read(self):
        t = self.t
        for name in ("directive-grant", "directive-current", "directive", "goal"):
            before = t.fragments[name]
            with self.subTest(name=name), patch.dict(t.fragments):
                t.mail.page_change = lambda _, p: (p["item"].update(uid="example-item"),
                                                    t.fragments.update({name: wire(dict(frame(before), changed=True))}))
                with self.assertRaises(Blocked):
                    self.resolve()

    def test_the_original_launch_must_authenticate_the_anchor_subject(self):
        t = self.t
        comm = SimpleNamespace(root=t.trust, subjects={"origin": t.source["subject"]},
                               policy=dict(through=t.now//1000+60))
        self.assertEqual(oneshot._owner(comm, self.route), self.resolve())
        with patch.dict(comm.subjects, origin=h("different launch")), self.assertRaises(Blocked):
            oneshot._owner(comm, self.route)
        with self.assertRaises(Blocked):
            origin.resolve(self.route, seed.CONTROL, trust=t.trust)


class FixedEvidence(unittest.TestCase):
    """Each case has its own valid hash chain, including the disputed original."""

    def resolve(self, change=None, display="your owner"):
        case = Instruction()
        case.alter, case.display = change, display
        try:
            case.setUp()
            return case.resolve()
        finally:
            case.doCleanups()

    def test_display_neither_confers_nor_withdraws_the_owner_permission(self):
        named = self.resolve()
        anonymous = self.resolve(display="someone Orca cannot name")
        self.assertEqual(named["key"], anonymous["key"])
        self.assertNotEqual(named["directive"], anonymous["directive"])
        for name, change in (
            ("self", lambda p: p["owner"].update(principal=h(["origin", "principal"]))),
            ("user window", lambda p: p["owner"]["data"].update(kind="lastAsked")),
            ("wrong actor", lambda p: p["owner"]["data"]["actor"].update(kind="bot")),
            ("same original", lambda p: p["grant"].update(original=p["owner"]["original"])),
            ("same reader", lambda p: p["check"].update(principal=p["inbox"]["principal"])),
            ("same domain", lambda p: p["sent"].update(domain=p["inbox"]["domain"])),
            ("other event", lambda p: p["grant"]["data"].update(event=h("other"))),
            ("wrong sender", lambda p: p["grant"]["data"].update(sender=sample.actor(9))),
            ("wrong target", lambda p: p["grant"]["data"].update(target=h("other"))),
            ("expired grant", lambda p: p["grant"]["data"].update(until=sample.iso(sample.START-2000))),
            ("partial send second", lambda p: p["grant"]["data"].update(until=sample.iso(1699999999500))),
        ):
            with self.subTest(name=name), self.assertRaises(Blocked):
                self.resolve(change)

    def test_typed_originals_and_non_consuming_projection_are_independently_mandatory(self):
        for change in (dict(consumed=["msg_synthetic"]), dict(query=["check"]), dict(generation=True)):
            with self.subTest(change=change), self.assertRaises(Blocked):
                self.resolve(lambda p: p["check"]["data"].update(change))
        for name in ("sent", "inbox", "check"):
            for change in (lambda rows: rows.clear(), lambda rows: rows.append(rows[0]),
                           lambda rows: rows[0].update(body="different"), lambda rows: rows[0].update(forwarded=True),
                           lambda rows: rows[0].update(id="msg_substitute")):
                with self.subTest(name=name, change=change), self.assertRaises(Blocked):
                    self.resolve(lambda p: change(p[name]["data"]["messages"]))
        for name, data in (("inbox", dict(queued=True)), ("sent", dict(replayed=True)),
                           ("sent", dict(to_handle="run:run_elsewhere")), ("inbox", dict(thread_id="other")),
                           ("inbox", dict(delivered_at=sample.iso(1700000000000))),
                           ("check", dict(delivered_at=sample.iso(1700000000000))),
                           ("check", dict(payload="not an object"))):
            with self.subTest(name=name, data=data), self.assertRaises(Blocked):
                self.resolve(lambda p: p[name]["data"]["messages"][0].update(data))

    def test_exclusive_tenure_must_meet_once_before_the_anchor(self):
        for number, change in ((0, dict(generation=True)), (0, dict(generation=2)),
                               (0, dict(run="run_origin")), (1, dict(generation=1)),
                               (1, dict(session=sample.actor(7))), (1, dict(at=sample.iso(sample.START-101))),
                               (1, dict(at=sample.iso(sample.START-99))),
                               (0, dict(at=sample.iso(1700000000000)))):
            with self.subTest(number=number, change=change), self.assertRaises(Blocked):
                self.resolve(lambda p: p["tenure"]["data"][number].update(change))
        with self.assertRaises(Blocked):
            self.resolve(lambda p: p["tenure"]["data"].append(p["tenure"]["data"][-1]))
