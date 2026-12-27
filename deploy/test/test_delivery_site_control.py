"""Pure data at the controller ports. No actual intake, native session, child or socket."""
import fcntl
import os
import sys
import struct
import unittest
from contextlib import ExitStack, contextmanager
from copy import copy, deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_controller as controls
import test_delivery_isolated_site as sample
from delivery import controller, github, orca, private_order, public_order, site_control
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import directory, frame, wire
from delivery.journal import locked


class Stopped(Exception):
    pass


class Linked(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = sample.Site()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()  # denies subprocess, socket and guest commands
        fixture.prepare()  # Same-tree anonymous P1 precheck and bind.
        self.frame = dict(fixture.bound, binding=fixture.binding)
        self.ctx = ctx = object.__new__(private_order.PrivateOrder)
        ctx.root, ctx.repo, ctx.home = fixture.root, fixture.repo, fixture.root / "native"
        ctx.order, ctx.field, ctx.requirement = fixture.flow, fixture.config, fixture.requirement
        ctx.config, ctx.anchor = ctx.order["control"], fixture.bound["order"]
        ctx.policy = dict(controls.grant(ctx.order, ctx.anchor), mode=public_order.LANE, version=2,
                          rounds=[fingerprint(i) for i in range(1 + ctx.config["repairs"])])
        ctx.isolation = dict(controls.isolation(ctx.policy), inspector=fingerprint("investigator"))
        ctx.inputs = {k: sha256(v) for k, v in fixture.files.items()}
        for name, raw in (("grant.json", wire(ctx.policy)), ("grant.sig", b"anonymous-signature")):
            private_order.put(ctx.root / name, raw)
            ctx.inputs[name] = sha256(raw)
        ctx.grant = ctx.inputs["grant.json"]
        ctx.location, ctx.checkout = directory(ctx.root), fingerprint("checkout")
        ctx.site = {key: ctx.config[key] for key in ("local", "field", "capacity")}
        ctx.runner = ctx.guard = lambda: None
        held = dict(key=fingerprint("consumption"), scope=fingerprint("held-scope"),
                    custodian=fingerprint("keeper"), archive=fingerprint("held-directory"),
                    at=(ctx.policy["issued_at"]-3)*1000, original=fingerprint("held-original"),
                    access=fingerprint("private-access"))
        held["projection"] = fixture.early
        registered = dict(site=fingerprint(held), at=ctx.policy["issued_at"]-2, id=ctx.order["id"],
                          release=ctx.order["release"], local=ctx.config["local"],
                          prefix=ctx.config["branch"].removesuffix("/candidate"))
        mandate = dict(key=held["key"], scope=held["scope"], custodian=held["custodian"], archive=held["archive"],
                       commission=self.frame["commission"], at=held["at"]-1, through=ctx.policy["expires_at"]*1000,
                       driver=fingerprint("operator-domain"), judge=fingerprint("private-domain"))
        bound = dict(at=(ctx.policy["issued_at"]-1)*1000, head=fingerprint("reservation"),
                     start=registered["at"], until=mandate["through"], received=ctx.policy["issued_at"]-1)
        self.archive = dict(held=held, registered=registered, bound=bound, mandate=mandate,
                            custody=directory(fixture.custody), original=fingerprint("order-grant-chain"),
                            order=ctx.anchor, grant=ctx.grant, signature=ctx.inputs["grant.sig"],
                            issuer=ctx.policy["issuer"], repo=ctx.checkout, location=ctx.location)
        self.member = dict(pid=os.getpid(), parent=os.getppid(), role="driver", access=fingerprint("access"),
                           run=ctx.config["run"], generation=ctx.config["generation"], endpoint=fingerprint("launch"),
                           domain=mandate["driver"], at=ctx.policy["issued_at"]*1000,
                           through=ctx.policy["expires_at"]*1000, mode="accept", previous=None, interruption=None)
        self.pin()
        self.requests = {}
        self.released = False
        self.interruption = None
        self.window = None
        self.wake = self.member["through"]
        self.during = lambda note: None

        def fact(name):
            if name == "order-" + ctx.anchor[7:]:
                return deepcopy(self.archive)
            if name.startswith("request-"):
                return self.requests[name]
            if name.startswith("execution-"):
                if not self.released:
                    raise Blocked(site_control.PAUSED)
                received = site_control.snapshot(self.attached, "driver").events[3]
                return dict(pid=os.getpid(), parent=os.getppid(), role="driver", order=ctx.anchor,
                            grant=ctx.grant, member=fingerprint(self.member), receipt=fingerprint(received),
                            endpoint=self.member["endpoint"], access=fingerprint("drive"),
                            at=max(received["data"]["at"], self.member["at"]), through=self.member["through"])
            if name.startswith("interruption-"):
                return self.interruption
            self.assertEqual(name, "member-" + str(os.getpid()))
            return deepcopy(self.member)

        self.fact = fact
        trust = patch.object(site_control, "fact", side_effect=fact)
        trust.start()
        self.addCleanup(trust.stop)
        self.calls = []
        self.stop = None
        self.after_read = lambda: None

    def pin(self):
        a, ctx = self.archive, self.ctx
        reg, bound, key = a["registered"], a["bound"], a["held"]["key"]
        reg["site"] = fingerprint(a["held"])
        bound["intent"] = fingerprint(dict(key=key, action="site",
            inputs=dict(site=reg["site"], order=ctx.anchor, next_at=bound["until"])))
        bound["record"] = sha256(wire(dict(frame=self.fixture.bound, binding=self.fixture.binding,
                                  **{k: bound[k] for k in ("head", "intent", "at")})))
        a["signed"] = dict(key=key, registration=fingerprint(reg), head=bound["head"],
                           receipt=dict(binding=self.fixture.binding, record=bound["record"]), grant=ctx.grant,
                           signature=a["signature"], issuer=a["issuer"], at=ctx.policy["issued_at"])
        self.member["pin"] = fingerprint(a)

    @staticmethod
    def packet(value):
        raw = wire(value)
        return struct.pack("!I", len(raw)) + raw

    def note(self, ctx):
        at = site_control.now_ms()
        request = dict(read="association", order=ctx.anchor, until=self.window, challenge=fingerprint("challenge"))
        self.requests["request-" + fingerprint(request)[7:]] = request
        reply_to = fingerprint([request, ctx.grant])
        request_bytes = self.packet(request)
        packet = self.packet(dict(request=reply_to, association=self.frame))
        note = dict(side="driver", order=ctx.anchor, stage="return", checked_stage="return", checked_at=at,
                    request=fingerprint(request), reply_to=reply_to, handed_at=at, until=self.window,
                    encoded=dict(at=at, size=len(request_bytes), digest=sha256(request_bytes)),
                    received=dict(at=at, size=len(packet), digest=sha256(packet), complete=True))
        self.during(note)
        return wire(note)

    def enter(self, *, resume=False, status=False, supervised=True, ports=None):
        case, ctx = self, copy(self.ctx)
        self.attached = ctx
        if resume or status:
            with locked(ctx.home / "driver") as log:
                self.member.update(mode="status" if status else "resume", previous=log.head,
                                   interruption=fingerprint(self.interruption) if resume else None)

        class Observer:
            association_seen = None

            def __init__(self, fd, order):
                case.assertEqual(ctx.anchor, order)

            def attach(self, original):
                case.assertIs(original, ctx)
                self.boundary("admitted")
                with locked(ctx.home / "driver") as log:
                    case.member["previous"] = log.head
                self.last = dict(next_at=case.wake, request=fingerprint(dict(event="admitted", order=ctx.anchor)))
                ctx.goal = self

            def boundary(self, event):
                case.calls.append(event)

            def close(self):
                pass

            def wait_limit(self):
                return 1

        def association(original):
            self.assertIs(original, ctx)
            self.calls.append("association")
            self.assertEqual(self.window, min(self.member["through"], self.archive["mandate"]["through"],
                                                self.wake, ctx.policy["expires_at"] * 1000))
            ctx.goal.association_seen = self.note(ctx)
            if self.stop:
                raise self.stop
            self.after_read()
            return self.frame

        def advance(args):
            self.calls.append("read" if args.status else "advance")
            raise Stopped

        def connected(_):
            self.calls.append("fork")
            raise Stopped

        @contextmanager
        def commands(limit):
            self.assertIsNone(self.window)
            self.window = limit
            try:
                yield
            finally:
                self.window = None

        def matches(received, packet):
            size = received["size"]
            return (type(size) is int and 0 < size <= len(packet)
                    and received["complete"] is (size == len(packet)) and sha256(packet[:size]) == received["digest"])

        relay = SimpleNamespace(Observer=Observer, association=association)
        modules = {"intake": SimpleNamespace(relay=relay), "intake.relay": relay,
                   "intake.sighting": SimpleNamespace(matches=matches),
                   "intake.goal_link": SimpleNamespace(commands=commands)}
        args = SimpleNamespace(order=str(ctx.root / "flow.json"), anchor=ctx.anchor, grant=ctx.grant,
                               max_steps=1, timeout=30, head=None, public_rehearsal=True,
                               resume=resume, status=status, record=None, seal=None,
                               authority_fd=None, adapter_fd=None)
        with ExitStack() as stack:
            if supervised and not status:
                args.intake_watch_fd = stack.enter_context(open(os.devnull, "rb")).fileno()
            stack.enter_context(patch.dict(sys.modules, modules))
            # The public seed carries only the static intake inventory.
            stack.enter_context(patch("delivery.common.verify_intake"))
            stack.enter_context(patch.object(site_control, "verify_intake"))
            stack.enter_context(patch.object(controller, "PrivateOrder", return_value=ctx))
            stack.enter_context(patch.object(controller, "field_adapter", return_value=SimpleNamespace(validate=lambda *_: True)))
            stack.enter_context(patch.object(github.Github, "preflight"))
            stack.enter_context(patch.object(orca.Orca, "preflight"))
            connect, advance_flow = ports or (connected, advance)
            stack.enter_context(patch.object(controller, "connected", connect))
            stack.enter_context(patch.object(controller, "advance", advance_flow))
            return controller.control(args)

    def test_admission_reply_loss_never_reopens_the_first_read(self):
        self.stop = Blocked("read-lost")
        with self.assertRaisesRegex(Blocked, "read-lost"):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        self.stop = None
        for mode in (dict(resume=True), dict(status=True), dict(resume=True, supervised=False)):
            with self.assertRaises(Blocked):
                self.enter(**mode)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual([e["action"] for e in log.events], ["open", "site-intent", "site-observed"])

    def test_admitted_once_before_fork_read_only_status_no_implicit_execution(self):
        with self.assertRaisesRegex(Blocked, "site-validation-unavailable"):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual([e["action"] for e in log.events], ["open", "site-intent", "site-observed", "site-received"])
            head = log.head
            self.assertEqual(log.events[3]["data"]["association"], self.frame)
            self.assertNotIn(self.fixture.private["nonce"], wire(log.events).decode())
        self.assertEqual(self.enter(status=True)["result"], "site-association-received")
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.head, head)
        self.member["through"] = 1
        with self.assertRaises(Blocked):
            self.enter(resume=True)
        self.member["through"] = self.ctx.policy["expires_at"]*1000
        with self.assertRaisesRegex(Blocked, "site-validation-unavailable"):
            self.enter(resume=True)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])

    def test_crash_before_checkpoint_and_archive_replay_do_not_reconsume(self):
        # The independent read mandate outlives the action grant in this case.
        self.archive["mandate"]["through"] += 3000
        self.pin()
        with patch.object(controller, "checkpoint", side_effect=Stopped), self.assertRaises(Stopped):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "site-received")
        expiry = self.ctx.policy["expires_at"] * 1000
        self.member["through"] = expiry + 3000
        with patch.object(site_control, "now_ms", return_value=expiry):
            self.assertEqual(self.enter(status=True)["pending"], "site-validation")
            with patch.object(site_control, "fact", side_effect=self.fact) as lookup:
                with self.assertRaisesRegex(Blocked, "expired-private-grant"):
                    self.enter(resume=True)
                lookup.assert_not_called()
        self.archive["bound"]["record"] = fingerprint("substituted")
        self.member["pin"] = fingerprint(self.archive)
        with self.assertRaises(Blocked):
            self.enter(status=True)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])

    def test_original_driver_requires_new_execution_authority_after_the_one_receipt(self):
        self.released = True
        self.ctx.runner = lambda: self.calls.append("run")
        with self.assertRaises(Stopped):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "association", "run", "fork", "before-return"])
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual([e["action"] for e in log.events],
                             ["open", "site-intent", "site-observed", "site-received", "advance"])
            self.assertEqual(log.events[-1]["data"]["writer"]["member"], fingerprint(self.member))
            self.assertEqual(self.attached.site_receipt, fingerprint(log.events[3]))

    def test_interrupted_after_receipt_needs_same_original_heads_and_observer_without_a_second_read(self):
        with patch.object(controller, "checkpoint", side_effect=Stopped), self.assertRaises(Stopped):
            self.enter()
        ctx = self.attached
        self.released = True
        with locked(ctx.home / "driver") as log:
            t = site_control.now_ms()
            self.member["at"] = t
            tip = log.head
            self.interruption = dict(order=ctx.anchor, grant=ctx.grant, receipt=tip, driver=tip,
                                     tips=controller.checkpoint(ctx, {})[0], run=ctx.config["run"],
                                     generation=ctx.config["generation"], endpoint=self.member["endpoint"],
                                     writer=os.getpid(), at=t, original=fingerprint("exit"))
        for name in ("order", "driver", "receipt", "run", "tips"):
            with self.subTest(name), patch.dict(self.interruption, {name: fingerprint("other")}), \
                    self.assertRaises(Blocked):
                self.enter(resume=True)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        with self.assertRaises(Stopped):
            self.enter(resume=True)
        self.assertEqual(self.calls, ["admitted", "association", "before-return", "admitted", "fork", "before-return"])

    def test_lost_frame_compares_only_what_the_original_process_saw(self):
        self.window = self.wake
        note = frame(self.note(self.ctx))
        from types import ModuleType
        module = ModuleType("intake.sighting")
        module.matches = lambda seen, raw: (seen["size"] <= len(raw) and seen["complete"] is
                                             (seen["size"] == len(raw)) and sha256(raw[:seen["size"]]) == seen["digest"])
        request = next(iter(self.requests.values()))
        raw = self.packet(dict(request=note.pop("reply_to"), association=self.frame))
        with patch.dict(sys.modules, {"intake.sighting": module}):
            for size in (1, 4, len(raw)-1, len(raw)):
                note["received"].update(size=size, digest=sha256(raw[:size]), complete=size == len(raw))
                self.assertFalse(site_control.compare_seen(self.ctx, note, note, request, self.frame))
                note["received"]["digest"] = sha256(b"other")
                with self.assertRaises(Blocked):
                    site_control.compare_seen(self.ctx, note, note, request, self.frame)

    def test_valid_shape_cannot_replace_the_original_precommitment(self):
        self.frame = dict(self.frame, commission=fingerprint("another"))
        self.frame["binding"] = sha256(wire({k: v for k, v in self.frame.items() if k != "binding"}))
        with self.assertRaisesRegex(Blocked, "changed-site-association"):
            self.enter()
        with self.assertRaisesRegex(Blocked, "unconfirmed-site-association"):
            self.enter(status=True)
        self.assertEqual(self.calls.count("association"), 1)

    def test_custody_withdrawn_during_read_stays_unconfirmed(self):
        def revoke():
            self.member["access"] = fingerprint("another-role")
        self.after_read = revoke
        with self.assertRaises(Blocked):
            self.enter()
        with self.assertRaisesRegex(Blocked, "unconfirmed-site-association"):
            self.enter(resume=True)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])

    def test_wrong_host_or_occupied_order_never_reads_the_association(self):
        fd = os.open(self.ctx.root, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(Blocked, "flow-busy"):
                self.enter()
        finally:
            os.close(fd)
        self.member["pid"] += 1
        with self.assertRaisesRegex(Blocked, "site-custody-unavailable"):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "before-return"])

    def test_the_unassociated_driver_keeps_its_existing_flow(self):
        with self.assertRaises(Stopped):
            self.enter(supervised=False)
        self.assertEqual(self.calls, ["fork"])
        with self.assertRaises(Stopped):
            self.enter(status=True)
        self.assertEqual(self.calls, ["fork", "read"])

    def test_only_the_earliest_wake_member_mandate_or_grant_can_limit_the_single_read(self):
        t = self.ctx.policy["issued_at"] * 1000 + 99000
        self.member["through"], self.wake = t + 2, t + 1
        self.archive["mandate"]["through"] = t
        self.archive["bound"]["until"] = t - 1
        self.pin()
        with patch.object(site_control, "now_ms", return_value=t-1), self.assertRaisesRegex(Blocked, "site-validation"):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[1]["data"]["until"], t)
            note = frame(log.events[2]["data"]["seen"].encode())
            self.assertEqual(note["until"], t)
            self.assertEqual(log.events[3]["data"]["received"], note["received"]["at"])
            self.assertEqual(log.events[3]["data"]["at"], t-1)
        self.assertEqual(self.calls.count("association"), 1)

    def test_overlap_cannot_hide_a_known_one_millisecond_reversal_or_missing_custody(self):
        held = self.archive["held"]
        held["at"] = self.archive["bound"]["at"] + 1
        self.archive["registered"]["at"] = held["at"] // 1000
        self.archive["bound"]["start"] = held["at"] // 1000
        self.pin()
        with self.assertRaisesRegex(Blocked, "changed-site-association"):
            self.enter()
        self.assertNotIn("association", self.calls)
        for name in ("held", "registered", "bound", "signed", "mandate"):
            with self.subTest(name), patch.dict(self.archive, {name: {}}):
                self.member["pin"] = fingerprint(self.archive)
                with self.assertRaises(Blocked):
                    site_control.archive_for(self.ctx)
        held["at"] -= 1
        self.pin()
        self.assertEqual(site_control.archive_for(self.ctx)[1], self.frame)
        self.archive["signed"]["receipt"]["record"] = fingerprint("another")
        with self.assertRaises(Blocked):
            site_control.archive_for(self.ctx)

    def test_recheck_after_intent_and_never_refill_the_gap(self):
        append = controller.Journal.append

        def revoke(log, action, *args, **kwargs):
            append(log, action, *args, **kwargs)
            if action == "site-intent":
                self.member["through"] = 1
        with patch.object(controller.Journal, "append", revoke), self.assertRaises(Blocked):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "site-observed")
            self.assertIsNone(log.events[-1]["data"]["seen"])
            self.assertEqual(log.events[-1]["data"]["reason"], site_control.UNAVAILABLE)
        self.member["through"] = self.wake
        for mode in (dict(status=True), dict(resume=True)):
            with self.assertRaisesRegex(Blocked, site_control.PENDING):
                self.enter(**mode)
        self.assertNotIn("association", self.calls)

    def test_admission_deadline_inside_archive_does_not_start_member_lookup(self):
        end = self.wake = site_control.now_ms() + 2000
        opened = []

        def read(name):
            opened.append(name.split("-", 1)[0])
            result = self.fact(name)
            if name.startswith("order-"):
                clock.return_value = end
            return result

        with patch.object(site_control, "now_ms", return_value=end-1) as clock, \
                patch.object(site_control, "fact", side_effect=read), self.assertRaises(Blocked):
            self.enter()
        self.assertEqual(opened, ["order"])
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual([e["action"] for e in log.events], ["open"])
        self.assertNotIn("association", self.calls)

    def test_waking_deadline_is_checked_before_a_new_execution_lookup(self):
        self.wake = site_control.now_ms() + 2000
        with self.assertRaisesRegex(Blocked, site_control.PAUSED):
            self.enter()
        self.released = True
        with patch.object(site_control, "now_ms", return_value=self.wake), \
                patch.object(site_control, "fact", side_effect=self.fact) as lookup:
            with self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
                site_control.guard(self.attached)
            lookup.assert_not_called()
            self.assertEqual(self.enter(status=True)["result"], "site-association-received")
            self.assertTrue(lookup.called)
        self.assertEqual(self.calls.count("association"), 1)

    def test_first_read_does_not_open_another_input_after_expiry(self):
        end = self.wake = site_control.now_ms() + 2000
        opened = []

        def sample():
            # No installed driver member yet. The same guard that checks the
            # order's originals during association must inherit the intent.
            self.assertFalse(hasattr(self.attached, "site_member"))
            with site_control.bound_reading(self.attached):
                opened.append("original")
                clock.return_value = end
            with site_control.bound_reading(self.attached):
                opened.append("next")

        self.after_read = sample
        with patch.object(site_control, "now_ms", return_value=end - 1) as clock, \
                self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
            self.enter()
        self.assertEqual(opened, ["original"])
        with locked(self.ctx.home / "driver") as log:
            observed = log.events[2]
            self.assertEqual(observed["action"], "site-observed")
            self.assertTrue(observed["data"]["seen"])
            self.assertIsNone(observed["data"]["returned"])
            self.assertEqual(observed["data"]["reason"], "stale-goal-checkpoint")
        self.assertNotIn("fork", self.calls)
        with self.assertRaisesRegex(Blocked, site_control.PENDING):
            self.enter(status=True)
        self.assertEqual(self.calls.count("association"), 1)

    def test_read_at_the_deadline_is_only_a_local_observation(self):
        now = self.wake = site_control.now_ms() + 2000
        def cross(note):
            note["received"]["at"] = note["checked_at"] = now
            note["expired_at"] = now
            clock.return_value = now
        self.during = cross
        with patch.object(site_control, "now_ms", return_value=now - 1) as clock, \
                self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "site-stopped")
            self.assertEqual(frame(log.events[2]["data"]["seen"].encode())["received"]["at"], now)
        with self.assertRaisesRegex(Blocked, site_control.PENDING):
            self.enter(status=True)

    def test_local_verification_at_the_deadline_cannot_backdate_use(self):
        end = self.wake = site_control.now_ms() + 1000
        def late(name):
            found = self.fact(name)
            if name.startswith("request-"):
                clock.return_value = end
            return found
        with patch.object(site_control, "now_ms", return_value=end - 1) as clock, \
                patch.object(site_control, "fact", side_effect=late), self.assertRaises(Blocked):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            stop = log.events[-1]
            self.assertEqual(stop["action"], "site-stopped")
            self.assertEqual((stop["data"]["received"], stop["data"]["checked"]), (end-1, end))
            self.assertNotIn("trusted", stop["data"])

    def test_returned_value_does_not_substitute_for_the_driver_prefix(self):
        def partial(note):
            note["received"] = dict(at=note["received"]["at"], size=2, complete=False, digest=sha256(b"xx"))
            note["stage"] = "receive"
        self.during = partial
        with self.assertRaises(Blocked):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "site-stopped")
            self.assertEqual(frame(log.events[2]["data"]["seen"].encode())["received"]["size"], 2)
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])

    def test_original_challenge_and_received_bytes_cannot_be_replaced_on_reopen(self):
        with self.assertRaisesRegex(Blocked, "site-validation"):
            self.enter()
        request = next(iter(self.requests.values()))
        request["challenge"] = fingerprint("replacement")
        with self.assertRaisesRegex(Blocked, site_control.CHANGED):
            self.enter(status=True)
        self.assertEqual(self.calls.count("association"), 1)

    def test_interruption_uses_the_last_proven_millisecond_and_the_original_writer(self):
        # All clocks describe this same head. The protected process-tree exit
        # and the subsequent membership consume one another, even within a tick.
        end = (site_control.now_ms() // 1000 + 2) * 1000
        self.wake = end
        with patch.object(site_control, "now_ms", return_value=end-1), \
                patch.object(controller, "checkpoint", side_effect=Stopped), self.assertRaises(Stopped):
            self.enter()
        ctx = self.attached
        with locked(ctx.home / "driver") as log, patch.object(site_control, "now_ms", return_value=end+200):
            tips, _ = controller.checkpoint(ctx, {})
            writer = log.events[1]["data"]["member"]
            self.assertEqual((log.events[-1]["at"], log.events[-1]["data"]["at"]), (end//1000-1, end-1))
            exit_proof = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt, driver=log.head,
                              tips=tips, run=ctx.config["run"], generation=ctx.config["generation"],
                              writer=writer["pid"], endpoint=writer["endpoint"], original=fingerprint("exit"),
                              at=end+1)
            self.released = True
            for delta in (-1001, -2, -1, 1, 101):
                with self.subTest(delta=delta):
                    self.interruption = dict(exit_proof, at=end+delta)
                    ctx.site_member = dict(writer, mode="resume", previous=log.head, at=end+100,
                                           interruption=fingerprint(self.interruption))
                    site_control.membership(ctx, ctx.site_member, self.archive, "resume", log.head, end+200)
                    self.member = ctx.site_member
                    site_control.guard(ctx, before_attach=True)
                    if delta in (-1, 1):
                        site_control.interrupted(ctx, tips, log)
                    else:
                        with self.assertRaises(Blocked):
                            site_control.interrupted(ctx, tips, log)
            for key in ("tips", "driver", "receipt", "writer", "endpoint"):
                with self.subTest(key=key), self.assertRaises(Blocked):
                    self.interruption = dict(exit_proof, **{key: writer["pid"]+1 if key == "writer"
                                                          else fingerprint("unrelated")})
                    ctx.site_member["interruption"] = fingerprint(self.interruption)
                    site_control.guard(ctx, before_attach=True)
                    site_control.interrupted(ctx, tips, log)
        self.assertEqual(self.calls.count("association"), 1)

    def test_missing_or_changed_run_at_the_last_check_never_forks(self):
        self.released = True
        self.ctx.runner = lambda: (_ for _ in ()).throw(Blocked("changed-run"))
        with self.assertRaisesRegex(Blocked, "changed-run"):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        with locked(self.ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "site-received")

    def test_execution_withdrawn_while_binding_cannot_start_a_peer(self):
        self.released = True
        self.ctx.runner = lambda: setattr(self, "released", False)
        with self.assertRaisesRegex(Blocked, site_control.PAUSED):
            self.enter()
        self.assertEqual(self.calls, ["admitted", "association", "before-return"])
        self.assertFalse(self.released)

    def test_expiry_in_the_last_read_never_authorizes_attach_or_status(self):
        start = site_control.now_ms()
        limit = start + 3000
        self.archive["mandate"]["through"] = limit + 50
        self.archive["bound"]["until"] = limit + 40
        self.wake = start + 1000
        self.pin()
        with patch.object(site_control, "now_ms", return_value=start), self.assertRaisesRegex(Blocked, site_control.PAUSED):
            self.enter()
        ctx = self.attached
        self.released = True
        with locked(ctx.home / "driver") as log:
            tips = controller.checkpoint(ctx, {})[0]
            self.interruption = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt, driver=log.head,
                tips=tips, run=ctx.config["run"], generation=ctx.config["generation"],
                endpoint=self.member["endpoint"], writer=os.getpid(), at=start + 1, original=fingerprint("host"))
            original = log.head
        self.member["at"] = start + 2
        for use in ("resume", "status"):
            for kind in ("member", "execution", "mandate"):
                self.member["through"] = limit if kind == "member" else limit + 100
                end = limit + 50 if kind == "mandate" else limit
                for now in (end - 1, end, end + 1):
                    trace = []

                    def observe(name):
                        row = self.fact(name)
                        label = name.split("-")[0]
                        trace.append(label)
                        if label == "execution" and kind == "execution":
                            row["through"] = limit
                        if ((use == "resume" and label == "interruption")
                                or (use == "status" and label == "request" and trace.count(label) == 2)):
                            timer.return_value = now
                        return row

                    with self.subTest(use=use, cutoff=kind, now=now), \
                            patch.object(site_control, "now_ms", return_value=end-1) as timer, \
                            patch.object(site_control, "fact", side_effect=observe):
                        if use == "status" and (now < end or kind == "execution"):
                            self.assertEqual(self.enter(status=True)["result"], "site-association-received")
                            self.assertNotIn("execution", trace)
                        elif use == "resume" and now < end:
                            interrupt = site_control.interrupted
                            def at_attach(*args):
                                interrupt(*args)
                                raise Stopped
                            with patch.object(site_control, "interrupted", side_effect=at_attach), self.assertRaises(Stopped):
                                self.enter(resume=True)
                        else:
                            with self.assertRaises(Blocked):
                                self.enter(**{use: True})
                            self.assertEqual(trace[-1], "interruption" if use == "resume" else "request")
                        self.assertEqual(self.calls.count("admitted"), 1)
                        self.assertNotIn("fork", self.calls)
        with locked(ctx.home / "driver") as log:
            self.assertEqual(log.head, original)
        self.assertEqual(self.calls.count("association"), 1)

    def test_interruption_cannot_precede_the_flow_tip_even_if_the_driver_is_older(self):
        now = site_control.now_ms()
        later = now // 1000 + 1
        with patch.object(site_control, "now_ms", return_value=now), self.assertRaisesRegex(Blocked, site_control.PAUSED):
            self.enter()
        self.released = True
        ctx = self.attached
        with locked(ctx.root / "state/flow") as flow:
            flow.append("request", dict(key=fingerprint("anonymous")), later)
        with locked(ctx.home / "driver") as log, patch.object(site_control, "now_ms", return_value=later*1000+10):
            tips = controller.checkpoint(ctx, {})[0]
            for delta in (-1, 0, 1):
                self.interruption = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt,
                    driver=log.head, tips=tips, run=ctx.config["run"], generation=ctx.config["generation"],
                    endpoint=self.member["endpoint"], writer=os.getpid(), at=later*1000+delta, original=fingerprint("exit"))
                self.member.update(at=later*1000+5, mode="resume", previous=log.head,
                                   interruption=fingerprint(self.interruption))
                ctx.site_member = deepcopy(self.member)
                site_control.guard(ctx, before_attach=True)
                if delta < 0:
                    with self.assertRaisesRegex(Blocked, site_control.CHANGED):
                        site_control.interrupted(ctx, tips, log)
                else:
                    site_control.interrupted(ctx, tips, log)
                with self.assertRaises(Blocked):
                    site_control.interrupted(ctx, dict(tips, flow=fingerprint("swapped")), log)
        self.assertEqual(self.calls.count("association"), 1)

    def test_later_driver_head_uses_that_writers_last_clock_and_only_its_exit(self):
        self.released = True
        at = site_control.now_ms()
        with patch.object(site_control, "now_ms", return_value=at), self.assertRaises(Stopped):
            self.enter()
        ctx = self.attached
        with locked(ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["action"], "advance")
            tips = controller.checkpoint(ctx, {})[0]
            endpoint = self.member["endpoint"]
            self.interruption = dict(order=ctx.anchor, grant=ctx.grant, receipt=ctx.site_receipt,
                        driver=log.head, tips=tips, run=ctx.config["run"], generation=ctx.config["generation"],
                        endpoint=endpoint, writer=os.getpid(), at=at, original=fingerprint("first-exit"))
        self.member.update(at=at+1, endpoint=fingerprint("second-endpoint"))
        with patch.object(site_control, "now_ms", return_value=at+2), self.assertRaises(Stopped):
            self.enter(resume=True)
        with locked(ctx.home / "driver") as log:
            self.assertEqual(log.events[-1]["data"]["writer"]["endpoint"], self.member["endpoint"])
            self.assertEqual(site_control.last_writer(log), (os.getpid(), self.member["endpoint"], at+2))
            self.interruption.update(driver=log.head, at=at+2, original=fingerprint("second-exit"))
        self.member.update(at=at+3)
        with patch.object(site_control, "now_ms", return_value=at+4):
            with self.assertRaises(Blocked):
                self.enter(resume=True)
            self.interruption.update(endpoint=self.member["endpoint"], at=at+1)
            with self.assertRaises(Blocked):
                self.enter(resume=True)
            self.interruption.update(at=at+2)
            with self.assertRaises(Stopped):
                self.enter(resume=True)
        self.assertEqual(self.calls.count("association"), 1)
        self.assertEqual(self.calls.count("fork"), 3)

    def test_earlier_receive_second_does_not_need_to_equal_the_later_commit_second(self):
        end = (site_control.now_ms() // 1000 + 2) * 1000
        tick = [end-1]
        self.wake = end+2
        self.after_read = lambda: tick.__setitem__(0, end)
        with patch.object(site_control, "now_ms", side_effect=lambda: tick[0]), self.assertRaisesRegex(
                Blocked, site_control.PAUSED):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            record = log.events[3]
            self.assertEqual(record["data"]["received"], end-1)
            self.assertEqual(record["at"], end//1000)
        with patch.object(site_control, "now_ms", return_value=end+10):
            self.assertEqual(self.enter(status=True)["result"], "site-association-received")
        self.assertEqual(self.calls.count("association"), 1)

    def test_commit_gate_at_first_deadline_cannot_spend_the_earlier_check(self):
        end = (site_control.now_ms() // 1000 + 2) * 1000
        self.wake = end
        tick = [end-1]
        append = controller.Journal.append

        def delayed(log, action, *args, **kwargs):
            if action == "site-received":
                tick[0] = end
            append(log, action, *args, **kwargs)
        with patch.object(site_control, "now_ms", side_effect=lambda: tick[0]), \
                patch.object(controller.Journal, "append", delayed), self.assertRaisesRegex(Blocked, "stale-goal"):
            self.enter()
        with locked(self.ctx.home / "driver") as log:
            self.assertNotIn("site-received", [e["action"] for e in log.events])
        self.assertEqual(self.calls.count("association"), 1)
        self.assertNotIn("fork", self.calls)
