"""A fictional original Run and a separate executor. No live commands, signatures or notifications."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_handoff
import test_once_cli
from delivery import controller, goal, orca, public_order, site_control
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.private_order import folder, put
from intake import continuity, goal_link, handoff, keeper, oneshot, origin, relay, seed, site_link, sources
from intake import native as preparation, sighting


def registration(ctx, name, args, *, timeout, issue):
    """Only the local native program is synthetic. Its final issue check is real."""
    group, verb, *rest = args
    assert name == "orca" and timeout == 30 and (group, verb) in (("repo", "add"), ("worktree", "create"))
    assert rest[:2] == ["--environment", "local"] and rest[-1] == "--json"
    issue()
    result = orca.call(ctx, verb, *rest[2:-1], group=group, full=False)
    return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))


class Target:
    def __init__(self, case, *, local=True, upstream=None, before_anchor=None):
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.trust = folder(self.root / "protected")
        self.home = folder(self.root / "goal")
        self.proofs = folder(self.home / "proofs")
        self.fragments = {}
        self.mail = mail = test_handoff.Mail()
        mail.route["orca"] = h("orca")
        self.caller = mail.route["session"]
        envelope = handoff.inbox(None, lambda _, *args: mail.invoke(
            SimpleNamespace(config=dict(binaries=dict(orca=mail.route["orca"]))), *args), mail.request)
        mail.calls.clear()
        put(self.home / "original", b"synthetic mandate")
        self.config = dict(version=1, location=directory(self.home), goal=sha256(b"synthetic mandate"),
                           received_at=envelope["delivered"] // 1_000_000, target=h("synthetic verification"),
                           owner=self.caller if local else test_handoff.SENDER, origin=upstream or self.caller,
                           coordinator=self.caller, run=mail.request["run"], generation=mail.request["generation"],
                           binaries=dict(orca=mail.route["orca"]),
                           stages=dict(intake=dict(needs=[], next="check"), other=dict(needs=[], next="verify")))
        if before_anchor:
            before_anchor(self)
        raw = wire(self.config)
        put(self.home / "mandate.json", raw)
        self.source = dict(root=str(self.home), anchor=sha256(raw), request=mail.request, envelope=envelope["envelope"],
                           target=self.config["target"], subject=h(["origin", "principal"]), stage="intake")
        self.link = h(self.source)
        self.now = self.config["received_at"]
        self.fragments["goal"] = wire(self.source)

    def prior(self):
        # Already enrolled under the legacy protocol. No empty first check.
        ctx = goal.Goal(self.home, self.source["anchor"])
        with ctx.journal() as log:
            verifier = self.record("verifier-bound", by=self.config["origin"],
                                   session="orca_session_id:be000000-0000-4000-a000-000000000001")
            ctx.ingest(log, [verifier])

    def external(self, root, name, error):
        if name not in self.fragments:
            raise Blocked(error)
        return self.fragments[name]

    def watch(self, *, route=None):
        return goal_link.Watch(self.trust, self.source["subject"], expected=self.link, route=route)

    def record(self, kind, **values):
        row = dict(kind=kind, by=values.pop("by", self.config["owner"]), goal=self.config["goal"],
                   at=self.now, **values)
        proof = b"test-only independent observation " + wire(row)
        put(self.proofs / sha256(proof)[7:], proof)
        raw = wire(dict(row, proof=sha256(proof)))
        return sha256(raw), raw

    def approved(self, key, order, ready):
        expected, raw = self.record("admitted", order=order)
        self.fragments["goal-admitted"] = raw
        self.fragments["goal-admission"] = wire(dict(key=key, link=self.link, ready=ready, expected=expected))

    def native(self, ctx, name, args, **kwargs):
        assert name == "orca" and args[1] == "run-current" and ctx.config == self.config
        return SimpleNamespace(stdout=wire(dict(ok=True, result=dict(run=self.mail.run))), returncode=0)


class BeforeAdmission(unittest.TestCase):
    def setup_target(self, *, local=True, upstream=None, before_anchor=None):
        t = self.target = Target(self, local=local, upstream=upstream, before_anchor=before_anchor)
        self.ports = Mock(scope=t.link)
        self.ports.identity.return_value = dict(subject=t.source["subject"], through=t.now // 1000 + 3600)
        for p in (patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": t.caller}, clear=True),
                  patch.object(sources, "Sources", return_value=self.ports),
                  patch.object(sources, "original", side_effect=t.external),
                  patch.object(goal, "now_ms", side_effect=lambda: t.now),
                  patch.object(goal.native, "notify", side_effect=AssertionError("no delivery")),
                  patch.object(orca, "invoke", side_effect=t.native),
                  patch.object(origin, "invoke", side_effect=t.mail.invoke),
                  patch.object(goal_link, "invoke", side_effect=t.mail.invoke)):
            p.start()
            self.addCleanup(p.stop)
        if upstream is None:
            t.prior()
        return t

    def cli(self, event):
        code, raw = test_cli.invoke([str(seed.ENTRY), "watch", "--event", event, "--trust", str(self.target.trust)])
        self.assertNotIn(self.target.caller.encode(), raw)
        self.assertNotIn(self.target.mail.row["id"].encode(), raw)
        self.assertEqual(code, 1)
        return frame(raw)

    def test_entrusted_before_item_timeout_duplicates_and_no_live_process(self):
        t = self.setup_target()
        t.mail.rows.clear()
        initial = self.cli("entrusted")
        self.assertEqual(initial["reason"], "goal-uncovered")
        self.assertEqual(initial["next_at"], t.now + 900000)
        t.now += 1800001
        self.assertEqual(self.cli("timeout")["foreground"], ["owner", "origin"])
        self.assertEqual(self.cli("resume")["foreground"], [])
        self.assertFalse(any(a[0] == "bot" for a in t.mail.calls))
        self.ports.ask.assert_not_called()
        self.assertNotIn("admitted", goal_link.EVENTS)

    def test_no_foreign_notification_or_caller_selected_goal(self):
        t = self.setup_target(local=False)
        t.now += 900001
        self.assertEqual(self.cli("timeout")["reason"], "goal-handoff-required")
        self.ports.scope = h("other")
        self.assertEqual(self.cli("native")["reason"], goal_link.WRONG)
        self.ports.scope = t.link
        t.mail.run["consumer_generation"] += 1
        self.assertEqual(self.cli("resume")["reason"], "wrong-origin-run")

    def test_strict_foreground_cannot_fall_back_to_unlinked_policy(self):
        t = self.setup_target()
        with patch.object(oneshot, "fact", return_value={}), patch.object(oneshot, "sponsor") as join:
            code, raw = test_cli.invoke([str(seed.ENTRY), "foreground", "--mode", "prepare",
                                         "--require-goal", "--trust", str(t.trust)])
        self.assertEqual((code, frame(raw)["reason"]), (1, goal_link.WRONG))
        join.assert_not_called()

    def test_origin_keeps_its_foreground_prompt_and_first_failure(self):
        t = self.setup_target()
        t.now += 900001
        policy = dict(coordinator=test_handoff.SENDER, goal=t.link, binaries=t.config["binaries"],
                      through=self.ports.identity.return_value["through"])
        comm = SimpleNamespace(root=t.trust, policy=policy, paths={}, scope=h(t.mail.route),
                               subjects=dict(origin=t.source["subject"]), binding=dict(id="run_other"))
        comm.enroll = lambda proof: setattr(comm, "key", proof["key"])
        with patch.object(oneshot, "fact", return_value=policy), patch.object(oneshot, "Commission", return_value=comm), \
                patch.object(oneshot, "check_paths"), patch.object(oneshot.peer, "runtime_locator", return_value=t.mail.route), \
                patch.object(oneshot, "serve_origin", side_effect=Blocked("lost-peer")):
            code, raw = test_cli.invoke([str(seed.ENTRY), "foreground", "--mode", "prepare",
                                         "--require-goal", "--trust", str(t.trust)])
        self.assertEqual((code, frame(raw)["reason"]), (1, "lost-peer"))
        self.assertEqual(frame(raw)["goal"]["foreground"], ["owner"])
        self.assertNotIn(t.caller.encode(), raw)
        self.assertEqual(comm.watch.wait_limit(15), 15)
        self.assertEqual(comm.watch.wait_limit(1800), 899.999)
        with comm.watch.watch.journal() as log:
            events = [entry["event"] for entry in goal.history(log, "check")]
            self.assertEqual(events[-2:], ["blocked", "before-return"])

    def test_order_requires_independent_original_exact_owner_and_matching_readback(self):
        t = self.setup_target()
        w = t.watch()
        order, ready = h("original order"), h("original ready")
        self.ports.ask.return_value = dict(order=order, ready=ready, opened_at=t.now)
        query = dict(key=w.key, event="admitted", order=order, link=t.link)
        with self.assertRaisesRegex(Blocked, goal_link.MISSING):
            w.answer(self.ports, query)
        t.approved(w.key, order, ready)
        for change in (dict(order=h("another")), dict(opened_at=t.now+1), dict(ready=h("late"))):
            with patch.dict(self.ports.ask.return_value, change), self.assertRaises(Blocked):
                w.answer(self.ports, query)
        expected = t.fragments["goal-admitted"]
        for invalid in (expected.rstrip(), wire(dict(frame(expected), by=test_handoff.SENDER))):
            with patch.dict(t.fragments, {"goal-admitted": invalid}), self.assertRaises(Blocked):
                w.answer(self.ports, query)
        for _ in range(2):
            self.assertEqual(t.watch().answer(self.ports, query)["order"], order)
        with w.watch.journal() as log:
            self.assertEqual(sum(row["kind"] == "admitted" for group in goal.history(log, "facts")
                                 for row in group.values()), 1)
            with self.assertRaisesRegex(Blocked, "goal-busy"):
                t.watch().observe("resume")
        with self.assertRaisesRegex(Blocked, "goal-already-admitted"):
            w.gate("entrusted", starting=True)
        t.now += 1
        t.approved(w.key, order, ready)
        with self.assertRaisesRegex(Blocked, goal_link.WRONG):
            t.watch().answer(self.ports, query)

    def test_mixed_binaries_and_reused_run_refused(self):
        t = self.setup_target()
        w = t.watch()
        query = dict(key=w.key, event="entrusted", link=t.link)
        self.ports.ask.return_value = w.answer(self.ports, query)
        permit = dict(goal=t.link, origin=dict(key=w.key), coordinator=test_handoff.SENDER,
                      binding=dict(id="run_other"), binaries=t.config["binaries"])
        self.assertTrue(goal_link.check(self.ports, permit, "entrusted")["available"])
        for change in (dict(binding=dict(id=t.config["run"])), dict(coordinator=t.caller),
                       dict(binaries=dict(orca=h("other program")))):
            with self.assertRaisesRegex(Blocked, goal_link.WRONG):
                goal_link.check(self.ports, dict(permit, **change), "entrusted")

    def test_unrelated_block_cannot_conceal_the_blocked_step(self):
        t = self.setup_target()
        w = t.watch()
        item = t.record("blocked", stage="intake", resolver=t.caller, reason="dependency", condition="original")
        state = w.observe("blocked", originals=[item])
        self.assertEqual(state["plan"]["available"], ["other/verify"])
        with self.assertRaisesRegex(Blocked, "goal-not-available"):
            w.gate("resume")
        with self.assertRaisesRegex(Blocked, "original-failure"):
            with goal_link.returning(Mock(side_effect=Blocked("lost-peer"))):
                raise Blocked("original-failure")


class AnonymousChannel(unittest.TestCase):
    def test_local_backoff_honors_millisecond_observer_deadline(self):
        with patch.object(relay.socket, "socket"):
            observer = relay.Observer(3, h("synthetic order"))
        observer.last = dict(next_at=1007)
        with patch.object(goal, "now_ms", return_value=1000), patch.object(observer, "boundary") as wake, \
                patch.object(controller.time, "sleep") as delay, patch.object(controller.time, "time", return_value=1):
            self.assertEqual(observer.wait_limit(), 1)
            self.assertEqual(controller.supervised_sleep(SimpleNamespace(goal=observer), 30), 0.007)
            delay.assert_called_once_with(0.007)
            wake.assert_called_once_with("native")

    def test_anonymous_observer_order_wakes_and_disconnect(self):
        # A credential-free Python child, without a controller, sandbox or platform calls.
        program = """
import os, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from intake.relay import Observer
from delivery.common import fingerprint
fd = int(sys.argv[-1])
assert sys.argv[-2] == '--intake-watch-fd' and os.get_inheritable(fd)
os.set_inheritable(fd, False)
if sys.argv[2] == 'lost':
    os.close(fd)
    sys.exit(0)
order = fingerprint('only synthetic order')
observer = Observer(fd, order)
observer.attach(SimpleNamespace(anchor=order))
observer.boundary('native')
observer.boundary('timeout')
assert 1 <= observer.wait_limit() <= 300
observer.boundary('before-return')
observer.close()
"""
        order = h("only synthetic order")
        ctx = SimpleNamespace(ports=object(), supervised={})
        with tempfile.TemporaryDirectory() as private:
            options = dict(cwd=private, env={"HOME": private, "TMPDIR": private, "LC_ALL": "C"},
                           stdin=subprocess.DEVNULL, close_fds=True)
            for mode in ("complete", "lost"):
                argv = [sys.executable, "-IBS", "-c", program, str(seed.ENTRY.parent), mode]
                with patch.object(goal_link, "check", return_value=dict(next_at=None)) as call:
                    result, failure = relay.run(ctx, argv, options, order)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(failure, relay.FAIL if mode == "lost" else None)
                self.assertEqual([a.args[2] for a in call.call_args_list], [] if mode == "lost" else
                                 ["admitted", "native", "timeout", "before-return"])

    def test_no_payload_no_reordered_or_second_admission(self):
        order = h("only synthetic order")
        request = dict(event="admitted", order=order)
        for opened, body in ((False, dict(request, proof=h("executor proof"))),
                             (False, dict(request, order=h("other order"))),
                             (False, dict(request, event="native")), (True, request)):
            with patch.object(goal_link, "check", side_effect=AssertionError("invalid wake")), \
                    self.assertRaises(Blocked):
                relay.forward(None, None, order, body, opened)


class LinkedIntake(test_once_cli.SyntheticChain, unittest.TestCase):
    def protect(self, ctx):
        """The fictional host projects the actual retained enrollment and binding."""
        host = self.hst
        saved = keeper.registry(self.paths["monitor"], host.key, contents=True)
        rows = saved["rows"]
        slot = self.paths["monitor"] / host.key[7:]
        bound = frame(raw_file(slot / "site-binding"))
        record = self.test.case.custodian.record
        comm = host.clients["coordinator"].commission
        registered = rows["open"]["registration"]
        self.assertEqual(h(record), registered["site"])
        self.assertEqual(saved["site_intent"]["head"], bound["head"])
        self.assertEqual(rows["receipt-site"], dict(record=sha256(wire(bound)), binding=bound["binding"]))
        self.assertEqual(bound["intent"], h(rows["intent-site"]))
        intent = dict(at=bound["at"], head=bound["head"], intent=bound["intent"],
                      start=saved["site_intent"]["at"], received=saved["site_intent"]["received"],
                      until=rows["intent-site"]["inputs"]["next_at"], record=rows["receipt-site"]["record"])
        mandate = {name: record[name] for name in ("key", "scope", "custodian", "archive")}
        mandate.update(commission=record["projection"]["commission"], at=record["at"],
                       through=comm.policy["through"] * 1000, driver=h("driver"), judge=h("judge"))
        signed = dict(key=host.key, registration=h(registered), head=bound["head"], receipt=rows["receipt-site"],
                      grant=ctx.grant, signature=ctx.inputs["grant.sig"],
                      issuer=ctx.policy["issuer"], at=ctx.policy["issued_at"])
        archive = dict(registered=registered, held=record, mandate=mandate, signed=signed, bound=intent,
                       custody=directory(slot), original=h("synthetic custody"), order=ctx.anchor,
                       grant=ctx.grant, signature=signed["signature"], issuer=signed["issuer"],
                       repo=ctx.checkout, location=ctx.location)
        opening = raw_file(ctx.home / "driver" / "head").decode()
        member = dict(pid=os.getpid(), parent=os.getppid(), role="driver", mode="accept",
                      pin=h(archive), domain=mandate["driver"], access=h("synthetic access"),
                      at=ctx.policy["issued_at"] * 1000, previous=opening, interruption=None,
                      run=ctx.config["run"], generation=ctx.config["generation"],
                      endpoint=comm.members["coordinator"]["launch"],
                      through=min(comm.members[r]["through"] for r in ("monitor", "coordinator")) * 1000)
        self.facts["order-" + ctx.anchor[7:]] = archive
        self.facts["member-" + str(os.getpid())] = member

    def setup_chain(self, *, receipt, read=None):
        make_socket = socket.socket
        send, receive = oneshot.send, oneshot.receive
        attach, association = relay.Observer.attach, relay.association
        self.facts = {}
        t = self.target = Target(self)
        test, mail, self.device, self.paths, self.field, _ = self.chain(goal=t.link)
        self.test, self.hst = test, test.hst
        case, hst = test.case, test.hst
        comm = hst.clients["origin"].commission
        comm.proof = hst.proof
        original_call = orca.call

        def native(ctx, *args, **kwargs):
            if isinstance(ctx, goal.Goal):
                self.assertEqual(args, ("run-current", "--from", ctx.config["coordinator"]))
                return dict(run=mail.run)
            return original_call(ctx, *args, **kwargs)

        case.activate(patch.object(goal.native, "notify", side_effect=AssertionError("no native notification")))
        case.activate(patch.object(orca, "call", side_effect=native))
        case.activate(patch.object(preparation, "invoke", registration))
        original_fact = sources.fact
        case.activate(patch.object(sources, "fact", side_effect=lambda root, name, failure:
                                   frame(t.external(root, name, failure)) if root == t.trust
                                   else original_fact(root, name, failure)))
        original_bytes = sources.original
        case.activate(patch.object(sources, "original", side_effect=lambda root, name, failure:
                                   t.external(root, name, failure) if root == t.trust
                                   else original_bytes(root, name, failure)))
        case.activate(patch.object(goal_link, "invoke", side_effect=mail.invoke))
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=t.caller):
            t.prior()
            comm.watch = t.watch(route=mail.route)
            comm.watch.gate("entrusted")
        self.events = []
        self.drives = 0
        self.receipt = receipt

        def attached(observer, ctx):
            attach(observer, ctx)
            self.assertIs(ctx.goal.first, ctx)
            self.assertTrue(ctx.site_required and public_order.public(ctx))
            self.protect(ctx)

        def first(ctx):
            port = hst.clients["coordinator"]
            commission = port.commission
            self.assertEqual((commission.action, commission.key, commission.policy["goal"]),
                             ("accept", hst.key, t.link))
            self.assertIs(ctx.goal.first, ctx)
            self.assertEqual(self.drives, 0)
            site_link.challenge(commission, port.registration)
            return read(ctx, association) if read is not None else association(ctx)

        def stop(ctx, args, log):
            self.drives += 1
            self.assertEqual(self.events, ["admitted"])
            self.assertTrue((t.home / "continuity/head").exists())
            self.assertIsInstance(ctx.goal, relay.Observer)
            self.assertEqual(ctx.anchor, frame(t.fragments["goal-admitted"])["order"])
            self.assertFalse(args.status or args.resume)
            self.assertIsNone(ctx.goal.first)
            self.assertEqual([e["action"] for e in log.events],
                             ["open", "site-intent", "site-observed", "site-received"])
            self.assertEqual(log.events[2]["data"]["seen"].encode(), ctx.goal.association_seen)
            self.assertEqual(ctx.site_receipt, log.head)
            self.assertEqual(log.events[3]["data"]["association"]["order"], ctx.anchor)
            ctx.goal.boundary("task-exit")
            return test.stop(ctx, args, log)

        def launch(ctx, argv, options, order):
            # One synchronous pump on an anonymous pair instead of a second process.
            # Preserve the driver's own framing, expiry checks and passive observations.
            replies, failures = [], []
            with patch.object(socket, "socket", make_socket):
                driver, parent = socket.socketpair()
            parent.settimeout(3)

            def pump(sock):
                self.assertIs(sock, driver)
                with sighting.observe(None):
                    request = receive(parent)
                    if "read" in request:
                        self.assertEqual(self.events, ["admitted"])
                        until = goal_link.earliest(replies[0]["next_at"], ctx.grant_expires * 1000,
                                                  ctx.supervised["through"] * 1000)
                        self.assertEqual((request["read"], request["order"], request["until"]),
                                         ("association", order, goal_link.command_limit()))
                        self.assertLessEqual(request["until"], until)
                        self.facts["request-" + h(request)[7:]] = request
                        try:
                            reply = relay._read(ctx.ports, ctx.supervised, order, request, until)
                        except Blocked as error:
                            # relay.run keeps the coordinator's refusal separately.
                            failures.append(error.reason)
                            parent.close()
                            raise
                        send(parent, reply, next_at=request["until"])
                    else:
                        self.events.append(request["event"])
                        if request["event"] == "admitted" and self.receipt:
                            t.now = time.time_ns() // 1_000_000
                            t.approved(hst.key, order, sha256(raw_file(hst.order / "ready.json")))
                        if failures:
                            raise Blocked(relay.FAIL)
                        try:
                            reply = relay.forward(ctx.ports, ctx.supervised, order, request, bool(replies))
                        except Blocked as error:
                            failures.append(error.reason)
                            raise
                        replies.append(reply)
                        send(parent, reply)
                return receive(sock)

            with driver, parent, patch.object(oneshot, "receive", side_effect=pump), \
                    patch.object(sources, "peer_pid", return_value=os.getppid()), \
                    patch.object(relay.socket, "socket", return_value=driver):
                result = test.run_child([*argv, "--intake-watch-fd", str(driver.fileno())], **options)
                return result, failures[0] if failures else None

        case.activate(patch.object(site_control, "fact", side_effect=lambda name: frame(wire(self.facts[name]))))
        case.activate(patch.object(relay.Observer, "attach", attached))
        case.activate(patch.object(relay, "association", side_effect=first))
        case.activate(patch.object(relay, "run", side_effect=launch))
        case.activate(patch.object(controller, "drive", side_effect=stop))

    def front(self, mode):
        code, raw = test_cli.invoke([str(seed.ENTRY), "foreground", "--mode", mode, "--require-goal",
                                     "--trust", str(self.test.case.trust)])
        self.assertEqual(code, 1)
        self.assertNotIn(self.target.caller.encode(), raw)
        self.assertNotIn(self.target.link.encode(), raw)
        return frame(raw)["reason"]

    def test_linked_foreground_after_bootstrap_before_drive(self):
        self.setup_chain(receipt=True)
        self.assertEqual(self.front("prepare"), "goal-uncovered")
        self.assertFalse(self.hst.argv)
        self.assertEqual(self.front("accept"), "controller-stopped")
        self.assertEqual(self.hst.exits[0]["reason"], "synthetic-stop-before-first-step")
        self.assertEqual(self.events, ["admitted", "task-exit", "before-return"])
        self.assertEqual(self.front("accept"), "controller-stopped")
        self.assertEqual((self.drives, len(self.hst.argv)), (1, 1))
        self.assertEqual([a for _, _, a in self.hst.calls].count("issue"), 1)
        self.assertEqual([a for _, _, a in self.hst.calls].count("goal-order"), 1)
        self.assertEqual(len(self.field.call_args.kwargs["references"]), 10)
        self.assertFalse((self.hst.order / "state/v1").exists())

    def test_first_driver_can_read_once_with_both_writers_locked(self):
        received = []
        # Real framing on the original foreground pair, with a synchronous pump in
        # place of the synthetic host's monitor process. Never listen on an address.
        sender, receiver = socket.socketpair()
        for sock in (sender, receiver):
            self.addCleanup(sock.close)
            sock.settimeout(3)
        send, receive = oneshot.send, oneshot.receive

        def read(ctx, association):
            host = self.hst
            client, peer = host.clients["coordinator"], host.peers["monitor"]

            def pump(channel):
                self.assertIs(channel, sender)
                request = receive(receiver)
                host.calls.append(("coordinator", "monitor", request["action"]))
                self.assertEqual(request["query"], dict(key=host.key, kind="association",
                                 until=goal_link.earliest(ctx.goal.last["next_at"], ctx.policy["expires_at"] * 1000)))
                send(receiver, frame(peer.respond(wire(request), client.client)))
                return receive(channel)

            def exchange(request, issuer):
                with patch.object(oneshot, "send", send), patch.object(oneshot, "receive", pump):
                    return oneshot.Bound.exchange(client, request, issuer)

            saved = keeper.registry(self.paths["monitor"], host.key, contents=True)
            rows = saved["rows"]
            self.assertEqual(next(reversed(rows)), "launch")
            self.assertTrue(host.peers["monitor"].monitor.history_evidence)
            pos = len(host.calls)
            with patch.object(client, "exchange", exchange), \
                    patch.object(client, "channels", {"monitor": sender}, create=True):
                value = association(ctx)
            received.append(value)
            seen = frame(ctx.goal.association_seen)
            self.assertEqual((seen["stage"], seen["order"], seen["until"]),
                             ("return", ctx.anchor, goal_link.command_limit()))
            self.assertTrue(peer.monitor.read_attempted)
            self.assertIsNone(peer.monitor.first_opening)
            self.assertEqual(host.calls[pos:], [("coordinator", "monitor", "lookup"),
                                                ("monitor", "origin", "current"),
                                                ("monitor", "origin", "current")])
            bound = dict(self.test.case.custodian.expected, order=ctx.anchor, **{
                k: ctx.inputs[k + ".json"] for k in ("field", "requirement", "previous")})
            self.assertEqual(value, dict(bound, binding=rows["receipt-site"]["binding"]))
            self.assertEqual(sha256(wire(bound)), value["binding"])
            after = len(host.calls)
            with self.assertRaisesRegex(Blocked, relay.FAIL):
                association(ctx)
            self.assertEqual(len(host.calls), after)
            with self.assertRaisesRegex(Blocked, site_link.PENDING):
                client.ask("lookup", dict(key=host.key, kind="association", until=seen["until"]))
            self.assertEqual(host.calls[after:], [("coordinator", "monitor", "lookup")])
            self.assertEqual(keeper.registry(self.paths["monitor"], host.key, contents=True), saved)
            return value

        self.setup_chain(receipt=True, read=read)
        self.assertEqual(self.front("accept"), "controller-stopped")
        self.assertEqual(self.hst.exits[0]["reason"], "synthetic-stop-before-first-step")
        self.assertEqual(self.front("accept"), "controller-stopped")
        self.assertEqual((len(received), self.drives, len(self.hst.argv)), (1, 1, 1))
        self.assertEqual(self.events, ["admitted", "task-exit", "before-return"])
        for verb in ("site-bind", "issue", "goal-order"):
            self.assertEqual([a for _, _, a in self.hst.calls].count(verb), 1)

    def test_first_receipt_does_not_grant_execution_or_undo_a_recorded_stop(self):
        # Reach the actual driver's first checkpoint on the synthetic order.
        drive = controller.drive
        self.setup_chain(receipt=True)
        root = self.hst.order / "native/driver"
        checked = []

        def original(name):
            if name.startswith("execution-"):
                checked.append(raw_file(root / "head"))
                raise Blocked(site_control.PAUSED)
            return frame(wire(self.facts[name]))

        with patch.object(controller, "drive", drive), patch.object(site_control, "fact", side_effect=original), \
                patch.object(controller, "connected", side_effect=AssertionError), \
                patch.object(controller, "advance", side_effect=AssertionError):
            self.assertEqual(self.front("accept"), "controller-stopped")
            self.assertEqual(self.hst.exits[0]["reason"], site_control.PAUSED)
            head, raw = raw_file(root / "head"), raw_file(root / "events")
            self.assertEqual(checked, [head])
            self.assertEqual([frame(row + b"\n")["action"] for row in raw.splitlines()],
                             ["open", "site-intent", "site-observed", "site-received"])
            self.assertEqual(self.events, ["admitted", "before-return"])
            self.assertEqual(len([k for k in self.facts if k.startswith("request-")]), 1)
            rows = keeper.registry(self.paths["monitor"], self.hst.key, contents=True)["rows"]
            self.assertEqual(rows["stopped"]["reason"], "controller-stopped")
            self.assertEqual(self.front("status"), "controller-stopped")
            self.assertEqual((len(self.hst.argv), checked), (1, [head]))
            self.assertEqual((raw_file(root / "head"), raw_file(root / "events")), (head, raw))

    def test_unconfirmed_driver_exit_reopens_original_receipt_without_another_association(self):
        drive = controller.drive
        self.setup_chain(receipt=True)
        launch = relay.run.side_effect

        def interrupted(*args):
            # Only the child saw its own stop. The parent received no result.
            launch(*args)
            return SimpleNamespace(returncode=-1, stdout=b""), None

        with patch.object(relay, "run", side_effect=interrupted):
            self.assertEqual(self.front("accept"), "controller-interrupted")
        host = self.hst
        root = host.order / "native/driver"
        head, raw = raw_file(root / "head"), raw_file(root / "events")
        rows = keeper.registry(self.paths["monitor"], host.key, contents=True)["rows"]
        self.assertNotIn("stopped", rows)
        key = "member-" + str(os.getpid())
        self.facts[key] = dict(self.facts[key], mode="status", previous=head.decode(),
                               access=h("independent reader"), at=time.time_ns() // 1_000_000)
        with patch.object(controller, "drive", drive), patch.object(controller, "connected", side_effect=AssertionError), \
                patch.object(controller, "advance", side_effect=AssertionError), \
                patch.object(relay, "association", side_effect=AssertionError):
            code, response = test_cli.invoke([str(seed.ENTRY), "foreground", "--mode", "status", "--require-goal",
                                              "--trust", str(self.test.case.trust)])
            self.assertEqual(code, 0, response)
            self.assertEqual(self.hst.argv[-1][-1], "--status")
            self.assertEqual(self.hst.exits[-1]["result"], "site-association-received")
            self.assertEqual(self.hst.exits[-1]["pending"], "site-validation")
            self.assertFalse(frame(response)["deployment_authorized"])
            self.assertEqual((raw_file(root / "head"), raw_file(root / "events")), (head, raw))
            self.assertEqual(self.events, ["admitted", "task-exit", "before-return"])
            self.assertEqual(len(host.argv), 2)
            self.assertEqual(keeper.registry(self.paths["monitor"], host.key, contents=True)["rows"], rows)
            for verb in ("issue", "site-bind", "goal-order"):
                self.assertEqual([a for _, _, a in self.hst.calls].count(verb), 1)

    def test_lost_monitor_history_cannot_be_replaced_by_new_admission_or_status(self):
        def read(ctx, association):
            host = self.hst
            monitor = host.peers["monitor"].monitor
            pos = len(host.calls)
            self.assertEqual(monitor.first_opening[0], host.key)
            self.assertTrue(monitor.history_evidence)
            with patch.object(monitor, "history_evidence", None), \
                    patch.object(monitor, "check_window", wraps=monitor.check_window) as check, \
                    self.assertRaisesRegex(Blocked, relay.FAIL) as refused:
                association(ctx)
            check.assert_called_once_with(host.peers["monitor"].permit)
            reply = frame(host.clients["coordinator"].proofs[-1])
            self.assertEqual(reply["result"], dict(refused=continuity.UNKNOWN))
            self.assertTrue(monitor.read_attempted)
            self.assertIsNone(monitor.first_opening)
            with self.assertRaisesRegex(Blocked, relay.FAIL):
                association(ctx)
            self.assertEqual(host.calls[pos:], [("coordinator", "monitor", "lookup")])
            raise refused.exception

        self.setup_chain(receipt=True, read=read)
        self.assertEqual(self.front("accept"), continuity.UNKNOWN)
        self.assertEqual(self.hst.exits[0]["reason"], relay.FAIL)
        journal = raw_file(self.hst.order / "native/driver/events")
        self.assertEqual([frame(row + b"\n")["action"] for row in journal.splitlines()],
                         ["open", "site-intent", "site-observed"])
        head = keeper.registry(self.paths["monitor"], self.hst.key)
        self.assertEqual(self.front("status"), "controller-stopped")
        self.assertEqual(keeper.registry(self.paths["monitor"], self.hst.key), head)
        self.assertEqual(raw_file(self.hst.order / "native/driver/events"), journal)
        self.assertEqual((self.drives, len(self.hst.argv)), (0, 2))
        self.assertEqual(self.hst.argv[1][-1], "--status")
        self.assertEqual(self.hst.exits[1]["reason"], site_control.PENDING)
        for verb in ("issue", "site-bind", "goal-order"):
            self.assertEqual([a for _, _, a in self.hst.calls].count(verb), 1)

    def test_no_admission_evidence_no_drive_no_second_launch(self):
        self.setup_chain(receipt=False)
        self.assertEqual(self.front("accept"), goal_link.MISSING)
        self.assertEqual(self.drives, 0)
        self.assertEqual(self.hst.exits[0]["reason"], relay.FAIL)
        rows = keeper.registry(self.paths["monitor"], self.hst.key, contents=True)["rows"]
        self.assertIn("launch", rows)
        self.assertNotIn("stopped", rows)
        checkpoint, = [v for k, v in rows.items() if k.startswith("checkpoint-")]
        observed = self.hst.overrides["interruption"] = dict(
            authority=self.hst.clients["monitor"].commission.authority, launch=h(rows["launch"]),
            snapshot=h(checkpoint), state="unknown", at=int(time.time()), event=h("fictional process tree"))
        self.assertEqual(self.front("resume"), "unconfirmed-interruption")
        self.assertEqual(len(self.hst.argv), 1)
        observed.update(state="interrupted")
        self.receipt = True
        self.events.clear()
        self.assertEqual(self.front("resume"), "controller-stopped")
        self.assertEqual(self.drives, 0)
        self.assertEqual(self.hst.exits[1]["reason"], site_control.PENDING)
        self.assertEqual(len(self.hst.argv), 2)
        self.assertIn("--resume", self.hst.argv[1])
        self.assertIsNone(self.hst.peers["monitor"].monitor.first_opening)
        self.assertEqual(self.hst.argv[0][:-2], self.hst.argv[1][:-3])
        self.assertEqual([a for _, _, a in self.hst.calls].count("issue"), 1)
