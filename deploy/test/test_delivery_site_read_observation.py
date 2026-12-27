"""Pure-value checks at the driver's protected request and membership reads."""
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_delivery_site_read_sequence as sequence
from delivery_support import sha
from delivery import site_control as control, site_window
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import wire


class ObservationReads(unittest.TestCase):
    limits = ((123, 223), (223, 123), (123, 123))

    def setUp(self):
        f = self.f = sequence.ReadSequence()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.ctx, self.epoch = f.ctx, f.epoch
        self.ctx.config = dict(run="run_example", generation=1)
        self.ctx.policy = dict(expires_at=f.second + 1)
        self.ctx.active = lambda at: self.assertEqual(at, f.second)
        names = "commission inspector oracle anchor promoted field requirement previous"
        source = dict(commit="a"*40, tree="b"*40, tool=sha("tool"), criteria=sha("criteria"))
        self.frame = dict(version=1, order=self.ctx.anchor, source=source, **{k: sha(k) for k in names.split()})
        self.frame["binding"] = sha256(wire(self.frame))
        f.patch(control, "os", new=NS(getpid=lambda: 7, getppid=lambda: 6))
        f.patch(control, "Path", return_value=NS(resolve=lambda **_: f.take("locate", Path("/example"))))
        f.patch(control, "archive_for", side_effect=lambda _: (self.archive, self.frame))
        f.patch(control, "verify_intake", return_value=None)
        f.patch(control, "raw_file", side_effect=self.raw)
        self.acquire = f.patch(control, "acquire", side_effect=AssertionError)
        f.stack.enter_context(patch.dict(sys.modules, {
            "intake.sources": NS(fact=self.protected), "intake.sighting": NS(matches=self.matches)}))

    def raw(self, path):
        if path.name == "head":
            return self.f.take("head", self.log.head.encode())
        self.assertEqual(path, self.ctx.root / "ready.json")
        return self.f.take("ready", self.ready)

    def protected(self, root, name, reason):
        self.assertEqual((root, reason), (Path("/example/ae-delivery"), control.UNAVAILABLE))
        if name == "member-7":
            return self.f.take("member", self.member)
        self.assertEqual(name, "request-" + self.note["request"][7:])
        if self.missing:
            self.f.take("request", None)
            raise Blocked("original-unavailable")
        return self.f.take("request", self.request)

    def matches(self, got, packet):
        self.f.take("compare", None)
        return got == dict(at=self.epoch+103, size=len(packet), digest=sha256(packet), complete=True)

    def prefix(self, member, mandate, *, mode="accept", wake=350):
        """Supply the already observed frame. There is no association call or real journal."""
        ctx, t = self.ctx, self.epoch
        self.f.begin(member, mandate)
        for attr in ("site_member", "site_mandate_until", "site_receipt"):
            vars(ctx).pop(attr, None)
        self.missing = False
        self.archive = dict(held=dict(key=sha("key")), bound=dict(at=t-1000),
                            mandate=dict(driver=sha("domain"), at=t-2000, through=t+mandate))
        self.log = NS(events=[], head=sha("location"))

        def add(action, **data):
            event = dict(action=action, previous=self.log.head, at=self.f.second, data=data)
            self.log.events.append(event)
            self.log.head = fingerprint(event)

        add("open", order=ctx.anchor, grant=ctx.grant, site=True, repo=sha("repo"),
            home=sha("home"), location=sha("root"))
        self.ready = wire(dict(driver=self.log.head))
        # The original holder may have expired before an independent reader reopens.
        self.member = holder = dict(
            pid=7, parent=6, role="driver", pin=fingerprint(self.archive), domain=sha("domain"),
            access=sha("access"), endpoint=sha("endpoint"), at=t+99, previous=self.log.head,
            through=t+(member if mode == "accept" else 112), mode="accept", interruption=None, **ctx.config)
        ctx.goal = NS(last=dict(request=fingerprint(dict(event="admitted", order=ctx.anchor)), next_at=t+wake))
        until = control.window(ctx, self.archive, holder, t+wake)
        self.intent = dict(order=ctx.anchor, grant=ctx.grant, key=sha("key"), ready=sha256(self.ready),
                           member=holder, pin=holder["pin"], at=t+100, until=until, wake=t+wake,
                           authority_until=control.window(ctx, self.archive, holder, None))
        add("site-intent", **self.intent)
        self.request = dict(read="association", order=ctx.anchor, until=until, challenge=sha("challenge"))
        reply = fingerprint([self.request, ctx.grant])
        sent = control.packet(self.request)
        got = control.packet(dict(request=reply, association=self.frame))
        self.note = dict(side="driver", order=ctx.anchor, until=until, stage="return", checked_stage="return",
                         checked_at=t+104, request=fingerprint(self.request), reply_to=reply, handed_at=t+102,
                         encoded=dict(at=t+101, size=len(sent), digest=sha256(sent)),
                         received=dict(at=t+103, size=len(got), digest=sha256(got), complete=True))
        add("site-observed", intent=self.log.head, key=sha("key"), member=fingerprint(holder),
            seen=wire(self.note).decode(), returned=fingerprint(self.frame), at=t+105, reason=None)
        if mode != "accept":
            add("site-received", association=self.frame, received=t+103, checked=t+106, trusted=t+107, at=t+108)
            self.member = dict(holder, access=sha("reader"), at=t+110, through=t+member,
                               mode=mode, previous=self.log.head,
                               interruption=sha("proof") if mode == "resume" else None)

    def observed(self):
        return control.check_observed(self.ctx, self.log, self.intent, self.frame, until=self.intent["until"])

    def install(self):
        self.ctx.site_member = self.member
        self.ctx.site_mandate_until = self.archive["mandate"]["through"]
        self.ctx.site_receipt = self.log.head

    def sweep(self, mode, ports, check, *, establishing=False):
        f = self.f
        for member, mandate in self.limits:
            for pos in range(len(ports)+1):
                for at in (122, 123, 124):
                    with self.subTest(member=member, mandate=mandate, pos=pos, at=at):
                        self.prefix(member, mandate, mode=mode)
                        f.cross, f.finish = pos, at
                        if not pos:
                            f.clock = at
                        before = fingerprint(self.log.events)
                        with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                            check()
                        # On first entry the member's bound is unknown until its own
                        # fetch returns. Only the mandate can stop that lookup early.
                        stop = max(2, pos) if establishing and mandate > 123 else pos
                        expected = ports if at < 123 else ports[:stop]
                        self.assertEqual(f.trace, [(k, 122 if i < pos else at) for i, k in enumerate(expected)])
                        if establishing and at >= 123:
                            self.assertFalse(hasattr(self.ctx, "site_receipt"))
                            self.assertFalse(hasattr(self.ctx, "site_member"))
                        self.assertEqual(fingerprint(self.log.events), before)
                        self.acquire.assert_not_called()

    def test_first_request_has_a_window_before_installation(self):
        def check():
            self.assertFalse(hasattr(self.ctx, "site_member"))
            self.assertEqual(self.observed(), self.epoch+103)
        self.sweep("accept", ["locate", "request", "compare"], check)

    def test_receipt_and_its_last_recheck_use_the_current_reader(self):
        ports = ["locate", "member", "ready", "locate", "request", "compare"]

        def check():
            self.install()
            control.recheck_read(self.ctx, self.log)

        self.sweep("status", ports, check)
        # Only verify the existing receipt in memory. Never run the controller or attach a peer.
        for mode in ("status", "resume"):
            def restore(mode=mode):
                control.restore(self.ctx, self.log, status=mode == "status")
                self.assertEqual(self.ctx.site_receipt, self.log.head)

            with self.subTest(mode=mode):
                self.sweep(mode, ports, restore, establishing=True)

    def test_original_member_checks_each_read_before_reuse(self):
        self.sweep("accept", ["locate", "member", "head", "ready"],
                   lambda: control.original_member(self.ctx, self.log, self.intent))

    def test_protected_request_is_not_a_retry_or_a_substitute_for_the_receipt(self):
        self.prefix(123, 223)
        for stopped in (False, True):
            if stopped:
                data = dict(at=self.epoch+123, intent=fingerprint(self.log.events[1]), reason=control.UNAVAILABLE)
                event = dict(action="site-stopped", at=self.f.second, previous=self.log.head, data=data)
                self.log.events.append(event)
                self.log.head = fingerprint(event)
            for status in (True, False):
                with self.subTest(stopped=stopped, status=status), self.assertRaisesRegex(Blocked, control.PENDING):
                    control.restore(self.ctx, self.log, status=status)
            self.assertEqual(self.f.trace, [])
        for missing in (True, False):
            self.prefix(123, 223)
            self.missing = missing
            if not missing:
                self.request["challenge"] = sha("different")
            with self.assertRaisesRegex(Blocked, "original-unavailable" if missing else control.CHANGED):
                self.observed()
            self.assertEqual(self.f.trace, [("locate", 122), ("request", 122)])
        self.acquire.assert_not_called()

    def test_only_an_independent_reader_can_check_the_old_intent_after_expiry(self):
        self.prefix(223, 223, wake=122)
        with self.assertRaises(Blocked):
            self.observed()
        self.assertEqual(self.f.trace, [])
        self.prefix(223, 223, mode="status", wake=111)
        self.install()
        control.recheck_read(self.ctx, self.log)
        self.assertEqual(self.f.trace[-1], ("compare", 122))
        self.assertLess(self.intent["until"], self.epoch+self.f.clock)

    def test_verified_bounds_stick_to_the_same_caller_only(self):
        f, ctx = self.f, self.ctx
        other = NS(site_member=dict(at=self.epoch+99, through=self.epoch+330), site_mandate_until=self.epoch+330)
        for who in ("member", "mandate"):
            for outer, inner in ((223, 123), (123, 223), (123, 123)):
                for at in (122, 123, 124, 222, 273):
                    with self.subTest(who=who, outer=outer, inner=inner, at=at):
                        self.prefix(inner if who == "member" else 350, inner if who == "mandate" else 350,
                                    mode="status")
                        with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                            with site_window.restrict(ctx, self.epoch+99, self.epoch+outer, control.UNAVAILABLE):
                                control.trusted(ctx, "status", self.log.head)
                                f.clock = at
                                with control.reading(other), site_window.part():
                                    f.take("independent", None)
                                with control.bound_reading(ctx):
                                    control.fact("request-" + self.note["request"][7:])
                        self.assertEqual(f.trace, [("locate", 122), ("member", 122), ("independent", at)]
                                         + ([("locate", 122), ("request", 122)] if at < 123 else []))

    def test_unconfirmed_member_is_not_an_effective_shorter_bound(self):
        f, ctx = self.f, self.ctx
        self.prefix(123, 223, mode="status")
        self.member["pin"] = sha("wrong")
        with site_window.restrict(ctx, self.epoch+99, self.epoch+223, control.UNAVAILABLE):
            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                control.trusted(ctx, "status", self.log.head)
            f.clock = 123
            # Probe only the outer clock, with no subsequent original read or action.
            site_window.check(ctx)
        self.assertEqual(f.trace, [("locate", 122), ("member", 122)])

    def test_pin_and_member_conflicts_stop_before_reading_the_request(self):
        for key in ("pin", "through"):
            self.prefix(223, 223, mode="status")
            self.install()
            self.member = dict(self.member, **{key: sha("bad") if key == "pin" else self.epoch+123})
            with self.assertRaisesRegex(Blocked, control.UNAVAILABLE if key == "pin" else control.CHANGED):
                control.recheck_read(self.ctx, self.log)
            self.assertEqual(self.f.trace, [("locate", 122), ("member", 122)])
            self.assertEqual(self.ctx.site_member["through"], self.epoch+223)

    def test_member_verification_must_finish_under_the_verified_window(self):
        membership = control.membership
        for who in ("member", "mandate"):
            for at in (122, 123, 124):
                with self.subTest(who=who, at=at):
                    self.prefix(123 if who == "member" else 223, 123 if who == "mandate" else 223)

                    def confirm(*args):
                        membership(*args)
                        self.f.clock = at

                    with patch.object(control, "membership", side_effect=confirm):
                        with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                            control.trusted(self.ctx, "accept", self.member["previous"])
                    self.assertEqual(self.f.trace, [("locate", 122), ("member", 122)])

    def test_explicit_receipt_limit_covers_ready_before_installation(self):
        # Check only the shared local receipt verifier with an already verified
        # deadline. No driver member is installed and no judge is started.
        def check():
            until = min(self.member["through"], self.archive["mandate"]["through"])
            anchor = control.receipt(self.ctx, self.log, self.archive, self.frame, until=until)
            self.assertEqual(anchor, self.log.head)
        self.sweep("status", ["ready", "locate", "request", "compare"], check)

    def test_original_intent_covers_location_request_and_use_before_installation(self):
        f = self.f
        ports = ["locate", "request", "compare"]
        for member, mandate, wake in ((123, 223, 350), (223, 123, 350), (223, 223, 123)):
            reason = "stale-goal-checkpoint" if wake == 123 else control.UNAVAILABLE
            for pos in range(1, 4):
                for at in (122, 123, 124):
                    with self.subTest(member=member, mandate=mandate, wake=wake, pos=pos, at=at):
                        self.prefix(member, mandate, wake=wake)
                        f.cross, f.finish = pos, at
                        times = {}
                        with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, reason):
                            with control.intent_reading(self.ctx, self.intent):
                                control.check_observed(self.ctx, self.log, self.intent, self.frame, times=times)
                        self.assertEqual(f.trace, [(k, 122) for k in (ports if at < 123 else ports[:pos])])
                        expected = dict(received=self.epoch+103)
                        if at < 123 or pos == 3:
                            expected["checked"] = self.epoch+at
                        self.assertEqual(times, expected)
                        self.assertFalse(hasattr(self.ctx, "site_member"))
                        self.acquire.assert_not_called()

    def test_atomic_return_is_checked_before_comparison(self):
        # A single return is one read. Its arrival at the cutoff ends the
        # attempt and leaves its time, without comparing or confirming it.
        for at in (122, 123, 124):
            with self.subTest(at=at):
                self.prefix(223, 223, wake=123)
                self.f.cross, self.f.finish = 1, at
                times = {}
                with patch.object(control, "fact", side_effect=lambda name: self.f.take("atomic", self.request)):
                    with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
                        with control.intent_reading(self.ctx, self.intent):
                            control.check_observed(self.ctx, self.log, self.intent, self.frame, times=times)
                self.assertEqual(self.f.trace, [("atomic", 122)] + ([("compare", 122)] if at < 123 else []))
                self.assertEqual(times, dict(received=self.epoch+103, checked=self.epoch+at))

    def test_late_processing_of_the_held_writer_prevents_installation(self):
        last_writer = control.last_writer
        for at in (122, 123, 124):
            with self.subTest(at=at):
                self.prefix(123, 223, mode="status")

                def process(log):
                    result = last_writer(log)
                    self.f.clock = at
                    return result

                with patch.object(control, "last_writer", side_effect=process):
                    with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        control.restore(self.ctx, self.log, status=True)
                self.assertEqual(hasattr(self.ctx, "site_receipt"), at < 123)
                self.assertEqual(hasattr(self.ctx, "site_member"), at < 123)
                self.assertEqual(self.f.trace[-1], ("compare", 122))

    def test_an_explicit_limit_and_installed_reader_must_both_hold(self):
        for reader, supplied in ((123, 223), (223, 123)):
            for at in (122, 123, 124):
                with self.subTest(reader=reader, supplied=supplied, at=at):
                    self.prefix(reader, 223, mode="status")
                    self.install()
                    self.f.clock = at
                    with nullcontext() if at < 123 else self.assertRaisesRegex(Blocked, control.UNAVAILABLE):
                        control.receipt(self.ctx, self.log, self.archive, self.frame, until=self.epoch+supplied)
                    self.assertEqual([k for k, _ in self.f.trace],
                                     ["ready", "locate", "request", "compare"] if at < 123 else [])
