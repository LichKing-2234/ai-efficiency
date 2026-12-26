"""One synthetic send, its command copies, and a separate recipient observation."""
import os
import subprocess
import unittest
from unittest.mock import patch

import test_delivery_goal_handover as transfer
import test_delivery_goal_ports as ports
import test_delivery_goal_route as routes
from test_delivery_goal_closing import fixture
from delivery import goal, goal_native as native, goal_route as route, orca
from delivery.common import Blocked
from delivery.flow import frame, wire


STAMP = routes.second(routes.START)


class DeliverySignals(unittest.TestCase):
    def test_each_command_and_its_direct_message_observe_the_same_delivery(self):
        data = dict(ok=True, mutation={}, result=dict(message=dict(id="msg_one"),
                                                     mutation=dict(requestId="req_one", replayed=False)),
                    metadata=dict(status=None, queued=True, delivered=False, error="ignored"))
        for path, part in (("top", data), ("result", data["result"]), ("mutation", data["mutation"]),
                           ("result.mutation", data["result"]["mutation"])):
            part.setdefault("message", dict(id="msg_one", payload=dict(status="rejected")))
            for obj in (part, part["message"]):
                # Compare a different copy even when the target is the primary message.
                other = data if obj is not data else data["result"]
                for here, there, expected in (
                        ({}, {}, False), (dict(error=None), dict(status="sent"), False),
                        (dict(delivered=False), dict(accepted=True), False),
                        (dict(delivered_at=None), dict(delivered=False), False),
                        (dict(delivered_at=STAMP), dict(delivered=True), False),
                        (dict(queued=True), dict(status="accepted"), True),
                        (dict(queued=True), dict(delivered=False), True),
                        (dict(queued=True), dict(status="queued"), True),
                        (dict(status="queued"), dict(accepted=True), True),
                        (dict(status="delivered"), dict(delivered=True), False),
                        (dict(status=None), dict(queued=True), "incomplete"),
                        (dict(status=None), dict(status="sent"), "conflict"),
                        (dict(queued=True), dict(queued=False), "conflict"),
                        (dict(queued=False), dict(status="queued"), "conflict"),
                        (dict(queued=True), dict(delivered=True), "conflict"),
                        (dict(delivered=False), dict(status="delivered"), "conflict"),
                        (dict(delivered=True), dict(delivered=False), "conflict"),
                        (dict(delivered_at=STAMP), dict(delivered=False), "conflict"),
                        (dict(deliveredAt=STAMP), dict(queued=True), "conflict"),
                        (dict(delivered_at=None), dict(status="delivered"), "conflict"),
                        (dict(accepted=False), dict(queued=True), "conflict"),
                        (dict(refused=True), dict(rejected=False), "conflict"),
                        (dict(error="denied"), dict(accepted=True), "conflict"),
                        (dict(status="rejected"), {}, "conflict"),
                        *(({k: v}, {}, "incomplete") for k in ("accepted", "queued", "delivered")
                          for v in (None, 0, "false", []))):
                    with self.subTest(path=path, message=obj is not part, here=here, there=there), \
                            patch.dict(obj, here), patch.dict(other, there):
                        if type(expected) is bool:
                            result = native.send_bytes(wire(data), mapped=True)
                            self.assertIs(result["queued"], expected)
                            continue
                        with self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                            native.send_bytes(wire(data), mapped=True)
                        facts = caught.exception.details
                        self.assertEqual((facts["message"], facts["request"]), ("msg_one", "req_one"))
                        self.assertEqual(bool(facts.get("delivery_conflict")), expected == "conflict")
                        if expected == "incomplete" and there:
                            self.assertTrue(facts["delivery"]["queued"])

    def test_refusal_needs_a_clear_result_without_an_opposite_signal(self):
        rejection = dict(ok=False, error=dict(code="recipient_busy"))
        for extra, expected in (({}, "rejected"), (dict(queued=False, accepted=False), "rejected"),
                                (dict(rejected=False), "unknown"), (dict(accepted=True), "unknown"),
                                (dict(status=None), "unknown"), (dict(delivered_at=STAMP), "unknown")):
            with self.subTest(extra=extra), self.assertRaisesRegex(Blocked, "goal-notice-" + expected):
                native.send_bytes(wire(dict(rejection, result=extra)), mapped=False, failed=True)
        for denied in (dict(error="denied"), dict(accepted=False), dict(status="rejected")):
            with self.subTest(denied=denied), self.assertRaises(Blocked) as caught:
                native.send_bytes(wire(dict(ok=True, result=denied)), mapped=False)
            self.assertTrue(caught.exception.details["delivery_conflict"])
        for extra in ({}, dict(accepted=True), dict(queued=True), dict(delivered_at=STAMP), dict(status="sent")):
            with self.subTest(extra=extra), self.assertRaisesRegex(Blocked, "goal-notice-unknown") as caught:
                data = dict(rejection, result=dict(messageId="msg_one", **extra))
                native.send_bytes(wire(data), mapped=False, failed=True)
            self.assertEqual(caught.exception.details["message"], "msg_one")
            self.assertEqual(bool(caught.exception.details.get("delivery_conflict")), bool(extra))

    def test_optional_status_and_duplicate_flags_preserve_only_uncontested_facts(self):
        data = dict(ok=True, result=dict(message=dict(id="msg_one", subject="test"),
                                         mutation=dict(queued=True, requestId="req_one")))
        m = data["result"]["mutation"]
        for additions, conflict in (({}, False), (dict(status=None), False),
                                    (dict(status="delivered"), True), (dict(error="busy"), True)):
            with self.subTest(additions=additions), patch.dict(data, additions):
                raw = ports.repeat_member(data, m, "queued", True, True)
                with self.assertRaises(Blocked) as caught:
                    native.send_bytes(raw, mapped=False)
                facts = caught.exception.details
                self.assertTrue(facts["delivery"]["queued"])
                self.assertEqual(bool(facts.get("delivery_conflict")), conflict)
                self.assertEqual((facts["message"], facts["echoes"]["request"]), ("msg_one", "req_one"))
        for values in ((True, False), (False, True), (True, 1)):
            with self.subTest(values=values), self.assertRaises(Blocked) as caught:
                native.send_bytes(ports.repeat_member(data, m, "queued", *values), mapped=False)
            self.assertTrue(caught.exception.details["delivery_conflict"])
            self.assertNotIn("queued", caught.exception.details.get("delivery", {}))

    def test_a_later_mailbox_read_may_advance_but_not_reverse_delivery(self):
        for positive in (dict(delivered=True), dict(status="delivered"), dict(delivered_at=STAMP)):
            raw = wire(dict(ok=True, result=dict(message=dict(id="msg_one", **positive))))
            with self.assertRaises(Blocked) as caught:
                native.send_bytes(raw, failed=True, mapped=False)
            original = caught.exception.details
            for changed in (dict(delivered=False), dict(status="queued"), dict(delivered_at=None)):
                with self.subTest(positive=positive, changed=changed), self.assertRaises(Blocked):
                    native.check_mail(dict(id="msg_one", **changed), [original])
            native.check_mail(dict(id="msg_one", delivered_at=STAMP), [original])
            native.check_mail(dict(id="msg_one"), [original])

    def test_advisory_query_never_turns_a_mixed_message_into_confirmation(self):
        with fixture() as g:
            data = dict(requestId="req_one", status="completed", message=dict(id="msg_one", delivered_at=STAMP))
            with patch.object(orca, "invoke", return_value=routes.response(data)):
                self.assertEqual(native.request_status(g, "req_one")["status"], "completed")
            for extra in (dict(delivered=False), dict(queued=True), dict(status=None), dict(request_id="req_else")):
                with self.subTest(extra=extra), patch.dict(data["message"], extra):
                    with patch.object(orca, "invoke", return_value=routes.response(data)), self.assertRaises(Blocked):
                        native.request_status(g, "req_one")
            self.assertFalse(g.sent)

    def test_original_send_and_later_recipient_are_different_observations(self):
        for n, role in enumerate(("owner", "origin"), 1):
            for case in ("accepted", "queued", "denied-clock", "null"):
                with self.subTest(role=role, case=case), fixture(routes.Routed) as f:
                    f.h.accept()
                    if n == 2:
                        f.g.check(900200)

                    def reply(_, data):
                        data["mutation"]["delivered"] = False
                        if case == "denied-clock":
                            data["message"]["delivered_at"] = data["message"]["created_at"]
                        if case == "queued":
                            data["mutation"]["queued"] = True
                        if case == "null":
                            data["status"] = None
                        return routes.response(data)

                    tick = 900000 * n + 200
                    with patch.object(f, "reply", side_effect=reply):
                        state = f.g.check(tick)
                    key = f.g.events("issue")[-1]["key"]
                    mid = f.rows[role]["id"]
                    if case in ("denied-clock", "null"):
                        self.assertEqual(state["unresolved"], [key])
                        self.assertEqual(state["notices"][key]["unknown"]["reason"],
                                         "send-unconfirmed" if case == "null" else "conflicting-delivery")
                        # A different complete stdout cannot replace the observed return.
                        f.record(f.g.events("issue")[-1], f.results[role])
                        with self.assertRaises(Blocked):
                            f.watch().recover(key)
                        with f.as_role(role), self.assertRaises(Blocked):
                            f.read(role)
                        self.assertEqual(f.g.check(1800201)["unresolved"], [key])
                        self.assertEqual(len(f.g.sent), n)
                        continue
                    self.assertEqual(state["notices"][key]["status"], case)
                    self.assertFalse(state["unresolved"])
                    with f.as_role(role):
                        for bad in (dict(delivered=False), dict(queued=True), dict(status=None)):
                            with patch.dict(f.rows[role], bad), self.assertRaises(Blocked):
                                f.read(role)
                        self.assertFalse(f.g.events("received"))
                        with self.assertRaises(Blocked):
                            f.watch().handle(mid)
                        self.assertFalse(f.read(role)["duplicate"])
                        self.assertTrue(f.read(role)["duplicate"])
                        self.assertFalse(f.watch().handle(mid)["duplicate"])
                        self.assertTrue(f.watch().handle(mid)["duplicate"])
                    self.assertEqual(f.g.check(1800201)["issued"], ["origin"] if n == 1 else [])
                    self.assertEqual(len(f.g.sent), 2)

    def test_lost_return_compares_all_identified_copies_before_recovery(self):
        for case in ("missing", "moved", "mixed", "contrary", "incomplete-primary"):
            with self.subTest(case=case), fixture(routes.Routed) as f:
                f.h.accept()
                with patch.object(f, "reply", side_effect=subprocess.TimeoutExpired("send", 1)):
                    key, = f.g.check(900200)["unresolved"]
                attempt, = f.g.events("issue")
                packet = frame(f.results["owner"])
                data = packet["result"]
                data["status"] = None
                data["mutation"]["queued"] = True
                if case == "mixed":
                    data["message"]["delivered_at"] = data["message"]["created_at"]
                    data["mutation"]["delivered"] = False
                if case == "incomplete-primary":
                    del data["status"]
                    packet["requestId"] = data["mutation"].pop("requestId")
                f.record(attempt, wire(packet))
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                self.assertTrue(f.g.events("unknown")[-1]["delivery"]["queued"])
                data.pop("status", None)
                del data["mutation"]["queued"]
                if case == "incomplete-primary":
                    data["mutation"]["requestId"] = packet.pop("requestId")
                if case == "mixed":
                    data["message"]["delivered_at"] = None
                if case in ("moved", "contrary", "incomplete-primary"):
                    packet["queued"] = case == "moved"
                f.record(attempt, wire(packet))
                if case in ("contrary", "mixed", "incomplete-primary"):
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    f.record(attempt, f.results["owner"])
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    self.assertEqual(f.g.events("unknown")[-1]["reason"], "conflicting-delivery")
                    end = f.g.record("cancelled", 1800200, target=f.c["target"])
                    state = f.g.check(1800201, originals=[end])
                    self.assertEqual((state["closed"], state["unresolved"]), ("cancelled", [key]))
                    self.assertEqual(len(f.g.sent), 1)
                else:
                    self.assertTrue(f.watch().recover(key)["queued"])
                    self.assertTrue(f.watch().recover(key)["duplicate"])
                    self.assertEqual(f.g.check(900201)["notices"][key]["status"], "queued")
                    with f.as_role("owner"):
                        self.assertFalse(f.read("owner")["duplicate"])
                    self.assertEqual(f.g.check(1800200)["issued"], ["origin"])

    def test_unmodified_old_receipt_is_projected_from_retained_raw_bytes(self):
        with fixture(routes.Routed) as f:
            f.launch()
            for role, receipt in zip(("owner", "origin"), f.g.events("receipt")):
                packet = frame(f.results[role])
                packet["result"]["mutation"]["queued"] = True
                old = dict(receipt, source=f.h.proof(wire(packet)), queued=False)
                current = route.rechecked_receipt(f.watch(), old, goal.verify_proof)
                self.assertTrue(current["queued"])
                self.assertFalse(old["queued"])
                row = f.rows[role]
                with patch.dict(row, delivered=False):
                    received = dict(old, source=f.h.proof(wire(row)), sent=old["source"],
                                    delivered_at=row["delivered_at"])
                    with self.assertRaises(Blocked):
                        route.verify_received(f.watch(), received, goal.verify_proof)
                packet["result"]["message"]["delivered_at"] = row["delivered_at"]
                packet["result"]["mutation"].update(delivered=False, queued=False)
                old["source"] = f.h.proof(wire(packet))
                with self.assertRaises(Blocked):
                    route.rechecked_receipt(f.watch(), old, goal.verify_proof)

    def test_inbox_and_legacy_recipients_cannot_clear_conflicting_send_evidence(self):
        for mode in ("ordinary", "receipt-test", "original"):
            for case in ("mixed", "null", "queued"):
                cls = transfer.Handover if mode == "original" else ports.Ports
                with self.subTest(mode=mode, case=case), fixture(cls) as setup:
                    if mode == "original":
                        setup.seal(*setup.ended())
                        setup.accept()
                        p = setup.p
                    else:
                        p = setup
                        if mode == "receipt-test":
                            p.delegate(mode)
                    g = p.g

                    def send(ctx, name, args, **kw):
                        if args[1] == "request-show":
                            return routes.response(dict(requestId=args[5], state="completed"))
                        if args[1] != "send" or g.sent:
                            return g.invoke(ctx, name, args, **kw)
                        g.sent.append(args)
                        row = dict(id="msg_sample1", run_id=p.c["run"], type="question",
                                   from_handle=p.c["coordinator"], to_handle=args[args.index("--to") + 1],
                                   subject=args[args.index("--subject") + 1], body=args[args.index("--body") + 1])
                        if mode != "ordinary":
                            row = p.mail(1)
                        g.received.append(row)
                        data = dict(message=dict(row), mutation=dict(requestId="req_one"))
                        if case == "mixed":
                            data["message"]["delivered_at"] = routes.second(g.now)
                            data["mutation"]["delivered"] = False
                        elif case == "null":
                            data["status"] = None
                        else:
                            data["mutation"]["queued"] = True
                        return routes.response(data)

                    with patch.object(orca, "invoke", side_effect=send):
                        first = g.check(900200)
                        key, = first["notices"]
                        self.assertEqual(first["notices"][key]["status"], "queued" if case == "queued" else "unknown")
                        row, = g.received
                        if mode == "ordinary":
                            if case != "queued":
                                with patch.dict(row, delivered=False, delivered_at=routes.second(g.now)):
                                    self.assertEqual(g.check(900201)["unresolved"], [key])
                        else:
                            actor = (p.c["owner"] if mode == "original"
                                     else p.c["supervision"]["seats"]["owner"]["session"])
                            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor):
                                with patch.dict(row, delivered=False), self.assertRaises(Blocked):
                                    p.goal().receive(row["id"])
                                if case == "mixed":
                                    with self.assertRaises(Blocked):
                                        p.goal().receive(row["id"])
                                    with self.assertRaises(Blocked):
                                        p.goal().handle(row["id"])
                                else:
                                    self.assertFalse(p.goal().receive(row["id"])["duplicate"])
                                    self.assertFalse(p.goal().handle(row["id"])["duplicate"])
                        again = g.check(1800200)
                        self.assertEqual(again["unresolved"], [key] if case == "mixed" else [])
                        self.assertEqual(again["issued"], [] if mode == "original" and case == "mixed" else ["origin"])
                        self.assertFalse(g.check(1800201)["issued"])
                        self.assertEqual(len(g.sent), len(again["issued"]) + 1)
