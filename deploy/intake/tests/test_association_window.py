"""Pure deadline and frame cases. No sockets, processes, platform, orders or custody material."""
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import frame, wire
from intake import goal_link, monitor, oneshot, relay, sighting, site_custody, sources


D = 10001


class Window(unittest.TestCase):
    def test_minimum_is_fixed_in_ms(self):
        for wake, expires, inherited, expected in (
            (None, 11, D, D), (D + 1, 11, D, D), (D - 1, 11, D, D - 1),
            (D, 10, D + 1, 10000), (D, 11, D, D),
        ):
            with self.subTest(wake=wake, expires=expires, inherited=inherited):
                self.assertEqual(relay._driver_window(wake, expires, inherited, linked=True), expected)
        self.assertEqual(relay._driver_window(None, 10, None, linked=False), 10000)
        with self.assertRaises(Blocked):
            relay._driver_window(None, 11, D, linked=False)
        for bad in (None, False, True, 0, -1, 10001.0, "10001"):
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                relay._driver_window(D, 11, bad, linked=True)

    def test_shape_is_selected_before_decoding_the_limit(self):
        old = dict(read="association", order="sample", challenge="example")
        new = dict(old, until=D)
        self.assertNotEqual(fingerprint([old, "sample"]), fingerprint([new, "sample"]))
        self.assertEqual(relay._request_window(old, D, linked=False), D)
        for local in (D - 1, D, D + 1):
            self.assertEqual(relay._request_window(frame(wire(new)), local, linked=True), min(D, local))
        for linked, request in ((True, old), (False, new), (True, dict(new, next_at=D))):
            with self.subTest(linked=linked, request=request), self.assertRaises(Blocked):
                relay._request_window(request, D, linked=linked)
        for bad in (None, True, 0, -1, float(D), str(D)):
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                relay._request_window(dict(new, until=bad), D, linked=True)

    def test_custodian_checks_original_seconds_and_grant_before_open(self):
        ends = [11000, 11, 11, 11]
        self.assertEqual(monitor._custody_window(D, *ends), D)
        for i in range(len(ends)):
            shorter = ends.copy()
            shorter[i] = 10000 if not i else 10
            with self.subTest(i=i), self.assertRaises(Blocked):
                monitor._custody_window(D, *shorter)
            self.assertEqual(monitor._custody_window(D - 1, *shorter), D - 1)

    def test_a_later_seconds_only_event_cannot_hide_reversed_milliseconds(self):
        for at in (D, D + 1):
            site_custody._binding_time(D, 10000, at, 11000)
        for at in (D - 1, 11000):
            with self.subTest(at=at), self.assertRaises(Blocked):
                site_custody._binding_time(D, 10000, at, 11000)

    @patch.object(goal_link, "_watch_commands", lambda: None)
    def test_spent_before_entry_between_reads_or_at_return(self):
        for stage in ("before", "between", "return"):
            for delta in (-1, 0, 1):
                with self.subTest(stage=stage, delta=delta), \
                        patch.object(goal_link.goal, "now_ms", return_value=D - 1) as clock:
                    steps = []
                    if stage == "before":
                        clock.return_value = D + delta
                    try:
                        with goal_link.commands(D), goal_link.association_reads(D + 500):
                            self.assertEqual(goal_link.association_limit(), D)
                            steps.append("first")
                            if stage == "between":
                                clock.return_value = D + delta
                            goal_link.check_read()
                            steps.append("second")
                            if stage == "return":
                                clock.return_value = D + delta
                        steps.append("returned")
                    except Blocked as error:
                        self.assertEqual(error.reason, goal_link.STALE)
                    count = 3 if delta < 0 else {"before": 0, "between": 1, "return": 2}[stage]
                    self.assertEqual(steps, ["first", "second", "returned"][:count])
                    self.assertIsNone(goal_link.association_limit())
                    self.assertIsNone(goal_link.command_limit())
                    goal_link.check_read()  # The live read does not close ordinary archive access.

    def test_encoding_can_spend_the_last_millisecond(self):
        reply = dict(result={"sample": 1})
        for action, query in (("lookup", dict(kind="association", until=D)), ("current", dict(until=D))):
            request = dict(action=action, query=query)
            limit = oneshot._reply_limit(request, reply)
            self.assertEqual(limit, D)
            self.assertIsNone(oneshot._reply_limit(request, dict(result=dict(refused="unavailable"))))
            with self.assertRaises(Blocked):
                oneshot._reply_limit(request, dict(result=dict(refused="unavailable", sample=1)))
            with self.assertRaises(Blocked):
                oneshot._reply_limit(dict(request, query=dict(query, until=None)), reply)
            for data in (request, reply):
                for delta in (-1, 0, 1):
                    with self.subTest(action=action, delta=delta, data=data), \
                            patch.object(goal_link.goal, "now_ms", return_value=D - 1) as clock:
                        def encode(value):
                            clock.return_value = D + delta
                            return wire(value)

                        with patch.object(oneshot, "wire", encode):
                            if delta < 0:
                                packet = oneshot._packet(data, limit)
                                self.assertEqual(packet, struct.pack("!I", len(wire(data))) + wire(data))
                            else:
                                with self.assertRaisesRegex(Blocked, goal_link.STALE):
                                    oneshot._packet(data, limit)
        for action, query in (("lookup", dict(kind="site")), ("current", {})):
            self.assertIsNone(oneshot._reply_limit(dict(action=action, query=query), reply))


class Observations(unittest.TestCase):
    def test_arrival_and_gate_are_not_the_encoding_clock(self):
        for arrival, check in ((-1, -1), (-1, 0), (-1, 1), (0, 0), (1, 1)):
            with self.subTest(arrival=arrival, check=check), \
                    patch.object(goal_link.goal, "now_ms", return_value=D - 1) as clock:
                sender, reader = dict(until=D + 50), dict(until=D, stage="receive")
                with sighting.observe(sender):
                    packet = oneshot._packet(dict(sample="text"), D)
                    sighting.handed()
                self.assertEqual(sender["encoded"]["at"], D - 1)
                self.assertEqual(sender["until"], D)
                self.assertNotIn("received", sender)
                try:
                    with sighting.observe(reader):
                        prefix = sighting.Prefix()
                        prefix.add(packet[:4], complete=False)
                        clock.return_value = D + arrival
                        prefix.add(packet[4:], complete=True)
                        goal_link.check_deadline(D)
                        reader["stage"] = "verify"
                        clock.return_value = D + check
                        goal_link.check_deadline(D)
                except Blocked as error:
                    self.assertEqual(error.reason, goal_link.STALE)
                self.assertEqual(reader["received"]["at"], D + arrival)
                self.assertEqual(reader["checked_at"], D + check)
                self.assertEqual(reader["checked_stage"], "receive" if arrival >= 0 else "verify")
                self.assertEqual("stopped_at" in reader, check >= 0)
                self.assertEqual(reader.get("expired_at"), D + check if check >= 0 else None)
                self.assertTrue(sighting.matches(frame(wire(reader))["received"], packet))
                self.assertFalse(sighting.matches(reader["received"], packet[:-1] + b"x"))

    @patch.object(goal_link.goal, "now_ms", return_value=D - 1)
    def test_only_observed_prefix_even_when_exception_is_later(self, clock):
        packet = oneshot._packet(dict(sample="private-example"), D)
        for size in (0, 1, 2, 4, 7, len(packet) - 1):
            reader = dict(until=D)
            clock.return_value = D - 1
            with self.assertRaises(ValueError), sighting.observe(reader):
                if size:
                    sighting.Prefix().add(packet[:size], complete=False)
                clock.return_value = D + 1
                raise ValueError("sample")
            self.assertEqual(reader["stopped_at"], D + 1)
            self.assertNotIn("expired_at", reader)
            self.assertNotIn("handed_at", reader)
            self.assertNotIn(b"private-example", wire(reader))
            if size:
                seen = reader["received"]
                self.assertEqual(seen["size"], size)
                self.assertEqual(seen["at"], D - 1)
                self.assertFalse(seen["complete"])
                self.assertTrue(sighting.matches(seen, packet[:-1] + b"x"))
                self.assertFalse(sighting.matches(seen, b"x" + packet[1:]))
            else:
                self.assertNotIn("received", reader)

    def test_cutoff_after_encoding_precedes_hand_off(self):
        note = dict(until=D)
        with patch.object(goal_link.goal, "now_ms", side_effect=[D - 1, D, D + 1]), \
                self.assertRaisesRegex(Blocked, goal_link.STALE), sighting.observe(note):
            oneshot._packet(dict(sample=True), D)
        self.assertEqual((note["encoded"]["at"], note["expired_at"], note["stopped_at"]), (D - 1, D, D + 1))
        self.assertNotIn("handed_at", note)
        self.assertNotIn("received", note)

    @patch.object(goal_link.goal, "now_ms", return_value=D - 1)
    def test_only_private_current_keeps_the_original_pair(self, clock):
        key, order = fingerprint("key"), fingerprint("order")
        previous = dict(action="launch", data=dict(value=dict(anchor=order)))
        head = fingerprint(previous)
        remote = dict(side="coordinator", order=order, request=fingerprint("sample"), until=D)
        local = dict(side="monitor", key=key, order=order, head=head, until=D)
        proofs = []
        for owner, action in ((remote, "lookup"), (local, "current"), (local, "current")):
            query = dict(key=key, until=D)
            if owner is remote:
                query["kind"] = "association"
            request = dict(action=action, query=query, sample=len(owner.get("reads", [])))
            if owner is remote:
                local["request"] = fingerprint(request)
            result = dict(sample="example")
            raw = wire(dict(request=fingerprint(request), result=result))
            with sighting.observe(owner), sighting.inquiry(request) as note:
                sighting.encoded(struct.pack("!I", len(wire(request))) + wire(request))
                sighting.Prefix().add(struct.pack("!I", len(raw)) + raw, complete=True)
                sighting.verified(note, wire(request), raw, result)
                if owner is remote:
                    proofs.extend((sha256(wire(request)), sha256(raw)))
                    sighting.check_original(remote, key, proofs[0], wire(request))
                    sighting.check_original(remote, key, proofs[1], raw)
                    with self.assertRaises(Blocked):
                        sighting.check_original(remote, fingerprint("other"), proofs[0], wire(request))
                elif len(owner["reads"]) == 2:
                    clock.return_value = D
                    with self.assertRaises(Blocked):
                        goal_link.check_deadline(D)
            self.assertNotIn("checked_at", owner)
        self.assertNotIn("refused", local["reads"][-1])
        self.assertEqual(local["reads"][-1]["expired_at"], D)
        self.assertNotIn(b"example", wire(remote))
        self.assertNotIn(b"originals", wire(remote))
        self.assertEqual(remote["reads"][0]["request"], local["request"])
        for action in ("stopped", "checkpoint-sample"):
            event = dict(previous=head, action=action, data=dict(value={}, proofs=proofs))
            sighting.review(event, previous, key)  # Legacy absence has no observation to infer.
            saved = frame(wire(local))
            # The late second pair is real evidence. It cannot have produced
            # the coordinator's verified non-refusal, even without a send stamp.
            combined = dict(event, data=dict(event["data"], seen=remote))
            sighting.review(combined, previous, key)
            with self.assertRaisesRegex(Blocked, sighting.LOST):
                sighting.review(frame(wire(combined)), previous, key, saved)
            self.assertEqual(wire(saved), wire(local))
            sighting.review(frame(wire(event)), previous, key, saved)
            saved["reads"][0]["received"]["digest"] = fingerprint("different")
            with self.assertRaises(Blocked):
                sighting.review(event, previous, key, saved)
            saved = frame(wire(local))
            saved["reads"][0]["originals"][1]["result"]["sample"] = "changed"
            with self.assertRaises(Blocked):
                sighting.review(event, previous, key, saved)
            with self.assertRaises(Blocked):
                sighting.review(event, previous, key, dict(local, head=fingerprint("other")))
            with self.assertRaises(Blocked):
                sighting.review(event, dict(previous, action="resume-sample"), key, local)

    @patch.object(goal_link.goal, "now_ms", return_value=D)
    def test_refusal_and_unidentified_prefix_are_distinct(self, _clock):
        key, order = fingerprint("key"), fingerprint("order")
        owner = dict(side="coordinator", until=D, order=order)
        with self.assertRaises(ValueError), sighting.observe(owner):
            sighting.Prefix().add(b"\x00", complete=False)
            raise ValueError("sample")
        event = dict(action="stopped", data=dict(value={}, proofs=[], seen=owner))
        launch = dict(action="launch", data=dict(value=dict(anchor=order)))
        sighting.review(event, launch, key)
        self.assertNotIn("request", owner)
        request = dict(action="lookup", query=dict(key=key, kind="association", until=D))
        result = dict(refused="example")
        with sighting.observe(dict(side="coordinator")), sighting.inquiry(request) as note:
            sighting.verified(note, wire(request), wire(dict(request=fingerprint(request), result=result)), result)
        self.assertEqual(note["envelope_at"], D)
        self.assertTrue(note["refused"])
        self.assertNotIn("expired_at", note)  # No cutoff test was observed on this refusal.
        self.assertNotIn("originals", note)


class LookupEvidence(unittest.TestCase):
    """Already observed values only. No transport or archive access."""
    deadline = 12000
    key, order = fingerprint("sample-key"), fingerprint("sample-order")
    launch = dict(action="launch", data=dict(value=dict(anchor=order)))

    @staticmethod
    def packet(raw):
        return struct.pack("!I", len(raw)) + raw

    def pair(self, action="stopped", *, refused=False, stamps=None):
        until = self.deadline
        query = dict(kind="association", key=self.key, until=until)
        request = dict(action="lookup", query=query)
        if stamps:
            request["at"] = stamps[0]
        result = dict(refused="sample") if refused else dict(association={"sample": 1}, grant=fingerprint("grant"))
        reply = dict(request=fingerprint(request), result=result)
        if stamps:
            reply["at"] = stamps[1]
        originals = wire(request), wire(reply)
        sent, answer = map(self.packet, originals)
        lookup = dict(request=fingerprint(request), until=until, envelope_at=until - 1,
                      proofs=[sha256(raw) for raw in originals],
                      encoded=dict(size=len(sent), digest=sha256(sent), at=until - 1),
                      received=dict(size=len(answer), digest=sha256(answer), at=until - 1, complete=True))
        remote = dict(side="coordinator", order=self.order, request=fingerprint("challenge"),
                      until=until, reads=[lookup])
        event = dict(action=action, previous=fingerprint(self.launch),
                     data=dict(value={}, proofs=sorted(lookup["proofs"]), seen=remote))
        local = dict(side="monitor", key=self.key, head=event["previous"], order=self.order,
                     request=fingerprint(request), until=until, received=dict(lookup["encoded"], complete=True),
                     encoded=dict(at=until - 1, size=len(answer), digest=sha256(answer)))
        if refused:
            lookup["refused"] = True
            local["refused_at"] = until - 1
        return event, local, originals

    def verify(self, event, local, originals):
        sighting.review(event, self.launch, self.key, local)
        for raw in originals:
            sighting.check_original(event["data"]["seen"], self.key, sha256(raw), raw, peer=local)

    def timed_pair(self, *, refused=False):
        event, local, originals = self.pair(refused=refused)
        lookup, = event["data"]["seen"]["reads"]
        lookup["encoded"]["at"] = 11990
        lookup["received"]["at"] = lookup["envelope_at"] = 11998
        local["received"]["at"] = local["decoded_at"] = 11998 if refused else 11990
        local["encoded"]["at"] = local["handed_at"] = 11998
        if refused:
            local["refused_at"] = 11998
        else:
            local["reads"] = []
            for start, end in ((11991, 11992), (11994, 11995)):
                query = dict(key=self.key, until=self.deadline)
                request = dict(action="current", query=query, sample=start)
                reply = dict(request=fingerprint(request), result=dict(sample=start))
                pair = [wire(request), wire(reply)]
                sent, received = map(self.packet, pair)
                local["reads"].append(dict(
                    request=fingerprint(request), until=self.deadline, originals=[request, reply],
                    proofs=[sha256(raw) for raw in pair], envelope_at=end, handed_at=start,
                    encoded=dict(at=start, size=len(sent), digest=sha256(sent)),
                    received=dict(at=end, size=len(received), digest=sha256(received), complete=True)))
        return event, local, originals

    def assert_timing(self, event, local, originals, *, consistent):
        # Permission to retain and the independent decision to confirm are separate.
        raw = wire(dict(event=event, local=local))
        self.assertEqual(tuple(sighting.placement(event, self.launch, self.key, local)), tuple(map(sha256, originals)))
        for data in (dict(event=event, local=local), frame(raw)):
            if consistent:
                self.verify(data["event"], data["local"], originals)
            else:
                with self.assertRaisesRegex(Blocked, sighting.LOST):
                    self.verify(data["event"], data["local"], originals)
            self.assertEqual(wire(data), raw)

    def test_refusal_must_follow_decode_and_precede_its_own_encoding(self):
        for at in (11997, 11998, 11999):
            with self.subTest(encoded=at):
                event, local, originals = self.timed_pair(refused=True)
                local["encoded"]["at"] = at
                self.assert_timing(event, local, originals, consistent=at == 11998)
        event, local, originals = self.timed_pair(refused=True)
        lookup, = event["data"]["seen"]["reads"]
        lookup["checked_at"] = 11990  # Request gate. Refusals have no post-envelope check.
        lookup["stopped_at"] = 11999
        local["handed_at"] = 12001  # The coordinator has already seen the reply.
        self.assert_timing(event, local, originals, consistent=True)
        local["refused_at"] = 11997
        self.assert_timing(event, local, originals, consistent=False)

    def test_current_calls_are_serial_and_finish_before_the_reply(self):
        for change in ("none", "swap", "early", "proofs", "overlap", "gap", "inside", "gate", "late-return"):
            with self.subTest(change=change):
                event, local, originals = self.timed_pair()
                first, second = local["reads"]
                if change == "swap":
                    local["reads"].reverse()
                elif change == "early":
                    local["encoded"]["at"] = 11994
                elif change == "proofs":
                    first["proofs"].reverse()
                elif change == "overlap":
                    first["envelope_at"] = 11995
                elif change == "gap":
                    del first["envelope_at"], second["encoded"]
                    second["handed_at"] = 11991
                elif change == "inside":
                    first["handed_at"] = 11993
                elif change == "gate":
                    second["checked_at"] = 11994
                elif change == "late-return":
                    event["data"]["seen"]["reads"][0]["handed_at"] = 11997
                    local["handed_at"] = 11999
                self.assert_timing(event, local, originals, consistent=change in ("none", "late-return"))

    def test_caller_and_responder_clocks_keep_their_own_directions(self):
        for change in ("none", "decode", "handed", "envelope", "outbound", "type"):
            with self.subTest(change=change):
                event, local, originals = self.timed_pair()
                remote = event["data"]["seen"]
                lookup, = remote["reads"]
                remote["decoded_at"] = 11989
                remote["reply_to"] = fingerprint("outer")
                packet = self.packet(wire(dict(request=remote["reply_to"], association={"sample": 1})))
                remote["encoded"] = dict(at=11999, size=len(packet), digest=sha256(packet))
                if change == "decode":
                    local["decoded_at"] = 11989
                elif change == "handed":
                    local["handed_at"] = 11997
                elif change == "envelope":
                    lookup["envelope_at"] = 11997
                elif change == "outbound":
                    remote["encoded"]["at"] = 11997
                elif change == "type":
                    remote["decoded_at"] = True
                self.assert_timing(event, local, originals, consistent=change == "none")

    def test_fractional_clock_is_invalid_before_and_after_serialization(self):
        event, local, originals = self.timed_pair()
        local["decoded_at"] = 11990.0
        with self.assertRaisesRegex(Blocked, sighting.LOST):
            self.verify(event, local, originals)
        with self.assertRaisesRegex(Blocked, "invalid-json-number"):
            frame(wire(local))

    def test_truncated_reply_only_orders_visible_steps(self):
        event, local, originals = self.timed_pair(refused=True)
        lookup, = event["data"]["seen"]["reads"]
        del lookup["refused"], lookup["envelope_at"], lookup["proofs"]
        event["data"]["proofs"] = []
        prefix = self.packet(originals[1])[:4]
        lookup["received"] = dict(complete=False, size=len(prefix), digest=sha256(prefix), at=12000)
        lookup["checked_at"], lookup["stopped_at"] = 11990, 12001
        self.assert_timing(event, local, (), consistent=True)
        lookup["stopped_at"] = 11999
        self.assert_timing(event, local, (), consistent=False)
        del lookup["received"]
        # The sender's return cannot establish when a caller without bytes stopped.
        lookup["stopped_at"] = 11991
        self.assert_timing(event, local, (), consistent=True)

    def test_interrupted_encoding_and_unidentified_bytes_do_not_imply_delivery(self):
        event, _, _ = self.timed_pair()
        remote = event["data"]["seen"]
        lookup, = remote["reads"]
        del lookup["proofs"], lookup["received"], lookup["envelope_at"]
        event["data"]["proofs"] = []
        lookup.update(checked_at=11989, stopped_at=11991)
        self.assert_timing(event, None, (), consistent=True)
        lookup["stopped_at"] = 11989  # Earlier than the visible encoding.
        self.assert_timing(event, None, (), consistent=False)
        del remote["request"], remote["reads"]
        remote.update(received=dict(at=11998, size=2, digest=sha256(b"\x00\x00"), complete=False),
                      stopped_at=11998)
        self.assert_timing(event, None, (), consistent=True)
        remote["stopped_at"] -= 1
        self.assert_timing(event, None, (), consistent=False)

    def test_reply_gate_and_same_end_with_missing_clocks(self):
        event, local, originals = self.timed_pair()
        local["checked_at"] = 11998
        self.assert_timing(event, local, originals, consistent=True)
        local["checked_at"] = 11997
        self.assert_timing(event, local, originals, consistent=False)
        del local["checked_at"], local["received"], local["reads"][0]["encoded"]
        self.assert_timing(event, local, originals, consistent=True)
        local["decoded_at"] = 11993
        self.assert_timing(event, local, originals, consistent=False)

    def test_expired_before_handoff_does_not_order_a_refusal_as_a_live_reply(self):
        for side in ("caller", "coordinator", "monitor", "refusal"):
            for delta in (-1, 0, 1):
                with self.subTest(side=side, delta=delta):
                    event, local, originals = self.timed_pair(refused=side == "refusal")
                    remote = event["data"]["seen"]
                    if side == "caller":
                        record, = remote["reads"]
                        for name in ("proofs", "received", "envelope_at"):
                            del record[name]
                        event["data"]["proofs"] = []
                        local, originals = None, ()
                    elif side == "coordinator":
                        record = remote
                        record["reply_to"] = fingerprint("outer")
                        packet = self.packet(wire(dict(request=record["reply_to"], association={"sample": 1})))
                        record["encoded"] = dict(size=len(packet), digest=sha256(packet))
                        local = None
                    else:
                        del event["data"]["seen"], local["handed_at"]
                        record, originals = local, ()
                        if side == "refusal":
                            record["refused_at"] = self.deadline
                    record["encoded"]["at"] = self.deadline + delta
                    record.update(checked_at=self.deadline, expired_at=self.deadline, stopped_at=self.deadline + 2)
                    self.assert_timing(event, local, originals,
                                       consistent=delta >= 0 if side == "refusal" else delta <= 0)

    def test_normal_reply_gate_and_in_flight_return(self):
        d = self.deadline
        for side in ("coordinator", "monitor"):
            with self.subTest(side=side):
                event, local, originals = self.timed_pair()
                if side == "coordinator":
                    owner = event["data"]["seen"]
                    owner["reply_to"] = fingerprint("outer")
                    value = dict(request=owner["reply_to"], association={"sample": 1})
                else:
                    owner = local
                    value = frame(originals[1])
                    del owner["handed_at"], event["data"]["seen"]
                    event["data"]["proofs"], originals = [], ()
                with patch.object(goal_link.goal, "now_ms", side_effect=[d - 1, d, d + 2]), \
                        self.assertRaises(sources.Unsent), sighting.observe(owner):
                    oneshot._packet(value, d)
                self.assertNotIn("handed_at", owner)
                self.assert_timing(event, local, originals, consistent=True)
                owner["handed_at"] = d + 1
                self.assert_timing(event, local, originals, consistent=False)
                del owner["expired_at"]
                self.assert_timing(event, local, originals, consistent=False)
                del owner["stopped_at"]
                owner["checked_at"] = d - 1
                self.assert_timing(event, local, originals, consistent=True)

    def test_peer_observed_reply_without_a_local_return(self):
        d = self.deadline
        event, local, originals = self.timed_pair()
        lookup, = event["data"]["seen"]["reads"]
        lookup["received"]["at"] = lookup["envelope_at"] = d + 1
        lookup.update(checked_at=d + 2, expired_at=d + 2, stopped_at=d + 3)
        local["encoded"]["at"] = local["checked_at"] = d - 1
        del local["handed_at"]
        self.assert_timing(event, local, originals, consistent=True)
        local.update(checked_at=d, expired_at=d, stopped_at=d + 2)
        self.assert_timing(event, local, originals, consistent=False)
        for raw in originals:
            sighting.check_original(event["data"]["seen"], self.key, sha256(raw), raw, peer=local)
        # A verified reply remains evidence even if its receive clock is missing.
        del lookup["received"]
        self.assert_timing(event, local, originals, consistent=False)
        for field in ("proofs", "envelope_at", "checked_at", "expired_at"):
            del lookup[field]
        event["data"]["proofs"] = []
        self.assert_timing(event, local, (), consistent=True)
        prefix = self.packet(originals[1])[:2]
        lookup["received"] = dict(size=len(prefix), digest=sha256(prefix), at=d + 1, complete=False)
        self.assert_timing(event, local, (), consistent=False)
        del local["expired_at"]
        local["checked_at"] = d - 1
        self.assert_timing(event, local, (), consistent=True)
        del local["checked_at"]
        local["encoded"]["at"] = d
        self.assert_timing(event, local, (), consistent=False)

    def test_passing_check_before_encoding_is_not_a_send_gate(self):
        event, local, originals = self.timed_pair()
        del local["handed_at"]
        local["checked_at"] = local["encoded"]["at"] - 1
        local["stopped_at"] = self.deadline
        self.assert_timing(event, local, originals, consistent=False)
        del event["data"]["seen"]
        event["data"]["proofs"] = []
        # No witness of a send. The interruption can precede the final gate.
        self.assert_timing(event, local, (), consistent=True)

    def test_late_refusal_has_no_gate_after_the_envelope(self):
        d = self.deadline
        event, local, originals = self.timed_pair(refused=True)
        local.update(checked_at=d, expired_at=d, refused_at=d, handed_at=d + 2)
        local["encoded"]["at"] = d + 1
        lookup, = event["data"]["seen"]["reads"]
        lookup["received"]["at"] = lookup["envelope_at"] = d + 1
        lookup["handed_at"] = lookup["checked_at"] = lookup["encoded"]["at"]
        self.assert_timing(event, local, originals, consistent=True)
        lookup["checked_at"] += 1
        self.assert_timing(event, local, originals, consistent=False)
        lookup["checked_at"] = d
        self.assert_timing(event, local, originals, consistent=False)

    def test_only_the_send_gate_precedes_the_peers_receipt(self):
        for delta in (-1, 0, 1):
            with self.subTest(delta=delta, side="request"):
                event, local, originals = self.timed_pair(refused=True)
                lookup, = event["data"]["seen"]["reads"]
                local["received"]["at"] = local["decoded_at"] = 11994
                lookup.update(checked_at=11994 + delta, handed_at=11996)
                self.assert_timing(event, local, originals, consistent=delta <= 0)
            with self.subTest(delta=delta, side="reply"):
                event, local, originals = self.timed_pair()
                lookup, = event["data"]["seen"]["reads"]
                lookup["checked_at"] = 11999  # Post-envelope check on a non-refusal.
                local["encoded"]["at"] = 11996
                local.update(checked_at=11998 + delta, handed_at=12001)
                self.assert_timing(event, local, originals, consistent=delta <= 0)

    def test_interrupted_inquiry_has_no_gate_between_send_return_and_verification(self):
        for action in ("stopped", "checkpoint-sample"):
            for side in ("lookup", "current"):
                for at, stopped, ok in ((11992, True, True), (11993, True, False), (11996, True, False),
                                        (11997, True, True), (11993, False, False), (11997, False, True)):
                    with self.subTest(action=action, side=side, at=at, stopped=stopped):
                        event, local, originals = self.timed_pair()
                        event["action"] = action
                        if side == "lookup":
                            read, = event["data"]["seen"]["reads"]
                            local = None
                        else:
                            event["data"] = dict(value={}, proofs=[])
                            del local["encoded"], local["handed_at"]
                            read = local["reads"].pop()
                            local["reads"] = [read]
                            originals = ()
                        read["encoded"]["at"], read["handed_at"] = 11991, 11992
                        read["received"]["at"], read["envelope_at"] = 11996, 11997
                        read["checked_at"] = at
                        if stopped:
                            read["stopped_at"] = 11998
                        self.assert_timing(event, local, originals, consistent=ok)

    def test_terminal_check_records_one_gate_sample_and_a_separate_exit(self):
        d = self.deadline
        for side in ("lookup", "current", "request", "coordinator", "monitor"):
            for check in (None, d - 1, d, d + 1, d + 3):
                with self.subTest(side=side, check=check):
                    event, local, originals = self.timed_pair()
                    remote = event["data"]["seen"]
                    read, = remote["reads"]
                    if side in ("current", "monitor"):
                        event["data"] = dict(value={}, proofs=[])
                        originals = ()
                        del local["handed_at"]
                        if side == "monitor":
                            read = local
                        else:
                            del local["encoded"]
                            read = local["reads"][-1]
                    elif side == "request":
                        local, originals = None, ()
                        event["data"]["proofs"] = []
                        del read["proofs"], read["received"], read["envelope_at"]
                    elif side == "coordinator":
                        local = None
                        read = remote
                        read["reply_to"] = fingerprint("outer")
                        packet = self.packet(wire(dict(request=read["reply_to"], association={"sample": 1})))
                        read["encoded"] = dict(size=len(packet), digest=sha256(packet), at=d - 1)
                    read.update(expired_at=d, stopped_at=d + 2)
                    if check is not None:
                        read["checked_at"] = check
                    self.assert_timing(event, local, originals, consistent=check in (None, d))

    def test_monitor_may_recheck_an_error_between_currents(self):
        event, local, _ = self.timed_pair()
        event["data"] = dict(value={}, proofs=[])
        local["reads"].pop()
        local["reads"][0]["checked_at"] = 11992
        local.update(expired_at=12000, checked_at=12001, refused_at=12002, handed_at=12004)
        reply = wire(dict(request=local["request"], result=dict(refused="sample")))
        packet = self.packet(reply)
        local["encoded"] = dict(at=12003, size=len(packet), digest=sha256(packet))
        self.assert_timing(event, local, (), consistent=True)
        local["checked_at"] = 12003
        self.assert_timing(event, local, (), consistent=False)

    def test_direct_monitor_expiry_outside_the_recompile(self):
        for before_first in (True, False):
            with self.subTest(before_first=before_first):
                event, local, _ = self.timed_pair()
                event["data"] = dict(value={}, proofs=[])
                del local["encoded"]
                if before_first:
                    del local["reads"]
                local.update(expired_at=12000, checked_at=12000, refused_at=12002, handed_at=12004)
                self.assert_timing(event, local, (), consistent=True)
                local["checked_at"] = 12001
                self.assert_timing(event, local, (), consistent=False)

    def test_request_seconds_before_encoding_and_missing_steps(self):
        for action in ("stopped", "checkpoint-sample"):
            for step in ("encoded", "checked_at", "handed_at", "peer"):
                for at in (10998, 11000, 11002):
                    with self.subTest(action=action, step=step, at=at):
                        event, local, originals = self.pair(action, refused=True, stamps=(11, 11))
                        read, = event["data"]["seen"]["reads"]
                        del read["encoded"]
                        if step == "encoded":
                            read["encoded"] = dict(at=at, size=local["received"]["size"],
                                                   digest=local["received"]["digest"])
                            read["handed_at"] = read["checked_at"] = 11002
                        elif step == "peer":
                            local["received"]["at"] = at
                        else:
                            read[step] = at
                        self.assert_timing(event, local, originals, consistent=at >= 11000)

    def test_reply_seconds_before_refusal_or_success_and_receipt(self):
        for refused in (False, True):
            for step in ("encoded", "no-encoding", "receipt", "verify"):
                for at in (10998, 11000, 11002):
                    with self.subTest(refused=refused, step=step, at=at):
                        event, local, originals = self.pair(refused=refused, stamps=(10, 11))
                        read, = event["data"]["seen"]["reads"]
                        read["encoded"]["at"] = 10980
                        local["received"]["at"] = local["decoded_at"] = 10983
                        read["received"]["at"], read["envelope_at"] = 11006, 11007
                        local["handed_at"] = 12001
                        if step == "encoded":
                            local["encoded"]["at"] = at
                        else:
                            del local["encoded"]
                        if step in ("receipt", "verify"):
                            local.pop("refused_at", None)
                            if step == "receipt":
                                read["received"]["at"] = at
                            else:
                                del read["received"]
                                read["envelope_at"] = at
                        elif refused:
                            local["refused_at"] = at
                        else:
                            local["checked_at"] = at
                        self.assert_timing(event, local, originals, consistent=at >= 11000)

    def test_reply_can_be_generated_before_request_send_returns(self):
        event, local, originals = self.pair(stamps=(10, 10))
        read, = event["data"]["seen"]["reads"]
        read["encoded"]["at"] = 10980
        read["handed_at"] = 11002
        local["received"]["at"] = local["decoded_at"] = 10983
        local["encoded"]["at"] = 11000
        local["handed_at"] = 12001
        self.assert_timing(event, local, originals, consistent=True)
        # Handling this request, unlike returning from sendall, precedes reply generation.
        local["decoded_at"] = 11000
        self.assert_timing(event, local, originals, consistent=False)

    def clocked_read(self, side, stamps, *, refused=False):
        event, local, originals = self.pair(refused=refused, stamps=stamps)
        if side == "lookup":
            owner = event["data"]["seen"]
            read, = owner["reads"]
            del read["encoded"], read["received"], read["envelope_at"]
            return event, None, originals, owner, read
        request = dict(action="current", query=dict(key=self.key, until=self.deadline), at=stamps[0])
        reply = dict(frame(originals[1]), request=fingerprint(request))
        read = dict(until=self.deadline, request=fingerprint(request), originals=[request, reply],
                    proofs=[sha256(wire(item)) for item in (request, reply)])
        if refused:
            read["refused"] = True
        event["data"] = dict(value={}, proofs=[])
        local = {k: local[k] for k in ("side", "key", "head", "order", "request", "until")}
        local["reads"] = [read]
        return event, local, (), local, read

    def assert_clock_pair(self, note, pair, *, consistent):
        original = wire(note)
        for data in (note, frame(original)):
            for first, last in (pair, pair[::-1]):
                seconds = {}
                sighting._check_original(data, self.key, sha256(first), first, seconds)
                if consistent:
                    sighting._check_original(data, self.key, sha256(last), last, seconds)
                else:
                    with self.assertRaisesRegex(Blocked, sighting.LOST):
                        sighting._check_original(data, self.key, sha256(last), last, seconds)
                self.assertEqual(wire(data), original)

    def test_original_seconds_join_in_both_digest_orders_without_other_clocks(self):
        for side in ("lookup", "current"):
            for stamps in ((10, 11), (11, 10), (11, 11)):
                with self.subTest(side=side, stamps=stamps):
                    event, local, originals, note, read = self.clocked_read(side, stamps)
                    ok = stamps[0] <= stamps[1]
                    # The lookup originals are separate from the retained event.
                    self.assert_timing(event, local, originals, consistent=ok or side == "lookup")
                    pair = originals or tuple(map(wire, read["originals"]))
                    self.assert_clock_pair(note, pair, consistent=ok)

    def test_gate_must_fit_one_site_with_all_surviving_clocks(self):
        for side in ("lookup", "current"):
            for at in (10995, 10997, 11000):
                with self.subTest(side=side, gate=at):
                    event, local, originals, _, read = self.clocked_read(side, (10, 11))
                    read.update(handed_at=10995, checked_at=at, stopped_at=11001)
                    self.assert_timing(event, local, originals, consistent=at != 10997)
            for refused in (True, False):
                for at in (10999, 11000):
                    with self.subTest(side=side, refused=refused, parent_gate=at):
                        event, local, originals, note, _ = self.clocked_read(side, (10, 11), refused=refused)
                        note["checked_at"] = at
                        note["stopped_at" if refused else "handed_at"] = 11003
                        self.assert_timing(event, local, originals, consistent=refused == (at < 11000))

    def test_an_interrupted_parent_cannot_switch_gates_between_proofs(self):
        for side in ("lookup", "current"):
            for at in (9999, 10000, 11000):
                with self.subTest(side=side, at=at):
                    event, local, originals, note, _ = self.clocked_read(side, (9, 11))
                    note.update(checked_at=at, stopped_at=11002)
                    ok = at != 10000
                    self.assert_timing(event, local, originals, consistent=ok or side == "lookup")
                    if side == "lookup":
                        self.assert_clock_pair(note, originals, consistent=ok)

    def test_current_seconds_bound_verified_and_partial_lookup_observations(self):
        for step in ("request", "reply", "prefix", "unseen"):
            for at in (10999, 11000):
                with self.subTest(step=step, at=at):
                    event, _, originals = self.pair(stamps=(10, 11))
                    lookup, = event["data"]["seen"]["reads"]
                    lookup["encoded"]["at"] = at if step == "request" else 10990
                    stamps = (10, 11) if step == "request" else (11, 11)
                    _, local, _, _, _ = self.clocked_read("current", stamps)
                    local["request"] = lookup["request"]
                    if step in ("prefix", "unseen"):
                        event["data"]["proofs"] = []
                        del lookup["proofs"], lookup["envelope_at"], lookup["received"]
                        lookup["stopped_at"] = at
                        if step == "prefix":
                            header = self.packet(originals[1])[:2]
                            lookup["received"] = dict(at=at, size=2, digest=sha256(header), complete=False)
                        originals = ()
                    elif step == "reply":
                        lookup["received"]["at"] = lookup["envelope_at"] = at
                    ok = at < 11000 if step == "request" else at >= 11000 or step == "unseen"
                    self.assert_timing(event, local, originals, consistent=ok)

    def test_refusal_can_be_sampled_after_expiry_but_not_a_live_reply(self):
        for side in ("lookup", "current"):
            for refused in (True, False):
                for sec in (11, 12, 13):
                    with self.subTest(side=side, refused=refused, sec=sec):
                        event, local, originals, _, read = self.clocked_read(side, (11, sec), refused=refused)
                        read["envelope_at"] = read["stopped_at"] = 13001
                        self.assert_timing(event, local, originals, consistent=refused or sec == 11)

    def test_reply_order_survives_missing_clocks(self):
        for refused in (False, True):
            for missing in ((), ("received",), ("envelope_at",), ("received", "envelope_at")):
                for at in (11997, 11998, 11999):
                    with self.subTest(refused=refused, missing=missing, at=at):
                        event, local, originals = self.timed_pair(refused=refused)
                        lookup, = event["data"]["seen"]["reads"]
                        if refused:
                            local["received"]["at"] = local["decoded_at"] = local["refused_at"] = 11997
                        local.update(handed_at=12001)
                        local["encoded"]["at"] = at
                        for name in missing:
                            del lookup[name]
                        self.assert_timing(event, local, originals, consistent=len(missing) == 2 or at <= 11998)
                        # A timing conflict does not change either original.
                        for raw in originals:
                            sighting.check_original(event["data"]["seen"], self.key, sha256(raw), raw, peer=local)
        for at in (11997, 11998, 11999):
            for received in (True, False):
                with self.subTest(refused_at=at, received=received):
                    event, local, originals = self.timed_pair(refused=True)
                    lookup, = event["data"]["seen"]["reads"]
                    if not received:
                        del lookup["received"]
                    del local["encoded"]
                    local["received"]["at"] = local["decoded_at"] = 11997
                    local.update(refused_at=at, handed_at=12001)
                    self.assert_timing(event, local, originals, consistent=at <= 11998)

    def test_peer_clocks_bound_both_possible_gates_without_claiming_a_send_return(self):
        for at in (11990, 11991, 11997, 11998):
            with self.subTest(at=at):
                event, local, originals = self.timed_pair()
                lookup, = event["data"]["seen"]["reads"]
                del lookup["received"], lookup["envelope_at"], local["handed_at"]
                lookup.update(checked_at=at, stopped_at=11999)
                self.assert_timing(event, local, originals, consistent=at in (11990, 11998))

    def test_monitor_exit_only_bounds_the_request(self):
        for clock in ("handed_at", "stopped_at"):
            for at in (11989, 11990, 11998, 12001):
                with self.subTest(clock=clock, at=at):
                    event, local, originals = self.timed_pair()
                    for name in ("received", "decoded_at", "reads", "encoded", "handed_at"):
                        del local[name]
                    local[clock] = at
                    # The monitor recognized this request. Its final local
                    # clock may be later than receipt of the actual reply.
                    self.assert_timing(event, local, originals, consistent=at >= 11990)
                    lookup, = event["data"]["seen"]["reads"]
                    lookup.update(checked_at=11991, stopped_at=11999)
                    self.assert_timing(event, local, originals, consistent=at >= 11991)

    def test_peer_clocks_do_not_supply_a_missing_deadline(self):
        event, local, originals = self.timed_pair(refused=True)
        del local["until"]
        self.assert_timing(event, local, originals, consistent=False)

    def test_refusal_prefix_and_unseen_reply_have_different_bounds(self):
        event, local, originals = self.timed_pair(refused=True)
        lookup, = event["data"]["seen"]["reads"]
        event["data"]["proofs"] = []
        del local["encoded"], lookup["proofs"], lookup["refused"], lookup["envelope_at"]
        prefix = self.packet(originals[1])[:2]
        for at in (11997, 11998, 11999):
            with self.subTest(at=at):
                lookup["received"] = dict(at=at, size=2, complete=False, digest=sha256(prefix))
                lookup["stopped_at"] = at
                self.assert_timing(event, local, (), consistent=at >= local["refused_at"])
                del lookup["received"]
                self.assert_timing(event, local, (), consistent=True)

    def test_outer_check_cannot_run_inside_an_inquiry(self):
        for at in (11992, 11994, 11995, 11996, 11997, 11998):
            with self.subTest(at=at):
                event, local, _ = self.timed_pair()
                event["data"] = dict(value={}, proofs=[])
                del local["encoded"], local["handed_at"]
                second = local["reads"][-1]
                second["received"]["at"] = second["envelope_at"] = 11997
                local.update(checked_at=at, stopped_at=11999)
                self.assert_timing(event, local, (), consistent=at in (11992, 11994, 11997, 11998))
                second["stopped_at"] = 11997
                self.assert_timing(event, local, (), consistent=at in (11992, 11994))

    def test_failed_before_request_send_vs_after_verification(self):
        d = self.deadline
        for side in ("lookup", "current"):
            with self.subTest(side=side):
                event, local, _ = self.timed_pair()
                event["data"]["proofs"] = []
                if side == "lookup":
                    read, = event["data"]["seen"]["reads"]
                    peer, local = local, None
                else:
                    del event["data"]["seen"]
                    read = local["reads"][-1]
                    del read["originals"]
                    local.update(refused_at=d + 4, handed_at=d + 6)
                    reply = wire(dict(request=local["request"], result=dict(refused="sample")))
                    local["encoded"] = dict(at=d + 5, size=len(self.packet(reply)), digest=sha256(self.packet(reply)))
                for name in ("received", "envelope_at", "proofs"):
                    del read[name]
                read.pop("handed_at", None)
                read.update(checked_at=d, expired_at=d, stopped_at=d + 2)
                self.assert_timing(event, local, (), consistent=True)
                if side == "lookup":
                    self.assert_timing(event, peer, (), consistent=False)
                    read.update(checked_at=read["encoded"]["at"] - 1)
                    del read["expired_at"]
                    self.assert_timing(event, peer, (), consistent=False)
                    self.assert_timing(event, None, (), consistent=True)
                    read.update(checked_at=d, expired_at=d)
                read["handed_at"] = d
                self.assert_timing(event, local, (), consistent=False)
                del read["handed_at"]
                read["received"] = dict(at=d, complete=False, size=2, digest=sha256(b"\x00\x00"))
                self.assert_timing(event, local, (), consistent=False)
                del read["expired_at"]
                read["checked_at"] = d - 1
                self.assert_timing(event, local, (), consistent=True)

    def test_only_a_returned_current_can_precede_another(self):
        d = self.deadline
        for change in ("last", "extra", "checked", "stop", "partial", "second", "equal"):
            with self.subTest(change=change):
                event, local, _ = self.pair(refused=True)
                del event["data"]["seen"]
                event["data"]["proofs"] = []
                local["received"]["at"] = local["decoded_at"] = d - 10
                local.update(refused_at=d + 4, handed_at=d + 6)
                local["encoded"]["at"] = d + 5
                first, second = self.timed_pair()[1]["reads"]
                local["reads"] = [first, second]
                first["encoded"]["at"] = first["handed_at"] = d - 3
                first["received"]["at"] = first["envelope_at"] = first["checked_at"] = d - 2
                second["encoded"]["at"] = second["handed_at"] = d - 1
                second["received"]["at"] = second["envelope_at"] = d - 1
                if change in ("last", "extra", "checked"):
                    first["checked_at"] = d
                    if change != "checked":
                        first.update(expired_at=d, stopped_at=d + 1)
                    if change == "last":
                        local["reads"].pop()
                    else:
                        for name in ("received", "envelope_at", "proofs", "originals", "handed_at"):
                            del second[name]
                        second["encoded"]["at"] = d + 2
                        second.update(checked_at=d + 2, expired_at=d + 2, stopped_at=d + 3)
                elif change == "stop":
                    first["stopped_at"] = d - 2
                elif change == "partial":
                    del first["proofs"], first["envelope_at"], first["originals"], first["checked_at"]
                    first["received"] = dict(at=d - 2, complete=False, size=2, digest=sha256(b"\x00\x00"))
                elif change == "second":
                    second.update(checked_at=d, expired_at=d, stopped_at=d + 1)
                else:
                    second["encoded"]["at"] = second["handed_at"] = d - 2
                    second["received"]["at"] = second["envelope_at"] = d - 2
                self.assert_timing(event, local, (), consistent=change in ("last", "second", "equal"))

    def test_stopped_lookup_and_current_cannot_feed_a_normal_answer(self):
        for action in ("stopped", "checkpoint-sample"):
            for side in ("lookup", "current"):
                with self.subTest(action=action, side=side):
                    event, local, originals = self.timed_pair()
                    event["action"] = action
                    remote = event["data"]["seen"]
                    if side == "lookup":
                        remote["reply_to"] = fingerprint("outer")
                        read, = remote["reads"]
                    else:
                        read = local["reads"][-1]
                    self.assert_timing(event, local, originals, consistent=True)
                    read["stopped_at"] = read["envelope_at"]
                    self.assert_timing(event, local, originals, consistent=False)

    def test_correlate_both_ends_without_losing_either(self):
        for action in ("stopped", "checkpoint-sample"):
            for refused in (True, False):
                self.verify(*self.pair(action, refused=refused))
            for change in ("request", "received", "encoded", "until", "refused_at", "refused",
                           "missing", "twice", "partial", "size", "reversed", "shortened"):
                with self.subTest(action=action, change=change):
                    event, local, originals = self.pair(action)
                    reads = event["data"]["seen"]["reads"]
                    if change in ("encoded", "received"):
                        local[change]["digest"] = fingerprint("changed")
                    elif change == "missing":
                        event["data"]["proofs"].pop()
                    elif change == "twice":
                        reads.append(reads[0])
                    elif change == "refused":
                        reads[0]["refused"] = True
                    elif change == "partial":
                        reads[0]["received"]["complete"] = False
                    elif change == "size":
                        local["received"]["size"] -= 1
                    elif change == "reversed":
                        local["received"]["at"] -= 1
                    elif change == "shortened":
                        reads[0]["until"] -= 1
                    else:
                        local[change] = fingerprint("changed") if change == "request" else self.deadline + 1
                    before = wire([event, local])
                    sighting.placement(event, self.launch, self.key, local)
                    with self.assertRaises(Blocked):
                        self.verify(event, local, originals)
                    self.assertEqual(wire([event, local]), before)

    def test_agreeing_notes_still_need_the_held_originals(self):
        for change in ("request", "response", "refusal", "concealed", "limit", "outer"):
            with self.subTest(change=change):
                event, local, originals = self.pair(refused=change == "concealed")
                remote = event["data"]["seen"]
                lookup, = remote["reads"]
                if change == "request":
                    del lookup["encoded"]  # Only the other end bears a packet digest.
                    local["received"]["digest"] = fingerprint("changed")
                elif change == "response":
                    del lookup["received"]
                    local["encoded"]["digest"] = fingerprint("changed")
                elif change == "refusal":
                    lookup["refused"], local["refused_at"] = True, self.deadline
                    # This also reverses the refusal and encoding. Isolate the
                    # original-value disagreement with a consistent clock next.
                    self.assert_timing(event, local, originals, consistent=False)
                    local["refused_at"] = local["encoded"]["at"]
                elif change == "concealed":
                    del lookup["refused"], local["refused_at"]
                elif change == "limit":
                    remote["until"] = lookup["until"] = local["until"] = self.deadline - 1
                    # Encoding exactly at the shortened cutoff already prevents
                    # this exchange. Also isolate the mismatch with the raw query.
                    self.assert_timing(event, local, originals, consistent=False)
                    lookup["encoded"]["at"] = local["received"]["at"] = self.deadline - 2
                    local["encoded"]["at"] = self.deadline - 2
                else:
                    remote["reply_to"] = fingerprint("outer")
                    packet = self.packet(wire(dict(request=remote["reply_to"], association={"sample": 1})))
                    remote["encoded"] = dict(at=self.deadline - 1, size=len(packet), digest=sha256(packet))
                    self.verify(event, local, originals)
                    remote["encoded"]["digest"] = fingerprint("changed")
                sighting.review(event, self.launch, self.key, local)
                with self.assertRaises(Blocked):
                    self.verify(event, local, originals)

    def test_legacy_and_one_sided_notes_stay_read_only(self):
        event, local, originals = self.pair()
        before = wire(event)
        self.verify(event, None, originals)
        self.assertEqual(wire(event), before)
        del event["data"]["seen"]
        before = wire([event, local])
        for peer in (local, None):
            sighting.review(event, self.launch, self.key, peer)
        self.assertEqual(wire([event, local]), before)
        for change in ("head", "key", "order"):
            with self.subTest(change=change), self.assertRaises(Blocked):
                sighting.placement(event, self.launch, self.key, dict(local, **{change: fingerprint("other")}))

    def test_current_is_private_and_cannot_turn_a_verified_refusal_into_success(self):
        request = dict(action="current", query=dict(key=self.key, until=self.deadline))
        result = dict(refused="sample")
        reply = dict(request=fingerprint(request), result=result)
        event, local, originals = self.pair(refused=True)
        with patch.object(goal_link.goal, "now_ms", return_value=self.deadline - 1), \
                sighting.observe(local), sighting.inquiry(request) as current:
            sighting.verified(current, wire(request), wire(reply), result)
        self.verify(event, local, originals)
        self.assertNotIn(b"originals", wire(event))
        current["originals"][1]["result"]["refused"] = "different"
        with self.assertRaises(Blocked):
            self.verify(event, local, originals)
        current["originals"][1]["result"]["refused"] = "sample"
        del current["refused"]
        with self.assertRaises(Blocked):
            self.verify(event, local, originals)
        current["refused"] = True
        current["until"] += 1
        with self.assertRaises(Blocked):
            self.verify(event, local, originals)
        current["until"] -= 1
        event, other, originals = self.pair()
        other["reads"] = [current]
        with self.assertRaises(Blocked):
            self.verify(event, other, originals)

    def test_refusal_does_not_make_a_partial_reply_complete(self):
        for size in (0, 2, 4, -1):
            event, local, originals = self.pair(refused=True)
            lookup, = event["data"]["seen"]["reads"]
            del lookup["refused"], lookup["envelope_at"], lookup["proofs"], lookup["received"]
            event["data"]["proofs"] = []
            packet = self.packet(originals[1])
            with patch.object(goal_link.goal, "now_ms", return_value=self.deadline), sighting.observe(lookup):
                if size:
                    sighting.Prefix().add(packet[:size], complete=False)
            self.verify(event, local, ())
            self.assertNotIn("refused", lookup)
            if size:
                received = lookup["received"]
                self.assertTrue(sighting.matches(received, packet[:-1] + b"x"))
                self.assertFalse(sighting.matches(received, b"x" + packet[1:]))
                if 0 < size <= 4:
                    received["digest"] = fingerprint("changed")
                    with self.assertRaises(Blocked):
                        self.verify(event, local, ())
            else:
                self.assertNotIn("received", lookup)

    def test_record_late_evidence_separately_from_eligibility(self):
        for arrival, check in ((-1, -1), (-1, 0), (0, 0), (1, 1)):
            with self.subTest(arrival=arrival, check=check):
                event, local, originals = self.pair()
                read, = event["data"]["seen"]["reads"]
                read["received"]["at"] = self.deadline + arrival
                read["envelope_at"] = self.deadline + check
                with patch.object(goal_link.goal, "now_ms", return_value=self.deadline + check):
                    if check >= 0:
                        with self.assertRaises(Blocked), sighting.observe(read):
                            goal_link.check_deadline(self.deadline)
                    else:
                        with sighting.observe(read):
                            goal_link.check_deadline(self.deadline)
                self.verify(event, local, originals)
                self.assertEqual(local["encoded"]["at"], self.deadline - 1)
                self.assertEqual(read["received"]["at"], self.deadline + arrival)
                self.assertEqual(read["checked_at"], self.deadline + check)
                self.assertEqual("expired_at" in read, check >= 0)
