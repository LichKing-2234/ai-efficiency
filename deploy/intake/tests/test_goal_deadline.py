"""The real goal request, reply and write gates with one synthetic clock and no external effects."""
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_supervised
from delivery import goal, goal_access, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import frame, wire
from delivery.journal import locked
from intake import batch, custody, entry, goal_link, peer, relay, supervised

sample = test_supervised.sample


def release_first(origin):
    """An owner original about A, independent of expiry and of any other assignment."""
    return origin.t.record("released", ref=origin.ref, reason="resolved")


class Deadline(unittest.TestCase):
    def setUp(self):
        self.origin = x = test_supervised.Delegated()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.t = t = x.t
        x.batch["originals"].remove(x.ref)
        self.due = t.now + 25
        self.clock = patch.object(time, "time", side_effect=lambda: t.now / 1000)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        # Keep Peer.respond and Sources.ask/check on the real path. Only
        # credentials, native calls, transport and the order are fixtures.
        self.host = host = SimpleNamespace(case=SimpleNamespace(trust=t.trust, home=t.home), calls=[],
                                           clients={}, peers={}, now=t.now//1000, until=t.now//1000+100)
        scope = h(t.mail.route)
        t.fragments["route"] = wire(dict(scope=scope, route=t.mail.route))
        for role in ("origin", "coordinator"):
            port = host.clients[role] = test_cli.LocalPort(host, role)
            port.scope = port.client["scope"] = scope
        host.peers["origin"] = peer.Peer("origin", host.clients["origin"], t.trust)
        self.ports = p = host.clients["coordinator"]
        self.permit = dict(goal=t.link, origin=dict(key=t.watch().key), coordinator=p.client["session"],
                           binding=dict(id="run_execution"), binaries=t.config["binaries"])
        self.ctx = SimpleNamespace(root=t.root / "exec", ports=p, pin={"synthetic": True}, config={"workers": []})
        self.ctx.root.mkdir()
        self.original = SimpleNamespace(anchor=h("order"), grant=h("grant"), checkout=h("checkout"),
                                        policy=dict(issuer=h("issuer"), expires_at=host.until), inputs={}, active=Mock())
        self.launch = dict(anchor=self.original.anchor, grant=self.original.grant, repo=self.original.checkout)
        self.book = SimpleNamespace(ports=p, key=self.permit["origin"]["key"], rows={}, base=t.root, check=Mock(),
                                    save=Mock(side_effect=Blocked("stopped-before-write")))

    def enroll(self, event="entrusted", *, other=None, waiting=False):
        x = self.origin
        if waiting:
            block = x.record("blocked", 0, stage="intake", reason="dependency",
                             resolver=x.config["owner"], condition="finish")
            x.record("stage-done", 25, stage="other")
            x.record("holder-wait", 4000, holder=h(x.holder), stage="intake", blocker=block,
                     channel="dispatch:ctx_9", trigger="handoff", until=self.due)
        else:
            x.ref = x.worker(1, 1_900_000, until=self.due-sample.START)
        if other:
            self.other = x.worker(2, 1_900_001, stage=other)
        x.stage()
        x.accept()
        with patch.object(goal.native, "probe", return_value=True):
            state = x.tick(event)
        self.assertEqual(state["next_at"], self.due)
        self.assertTrue(state["can_return"])

    def delay_reply(self, effect):
        exchange = self.ports.exchange

        def receive(request, role):
            raw, issuer = exchange(request, role)
            response = frame(raw)
            self.assertEqual(response["result"]["next_at"], self.due)
            effect()
            self.assertLess(self.t.now, response["until"] * 1000)
            return raw, issuer

        return patch.object(self.ports, "exchange", side_effect=receive)

    def deliver(self, mode="start", local=lambda: None, *, interrupted=True, guard=None):
        def inspect(**kwargs):
            local()
            return self.ctx.pin

        def lookup(ports, key, kind):
            if kind == "interruption":
                return dict(launch=h(self.launch), snapshot=h({}), state="interrupted" if interrupted else "unknown")
            self.assertEqual(kind, "authorization")
            return dict(order=self.original.anchor, grant=self.original.grant, signer=self.original.policy["issuer"])

        if mode == "resume":
            self.book.rows = {"launch": self.launch}
            self.book.get = self.book.rows.__getitem__
        with patch.object(entry.site_link, "original"), \
                patch.object(entry, "reopen", return_value=self.original), patch.object(custody, "lookup", lookup), \
                patch.object(custody, "checkpoint", return_value={}), patch.object(entry.native, "check_run"), \
                patch.object(entry.seed, "check_store"), patch.object(entry.seed, "inspect_source", inspect), \
                patch.object(entry.policy, "guard", side_effect=guard), patch.object(entry, "controller",
                    side_effect=AssertionError("no controller")):
            entry.delivery(self.ctx, self.permit, self.book, mode)

    def test_reply_transit_meets_or_crosses_the_only_assignment_end(self):
        self.enroll()
        for delta in (-1, 0, 1, 1100):
            with self.subTest(delta=delta), patch.object(self.t, "now", self.due-25):
                self.book.save.reset_mock()
                reason = "stopped-before-write" if delta < 0 else supervised.STALE
                with self.delay_reply(lambda: setattr(self.t, "now", self.due+delta)), \
                        self.assertRaisesRegex(Blocked, reason):
                    self.deliver()
                if delta < 0:
                    self.book.save.assert_called_once_with("launch", self.launch)
                else:
                    self.book.save.assert_not_called()
        self.assertEqual(len(self.host.calls), 4)

    def test_local_inspection_and_order_check_cannot_spend_expired_view(self):
        self.enroll()
        for where in ("inspection", "active"):
            for delta in (-1, 0, 1, 1100):
                with self.subTest(where=where, delta=delta), patch.object(self.t, "now", self.due-25):
                    def move(*_):
                        self.t.now = self.due + delta
                    self.book.save.reset_mock()
                    self.original.active.side_effect = move if where == "active" else None
                    with self.assertRaises(Blocked):
                        self.deliver(local=move if where == "inspection" else lambda: None)
                    self.assertEqual(self.book.save.call_count, int(delta < 0))

    def test_last_origin_read_follows_expensive_local_work(self):
        self.enroll()
        t = self.t
        for source in ("goal-checkpoint", "goal-batch", "head", "live"):
            with self.subTest(source=source), patch.dict(t.fragments), \
                    patch.dict(self.origin.workers["ctx_1"][1]["observation"]):
                def change():
                    if source == "goal-checkpoint":
                        t.fragments.pop(source)
                    elif source == "goal-batch":
                        t.fragments[source] = wire(dict(self.origin.batch, pending=[h("pending")]))
                    elif source == "head":
                        pin = frame(t.fragments["goal-checkpoint"])
                        t.fragments["goal-checkpoint"] = wire(dict(pin, head=h("different")))
                    else:
                        self.origin.workers["ctx_1"][1]["observation"]["addressable"] = False
                with self.assertRaises(Blocked):
                    self.deliver(local=change)
                self.book.save.assert_not_called()

    def test_resume_requires_confirmed_interruption_and_unexpired_reply(self):
        self.enroll("resume")
        with self.assertRaisesRegex(Blocked, "unconfirmed-interruption"):
            self.deliver("resume", interrupted=False)
        self.book.save.assert_not_called()
        with self.delay_reply(lambda: setattr(self.t, "now", self.due)), self.assertRaises(Blocked):
            self.deliver("resume")
        self.book.save.assert_not_called()
        self.assertEqual(list(self.book.rows), ["launch"])

    def terminal(self):
        x = self.origin
        x.ref = x.worker(1, 1_900_000)
        ref = x.worker(2)
        row, show = x.workers["ctx_2"]
        claim = self.t.fragments["goal-fact-" + ref[7:]]
        prefix = sample.iso(sample.START + 4000).split(".")[0]
        dispatch = prefix + ".511Z"
        row.update(status="completed", completed_at=prefix + ".512Z")
        show["dispatch"].update(status="completed", completedAt=dispatch, capabilityRevokedAt=dispatch)
        show["worker"].update(state="settled", stage="succeeded")
        self.assertEqual(show["observation"]["status"], "live")
        return row, show, claim, prefix + ".513Z"

    def test_released_links_need_native_dispatch_and_cannot_hide_a_changed_task_clock(self):
        x, t = self.origin, self.t
        row, show, claim, changed = self.terminal()
        original = goal_access.project(x.config, claim, row, show, t.now-1, t.now+1000)
        t.fragments["goal-observation-" + sha256(original)[7:]] = original
        x.batch["observations"] = [sha256(original)]
        released = dict(dispatch_id=None, assignee_handle=None)
        with patch.dict(row, released):
            with patch.object(x, "dispatch", side_effect=Blocked("missing-dispatch")), self.assertRaises(Blocked):
                x.read()  # Prior evidence does not authorize inventing a fresh projection.
            prepared = x.stage()
            indexed, = [frame(v)["observation"] for v in prepared.observations
                        if "linkage" in frame(v)["observation"]]
            self.assertEqual(indexed["linkage"]["status"], "completed")
            self.assertEqual(indexed["task_status"], row["status"])
            self.assertEqual(indexed["also"]["task-ended"], row["completed_at"])
            self.assertEqual(indexed["clock"], show["dispatch"]["completedAt"])
            self.assertEqual(indexed["also"]["lost"], show["dispatch"]["capabilityRevokedAt"])
            self.assertIsNone(row["dispatch_id"])
            self.assertIsNone(row["assignee_handle"])
        x.accept()
        for event, mode in (("entrusted", "start"), ("resume", "resume"), ("before-return", None)):
            head = x.tick(event)["head"]
            events = t.home / "continuity/events"
            before = events.read_bytes()
            for links in (released, {}):
                with self.subTest(event=event, links=links), patch.dict(row, links):
                    x.accept()  # Idempotent import is not a live check.
                    self.assertEqual(x.gate(event)["head"], head)
                    with patch.dict(row, completed_at=changed):
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            x.gate(event)
                        if mode:
                            self.book.save.reset_mock()
                            with self.assertRaisesRegex(Blocked, "independent-goal-check-unavailable"):
                                self.deliver(mode)
                            self.book.save.assert_not_called()
                    if mode:
                        with self.assertRaisesRegex(Blocked, "stopped-before-write"):
                            self.deliver(mode)
            self.assertEqual(events.read_bytes(), before)

    def test_terminal_status_is_part_of_the_same_source_even_after_release(self):
        x, t = self.origin, self.t
        row, show, claim, _ = self.terminal()
        raw = goal_access.project(x.config, claim, row, show, t.now-1, t.now+1000)
        t.fragments["goal-observation-" + sha256(raw)[7:]] = raw
        x.batch["observations"] = [sha256(raw)]
        with patch.dict(row, status="failed"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.read()
        x.stage()
        x.accept()
        for event, mode in (("entrusted", "start"), ("resume", "resume"), ("before-return", None)):
            x.tick(event)
            for links in ({}, dict(dispatch_id=None, assignee_handle=None)):
                with self.subTest(event=event, released=bool(links)), patch.dict(row, links):
                    x.accept()
                    self.assertTrue(x.gate(event)["available"])
                    with patch.dict(row, status="failed"):
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            x.gate(event)
                        if mode:
                            with self.assertRaisesRegex(Blocked, "independent-goal-check-unavailable"):
                                self.deliver(mode)
                            self.book.save.assert_not_called()
                        x.tick(event)  # A fresh head cannot cure the same contradiction.
                        with self.assertRaisesRegex(Blocked, batch.DRIFT):
                            x.gate(event)

    def test_earlier_task_only_source_stays_verifiable_after_a_new_dispatch_end(self):
        x = self.origin
        row, show, _, _ = self.terminal()
        row["status"] = "failed"
        with patch.dict(show["dispatch"], status="dispatched", completedAt=None, capabilityRevokedAt=None):
            x.stage()
            x.accept()
            x.tick("resume")
            self.assertTrue(x.gate("resume")["available"])
        # Later independent fields and display state may change. Neither
        # supplies a new Task clock nor turns the old worker into active work.
        row.update(dispatch_id=None, assignee_handle=None)
        show["observation"]["status"] = "dead"
        show["worker"]["stage"] = "failed"
        self.assertTrue(x.gate("resume")["available"])
        with patch.dict(row, status="completed"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.gate("resume")
        with patch.dict(show["dispatch"], dispatchedAt=sample.iso(sample.START-1)), self.assertRaises(Blocked):
            x.gate("resume")

    def test_archival_cannot_hide_conflicting_joint_originals(self):
        x, t = self.origin, self.t
        row, show, claim, _ = self.terminal()
        x.stage()
        x.accept()
        del x.workers["ctx_2"]
        for status in ("completed", "failed"):
            t.now += 1
            raw = goal_access.project(x.config, claim, dict(row, status=status), show, t.now, t.now+1000)
            if status == "completed":
                x.tick("resume", [x.observed(raw)])
                self.assertTrue(x.gate("resume")["available"])
            else:
                with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
                    x.tick("resume", [x.observed(raw)])
                with self.assertRaisesRegex(Blocked, supervised.STALE):
                    x.gate("resume")
                self.assertTrue(x.tick("resume")["pending_inputs"])
                with self.assertRaisesRegex(Blocked, supervised.STALE):
                    x.gate("resume")

    def test_terminal_index_requires_complete_reads_but_allows_archival(self):
        x = self.origin
        row, show, _, changed = self.terminal()
        x.worker(3, 1_900_001)
        x.stage()
        x.accept()
        x.tick("resume")
        row.update(dispatch_id=None, assignee_handle=None)
        for updates in (dict(completedAt=changed), dict(status="failed"), dict(capabilityRevokedAt=changed)):
            with self.subTest(updates=updates), patch.dict(show["dispatch"], updates), self.assertRaises(Blocked):
                x.gate("resume")

        def missing(ctx, verb, *args, **kwargs):
            if verb == "worker-show" and args[-1] == unavailable:
                raise Blocked("native-read-unavailable")
            return x.native(ctx, verb, *args, **kwargs)

        with patch.object(orca, "call", side_effect=missing):
            unavailable = "ctx_3"
            self.assertTrue(x.gate("resume")["available"])  # independent active assignment
            unavailable = "ctx_2"
            with self.assertRaisesRegex(Blocked, batch.MISSING):
                x.gate("resume")
            del x.workers["ctx_2"]
            self.assertTrue(x.gate("resume")["available"])  # no need for a retired Worker

        for change in (dict(truncated=True), dict(total=100), dict(nextCursor="next")):
            reads = []

            def partial(ctx, verb, *args, **kwargs):
                answer = x.native(ctx, verb, *args, **kwargs)
                if verb == "task-list":
                    reads.append(verb)
                    if len(reads) == 2:
                        return dict(answer, **change)
                return answer

            with self.subTest(change=change), patch.object(orca, "call", side_effect=partial), \
                    self.assertRaisesRegex(Blocked, batch.MISSING):
                x.gate("resume")

    def test_released_task_still_requires_one_complete_identity_on_every_index_read(self):
        x = self.origin
        row, show, _, changed = self.terminal()
        x.worker(3, 1_900_001)  # Another eligible worker cannot mask historical drift.
        x.stage()
        x.accept()
        x.tick("resume")
        original = row.copy()
        row.update(dispatch_id=None, assignee_handle=None)
        for change in (dict(run_id="run_other"), dict(created_by_run_generation=True), dict(spec="other"),
                       dict(dispatch_id="ctx_other"), dict(assignee_handle=original["assignee_handle"]),
                       dict(dispatch_id=original["dispatch_id"]), dict(status="dispatched"),
                       dict(truncated=True), dict(completed_at=None), dict(completed_at=changed)):
            with self.subTest(change=change), patch.dict(row, change), self.assertRaisesRegex(Blocked, batch.DRIFT):
                x.gate("resume")
        with patch.dict(row), self.assertRaisesRegex(Blocked, batch.DRIFT):
            del row["assignee_handle"]
            x.gate("resume")
        with patch.dict(x.workers, duplicate=(original, show)), self.assertRaisesRegex(Blocked, batch.DRIFT):
            x.gate("resume")

        for updates in (dict(completed_at=changed), dict(status="failed")):
            def after_holder(ctx, verb, *args, **kwargs):
                result = x.native(ctx, verb, *args, **kwargs)
                if verb == "worker-show" and args[-1] == "ctx_9":
                    row.update(updates)
                return result

            with patch.dict(row), patch.object(orca, "call", side_effect=after_holder), \
                    self.assertRaisesRegex(Blocked, batch.DRIFT):
                x.gate("resume")
        del x.workers["ctx_2"]  # Full archival retains the independently fixed evidence.
        self.assertTrue(x.gate("resume")["available"])

    def test_new_checked_head_can_use_another_same_stage_assignment(self):
        self.enroll("resume", other="intake")
        with self.delay_reply(lambda: setattr(self.t, "now", self.due)), self.assertRaises(Blocked):
            self.deliver("resume")
        self.book.save.assert_not_called()
        state = self.origin.tick("resume", [release_first(self.origin)])
        self.assertFalse(state["indeterminate"])
        self.assertEqual(state["active"], [self.other])
        with self.assertRaisesRegex(Blocked, "stopped-before-write"):
            self.deliver("resume")
        self.assertEqual(self.book.save.call_count, 1)
        self.assertTrue(self.book.save.call_args.args[0].startswith("resume-"))

    def test_another_stage_cannot_renew_the_expired_assignment(self):
        self.enroll(other="other")
        self.t.now = self.due
        state = self.origin.tick("entrusted", [release_first(self.origin)])
        self.assertFalse(state["indeterminate"])
        self.assertEqual(state["active"], [self.other])
        with self.assertRaisesRegex(Blocked, "goal-not-available"):
            self.deliver()
        self.book.save.assert_not_called()

    def test_holder_wait_expires_in_transit_before_return(self):
        self.enroll("before-return", waiting=True)

        def read(event):
            return goal_link.check(self.ports, self.permit, event, gate=False)

        def finish(delta):
            with self.delay_reply(lambda: setattr(self.t, "now", self.due+delta)), goal_link.returning(read):
                pass

        finish(-1)
        for delta in (0, 1, 1100):
            with self.subTest(delta=delta), patch.object(self.t, "now", self.due-25), \
                    self.assertRaisesRegex(Blocked, supervised.STALE):
                finish(delta)
        self.assertEqual(len(self.host.calls), 4)
        self.book.save.assert_not_called()

    def test_watch_cannot_return_after_slow_final_identity_read(self):
        self.enroll("before-return")
        identity = self.origin.ports.identity
        prior = identity.return_value

        def last(*args):
            if identity.call_count == 2:
                self.t.now = self.due
            return prior

        args = SimpleNamespace(trust=self.t.trust, event="before-return", wait_ms=0)
        with patch.object(identity, "side_effect", last), self.assertRaisesRegex(Blocked, supervised.STALE):
            identity.reset_mock()
            goal_link.early(args)
        self.assertEqual(identity.call_count, 2)

    def test_reply_carries_the_earliest_original_limit(self):
        self.due = self.t.now + 1025
        self.enroll()
        with patch.object(supervised, "MAX_AGE", 1):
            reply = goal_link.check(self.ports, self.permit, "entrusted")
        self.assertEqual(reply["next_at"], self.t.now + 1000)

    def test_real_intent_checks_again_after_retaining_originals(self):
        self.enroll()
        with locked(self.t.root / "empty-ledger", create=True) as journal:
            book = self.book = custody.Book(self.t.root, self.ports, self.book.key, journal)
            book.base = self.t.root

            def retain(raw):
                self.t.now = self.due

            with patch.object(book, "retain", side_effect=retain) as archive, \
                    patch.object(journal, "file", side_effect=AssertionError("no journal write")), \
                    self.assertRaisesRegex(Blocked, supervised.STALE):
                self.deliver()
            self.assertTrue(archive.called)
            self.assertFalse(journal.events)
            self.assertFalse(book.rows)

    def test_expiry_after_intent_never_starts_or_replays(self):
        self.enroll()
        self.book.save.side_effect = lambda name, value: self.book.rows.update({name: value})
        def guard(*args, **kwargs):
            self.t.now = self.due

        with self.assertRaisesRegex(Blocked, supervised.STALE):
            self.deliver(guard=guard)
        self.book.check.assert_called_once()
        self.book.save.assert_called_once_with("launch", self.launch)
        with self.assertRaisesRegex(Blocked, "existing-controller-state"):
            self.deliver()
        self.book.save.assert_called_once()

    def test_invalid_view_or_lost_reply_cannot_authorize_start(self):
        self.enroll()
        state = goal_link.check(self.ports, self.permit, "entrusted")
        for change in (dict(next_at=None), dict(next_at=False), dict(next_at=str(self.due)),
                       dict(next_at=self.t.now), dict(head="invalid"), dict(available=1),
                       dict(link=h("other")), dict(can_return=1), dict(order="bad")):
            with self.subTest(change=change), patch.object(self.ports, "ask", return_value=dict(state, **change)), \
                    self.assertRaises(Blocked):
                self.deliver()
            self.book.save.assert_not_called()
        for change in (dict(closed=[]), dict(closed="unverified"), dict(closed="cancelled")):
            with self.subTest(change=change), patch.object(self.ports, "ask", return_value=dict(state, **change)), \
                    self.assertRaises(Blocked):
                goal_link.check(self.ports, self.permit, "before-return", gate=False)
        with patch.object(self.ports, "exchange", side_effect=Blocked("lost-peer")) as lost, \
                self.assertRaisesRegex(Blocked, "lost-peer"):
            self.deliver()
        lost.assert_called_once()
        self.book.save.assert_not_called()

    def test_controller_limit_covers_the_process_event(self):
        self.enroll()
        channel = MagicMock()
        child = MagicMock()
        self.ctx.launch_until = self.due

        def delayed(*args, **kwargs):
            self.t.now = self.due
            sys.audit("subprocess.Popen", "synthetic", [], None, None)
            self.fail("expired start")

        child.fileno.return_value = 42
        with patch.object(relay.socket, "socketpair", return_value=(channel, child)), \
                patch.object(relay.subprocess, "Popen", delayed), self.assertRaisesRegex(Blocked, goal_link.STALE):
            relay.run(self.ctx, [], {}, self.original.anchor)

    def test_receiver_and_controller_spawn_recheck_the_current_millisecond(self):
        self.enroll()
        channel = MagicMock()
        child = MagicMock()
        child.fileno.side_effect = lambda: setattr(self.t, "now", self.due) or 42
        self.ctx.launch_until = self.due
        with patch.object(relay.socket, "socketpair", return_value=(channel, child)), \
                patch.object(relay.subprocess, "Popen", side_effect=AssertionError("no process")), \
                self.assertRaises(Blocked):
            relay.run(self.ctx, [], {}, self.original.anchor)
        order = self.original.anchor
        with patch.object(relay.socket, "socket", return_value=channel), patch.object(relay.oneshot, "send"), \
                patch.object(relay.oneshot, "receive", return_value=dict(
                    request=h(dict(event="admitted", order=order)), next_at=self.due)), \
                self.assertRaisesRegex(Blocked, relay.FAIL):
            relay.Observer(42, order).boundary("admitted")
