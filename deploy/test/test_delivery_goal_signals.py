"""One synthetic send, its command copies, and a separate recipient observation."""
import os
import subprocess
import unittest
from unittest.mock import patch

import test_delivery_goal_handover as transfer
import test_delivery_goal_ports as ports
import test_delivery_goal_route as routes
import test_delivery_goal_segment as segment
from test_delivery_goal_closing import fixture
from delivery import goal, goal_native as native, goal_route as route, orca
from delivery.common import Blocked
from delivery.flow import frame, wire


STAMP = routes.second(routes.START)


def lost(f, role="owner", *, prefix=b"", limited=None):
    if limited:
        limited.build()
        limited.accept()
    else:
        f.h.accept()
    if role == "origin":
        if limited:
            limited.review(900200, "owner")
        f.g.check(900200)
        with f.as_role("owner"):
            f.read("owner")
            f.watch().handle(f.rows["owner"]["id"])

    def timeout(ctx, name, args, **kw):
        reply = f.invoke(ctx, name, args, **kw)
        if args[1] != "send":
            return reply
        captured = prefix(reply.stdout) if callable(prefix) else prefix
        if not captured:
            raise subprocess.TimeoutExpired("send", 1)
        f.assertTrue(reply.stdout.startswith(captured))
        raise Blocked("native-read-unavailable", **kw["timeout_evidence"](captured))

    tick = 900200 if role == "owner" else 1800200
    if limited:
        limited.review(tick, role)
    with patch.object(orca, "invoke", side_effect=timeout):
        key, = f.g.check(tick)["unresolved"]
    return key, f.g.events("issue")[-1]


class DeliverySignals(unittest.TestCase):
    def interrupt_recovery(self, f, attempt, raw):
        f.record(attempt, raw)
        write = goal.append

        def stop(log, action, data, **kw):
            write(log, action, data, **kw)
            if action == "return-seen":
                raise InterruptedError

        with patch.object(goal, "append", side_effect=stop), self.assertRaises(InterruptedError):
            f.watch().recover(attempt["key"])
        with f.watch().journal(readonly=True) as log:
            self.assertEqual(log.events[-1]["action"], "return-seen")
            self.assertNotIn(attempt["key"], goal.accounted(log))

    def test_original_request_reads_and_status_events_after_interrupted_recovery(self):
        for cls in (routes.Routed, segment.Limited):
            for role in ("owner", "origin"):
                for kind in ("complete", "empty", "prefix", "no-recovery", "conflict"):
                    with self.subTest(cls=cls, role=role, kind=kind), fixture(cls) as run:
                        self.original_request_reads(run, role, kind)

    def original_request_reads(self, run, role, kind):
        limited = run if isinstance(run, segment.Limited) else None
        f = run.r if limited else run
        g, request = f.g, "req_" + role
        if kind == "prefix":
            def reply(recipient, result):
                # Same request echoed before the truncation and in the complete original.
                original = routes.response(result)
                if recipient == role:
                    original.stdout = wire(dict(frame(original.stdout), requestId=request))
                    f.results[recipient] = original.stdout
                return original

            f.reply = reply

        def capture(raw):
            return raw[:raw.index(b'"message"')] if kind == "prefix" else raw

        key, attempt = lost(f, role, prefix=b"" if kind == "empty" else capture, limited=limited)
        raw, tick = f.results[role], attempt["issued_at"] - routes.START
        independent = kind not in ("empty", "prefix")
        observation, = g.events("unknown")
        self.assertEqual(observation["request"], request if independent else None)
        if kind == "prefix":
            self.assertEqual(observation["echoes"]["request"], request)
        if kind != "no-recovery":
            self.interrupt_recovery(f, attempt, raw)
        if kind == "conflict":
            g.now += 1
            f.record(attempt, raw, at=g.now)
            with self.assertRaisesRegex(Blocked, "conflicting-goal-receipt"):
                f.watch().recover(key)
            self.assertEqual(g.events("unknown")[-1]["reason"], "conflicting-delivery")
            f.record(attempt, raw)

        calls = []

        def audit(ctx, name, args, **kw):
            if args[1] == "request-show":
                calls.append(args)
                return routes.response(dict(requestId=request, state="completed"))
            return f.invoke(ctx, name, args, **kw)

        expected = ["orchestration", "request-show", "--environment", "local",
                    "--request", request, "--json", "--full"]
        allowed = independent and kind != "conflict"
        with patch.object(orca, "invoke", side_effect=audit):
            for n in (1, 2, 3):
                elapsed = tick + n if n < 3 else 1800203
                if limited:
                    limited.review(elapsed, "origin" if role == "owner" and n == 3 else None)
                state = g.check(elapsed)
                self.assertEqual(calls, [expected] * n if allowed else [])
                self.assertEqual(len(g.events("request-status")), int(allowed))
                self.assertEqual((state["unresolved"], state["issued"], state["notices"][key]["status"]),
                                 ([key], [], "unknown"))
                if limited:
                    self.assertEqual(state["segment"]["pending"], allowed and n == 1)
        with f.as_role(role), self.assertRaises(Blocked):
            f.read(role)
        with f.as_role(role), self.assertRaises(Blocked):
            f.watch().handle(f.rows[role]["id"])
        f.record(attempt, raw)
        if kind == "conflict":
            with self.assertRaises(Blocked):
                f.watch().recover(key)
        else:
            result = f.watch().recover(key)
            self.assertEqual((result["observed"], result["duplicate"]), (attempt["issued_at"], False))
            self.assertTrue(f.watch().recover(key)["duplicate"])
        # The audit intercepts every permitted query. Neither recovery nor
        # either recipient can query a request independently of that check.
        self.assertNotIn("request-show", f.calls)
        count = 1 if role == "owner" else 2
        self.assertEqual((len(g.events("issue")), len(g.events("submitted")), len(g.sent)), (count,) * 3)

    def test_original_request_requires_a_current_observer_and_route_on_each_read(self):
        with fixture(routes.Routed) as f:
            key, attempt = lost(f, prefix=lambda raw: raw)
            self.interrupt_recovery(f, attempt, f.results["owner"])
            g = f.g
            own, _ = g.workers[f.seat["dispatchId"]]
            with f.as_role("owner"), self.assertRaises(Blocked):
                g.check(900201)
            with patch.dict(own, created_by_run_generation=2), self.assertRaises(Blocked):
                g.check(900202)
            self.assertNotIn("request-show", f.calls)
            self.assertEqual(g.check(900203)["unresolved"], [key])
            self.assertEqual(f.calls.count("request-show"), 1)
            prior, = g.events("request-status")
            self.assertEqual((prior["request"], prior["status"]), ("req_owner", "completed"))
            f.publish(900204, routes.START + 900205)
            self.assertEqual(g.check(900205)["unresolved"], [key])
            self.assertEqual(f.calls.count("request-show"), 1)

            def withdrawn(ctx, name, args, **kw):
                reply = f.invoke(ctx, name, args, **kw)
                if args[1] == "request-show":
                    f.revoke()
                    return routes.response(dict(requestId=args[5], state="pending"))
                return reply

            f.publish(900206, f.until)
            with patch.object(orca, "invoke", side_effect=withdrawn):
                self.assertEqual(g.check(900206)["unresolved"], [key])
            for tick in (900207, 1800200):
                state = g.check(tick)
                self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
            self.assertEqual((f.calls.count("request-show"), g.events("request-status")), (2, [prior]))
            self.assertFalse(g.events("receipt"))

    def test_original_request_cannot_borrow_a_previous_level_or_outlive_a_conflict(self):
        for case in ("request", "message", "destination", "clock"):
            with self.subTest(case=case), fixture(routes.Routed) as f:
                def reply(role, data):
                    if role == "origin" and case == "request":
                        data["mutation"]["requestId"] = "req_owner"
                    if role == "origin" and case == "message":
                        data["message"]["id"] = f.rows["owner"]["id"]
                    if role == "origin" and case == "destination":
                        data["message"]["to_handle"] = f.rows["owner"]["to_handle"]
                    return routes.response(data)

                f.reply = reply
                key, attempt = lost(f, "origin", prefix=lambda raw: raw)
                g = f.g
                n = int(case == "clock")
                self.assertEqual(g.check(1800201)["unresolved"], [key])
                self.assertEqual(f.calls.count("request-show"), n)
                if case == "clock":
                    self.interrupt_recovery(f, attempt, f.results["origin"])
                    f.record(attempt, f.results["origin"], at=g.now)
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    f.record(attempt, f.results["origin"])
                self.assertEqual(g.check(1800202)["unresolved"], [key])
                self.assertEqual((f.calls.count("request-show"), len(g.events("request-status"))), (n, n))
                self.assertEqual((len(g.events("receipt")), len(g.sent)), (1, 2))

    def test_limited_seen_return_moves_the_cursor_but_cannot_settle_an_issue(self):
        with fixture(segment.Limited) as f:
            f.build()
            f.accept()
            f.review(900200, "owner")
            with patch.object(f.r, "reply", side_effect=subprocess.TimeoutExpired("send", 1)):
                key, = f.g.check(900200)["unresolved"]
            attempt, = f.g.events("issue")
            f.r.record(attempt, f.r.results["owner"])
            before = f.watch().segment_status()["cursor"]
            write = goal.append

            def stop(log, action, data, **kw):
                if action == "receipt":
                    raise InterruptedError
                write(log, action, data, **kw)

            with patch.object(goal, "append", side_effect=stop), self.assertRaises(InterruptedError):
                f.watch().recover(key)
            with f.watch().journal(readonly=True) as log:
                self.assertNotIn(key, goal.accounted(log))
                self.assertEqual(log.events[-1]["action"], "return-seen")
                cursor = goal.fingerprint(log.events[-1])
            self.assertNotEqual(cursor, before)
            state = f.g.check(900201)
            self.assertEqual((state["segment"]["cursor"], state["unresolved"]), (cursor, [key]))
            self.assertEqual(f.g.events("check")[-1]["state"]["unresolved"], [key])
            self.assertFalse(f.watch().recover(key)["duplicate"])
            self.assertFalse(f.g.check(1800200)["issued"])
            f.review(1800201, "origin")
            self.assertEqual(f.g.check(1800201)["issued"], ["origin"])
            self.assertEqual(len(f.g.sent), 2)

    def test_direct_send_survives_an_interrupted_write_without_a_different_return(self):
        with fixture(routes.Routed) as f:
            f.h.accept()
            write = goal.append

            def interrupted(log, action, data, **kw):
                write(log, action, data, **kw)
                if action == "return-seen":
                    raise InterruptedError

            with patch.object(goal, "append", side_effect=interrupted), self.assertRaises(InterruptedError):
                f.g.check(900200)
            issued, = f.g.events("issue")
            key = issued["key"]
            self.assertEqual(f.g.check(1800200)["unresolved"], [key])
            self.assertFalse(f.g.events("unknown") or f.g.events("receipt"))
            self.assertNotIn("request-show", f.calls)
            saved = f.results["owner"]
            f.record(issued, wire(dict(frame(saved), queued=True)))
            with self.assertRaises(Blocked):
                f.watch().recover(key)
            f.record(issued, saved)
            self.assertFalse(f.watch().recover(key)["duplicate"])
            self.assertEqual(len(f.g.events("return-seen")), 1)
            self.assertEqual(len(f.g.sent), 1)

    def test_sender_copies_share_facts_but_cannot_lend_each_other_required_fields(self):
        for earlier, later, expected in (
                (dict(ok=False), {}, None), (dict(status="failed"), {}, None),
                (dict(status="sent"), dict(status="accepted"), None),
                (dict(accepted=False), {}, None), (dict(refused=True), {}, None),
                (dict(rejected=True), dict(refused=False), None),
                (dict(error=dict(code="denied")), {}, None),
                (dict(replayed=True), {}, None), (dict(replayed=0), {}, None),
                (dict(delivered_at=STAMP), {}, None), (dict(delivered=True), {}, None),
                (dict(queued=True), dict(queued=False), None),
                (dict(queued=1), dict(queued=True), None),
                (dict(delivery_contract=None), {}, None), (dict(requestId="req_other"), {}, None),
                (dict(id="msg_other"), {}, None), (dict(created_at=STAMP), {}, None),
                (dict(error=None, delivered=False), dict(status="accepted"), False),
                (dict(status="queued"), {}, True), (dict(queued=True), dict(status="accepted"), True)):
            with self.subTest(earlier=earlier, later=later), fixture(routes.Routed) as f:
                key, attempt = lost(f, prefix=b'{"')
                first = frame(f.results["owner"])
                del first["ok"]  # A comparable copy, never a successful command.
                first["result"]["mutation"] = {}
                first["result"]["message"].update(earlier)
                f.record(attempt, wire(first))
                for _ in range(2):
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                self.assertEqual(len(f.g.events("unknown")), 2)
                saved = f.results["owner"]
                f.record(attempt, wire(dict(frame(saved), mutation=later)))
                if expected is None:
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    f.record(attempt, saved)
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    self.assertFalse(f.g.events("receipt"))
                    self.assertEqual(f.g.check(1800200)["unresolved"], [key])
                else:
                    self.assertIs(f.watch().recover(key)["queued"], expected)
                    self.assertEqual(f.g.check(900201)["notices"][key]["status"],
                                     "queued" if expected else "accepted")
                    with f.as_role("owner"):
                        self.assertFalse(f.read("owner")["duplicate"])
                self.assertEqual(len(f.g.sent), 1)
                self.assertNotIn("request-show", f.calls)

    def test_return_switch_during_a_native_read_is_not_a_receipt(self):
        for stage in ("recover", "receive", "handle"):
            with self.subTest(stage=stage), fixture(routes.Routed) as f:
                key, attempt = lost(f)
                packet = frame(f.results["owner"])
                packet["result"]["status"] = "accepted"
                original = wire(packet)
                f.record(attempt, original)
                packet["result"]["status"] = None
                if stage != "recover":
                    f.watch().recover(key)
                if stage == "handle":
                    with f.as_role("owner"):
                        f.read("owner")
                reads = 0

                def replace(ctx, name, args, **kw):
                    nonlocal reads
                    if args[1] == ("dispatch-show" if stage == "recover" else "run-current"):
                        reads += 1
                        if reads == 2:
                            f.record(attempt, wire(packet))
                    return f.invoke(ctx, name, args, **kw)

                with patch.object(orca, "invoke", side_effect=replace), self.assertRaises(Blocked):
                    if stage == "recover":
                        f.watch().recover(key)
                    else:
                        with f.as_role("owner"):
                            if stage == "receive":
                                f.read("owner")
                            else:
                                f.watch().handle(f.rows["owner"]["id"])
                self.assertEqual(reads, 2)
                self.assertFalse(f.g.events(dict(recover="receipt", receive="received", handle="handled")[stage]))
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                f.record(attempt, original)
                self.assertEqual(f.g.check(1800200)["unresolved"], [key])
                self.assertEqual(len(f.g.sent), 1)

    def test_last_identity_read_can_interrupt_but_not_replace_a_verified_return(self):
        for changed in ("same", "conflict", "supplement"):
            with self.subTest(changed=changed), fixture(routes.Routed) as f:
                key, attempt = lost(f, prefix=b'{"ok":')
                packet = frame(f.results["owner"])
                if changed != "supplement":
                    packet["result"]["status"] = "accepted"
                f.record(attempt, wire(packet))
                reads = 0

                def interrupted(ctx, name, args, **kw):
                    nonlocal reads
                    if args[1] == "dispatch-show":
                        reads += 1
                        if reads == 2:
                            raise SystemExit
                    return f.invoke(ctx, name, args, **kw)

                with patch.object(orca, "invoke", side_effect=interrupted), self.assertRaises(SystemExit):
                    f.watch().recover(key)
                self.assertFalse(f.g.events("receipt"))
                if changed != "same":
                    # Even a compatible but substituted full stdout can
                    # constrain the next one, without replacing our pin.
                    for status in (("accepted", None) if changed == "supplement" else ("queued",)):
                        packet["result"]["status"] = status
                        f.record(attempt, wire(packet))
                        with self.assertRaises(Blocked):
                            f.watch().recover(key)
                    f.record(attempt, f.results["owner"])
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                else:
                    self.assertFalse(f.watch().recover(key)["duplicate"])
                state = f.g.check(1800200)
                self.assertEqual(state["unresolved"], [] if changed == "same" else [key])
                self.assertEqual(len(f.g.sent), 2 if changed == "same" else 1)

    def test_a_later_lookup_cannot_replace_a_bound_return(self):
        for change in ("when", "missing", "reversed", "unrelated"):
            with self.subTest(change=change), fixture(routes.Routed) as f:
                key, attempt = lost(f)
                saved = frame(f.results["owner"])
                first = frame(f.results["owner"])
                first["result"]["status"] = None
                if change in ("reversed", "unrelated"):
                    saved["result"]["status"] = "accepted"
                    f.record(attempt, wire(saved))
                    f.watch().recover(key)
                    if change == "unrelated":
                        first["result"]["message"]["body"] = "another question"
                else:
                    f.record(attempt, wire(first))
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                f.g.now += 1
                if change == "when":
                    f.record(attempt, wire(first), at=f.g.now)
                elif change == "missing":
                    # A temporary gap must not discard the next attributable observation.
                    (f.g.root / "proofs" / goal.sha256(wire(first))[7:]).unlink()
                    other = frame(f.results["owner"])
                    other["status"] = "sent"
                    f.record(attempt, wire(other))
                else:
                    f.record(attempt, wire(first))
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                f.h.proof(wire(first))
                f.record(attempt, wire(saved))
                if change == "unrelated":
                    self.assertTrue(f.watch().recover(key)["duplicate"])
                    self.assertEqual(f.g.check(1800200)["issued"], ["origin"])
                    continue
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                state = f.g.check(1800200)
                self.assertEqual((state["unresolved"], state["issued"], len(f.g.sent)), ([key], [], 1))

    def test_lost_send_compares_the_same_observation_across_reopens(self):
        for n, role in enumerate(("owner", "origin"), 1):
            for first, second, conflict in (
                    (dict(ok=True, status=None), "accepted", True),
                    (dict(ok=False, status="failed"), "accepted", True),
                    (dict(ok=True, status=None), None, False)):
                with self.subTest(role=role, first=first, second=second), fixture(routes.Routed) as f:
                    key, attempt = lost(f, role)
                    tick = 900000 * n + 200
                    packet = frame(f.results[role])
                    packet["ok"] = first["ok"]
                    packet["result"]["status"] = first["status"]
                    f.record(attempt, wire(packet))
                    with self.assertRaises(Blocked):
                        f.watch().recover(key)
                    packet = frame(f.results[role])
                    if second is not None:
                        packet["result"]["status"] = second
                    f.record(attempt, wire(packet))
                    for duplicate in (False, True):
                        if conflict:
                            with self.assertRaises(Blocked):
                                f.watch().recover(key)
                        else:
                            self.assertIs(f.watch().recover(key)["duplicate"], duplicate)
                        with f.as_role(role):
                            mid = f.rows[role]["id"]
                            if conflict:
                                with self.assertRaises(Blocked):
                                    f.read(role)
                                with self.assertRaises(Blocked):
                                    f.watch().handle(mid)
                            else:
                                self.assertIs(f.read(role)["duplicate"], duplicate)
                                self.assertIs(f.watch().handle(mid)["duplicate"], duplicate)
                    for at in ((1800199, 1800200) if n == 1 else (tick + 1, tick + 2)):
                        state = f.g.check(at)
                        self.assertEqual(state["unresolved"], [key] if conflict else [])
                        self.assertEqual(state["issued"], ["origin"] if not conflict and at == 1800200 else [])
                    self.assertEqual(len(f.g.sent), n if conflict else 2)
                    self.assertEqual(len(f.g.events("handled")), n - int(conflict))
                    self.assertNotIn("request-show", f.calls)

    def test_recovered_receipt_still_depends_on_its_earlier_send_originals(self):
        for stage in ("receipt", "received", "handled"):
            with self.subTest(stage=stage), fixture(routes.Routed) as f:
                key, attempt = lost(f)
                saved = f.results["owner"]
                packet = frame(saved)
                packet["result"]["status"] = None
                early = wire(packet)
                f.record(attempt, early)
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                f.record(attempt, saved)
                self.assertFalse(f.watch().recover(key)["duplicate"])
                mid = f.rows["owner"]["id"]
                with f.as_role("owner"):
                    if stage != "receipt":
                        f.read("owner")
                    if stage == "handled":
                        f.watch().handle(mid)
                receipt = f.g.events("receipt")
                path = f.g.root / "proofs" / goal.sha256(early)[7:]
                path.unlink()
                with self.assertRaises(Blocked):
                    f.watch().recover(key)
                with f.as_role("owner"):
                    if stage == "handled":
                        self.assertTrue(f.read("owner")["duplicate"])
                        self.assertTrue(f.watch().handle(mid)["duplicate"])
                    else:
                        with self.assertRaises(Blocked):
                            f.read("owner")
                        with self.assertRaises(Blocked):
                            f.watch().handle(mid)
                state = f.g.check(1800200)
                self.assertEqual((state["unresolved"], state["issued"]), ([key], []))
                self.assertEqual(f.g.events("receipt"), receipt)
                f.h.proof(early)
                self.assertTrue(f.watch().recover(key)["duplicate"])
                with f.as_role("owner"):
                    self.assertIs(f.read("owner")["duplicate"], stage != "receipt")
                    self.assertIs(f.watch().handle(mid)["duplicate"], stage == "handled")
                self.assertEqual(f.g.check(1800201)["issued"], ["origin"])
                self.assertEqual(len(f.g.sent), 2)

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
                key, attempt = lost(f)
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
                        row = dict(id="msg_sample1", run_id=p.c["run"], type="question", created_at=routes.second(g.now),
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
                        self.assertFalse(g.events("return-seen"))
                        self.assertEqual(g.events("check")[-1]["state"]["unresolved"], again["unresolved"])
