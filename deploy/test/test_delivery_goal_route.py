"""Synthetic original Bot endpoints. No Orca process, user, order or mailbox."""
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_handover as fixtures
from test_delivery_goal_ports import repeat_member
from delivery import goal, goal_facts, goal_route as route, orca
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import directory, frame, wire

START, actor, sha = sample.START, sample.actor, sample.sha


def response(data):
    return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=data)))


def second(ms):
    return datetime.fromtimestamp(ms // 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Routed(unittest.TestCase):
    def setUp(self):
        self.prepare()
        self.h.seal(*self.h.ended())
        self.publish(100, self.until)

    def prepare(self):
        caller = patch.dict(os.environ, ORCA_TERMINAL_HANDLE="")
        caller.start()
        self.addCleanup(caller.stop)
        self.h = fixtures.Handover()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.g, self.c, self.watch = self.h.g, self.h.c, self.h.p.goal
        self.seat = self.h.seats["observer"]
        self.routes = {"owner": ("run_sample", 1), "origin": ("run_destination", 3)}
        self.senders = dict.fromkeys(self.routes, self.seat["handle"])
        self.rows, self.calls, self.results = {}, [], {}
        self.before = self.after = self.on_read = lambda: None
        self.stub = patch.object(orca, "invoke", side_effect=self.invoke)
        self.stub.start()
        self.addCleanup(self.stub.stop)
        self.c["handover"] = dict(registry=directory(self.h.parent), holder=sha("holder"))
        self.until = START + 2_500_000
        self.approval = dict(kind="local-observer-bot-question", goal=self.c["goal"], target=self.c["target"],
                             holder=sha("holder"), observer=fingerprint(self.seat), sender=self.senders,
                             at=START + 20, until=self.until, permission=self.h.proof(b"external authority"),
                             bots=dict(owner=self.h.proof(b"owner bot"), origin=self.h.proof(b"origin bot")),
                             owner=frame(self.capture("owner", 10)), origin=frame(self.capture("origin", 12)))
        raw = wire(self.approval)
        self.c["origin_route"] = route.mapping(self.c, raw)
        self.assertEqual(self.h.proof(raw), self.c["origin_route"]["proof"])

    def capture(self, role, ms, until=None):
        with self.as_role(role), patch.object(route.time, "time_ns", return_value=(START + ms) * 1_000_000):
            return route.capture(self.c, self.g.root, until=until or self.until)

    def publish(self, ms, until):
        name, raw = route.lease(self.c, self.capture("owner", ms, until), self.capture("origin", ms, until),
                                at=START + ms, until=until, permission=self.h.proof(wire(dict(verification=ms))))
        self.control = self.h.parent / name
        sample.store(self.control, raw, replace=self.control.exists())
        self.lease = raw

    def as_role(self, role):
        return patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.c[role])

    def invoke(self, ctx, name, args, **kw):
        self.assertEqual((name, args[0], args[2:4], args[-2:]),
                         ("orca", "orchestration", ["--environment", "local"], ["--json", "--full"]))
        op = args[1]
        self.calls.append(op)
        caller = os.environ["ORCA_AGENT_SESSION_ID"]
        if op == "run-current":
            role, = [r for r in self.routes if self.c[r] == caller]
            self.assertIn(args[4:-2], [[], ["--from", caller]])
            run, generation = self.routes[role]
            return response(dict(run=dict(id=run, consumer_generation=generation)))
        if op == "check":
            role, = [r for r in self.routes if self.c[r] == caller]
            self.assertEqual(args[4:-2], ["--all", "--types", "question"])
            self.on_read()
            return response(dict(messages=self.g.received))
        if op == "request-show":
            return response(dict(requestId=args[5], status="completed"))
        if op != "send":
            self.assertIn(op, ("dispatch-show", "worker-show"))
            return self.g.invoke(ctx, name, args, **kw)
        self.assertEqual(caller, self.seat["session"])
        self.assertNotIn("--from", args)
        self.assertNotIn("--delivery", args)
        self.assertNotIn("--item", args)
        self.assertEqual(args[args.index("--type") + 1], "question")
        self.assertNotIn("--retry-request", args)
        to = args[args.index("--to") + 1]
        role = "origin" if to == self.c["origin"] else "owner"
        self.assertEqual(args[4:10], ["--run", self.c["run"], "--to",
                                      self.c["origin"] if role == "origin" else "run:run_sample",
                                      "--type", "question"])
        self.assertEqual(args[10:-2:2], ["--subject", "--body"])
        self.before()
        kw["issue"]()
        self.g.sent.append(args)
        run = self.routes[role][0]
        row = dict(self.h.p.mail(len(self.g.sent)), created_at=second(self.g.now), delivered_at=None,
                   delivery_contract="current_delivery",
                   from_handle=self.senders[role], to_handle="run:" + run, run_id=run)
        self.rows[role] = dict(row, delivered_at=second(self.g.now))
        result = dict(message=row, mutation=dict(requestId="req_" + role, replayed=False),
                      pending_ask=dict(id=row["id"]))
        self.results[role] = response(result).stdout
        self.after()
        return self.reply(role, result)

    def reply(self, role, result):
        return response(result)

    def launch(self):
        self.h.accept()
        first = self.g.check(900200)
        self.assertEqual(first["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)
        return self.g.check(1800200)

    def read(self, role):
        self.g.received[:] = [self.rows[role]]
        return self.watch().receive(self.rows[role]["id"])

    def test_two_domains_are_distinct_from_the_two_recipient_test(self):
        self.assertNotIn("anchor", self.approval)
        self.assertEqual(self.c["origin_route"]["run"], "run_destination")
        self.assertEqual(frame(self.lease)["anchor"], self.g.anchor)
        first = self.h.accept()
        self.assertFalse(self.g.sent)
        for ms, role in ((900200, "owner"), (1800200, "origin")):
            self.assertFalse(self.g.check(ms - 1)["issued"])
            state = self.g.check(ms)
            self.assertEqual(state["issued"], [role])
            key = self.g.events("issue")[-1]["key"]
            self.assertEqual(key, fingerprint([self.c["goal"], role, START + 200]))
            receipt = state["notices"][key]["receipt"]
            self.assertEqual(receipt["source"], sha256(self.results[role]))
            self.assertEqual(receipt["request"], "req_" + role)
            self.assertIsNone(receipt["delivered_at"])
            self.assertEqual(state["notices"][key]["status"], "accepted")
            mid = receipt["message"]
            with self.as_role(role):
                with self.assertRaisesRegex(Blocked, "unverified-goal-message"):
                    self.watch().handle(mid)
                seen = self.read(role)
                self.assertEqual((seen["run"], seen["key"], seen["sent"]),
                                 (self.routes[role][0], key, receipt["source"]))
                self.assertEqual(seen["delivered_at"], self.rows[role]["delivered_at"])
                self.assertFalse(seen["duplicate"])
                self.assertTrue(self.read(role)["duplicate"])
                self.assertFalse(self.watch().handle(mid)["duplicate"])
                self.assertTrue(self.watch().handle(mid)["duplicate"])
            self.assertEqual(self.h.accept(), first)
        again = self.g.check(1800201)
        self.assertFalse(again["covered"])
        self.assertFalse(again["issued"])
        self.assertEqual([len(self.g.events(op)) for op in ("issue", "submitted", "receipt", "received", "handled")],
                         [2, 2, 2, 2, 2])
        self.assertEqual(len(self.g.sent), 2)

    def test_mandate_and_native_projection_cannot_grant_a_different_route(self):
        c = self.c
        for field, value in (("observer", sha("another")), ("holder", sha("other")), ("permission", True),
                             ("target", sha("else")), ("kind", "execution-bound"),
                             ("sender", dict(self.senders, origin=c["coordinator"])),
                             ("sender", dict(self.senders, origin=self.seat["session"])),
                             ("origin", dict(self.approval["origin"], by=c["owner"])),
                             ("origin", dict(self.approval["origin"], run=c["run"])),
                             ("origin", dict(self.approval["origin"], generation=True)),
                             ("owner", dict(self.approval["owner"], generation=2)),
                             ("at", START + 1), ("until", self.c["supervision"]["until"] + 1)):
            with self.subTest(field=field, value=value), self.assertRaises(Blocked):
                route.mapping(c, wire(dict(self.approval, **{field: value})))
        with self.assertRaises(Blocked):
            route.capture(c, self.g.root, until=self.until)
        with self.assertRaises(Blocked):
            goal_facts.mandate({k: v for k, v in c.items() if k != "handover"})
        with self.assertRaises(Blocked):
            goal_facts.mandate(dict(c, supervision=dict(c["supervision"], mode="receipt-test")))
        self.assertFalse(self.g.sent)

    def test_dispatch_and_default_sender_must_identify_the_same_local_caller(self):
        self.h.accept()
        with patch.dict(os.environ, ORCA_TERMINAL_HANDLE="other"), self.assertRaisesRegex(Blocked, "wrong-goal-caller"):
            self.g.check(900200)
        self.assertFalse(self.g.events("issue"))
        with patch.dict(os.environ, ORCA_TERMINAL_HANDLE=self.seat["handle"]):
            self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)

    def test_neither_order_authority_nor_a_reply_can_supply_receipt_authority(self):
        self.h.accept()
        admitted = self.g.record("admitted", 1100, order=sha("example order"))
        bound = self.g.record("execution-bound", 1101, order=sha("example order"),
                              run=self.c["origin_route"]["run"], coordinator=actor(5), generation=3)
        with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
            self.g.check(1101, originals=[admitted, bound])
        self.assertFalse(self.g.sent)
        self.g.check(1800200)
        row = self.rows["origin"]
        self.g.received[:] = [dict(row, type="reply", run_id=self.c["run"],
                                   to_handle="dispatch:" + self.seat["dispatchId"],
                                   delivered_at=None, read=0)]
        with self.as_role("origin"), self.assertRaises(Blocked):
            self.watch().receive(row["id"])
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.events("handled"))
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_keep_only_matching_bytes_and_recheck_both_sources_before_processing(self):
        self.launch()
        mid = self.rows["origin"]["id"]
        sender = self.g.root / "proofs" / sha256(self.results["origin"])[7:]
        self.assertEqual(sender.read_bytes(), self.results["origin"])
        with self.as_role("origin"):
            sender.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                self.read("origin")
            self.assertFalse(self.g.events("received"))
            sample.store(sender, self.results["origin"])
            other = dict(self.rows["origin"], id="msg_other")
            self.g.received[:] = [other, self.rows["origin"]]
            received = self.watch().receive(mid)
            source = self.g.root / "proofs" / received["source"][7:]
            self.assertEqual(source.read_bytes(), wire(self.rows["origin"]).rstrip())
            self.assertFalse((source.parent / sha256(wire(other).rstrip())[7:]).exists())
            source.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                self.watch().handle(mid)
            self.assertFalse(self.g.events("handled"))
            sample.store(source, wire(self.rows["origin"]).rstrip())
            for conflict in (dict(messageId="msg_else"), dict(request_id="req_else"),
                             dict(toHandle="run:run_sample"), {"from": self.c["origin"]}):
                raw = wire(dict(self.rows["origin"], **conflict)).rstrip()
                saved = dict(received, source=self.h.proof(raw))
                with self.subTest(conflict=conflict), self.assertRaises(Blocked):
                    route.verify_received(self.watch(), saved, goal.verify_proof)
            self.assertFalse(self.watch().handle(mid)["duplicate"])
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_only_the_selected_result_row_is_retained_despite_other_message_arrays(self):
        self.launch()
        for role in ("owner", "origin"):
            row = dict(self.rows[role], payload={"messages": [], "error": "quoted ] }, {"},
                       extra="unrelated \u2603", request_id="req_" + role)
            original = json.dumps(row, indent=1, ensure_ascii=False).encode()
            decoy = json.dumps(row, indent=3).encode()
            other = wire(dict(row, id="msg_else")).rstrip()
            # Preserve the braces and their contents, without separator whitespace.
            body = (b' \t{"ok":true,"metadata":{"messages":[' + decoy +
                    b']},"res\\u0075lt":{"extra":[{"messages":[]}],"mess\\u0061ges":[\n' +
                    other + b', \r\n\t ' + original + b'  \n],"warning":null}} \n')

            def check(ctx, name, args, **kw):
                if args[1] == "check":
                    return SimpleNamespace(returncode=0, stdout=body)
                return self.invoke(ctx, name, args, **kw)

            with self.subTest(role=role), self.as_role(role), patch.object(orca, "invoke", side_effect=check):
                saved = self.watch().receive(row["id"])
                self.assertEqual(saved["source"], sha256(original))
                proofs = self.g.root / "proofs"
                self.assertEqual((proofs / saved["source"][7:]).read_bytes(), original)
                self.assertFalse(any((proofs / sha256(raw)[7:]).exists() for raw in (other, decoy, body)))
                self.assertTrue(self.watch().receive(row["id"])["duplicate"])
                self.assertFalse(self.watch().handle(row["id"])["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_malformed_or_conflicting_inbox_does_not_consume_the_send(self):
        self.launch()
        row = self.rows["origin"]
        data = dict(messages=[row])
        for reply in (dict(ok=True, metadata=data, result={}), dict(ok=True, result=dict(messages=None)),
                      dict(ok=True, result=dict(messages=[None, row])),
                      dict(ok=True, result=dict(messages=[row, row])),
                      dict(ok=True, result=dict(messages=[dict(row, to_handle="run:run_other"), row])),
                      dict(ok=True, result=dict(messages=[row, dict(row, id="msg_other", message_id=row["id"])])),
                      dict(ok=True, result=dict(data, mutation=dict(error="denied"))),
                      dict(ok=True, result=dict(data, mutation=dict(status="rejected"))),
                      dict(ok=True, result=dict(messages=[dict(row, status="rejected")])),
                      dict(ok=True, mutation=dict(error="denied"), result=data)):
            def check(ctx, name, args, **kw):
                if args[1] == "check":
                    return SimpleNamespace(returncode=0, stdout=wire(reply))
                return self.invoke(ctx, name, args, **kw)

            with self.subTest(reply=reply), self.as_role("origin"), patch.object(orca, "invoke", side_effect=check):
                with self.assertRaises(Blocked):
                    self.read("origin")
                self.assertFalse(self.g.events("received"))
        with self.as_role("origin"):
            self.assertFalse(self.read("origin")["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_absent_principal_authority_and_freshness_originals_are_not_grants(self):
        self.h.accept()
        for key in (*self.approval["bots"].values(), self.approval["permission"],
                    self.c["origin_route"]["proof"], frame(self.lease)["permission"]):
            path = self.g.root / "proofs" / key[7:]
            raw = path.read_bytes()
            path.unlink()
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                self.g.check(900200)
            sample.store(path, raw)
        self.assertFalse(self.g.sent)
        self.assertFalse(self.g.events("issue"))
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])

    def test_preflight_missing_stale_swapped_or_changed_claim_never_spends_an_issue(self):
        self.h.accept()
        before = frame(self.lease)
        self.control.unlink()
        with self.assertRaises(Blocked):
            self.g.check(900200)
        for changes in (dict(anchor=sha("other")), dict(permission=None),
                        dict(origin=dict(before["origin"], generation=4)),
                        dict(owner=dict(before["owner"], run="run_new")),
                        dict(origin=dict(before["origin"], by=actor(9))),
                        dict(origin=dict(before["origin"], until=START + 900200)),
                        dict(at=START + 900201)):
            sample.store(self.control, wire(dict(before, **changes)), replace=self.control.exists())
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.g.check(900200)
        self.publish(200, START + 900200)
        with self.assertRaisesRegex(Blocked, "expired-goal-route"):
            self.g.check(900200)
        self.assertFalse(self.g.events("issue"))
        self.assertFalse(self.g.sent)
        self.publish(900200, self.until)
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.assertFalse(self.g.check(900200)["issued"])

    def test_only_the_bound_recipient_can_use_the_same_full_original(self):
        self.launch()
        row = self.rows["origin"]
        mid = row["id"]
        self.g.received[:] = [row]
        with self.assertRaises(Blocked):
            self.watch().receive(mid)
        with self.as_role("owner"), self.assertRaises(Blocked):
            self.watch().receive(mid)
        with self.as_role("origin"):
            for changes in (dict(id="msg_else"), dict(type="status"), dict(subject="other"),
                            dict(body="other"), dict(from_handle=self.seat["session"]),
                            dict(delivery_contract="other"), dict(type="reply", delivered_at=None),
                            dict(from_handle=self.c["coordinator"]), dict(to_handle=self.c["origin"]),
                            dict(to_handle="bot:alias"), dict(to_handle="run:run_sample"), dict(run_id="run_other"),
                            dict(request_id="req_owner"), dict(requestId="req_origin", request_id="req_owner"),
                            dict(messageId="msg_else"), dict(message_id=None), dict(runId="run_else"),
                            dict(error="denied"), dict(ok=False), dict(rejected=True), dict(replayed=True),
                            {"from": self.c["origin"]}, dict(fromHandle=self.c["coordinator"]),
                            dict(toHandle="run:run_sample"), dict(delivered_at=None),
                            dict(createdAt=sample.iso(START)), dict(deliveredAt=None),
                            dict(deliveryContract="other"),
                            dict(delivered_at=sample.iso(self.g.now + 1)),
                            dict(created_at=sample.iso(self.g.now))):
                with self.subTest(changes=changes), patch.dict(row, changes), self.assertRaises(Blocked):
                    self.watch().receive(mid)
            with patch.dict(self.routes, origin=("run_destination", 4)), self.assertRaises(Blocked):
                self.watch().receive(mid)
            self.assertFalse(self.g.events("received"))
            row.update(messageId=mid, requestId="req_origin", request_id="req_origin", fromHandle=row["from_handle"])
            self.assertFalse(self.read("origin")["duplicate"])
            with patch.dict(self.routes, origin=("run_drift", 3)), self.assertRaises(Blocked):
                self.watch().handle(mid)
            self.assertFalse(self.g.events("handled"))
        self.assertFalse(self.g.check(1800200)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def emit_second(self, change):
        self.h.accept()
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.reply = lambda _, data: change(data)
        return self.g.check(1800200)

    def record(self, attempt, raw, /, **changes):
        record = dict(anchor=self.g.anchor, attempt=fingerprint(attempt), at=attempt["issued_at"],
                      returncode=0, proof=self.h.proof(raw))
        path = self.h.parent / ("goal-return-" + attempt["key"][7:])
        sample.store(path, wire(dict(record, **changes)), replace=path.exists())
        return path

    def test_echoed_message_on_both_routes_and_the_retained_original(self):
        for lost in (False, True):
            for conflict in (False, True):
                for n, role in enumerate(("owner", "origin"), 1):
                    with self.subTest(role=role, lost=lost, conflict=conflict):
                        f = Routed()
                        f.setUp()
                        self.addCleanup(f.doCleanups)
                        f.h.accept()
                        if n == 2:
                            f.g.check(900200)

                        def reply(recipient, data):
                            echo = dict(data["message"])
                            if conflict:
                                echo["id"] = "msg_another"
                            raw = wire(dict(ok=True, result=data, message=echo,
                                            metadata=dict(message=dict(id="msg_trace"))))
                            f.results[recipient] = raw
                            if lost:
                                raise Blocked("native-read-unavailable")
                            return SimpleNamespace(returncode=0, stdout=raw)

                        f.reply = reply
                        tick = n * 900000 + 200
                        state = f.g.check(tick)
                        attempt = f.g.events("issue")[-1]
                        key = attempt["key"]
                        self.assertEqual(key in state["unresolved"], conflict or lost)
                        mid = f.rows[role]["id"]
                        if lost or conflict:
                            f.record(attempt, f.results[role])
                            if conflict:
                                with self.assertRaises(Blocked):
                                    f.watch().recover(key)
                            else:
                                self.assertFalse(f.watch().recover(key)["duplicate"])
                                self.assertTrue(f.watch().recover(key)["duplicate"])
                        with f.as_role(role):
                            if conflict:
                                with self.assertRaises(Blocked):
                                    f.read(role)
                                with self.assertRaises(Blocked):
                                    f.watch().handle(mid)
                            else:
                                self.assertFalse(f.read(role)["duplicate"])
                                self.assertFalse(f.watch().handle(mid)["duplicate"])
                        again = f.g.check(tick + 1)
                        self.assertEqual(again["notices"][key]["status"], "unknown" if conflict else "handled")
                        self.assertEqual((again["issued"], len(f.g.sent)), ([], n))

    def test_partial_send_on_both_routes_binds_the_original_and_never_reissues(self):
        for n, role in enumerate(("owner", "origin"), 1):
            for case in ("consistent", "conflict", "echo-only"):
                with self.subTest(role=role, case=case):
                    f = Routed()
                    f.setUp()
                    self.addCleanup(f.doCleanups)
                    f.h.accept()
                    if n == 2:
                        f.g.check(900200)

                    def partial(recipient, data):
                        request = data["mutation"]["requestId"]
                        row = dict(data["message"], requestId="req_else" if case == "conflict" else request)
                        body = dict(ok=True, result=dict(message=row, mutation=None))
                        if case != "echo-only":
                            body["requestId"] = request
                        return SimpleNamespace(returncode=0, stdout=wire(body))

                    f.reply = partial
                    tick = n * 900000 + 200
                    state = f.g.check(tick)
                    key, = state["unresolved"]
                    mid = f.rows[role]["id"]
                    unknown = state["notices"][key]["unknown"]
                    self.assertEqual(unknown["message"], mid)
                    self.assertEqual(unknown["request"], "req_" + role if case == "consistent" else None)
                    self.assertEqual(unknown["reason"] == "conflicting-identifiers", case == "conflict")
                    if case == "echo-only":
                        self.assertEqual(unknown["echoes"]["request"], "req_" + role)
                    # The same malformed packet cannot be accepted by recover.
                    # Nor can a different, superficially clean copy replace its bytes.
                    attempt = f.g.events("issue")[-1]
                    saved = f.results[role]
                    bad = partial(role, frame(saved)["result"]).stdout
                    self.assertEqual(unknown["source"], sha256(bad))
                    for raw in (bad, saved):
                        f.record(attempt, raw)
                        with self.assertRaises(Blocked):
                            f.watch().recover(key)
                        with f.as_role(role):
                            with self.assertRaises(Blocked):
                                f.read(role)
                            with self.assertRaises(Blocked):
                                f.watch().handle(mid)
                        again = f.g.check(1800201)
                        self.assertEqual((again["unresolved"], again["issued"]), ([key], []))
                        self.assertEqual("request-show" in f.calls, case == "consistent")
                    self.assertEqual(len(f.g.events("receipt")), n - 1)
                    self.assertFalse(f.g.events("received") or f.g.events("handled"))
                    self.assertEqual(len(f.g.sent), n)

    def test_partial_recovery_distinguishes_a_bound_conflict_from_an_unrelated_read(self):
        for n, role in enumerate(("owner", "origin"), 1):
            with self.subTest(role=role):
                f = Routed()
                f.setUp()
                self.addCleanup(f.doCleanups)
                f.h.accept()
                if n == 2:
                    f.g.check(900200)
                with patch.object(f, "reply", side_effect=Blocked("native-read-unavailable")):
                    key, = f.g.check(n * 900000 + 200)["unresolved"]
                attempt = f.g.events("issue")[-1]
                saved = f.results[role]
                packet = frame(saved)
                packet["requestId"] = "req_" + role
                packet["result"]["mutation"] = None
                row = packet["result"]["message"]
                row["request_id"] = "req_other"
                for field in ("from_handle", "to_handle", "run_id", "subject", "body"):
                    with patch.dict(row, {field: "unrelated"}):
                        f.record(attempt, wire(packet))
                        with self.assertRaises(Blocked):
                            f.watch().recover(key)
                    self.assertEqual(len(f.g.events("unknown")), 1)
                bad = wire(packet)
                for raw in (bad, bad, saved):
                    f.record(attempt, raw)
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    with f.as_role(role), self.assertRaises(Blocked):
                        f.read(role)
                    state = f.g.check(1800201)
                    self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
                first, conflict = f.g.events("unknown")
                self.assertEqual(first["reason"], "send-unconfirmed")
                self.assertEqual((conflict["reason"], conflict["source"], conflict["message"], conflict["request"]),
                                 ("conflicting-identifiers", sha256(bad), row["id"], None))
                self.assertFalse(f.g.events("received") or f.g.events("handled"))
                self.assertEqual((len(f.g.sent), len(f.g.events("receipt"))), (n, n - 1))

    def test_partial_recovery_remembers_comparisons_without_granting_a_query(self):
        for case in ("duplicate", "number", "different", "same"):
            with self.subTest(case=case):
                f = Routed()
                f.setUp()
                self.addCleanup(f.doCleanups)
                f.h.accept()
                with patch.object(f, "reply", side_effect=Blocked("native-read-unavailable")):
                    key, = f.g.check(900200)["unresolved"]
                attempt, = f.g.events("issue")
                original = f.results["owner"]
                packet = frame(original)
                packet["requestId"] = "req_other" if case == "different" else "req_owner"
                packet["result"]["message"]["request_id"] = (
                    "req_conflict" if case in ("duplicate", "number") else packet["requestId"])
                packet["result"]["mutation"] = None
                raw = wire(packet)
                if case == "duplicate":
                    raw = raw.replace(b'"mutation":null', b'"mutation":null,"mutation":{}')
                if case == "number":
                    raw = raw.replace(b'"mutation":null', b'"mutation":1.5')
                f.record(attempt, raw)
                for _ in range(2):
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    self.assertEqual(f.g.check(900201)["unresolved"], [key])
                self.assertNotIn("request-show", f.calls)
                _, copy = f.g.events("unknown")
                self.assertEqual((copy["source"], copy["message"]), (sha256(raw), f.rows["owner"]["id"]))
                self.assertEqual(copy["reason"] == "conflicting-identifiers", case in ("duplicate", "number"))
                f.record(attempt, original)
                if case == "same":
                    self.assertFalse(f.watch().recover(key)["duplicate"])
                    self.assertTrue(f.watch().recover(key)["duplicate"])
                else:
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    self.assertEqual(f.g.events("unknown")[-1]["reason"], "conflicting-identifiers")
                state = f.g.check(900202)
                self.assertEqual(state["unresolved"], [] if case == "same" else [key])
                self.assertFalse(f.g.events("received") or f.g.events("handled"))
                self.assertEqual(len(f.g.sent), 1)

    def test_repeated_members_compare_each_question_without_splicing_copies(self):
        self.h.accept()
        self.g.check(900200)
        attempt, = self.g.events("issue")
        row = dict(frame(self.results["owner"])["result"]["message"], requestId="req_other")
        identity = ("run_id", "from_handle", "to_handle", "type", "subject", "body")

        def compare(raw, bound):
            with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                goal.native.send_bytes(raw, mapped=True, binding=(self.c, attempt), known=())
            details = caught.exception.details
            self.assertEqual(details["source"], sha256(raw))
            self.assertTrue(details["conflict"])
            self.assertIsNone(details["request"])
            self.assertEqual(bool(details.get("identified")), bound)

        for location in ("top", "mutation", "result", "result.mutation"):
            data = dict(ok=True, mutation={}, result=dict(mutation=dict(requestId="req_owner", replayed=False)))
            part = {"top": data, "mutation": data["mutation"], "result": data["result"],
                    "result.mutation": data["result"]["mutation"]}[location]
            part["message"] = row
            for name in (*identity, "id", "requestId"):
                v = row[name]
                for copies in ((v, v), (v, "other"), ("other", v), (v, "other", v)):
                    with self.subTest(location=location, name=name, matches=tuple(x == v for x in copies)):
                        raw = repeat_member(data, row, name, *copies)
                        compare(raw, name not in identity or all(value == v for value in copies))
            # Duplicate literal message keys still describe separate objects.
            for name in identity:
                partial = {k: v for k, v in row.items() if k != name}
                with self.subTest(location=location, missing=name):
                    compare(repeat_member(data, part, "message", partial, {name: row[name]}), False)
                    compare(repeat_member(data, part, "message", partial, row), True)
                    compare(repeat_member(data, part, "message", row, partial), True)

    def test_repeated_identity_at_recovery_survives_reopen_and_closure(self):
        for n, role in enumerate(("owner", "origin"), 1):
            for case in ("conflict", "consistent", "late-change", "ambiguous"):
                with self.subTest(role=role, case=case):
                    f = Routed()
                    f.setUp()
                    self.addCleanup(f.doCleanups)
                    f.h.accept()
                    if n == 2:
                        f.g.check(900200)
                    tick = n * 900000 + 200
                    with patch.object(f, "reply", side_effect=subprocess.TimeoutExpired(["fixture"], 30)):
                        key, = f.g.check(tick)["unresolved"]
                    attempt = f.g.events("issue")[-1]
                    self.assertEqual(f.g.events("submitted")[-1]["key"], key)
                    self.assertIsNone(f.g.events("unknown")[-1]["source"])
                    saved = f.results[role]
                    data = frame(saved)
                    row = data["result"]["message"]
                    if case == "late-change":
                        data["result"]["mutation"]["requestId"] = "req_earlier"
                    row["requestId"] = ("req_other" if case in ("ambiguous", "conflict")
                                        else data["result"]["mutation"]["requestId"])
                    raw = repeat_member(data, row, "subject", row["subject"],
                                        "another question" if case == "ambiguous" else row["subject"])
                    f.record(attempt, raw)
                    for _ in range(2):
                        with self.assertRaises(Blocked):
                            f.watch().recover(key)
                    self.assertEqual(f.g.check(tick + 1)["unresolved"], [key])
                    self.assertNotIn("request-show", f.calls)
                    unknown = f.g.events("unknown")
                    self.assertEqual(len(unknown), 1 if case == "ambiguous" else 2)
                    if case != "ambiguous":
                        self.assertEqual(unknown[-1]["source"], sha256(raw))
                        self.assertEqual(unknown[-1]["reason"] == "conflicting-identifiers", case == "conflict")
                    f.record(attempt, saved)
                    mid = row["id"]
                    self.assertFalse({"requestId", "request_id"} & f.rows[role].keys())
                    blocked = case in ("conflict", "late-change")
                    if blocked:
                        if case == "late-change":
                            with self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                                f.watch().recover(key)
                            self.assertEqual(f.g.events("unknown")[-1]["reason"], "conflicting-identifiers")
                        with self.assertRaisesRegex(Blocked, "conflicting-goal-receipt"):
                            f.watch().recover(key)
                        with f.as_role(role):
                            with self.assertRaises(Blocked):
                                f.read(role)
                            with self.assertRaises(Blocked):
                                f.watch().handle(mid)
                    else:
                        self.assertFalse(f.watch().recover(key)["duplicate"])
                        self.assertTrue(f.watch().recover(key)["duplicate"])
                        with f.as_role(role):
                            self.assertFalse(f.read(role)["duplicate"])
                            self.assertFalse(f.watch().handle(mid)["duplicate"])
                    kind = "cancelled" if n == 1 else "entity-accepted"
                    close = f.g.record(kind, tick + 2, target=f.c["target"])
                    for state in (f.g.check(tick + 2, originals=[close]), f.g.check(1800300)):
                        self.assertEqual(state["closed"], kind)
                        self.assertEqual(state["notices"][key]["status"], "unknown" if blocked else "handled")
                    count = int(not blocked)
                    self.assertEqual([len(f.g.events(k)) for k in ("receipt", "received", "handled")],
                                     [n - 1 + count, count, count])
                    self.assertEqual((len(f.g.sent), len(f.g.events("issue"))), (n, n))

    def test_partial_timeout_needs_the_exact_prefix_and_an_independent_success(self):
        self.h.accept()

        def interrupted(ctx, name, args, **kw):
            answer = self.invoke(ctx, name, args, **kw)
            if args[1] == "send":
                fragment = answer.stdout[:len(answer.stdout) // 2]
                raise Blocked("native-read-unavailable", **kw["timeout_evidence"](fragment))
            return answer

        with patch.object(orca, "invoke", side_effect=interrupted):
            key, = self.g.check(900200)["unresolved"]
        attempt, = self.g.events("issue")
        raw = self.results["owner"]
        self.assertEqual(self.g.events("unknown")[0]["source"], sha256(raw[:len(raw) // 2]))
        self.record(attempt, b" " + raw)
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        self.record(attempt, raw, returncode=1)
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        self.assertEqual(self.g.check(900201)["unresolved"], [key])
        self.record(attempt, raw)
        self.assertFalse(self.watch().recover(key)["duplicate"])
        self.assertTrue(self.watch().recover(key)["duplicate"])
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.assertEqual(len(self.g.sent), 1)

    def test_full_response_requires_original_not_replay_or_an_alias(self):
        for changes in (dict(run_id="run_sample"), dict(to_handle=self.c["origin"]),
                        dict(from_handle=self.c["coordinator"]), dict(from_handle=self.seat["session"]),
                        dict(delivery_contract="other"),
                        dict(type="status"), dict(body="unrelated"), dict(subject="other"),
                        dict(created_at=sample.iso(START + 1800199)), dict(created_at=sample.iso(START + 1800201)),
                        dict(request_id="other"), dict(id="msg_sample1"),
                        dict(mutation={"requestId": "req_origin", "replayed": True}),
                        dict(mutation={"requestId": "req_origin"}), dict(mutation={"replayed": False}),
                        dict(mutation={"requestId": "req_owner", "replayed": False})):
            with self.subTest(changes=changes):
                other = Routed()
                other.setUp()
                try:
                    def changed(data):
                        if "mutation" in changes:
                            data.update(changes)
                        else:
                            data["message"].update(changes)
                        return response(data)

                    state = other.emit_second(changed)
                    key, = state["unresolved"]
                    self.assertEqual(state["notices"][key]["status"], "unknown")
                    attempt = other.g.events("issue")[1]
                    other.record(attempt, other.results["origin"])
                    with self.assertRaises(Blocked):
                        other.watch().recover(key)
                    with other.as_role("origin"), self.assertRaises(Blocked):
                        other.read("origin")
                    again = other.g.check(1800201)
                    self.assertEqual((again["issued"], again["unresolved"], again["wake"]),
                                     ([], [key], "read-original"))
                    self.assertEqual(len(other.g.sent), 2)
                    self.assertFalse(other.g.events("received"))
                finally:
                    other.doCleanups()

    def test_mixed_mutation_error_stays_unknown_on_both_routes_and_on_recovery(self):
        variants = ((dict(error=dict(code="permission_denied")), False), (dict(status="rejected"), False),
                    (dict(accepted=False), False), (dict(status=None), True))
        for (i, role), (signal, queryable) in product(enumerate(("owner", "origin"), 1), variants):
            with self.subTest(role=role, signal=signal):
                f = Routed()
                f.setUp()
                self.addCleanup(f.doCleanups)
                f.h.accept()
                if i == 2:
                    f.g.check(900200)

                def mixed(recipient, data):
                    data["mutation"].update(signal)
                    f.results[recipient] = response(data).stdout
                    return response(data)

                f.reply = mixed
                state = f.g.check(i * 900000 + 200)
                attempt = f.g.events("issue")[-1]
                key = attempt["key"]
                self.assertEqual((state["unresolved"], state["rejected"]), ([key], []))
                unknown, = f.g.events("unknown")
                self.assertEqual((unknown["source"], unknown["request"]), (sha256(f.results[role]), "req_" + role))
                f.record(attempt, f.results[role])
                with self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                    f.watch().recover(key)
                with f.as_role(role):
                    with self.assertRaisesRegex(Blocked, "missing-goal-send-proof"):
                        f.read(role)
                    with self.assertRaisesRegex(Blocked, "unverified-goal-message"):
                        f.watch().handle(f.rows[role]["id"])
                again = f.g.check(1800201)
                self.assertEqual((again["unresolved"], again["issued"], again["wake"]), ([key], [], "read-original"))
                # An isolated unproven status leaves the original request readable.
                # Explicit contradictions still retain its id, but stop new reads.
                self.assertEqual(unknown["reason"], "send-unconfirmed" if queryable else "conflicting-delivery")
                self.assertEqual(f.calls.count("request-show"), int(queryable))
                if queryable:
                    self.assertEqual(f.g.events("request-status")[-1]["status"], "completed")
                else:
                    self.assertFalse(f.g.events("request-status"))
                self.assertEqual(len(f.g.events("receipt")), i - 1)
                self.assertFalse(f.g.events("received") or f.g.events("handled"))
                self.assertEqual((len(f.g.sent), len(f.g.events("issue"))), (i, i))

    def test_retained_send_must_still_prove_acceptance_before_a_new_receipt_or_handling(self):
        self.launch()
        for role, receipt in zip(("owner", "origin"), self.g.events("receipt")):
            raw = self.results[role]
            self.assertEqual(receipt["source"], sha256(raw))
            route.verify_sent(self.watch(), receipt, receipt["source"], goal.verify_proof)
            old = frame(raw)
            old["result"]["mutation"]["error"] = dict(code="permission_denied")
            with self.subTest(role=role), self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                route.verify_sent(self.watch(), receipt, self.h.proof(wire(old)), goal.verify_proof)
            old = frame(raw)
            old["result"]["mutation"]["status"] = "rejected"
            with self.subTest(role=role), self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                route.verify_sent(self.watch(), receipt, self.h.proof(wire(old)), goal.verify_proof)
            old = frame(raw)
            old["message"] = dict(old["result"]["message"], id="msg_else")
            with self.subTest(role=role), self.assertRaisesRegex(Blocked, "goal-notice-unknown"):
                route.verify_sent(self.watch(), receipt, self.h.proof(wire(old)), goal.verify_proof)
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.assertEqual(len(self.g.sent), 2)

    def test_first_send_proof_is_rechecked_before_a_later_level_without_reissuing(self):
        self.h.accept()
        self.g.check(900200)
        receipt, = self.g.events("receipt")
        key = receipt["key"]
        path = self.g.root / "proofs" / receipt["source"][7:]
        saved = path.read_bytes()
        path.unlink()
        for tick in (1800200, 1800201):
            again = self.g.check(tick)
            self.assertEqual((again["unresolved"], again["wake"], again["issued"]), ([key], "read-original", []))
            self.assertEqual(again["notices"][key]["status"], "unknown")
            self.assertEqual(self.g.events("receipt"), [receipt])
            self.assertEqual(len(self.g.sent), 1)
        sample.store(path, saved)
        restored = self.g.check(1800202)
        self.assertEqual((restored["unresolved"], restored["issued"]), ([], ["origin"]))
        self.assertEqual(restored["notices"][key]["status"], "accepted")
        self.assertFalse(self.g.check(1800203)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_extra_non_command_fields_and_null_errors_are_not_failures(self):
        def additional(data):
            data["message"]["payload"] = dict(error="quoted", replayed=True, requestId="unrelated")
            data["mutation"].update(error=None, warning=dict(error="quoted"))
            return SimpleNamespace(returncode=0, stdout=wire(dict(
                ok=True, result=data, error=None, requestId="req_origin",
                mutation=dict(requestId="req_origin", replayed=False), metadata=dict(error="quoted"))))

        state = self.emit_second(additional)
        self.assertFalse(state["unresolved"])
        with self.as_role("origin"):
            self.assertFalse(self.read("origin")["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_first_explicit_refusal_is_not_a_lost_return(self):
        def denied(data):
            return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, error=dict(code="permission_denied"),
                                                                 result=dict(mutation=data["mutation"]))))

        state = self.emit_second(denied)
        attempt = self.g.events("issue")[1]
        key = attempt["key"]
        self.assertEqual(state["rejected"], [key])
        self.assertFalse(state["unresolved"])
        self.record(attempt, self.results["origin"])
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        with self.as_role("origin"), self.assertRaises(Blocked):
            self.read("origin")
        self.assertEqual(self.g.check(1800201)["rejected"], [key])
        self.assertEqual(len(self.g.sent), 2)

    def test_native_argument_refusal_never_changes_target_or_delivery(self):
        def invalid(data):
            return SimpleNamespace(returncode=1, stdout=wire(dict(
                ok=False, error=dict(code="invalid_argument"), result=dict(mutation=data["mutation"]))))

        state = self.emit_second(invalid)
        key = self.g.events("issue")[1]["key"]
        self.assertEqual((state["rejected"], state["unresolved"]), ([key], []))
        self.assertEqual(self.g.events("rejected")[0]["reason"], "invalid_argument")
        self.assertEqual(self.g.check(1800201)["rejected"], [key])
        self.assertEqual(len(self.g.sent), 2)

    def test_submillisecond_creation_before_submission_is_not_rounded_to_a_match(self):
        def early(data):
            at = self.g.now
            data["message"]["created_at"] = sample.iso(at - 1)[:-1] + "999999Z"
            return response(data)

        state = self.emit_second(early)
        key, = state["unresolved"]
        self.assertEqual(state["notices"][key]["status"], "unknown")
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_empty_reply_retains_loss_and_retrieves_only_the_original_result(self):
        state = self.emit_second(lambda _: SimpleNamespace(returncode=1, stdout=b""))
        key, = state["unresolved"]
        self.assertTrue(state["notices"][key]["unknown"]["empty"])
        self.record(self.g.events("issue")[1], self.results["origin"])
        self.watch().recover(key)
        saved = self.g.root / "proofs" / sha256(self.results["origin"])[7:]
        raw = saved.read_bytes()
        saved.unlink()
        with self.as_role("origin"):
            with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
                self.read("origin")
            sample.store(saved, raw)
            self.assertFalse(self.read("origin")["duplicate"])
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_completed_request_alone_and_replayed_denial_cannot_clear_uncertainty(self):
        def replayed(data):
            return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, error="refused", result=dict(
                mutation=dict(data["mutation"], replayed=True)))))

        state = self.emit_second(replayed)
        key, = state["unresolved"]
        self.assertEqual(self.g.check(1800201)["unresolved"], [key])
        self.assertEqual(self.g.events("request-status")[0]["status"], "completed")
        self.assertFalse(self.g.events("rejected"))
        self.assertEqual(len(self.g.sent), 2)

    def test_lost_return_needs_original_sender_custody_and_independent_receiver(self):
        def lost(_):
            raise Blocked("native-read-unavailable")

        state = self.emit_second(lost)
        key, = state["unresolved"]
        attempt = self.g.events("issue")[1]
        self.assertEqual(state["wake"], "read-original")
        self.assertFalse(self.g.check(1800201)["issued"])
        with self.as_role("origin"), self.assertRaises(Blocked):
            self.read("origin")
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        for changes in (dict(at=START + 1800199), dict(at=START + 1800202), dict(attempt=sha("other")),
                        dict(anchor=sha("other")), dict(returncode=1), dict(proof=sha("missing"))):
            self.record(attempt, self.results["origin"], **changes)
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.watch().recover(key)
        self.record(attempt, self.results["owner"])
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        self.record(attempt, self.results["origin"])
        with self.as_role("origin"), self.assertRaises(Blocked):
            self.watch().recover(key)
        accepted = self.watch().recover(key)
        self.assertEqual(accepted["via"], "original")
        self.assertTrue(self.watch().recover(key)["duplicate"])
        self.assertFalse(self.g.events("received"))
        with self.as_role("origin"):
            seen = self.read("origin")
            self.assertEqual(seen["sent"], accepted["source"])
            self.assertFalse(self.watch().handle(seen["message"])["duplicate"])
        final = self.g.check(1800202)
        self.assertFalse(final["unresolved"])
        self.assertEqual(final["notices"][key]["status"], "handled")
        self.assertEqual(len(self.g.events("unknown")), 1)
        self.assertEqual(len(self.g.sent), 2)

    def test_lost_owner_before_escalation_holds_next_send(self):
        self.h.accept()
        with patch.object(self, "reply", side_effect=Blocked("native-read-unavailable")):
            state = self.g.check(1800200)
        self.assertEqual(state["issued"], ["owner"])
        self.assertEqual(self.g.check(1800201)["wake"], "read-original")
        attempt, = self.g.events("issue")
        self.record(attempt, self.results["owner"])
        self.watch().recover(attempt["key"])
        self.assertEqual(self.g.check(1800201)["issued"], ["origin"])
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_interrupt_after_send_has_no_second_send_even_without_an_unknown_row(self):
        self.h.accept()
        original = goal.append

        def interrupt(log, name, row, **kwargs):
            if name == "receipt":
                raise InterruptedError
            original(log, name, row, **kwargs)

        with patch.object(goal, "append", side_effect=interrupt), self.assertRaises(InterruptedError):
            self.g.check(900200)
        self.assertFalse(self.g.events("unknown"))
        attempt, = self.g.events("issue")
        self.assertEqual(self.g.check(900200)["unresolved"], [attempt["key"]])
        self.record(attempt, self.results["owner"])
        self.watch().recover(attempt["key"])
        self.assertFalse(self.g.check(900201)["issued"])
        self.assertEqual(len(self.g.sent), 1)

    def revoke(self):
        sample.store(self.control, wire(dict(anchor=self.g.anchor, revoked_at=self.g.now,
                                             proof=self.h.proof(b"independent withdrawal"))), replace=True)

    def test_withdrawal_at_command_boundary_suppresses_without_retargeting(self):
        self.h.accept()
        self.before = self.revoke
        state = self.g.check(900200)
        self.assertEqual(len(self.g.events("suppressed")), 1)
        self.assertFalse(state["unresolved"])
        self.assertFalse(self.g.sent)
        self.assertFalse(self.g.events("submitted"))
        sample.store(self.control, self.lease, replace=True)
        with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
            self.g.check(1800200)
        self.assertFalse(self.g.sent)

    def test_revoked_after_submission_preserves_original_without_a_second_effect(self):
        self.h.accept()
        self.after = self.revoke
        state = self.g.check(900200)
        key, = state["unresolved"]
        self.assertEqual(state["notices"][key]["unknown"]["source"], sha256(self.results["owner"]))
        sample.store(self.control, self.lease, replace=True)
        self.record(self.g.events("issue")[0], self.results["owner"])
        with self.assertRaises(Blocked):
            self.watch().recover(key)
        self.assertFalse(self.g.check(1800200)["issued"])
        self.assertEqual(len(self.g.sent), 1)

    def test_binding_change_during_read_does_not_record_receipt(self):
        self.launch()
        self.on_read = lambda: self.routes.update(origin=("run_destination", 4))
        with self.as_role("origin"), self.assertRaises(Blocked):
            self.read("origin")
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_lease_expires_while_reading_the_original(self):
        self.launch()
        self.on_read = lambda: setattr(self.g, "now", self.until)
        with self.as_role("origin"), self.assertRaisesRegex(Blocked, "expired-goal-route"):
            self.read("origin")
        self.assertFalse(self.g.events("received"))
        self.assertEqual(len(self.g.sent), 2)

    def test_withdrawal_after_read_cannot_be_used_to_handle(self):
        self.launch()
        with self.as_role("origin"):
            row = self.read("origin")
            self.revoke()
            with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                self.watch().handle(row["message"])
            sample.store(self.control, self.lease, replace=True)
            with self.assertRaisesRegex(Blocked, "revoked-goal-route"):
                self.watch().handle(row["message"])
        self.assertFalse(self.g.events("handled"))
        self.assertEqual(len(self.g.events("received")), 1)

    def test_both_recipients_keep_the_pre_read_limit_even_if_the_old_file_returns(self):
        self.launch()
        old = self.lease
        for offset, role in enumerate(self.routes):
            at = 1800200 + 3 * offset
            self.g.now = START + at
            self.publish(at, self.g.now + 1)
            short = self.lease

            def replace():
                sample.store(self.control, old, replace=True)
                self.g.now += 2

            with self.as_role(role):
                self.on_read = replace
                with self.assertRaisesRegex(Blocked, "stale-goal-route"):
                    self.read(role)
                self.on_read = lambda: None
                with self.assertRaisesRegex(Blocked, "stale-goal-route"):
                    self.read(role)
                sample.store(self.control, short, replace=True)
                with self.assertRaisesRegex(Blocked, "expired-goal-route"):
                    self.read(role)
                self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.publish(1800205, self.until)
        for role in self.routes:
            with self.as_role(role):
                row = self.read(role)
                self.assertFalse(row["duplicate"])
                self.assertFalse(self.watch().handle(row["message"])["duplicate"])
                self.assertTrue(self.watch().handle(row["message"])["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_receipt_process_exit_after_verification_does_not_lose_the_witness(self):
        self.launch()
        old = self.lease
        self.publish(1800200, self.g.now + 500)
        child = """
import os, sys
from types import SimpleNamespace
sys.path.insert(0,sys.argv[1])
from delivery import goal, orca
from delivery.flow import wire
def invoke(ctx,name,args,**kw):
    if args[1] == "check":
        os._exit(47)
    assert args[1] == "run-current"
    return SimpleNamespace(returncode=0,stdout=wire(dict(ok=True,result=dict(
        run=dict(id="run_destination",consumer_generation=3)))))
orca.invoke=invoke
goal.now_ms=lambda:int(sys.argv[4])
goal.Goal(sys.argv[2],sys.argv[3]).receive(sys.argv[5])
"""
        msg = self.rows["origin"]["id"]
        result = subprocess.run([sys.executable, "-IBS", "-c", child, str(sample.DEPLOY),
                                 str(self.g.root), self.g.anchor, str(self.g.now), msg],
                                env=dict(HOME=str(self.g.root), ORCA_AGENT_SESSION_ID=self.c["origin"]),
                                capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
        self.assertEqual(result.returncode, 47, result.stderr)
        sample.store(self.control, old, replace=True)
        for role in self.routes:
            with self.as_role(role), self.assertRaisesRegex(Blocked, "stale-goal-route"):
                self.read(role)
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.assertEqual(len(self.g.sent), 2)

    def test_failed_read_and_withdrawal_survive_return_of_earlier_grants(self):
        self.launch()
        old = self.lease
        self.publish(1800200, self.until)

        def interrupted():
            raise Blocked("native-read-unavailable")

        self.on_read = interrupted
        with self.as_role("owner"), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
            self.read("owner")
        self.on_read = lambda: None
        sample.store(self.control, old, replace=True)
        with self.as_role("owner"), self.assertRaisesRegex(Blocked, "stale-goal-route"):
            self.read("owner")
        self.revoke()
        with self.as_role("owner"), self.assertRaisesRegex(Blocked, "revoked-goal-route"):
            self.read("owner")
        self.g.now += 1
        self.publish(1800201, self.until)
        with self.as_role("origin"), self.assertRaisesRegex(Blocked, "revoked-goal-route"):
            self.read("origin")
        self.assertEqual(len(self.g.events("route-revoked")), 1)
        self.assertFalse(self.g.events("received"))

    def test_handle_checks_the_new_limit_before_and_after_rebinding(self):
        self.launch()
        with self.as_role("owner"):
            msg = self.read("owner")["message"]
        old = self.lease
        self.publish(1800200, self.g.now + 1)
        original = goal.access.bind

        def change(ctx, role, clock):
            original(ctx, role, clock)
            if binding.call_count == 2:
                self.g.now += 2
                sample.store(self.control, old, replace=True)

        with self.as_role("owner"):
            with patch.object(goal.access, "bind", side_effect=change) as binding, self.assertRaises(Blocked):
                self.watch().handle(msg)
            with self.assertRaisesRegex(Blocked, "stale-goal-route"):
                self.watch().handle(msg)
            self.assertFalse(self.g.events("handled"))
            self.publish(1800202, self.until)
            self.assertFalse(self.watch().handle(msg)["duplicate"])
            self.assertTrue(self.watch().handle(msg)["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_newer_but_already_expired_lease_blocks_fallback_even_during_first_import(self):
        old = self.lease
        self.publish(500, START+1000)
        with self.assertRaisesRegex(Blocked, "expired-goal-route"):
            self.h.accept()
        sample.store(self.control, old, replace=True)
        with self.assertRaisesRegex(Blocked, "stale-goal-route"):
            self.h.accept()
        self.assertFalse(self.g.events("handover"))
        self.publish(1000, self.until)
        first = self.h.accept()
        self.assertEqual(first, self.h.accept())
        self.assertEqual(len(self.g.events("handover")), 1)
        self.assertFalse(self.g.sent)

    def test_equal_time_conflict_needs_genuine_new_evidence_not_the_first_file(self):
        self.h.accept()
        first = self.lease
        self.publish(100, self.until-10)
        for data in (self.lease, first, self.lease):
            sample.store(self.control, data, replace=True)
            with self.assertRaises(Blocked):
                self.g.check(900200)
        self.assertFalse(self.g.sent or self.g.events("issue"))
        self.publish(900200, self.until)
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        self.assertFalse(self.g.check(900200)["issued"])
        self.assertEqual(len(self.g.sent), 1)

    def test_a_new_lease_cannot_rewrite_one_endpoint_at_the_same_instant(self):
        self.h.accept()
        previous = frame(self.lease)
        changed = dict(previous["origin"], source=sha("different original"))
        sample.store(self.control, wire(dict(previous, at=START+300, origin=changed)), replace=True)
        with self.assertRaises(Blocked):
            self.g.check(900200)
        sample.store(self.control, self.lease, replace=True)
        with self.assertRaises(Blocked):
            self.g.check(900200)
        self.assertFalse(self.g.sent or self.g.events("issue"))
        self.publish(900200, self.until)
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])

    def test_pre_send_change_is_kept_even_when_issue_is_suppressed(self):
        self.h.accept()
        old = self.lease
        self.before = lambda: self.publish(900200, START+900201)
        self.g.check(900200)
        self.assertEqual(len(self.g.events("suppressed")), 1)
        self.before = lambda: None
        sample.store(self.control, old, replace=True)
        with self.assertRaisesRegex(Blocked, "stale-goal-route"):
            self.g.check(1800200)
        self.assertFalse(self.g.sent or self.g.events("submitted"))
        self.publish(1800200, self.until)
        self.assertEqual(self.g.check(1800200)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 1)

    def test_unknown_write_lookup_cannot_discard_a_new_limit_on_missing_original(self):
        state = self.emit_second(lambda _: SimpleNamespace(returncode=1, stdout=b""))
        key, = state["unresolved"]
        old = self.lease
        self.publish(1800200, self.g.now+1)
        with self.assertRaisesRegex(Blocked, "missing-goal-route-proof"):
            self.watch().recover(key)
        self.record(self.g.events("issue")[1], self.results["origin"])
        self.g.now += 2
        sample.store(self.control, old, replace=True)
        with self.assertRaisesRegex(Blocked, "stale-goal-route"):
            self.watch().recover(key)
        self.assertEqual(self.g.check(1800202)["unresolved"], [key])
        self.publish(1800202, self.until)
        self.assertFalse(self.watch().recover(key)["duplicate"])
        self.assertTrue(self.watch().recover(key)["duplicate"])
        self.assertEqual(len(self.g.sent), 2)

    def test_run_binding_requires_coherent_local_success_at_both_roles(self):
        self.launch()
        for role in self.routes:
            valid = dict(id=self.routes[role][0], consumer_generation=self.routes[role][1])
            for reply in (dict(ok=True, error="denied", result=dict(run=valid)),
                          dict(ok=True, result=dict(error=dict(code="unavailable"), run=valid)),
                          dict(ok=False, result=dict(run=valid)), dict(result=dict(run=valid)),
                          dict(ok=True), dict(ok=True, result=None), dict(ok=True, result={}),
                          dict(ok=True, result=dict(run=None)), dict(ok=True, result=dict(run=dict(id=valid["id"]))),
                          dict(ok=True, result=dict(run=dict(consumer_generation=1))),
                          dict(ok=True, result=dict(run=dict(valid, consumer_generation=True)))):
                def invoke(ctx, name, args, **kw):
                    if args[1] == "run-current":
                        return SimpleNamespace(returncode=0, stdout=wire(reply))
                    return self.invoke(ctx, name, args, **kw)

                with self.subTest(role=role, body=reply), patch.object(orca, "invoke", side_effect=invoke):
                    with self.assertRaises(Blocked):
                        self.capture(role, 1800200)
                    with self.as_role(role), self.assertRaises(Blocked):
                        self.read(role)
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.assertEqual(len(self.g.sent), 2)

    def test_identity_and_read_errors_after_an_earlier_good_read_are_not_mailed_receipts(self):
        self.launch()
        for role in self.routes:
            for op in ("check", "run-current"):
                calls = []

                def invoke(ctx, name, args, **kw):
                    reply = self.invoke(ctx, name, args, **kw)
                    calls.append(args[1])
                    if args[1] == op and "check" in calls:
                        body = frame(reply.stdout)
                        body["result"]["error"] = "conflict"
                        reply.stdout = wire(body)
                    return reply

                with self.as_role(role), patch.object(orca, "invoke", side_effect=invoke):
                    with self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                        self.read(role)
        self.assertEqual(len(self.g.sent), 2)
        self.assertFalse(self.g.events("received"))

    def test_worker_verification_rejects_ambiguous_originals_before_any_issue(self):
        self.h.accept()
        for op in ("dispatch-show", "worker-show"):
            def invoke(ctx, name, args, **kw):
                reply = self.invoke(ctx, name, args, **kw)
                if args[1] == op:
                    reply.stdout = wire(dict(frame(reply.stdout), error="incomplete"))
                return reply

            with patch.object(orca, "invoke", side_effect=invoke), self.assertRaises(Blocked):
                self.g.check(900200)
        self.assertFalse(self.g.sent or self.g.events("issue"))
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])

    def test_request_show_state_and_legacy_status_are_advisory_only(self):
        def replay(data):
            return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, error="refused", result=dict(
                mutation=dict(data["mutation"], replayed=True)))))

        key, = self.emit_second(replay)["unresolved"]
        for index, (data, expected) in enumerate((
            (dict(state="pending"), "pending"), (dict(state="absent"), "absent"),
            (dict(state="completed"), "completed"), (dict(state="pending", status="pending"), "pending"),
            (dict(status="completed"), "completed"), (dict(state="other"), None),
            (dict(state="absent", status="completed"), None), (dict(state="pending", status=None), None),
            (dict(state="completed", requestId="req_else"), None), (dict(state="absent", error="denied"), None),
            ({}, None)
        )):
            def invoke(ctx, name, args, **kw):
                if args[1] == "request-show":
                    self.assertEqual(args[4:6], ["--request", "req_origin"])
                    return response(dict(dict(requestId=args[5], interpretation="advisory"), **data))
                return self.invoke(ctx, name, args, **kw)

            prior = self.g.events("request-status")
            with self.subTest(data=data), patch.object(orca, "invoke", side_effect=invoke):
                state = self.g.check(1800201 + index)
                self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
                actual = self.g.events("request-status")
                if expected is None:
                    self.assertEqual(actual, prior)
                else:
                    self.assertEqual(actual[-1]["status"], expected)
                    self.assertEqual(actual[-1]["request"], "req_origin")
        self.assertEqual(len(self.g.events("receipt")), 1)
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
        self.assertEqual(len(self.g.sent), 2)

    def test_query_metadata_never_resolves_a_contradictory_original_request(self):
        def lost(data):
            return SimpleNamespace(returncode=1, stdout=wire(dict(ok=False, result=dict(
                mutation=dict(data["mutation"], replayed=True)))))

        key, = self.emit_second(lost)["unresolved"]
        for index, (field, extra, valid) in enumerate((
            ("top", dict(requestId="req_other"), False),
            ("result", dict(mutation=dict(requestId="req_other")), False),
            ("top", dict(mutation=dict(requestId="req_other")), False),
            ("result", dict(request_id="req_other"), False),
            ("top", dict(message=dict(request_id="req_other")), False),
            ("result", dict(mutation=dict(message=dict(requestId="req_other"))), False),
            ("top", dict(mutation=None), False),
            ("result", dict(mutation=dict(error="refused")), False),
            ("result", dict(requestId=None), False),
            ("top", dict(queryId="query_trace", traceId="trace_only"), True),
            ("result", dict(message=dict(request_id="req_origin", payload=dict(requestId="req_other"))), True),
            ("result", dict(mutation=dict(requestId="req_origin")), True),
            ("top", dict(requestId="req_origin", mutation=dict(requestId="req_origin")), True)
        )):
            def invoke(ctx, name, args, **kw):
                if args[1] != "request-show":
                    return self.invoke(ctx, name, args, **kw)
                self.assertEqual(args[4:6], ["--request", "req_origin"])
                body = dict(ok=True, result=dict(requestId=args[5], state="completed", interpretation=str(index)))
                (body if field == "top" else body["result"]).update(extra)
                return SimpleNamespace(returncode=0, stdout=wire(body))

            count = len(self.g.events("request-status"))
            with self.subTest(field=field, extra=extra), patch.object(orca, "invoke", side_effect=invoke):
                state = self.g.check(1800201+index)
                self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
                self.assertEqual(len(self.g.events("request-status")), count+int(valid))
        self.assertEqual((len(self.g.sent), len(self.g.events("receipt"))), (2, 1))
        self.assertFalse(self.g.events("received") or self.g.events("handled"))
