"""Only synthetic, read-only inputs. Any import, send, issuance or cross-Run read fails the test."""
import fcntl
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_goal_link
import test_handoff
from delivery import goal, orca
from delivery.common import Blocked, canonical, fingerprint as h, sha256
from delivery.flow import frame, wire
from intake import batch, goal_link, handoff, issuer, seed

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "test"), *sys.path]):
    import test_delivery_goal as fixture


class FirstBatch(unittest.TestCase):
    setup_target = test_goal_link.BeforeAdmission.setup_target

    def setUp(self):
        self.t = t = self.setup_target(upstream=test_handoff.SENDER)
        self.config, self.workers = t.config, {}
        t.now = fixture.START + 2_000_000
        self.ports.identity.return_value.update(session=t.caller, through=t.now // 1000 + 90)
        for p in (patch.object(batch, "invoke", side_effect=t.mail.invoke),
                  patch.object(orca, "call", side_effect=self.native),
                  patch.object(goal.Goal, "check", side_effect=AssertionError("no import or check"))):
            p.start()
            self.addCleanup(p.stop)
        self.series = [dict(id=t.mail.row["id"], envelope=t.source["envelope"])]
        key = h(["ae-orca-owner-handoff-v1", t.mail.request["handoff"]])
        self.holder = dict(key=key, anchor=t.source["anchor"], session=t.caller)
        self.batch = dict(holder=self.holder, series=self.series, at=t.now, through=t.now+10000, head=None,
                          originals=[], attempts=[], pending=[], decision=None)
        self.pin()

    def pin(self):
        t = self.t
        t.source.update(holder=h(self.holder))
        self.ports.scope = self.batch["link"] = t.link = h(t.source)
        t.fragments["goal"] = wire(t.source)

    def native(self, ctx, verb, *args, **kwargs):
        self.assertEqual(ctx.config, self.config)
        if verb == "task-list":
            self.assertEqual(args, ("--run", self.config["run"]))
            return dict(runId=args[1], tasks=[row for row, _ in self.workers.values()])
        if verb == "run-current":
            return dict(run=self.t.mail.run)
        self.assertEqual((verb, args[0]), ("worker-show", "--dispatch"))
        return self.workers[args[1]][1]

    def record(self, kind, ms, **values):
        t = self.t
        with patch.object(t, "now", fixture.START + ms):
            ref, raw = t.record(kind, **values)
        t.fragments["goal-fact-" + ref[7:]] = raw
        self.batch["originals"].append(ref)
        return ref

    def worker(self, n=1, ms=0, *, stage="intake", **options):
        ref = fixture.Continuity.worker(self, n, ms, stage=stage, **options)
        row, show = self.workers[f"ctx_{n}"]
        row.update(run_id=self.config["run"], created_by_run_generation=self.config["generation"])
        show["dispatch"].update(runId=self.config["run"])
        return ref

    def extend(self, seconds):
        m = self.t.mail
        message = f"msg_later_{seconds}"
        stamp = fixture.iso(self.config["received_at"] + seconds*1000).replace(".000Z", "Z")
        payload = dict(botRequest={**m.recent["payload"]["botRequest"], "for": "someone Orca cannot name"})
        row = dict(m.row, id=message, created_at=stamp, delivered_at=stamp, payload=canonical(payload).decode())
        check = dict(m.recent, id=message, payload=payload)
        m.mail.append(row)
        m.check.append(check)
        self.series.append(dict(id=message, envelope=handoff.envelope(row, check, m.request, initial=False)["envelope"]))

    def read(self, cli=False):
        self.t.fragments["goal-batch"] = wire(self.batch)
        # Use the same fictional UTC as goal.now_ms for local authority checks.
        clock = SimpleNamespace(time_ns=lambda: self.t.now * 1_000_000)
        with patch.object(handoff, "time", clock), patch.object(batch.origin, "time", clock):
            if cli:
                code, raw = test_cli.invoke([str(seed.ENTRY), "first-batch", "--trust", str(self.t.trust)])
                self.assertNotIn(self.t.caller.encode(), raw)
                self.assertNotIn(b"msg_", raw)
                return code, frame(raw)
            return batch.prepare(self.t.trust)

    def test_serial_verification_uses_the_actual_mandate_sample(self):
        self.worker()
        verify = goal.Goal.verify
        for delay in (0, -1, 1, 10000):
            seen = []

            def bound(ctx, **kwargs):
                if not kwargs:
                    return verify(ctx)
                with patch.object(goal, "now_ms", side_effect=[self.t.now+delay]) as clock:
                    try:
                        return verify(ctx, **kwargs)
                    finally:
                        seen.append(clock.call_count)

            with self.subTest(delay=delay), patch.object(goal.Goal, "verify", bound):
                if delay:
                    with self.assertRaisesRegex(Blocked, batch.DRIFT):
                        self.read()
                else:
                    self.read()
                self.assertEqual(seen, [1])

    def test_expanded_series_and_decision_recheck_each_live_snapshot(self):
        self.worker()
        for n in (1, 3, 5, 7):
            self.extend(n)
        t, m = self.t, self.t.mail
        m.route["request"] = dict(m.request, updates=[r["id"] for r in self.series[1:]])
        self.batch["decision"] = dict(route=m.route, expected=issuer.mandate(m.resolve()))
        original = self.read()
        m.calls.clear()
        index = m.expanded_mail(t.now)
        t.fragments["handoff-window"] = wire(index)
        self.assertEqual(self.read(), original)
        # Early receipt, then the series and the independent decision on both sides of the work.
        self.assertEqual(m.limits(), ["500", "1000", "2000"] * 5)
        self.assertEqual([a[1] for a in m.calls].count("check"), 5)
        self.assertEqual([a[-1] for a in m.calls if "--after" in a], ["e50", "e100"] * 2)
        t.fragments["handoff-window"] = wire(dict(index, ids=h("unrelated inventory")))
        with self.assertRaisesRegex(Blocked, handoff.TRUNCATED):
            self.read()
        self.assertFalse((t.home / "continuity").exists())
        self.ports.ask.assert_not_called()

    def test_expanded_series_without_a_decision_still_binds_the_chat_instance(self):
        self.worker()
        t, m = self.t, self.t.mail
        t.fragments["handoff-window"] = wire(m.expanded_mail(t.now))

        def move(ctx, name, args):
            result = m.invoke(ctx, name, args)
            if "2000" in args:
                m.chat["places"][0]["instanceId"] = "different-instance"
            return result

        with patch.object(batch, "invoke", side_effect=move), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.assertEqual(m.limits()[-3:], ["500", "1000", "2000"])
        self.assertFalse((t.home / "continuity").exists())

    def test_exact_seconds_all_amendments_and_latest_owner_tail_before_return(self):
        t = self.t
        self.worker()
        for n in (1, 4, 9):
            self.extend(n)
        m = t.mail
        m.route["request"] = dict(m.request, updates=[r["id"] for r in self.series[1:]])
        self.batch["decision"] = dict(route=m.route, expected=issuer.mandate(m.resolve()))
        verified = self.read()
        self.assertEqual((verified.received, len(verified.deliveries)), (m.row["delivered_at"], 4))
        self.assertEqual(verified.holder, h(self.holder))
        self.assertEqual(verified, self.read())
        code, result = self.read(cli=True)
        self.assertEqual(code, 0, result)
        self.assertEqual((result["imported"], result["admitted"], result["can_return"]), (False, False, False))
        m.rows[-1].update(kind="withdrawn")
        with self.assertRaises(Blocked):
            self.read()
        self.assertFalse((t.home / "continuity").exists())
        self.ports.ask.assert_not_called()

    def test_foreign_or_partial_source_cannot_replace_the_original(self):
        self.worker()
        self.extend(2)
        m = self.t.mail
        for target, change in ((m.metadata, dict(hasMore=True)), (m.run, dict(consumer_generation=8)),
                               (m.mail[-1], dict(revokedAt="later")), (m.mail[-1], dict(from_handle=self.t.caller)),
                               (m.mail[-1], dict(delivered_at="2023-11-14T22:13:23Z")),
                               (self.batch, dict(link=h("other"))), (self.holder, dict(session=test_handoff.SENDER))):
            with self.subTest(change=change), patch.dict(target, change), self.assertRaises(Blocked):
                self.read()
        m.check.pop()
        with self.assertRaises(Blocked):
            self.read()

    def test_dispatch_and_task_clocks_and_closed_gaps_are_never_sent(self):
        self.worker()
        fixture.Continuity.exit(self, 1, 4000)
        row, show = self.workers["ctx_1"]
        row["completed_at"] = fixture.iso(fixture.START + 4001)
        self.worker(2, 1_900_000)
        result = self.read()
        old, current = map(frame, result.observations)
        self.assertEqual((old["at"], old["task_completed"]), (fixture.START + 4000, row["completed_at"]))
        self.assertEqual(current["state"], "active")
        self.assertEqual([frame(r)["earliest"] for r in result.missed],
                         [fixture.START + 904000, fixture.START + 1804000])
        with patch.dict(show["dispatch"], completedAt=None), self.assertRaises(Blocked):
            self.read()
        with patch.dict(row, status="dispatched"), self.assertRaisesRegex(Blocked, batch.INVALID):
            self.read()
        self.assertFalse((self.t.home / "enrolled").exists())

    def test_distinct_terminal_sources_have_no_relative_order_or_skew_limit(self):
        self.worker()
        fixture.Continuity.exit(self, 1, 4000)
        self.worker(2, 1_900_000)
        row, show = self.workers["ctx_1"]
        prefix = fixture.iso(fixture.START + 4000).split(".")[0]
        for dispatch, task in ((".510900Z", ".510100Z"), (".510100Z", ".510900Z"),
                               (".511Z", ".510Z"), (".001Z", ".900Z"), (".900Z", ".001Z"),
                               (".510Z", "Z"), ("Z", ".510Z")):
            with self.subTest(dispatch=dispatch, task=task):
                show["dispatch"]["completedAt"] = prefix + dispatch
                row["completed_at"] = prefix + task
                old = frame(self.read().observations[0])
                self.assertEqual((old["completed"], old["task_completed"]), (prefix+dispatch, prefix+task))
        row["completed_at"] = None
        with self.assertRaises(Blocked):
            self.read()

    def test_each_terminal_clock_must_support_the_original_dispatch_and_assignment(self):
        offset = 4511 - fixture.START % 1000
        self.worker(ms=offset)
        fixture.Continuity.exit(self, 1, 5000)
        self.worker(2, 1_900_000)
        row, show = self.workers["ctx_1"]
        prefix = fixture.iso(fixture.START + offset).split(".")[0]
        show["dispatch"]["dispatchedAt"] = prefix.replace("T", " ") + ".510900"
        for source, field in ((row, "completed_at"), (show["dispatch"], "completedAt")):
            for value in (".510100Z", ".510899999Z", ".510999999Z"):
                with self.subTest(field=field, value=value), patch.dict(source, {field: prefix+value}), \
                        self.assertRaisesRegex(Blocked, batch.INVALID):
                    self.read()
            with patch.dict(source, {field: prefix+".511000001Z"}):
                self.read()

    def test_exit_projection_pins_each_source_across_reopen(self):
        ref = self.worker()
        fixture.Continuity.exit(self, 1, 4000)
        self.worker(2, 5000)
        task, show = self.workers["ctx_1"]
        task["completed_at"] = fixture.iso(fixture.START + 4001)
        old = frame(self.read().observations[0])
        ctx = goal.Goal(self.t.home, self.t.source["anchor"])
        with ctx.journal() as log:
            ctx.ingest(log, [(ref, self.t.fragments["goal-fact-"+ref[7:]])])
            goal.append(log, "observation", old)
            self.batch["head"] = log.head
        self.assertEqual(self.read(), self.read())
        for source, change in ((task, dict(completed_at=fixture.iso(fixture.START+4002))),
                               (task, dict(completed_at=None)), (task, dict(status="dispatched")),
                               (show["dispatch"], dict(completedAt=fixture.iso(fixture.START+3999)))):
            with self.subTest(change=change), patch.dict(source, change), self.assertRaises(Blocked):
                self.read()

    def test_coordinator_precheck_matches_the_original_multi_clock_journal(self):
        self.worker()
        fixture.Continuity.exit(self, 1, 4000)
        self.worker(2, 1_900_000)
        task, show = self.workers["ctx_1"]
        gap = (fixture.START // 1000 + 4)*1000+511
        task["completed_at"] = fixture.iso(gap)
        show["dispatch"]["completedAt"] = task["completed_at"].split(".")[0]+"Z"
        before = self.read()
        ctx = goal.Goal(self.t.home, self.t.source["anchor"])
        with ctx.journal() as log:
            records = ctx.ingest(log, before.originals)
            tasks = [x[0] for x in self.workers.values()]
            with patch.object(goal.native, "tasks", return_value=tasks), patch.object(goal.native, "exits", return_value={}):
                readings = goal.refresh(ctx, log, records, False)
            replay = goal.facts.replay(ctx.config, records, readings, self.t.now)
            attempts = goal.attributed_attempts(log, ctx.config, records, readings, replay)
            self.assertEqual(attempts, [])
            historical = goal.accounting(log, replay, attempts, unresolved=[])["missed"]
            self.batch["head"] = log.head
        expected = [gap + 900000, gap + 1800000]
        self.assertEqual([r["due_at"] for r in historical], expected)
        for prepared in (before, self.read(), self.read()):
            self.assertEqual([frame(r)["earliest"] for r in prepared.missed], expected)
        with patch.dict(task, completed_at=fixture.iso(gap+1)), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()

    def test_task_fallback_is_local_and_needs_the_verified_dispatch_start(self):
        ref = self.worker()
        raw = self.t.fragments["goal-fact-"+ref[7:]]
        task, show = self.workers["ctx_1"]
        prefix = fixture.iso(fixture.START).split(".")[0]
        show["dispatch"]["dispatchedAt"] = prefix.replace("T", " ")+".510900"
        ctx = goal.Goal(self.t.home, self.t.source["anchor"])
        direct = goal.native.inspect(ctx, [task], {}, frame(raw))
        self.assertEqual(direct["dispatch_clock"], show["dispatch"]["dispatchedAt"])
        issued = self.t.now
        projection = goal.access.project(self.config, raw, task, show, issued, issued+1000)
        self.assertNotIn("dispatch_clock", frame(projection)["observation"])
        with patch.object(orca, "call", side_effect=Blocked("unavailable")) as call:
            task.update(status="completed", completed_at=prefix+".510100Z")
            with self.assertRaisesRegex(Blocked, "goal-observation-unavailable"):
                goal.access.project(self.config, raw, task, None, issued, issued+1000)
            call.assert_not_called()
            options = dict(known_handle=direct["handle"], known_start=direct["dispatch_clock"])
            with self.assertRaisesRegex(Blocked, "invalid-goal-exit"):
                goal.native.inspect(ctx, [task], {}, frame(raw), **options)
            task["completed_at"] = prefix+".511900Z"
            for key in options:
                with patch.dict(options, {key: None}), self.assertRaisesRegex(Blocked, "unavailable"):
                    goal.native.inspect(ctx, [task], {}, frame(raw), **options)
            end = goal.native.inspect(ctx, [task], {}, frame(raw), **options)
            self.assertEqual((end["state"], end["clock"]), ("task-ended", task["completed_at"]))
        # Neither a handle digest nor a rounded timestamp proves the original string.
        with patch.dict(task, status="dispatched", completed_at=None):
            row = frame(self.read().observations[0])
        old = dict(direct, ref=ref, at=fixture.START)
        with patch.dict(old, dispatch_clock=prefix.replace("T", " ")+".510100"), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            batch.compare_history({ref: frame(raw)}, [old], [row])

    def test_second_precision_does_not_synthesize_an_exact_millisecond(self):
        self.worker(ms=1_900_000)
        first, second = map(frame, self.read().missed)
        self.assertEqual(first["latest"] - first["earliest"], 999)
        self.assertEqual(second["earliest"], self.config["received_at"] + 1_800_000)
        self.worker(2, 900_000)
        with self.assertRaisesRegex(Blocked, "ambiguous-goal-clock"):
            self.read()

    def test_no_initial_tick_even_through_legacy_routes_or_with_empty_evidence(self):
        t = self.t
        with self.assertRaisesRegex(Blocked, batch.MISSING):
            self.read()
        with self.assertRaisesRegex(Blocked, "goal-handover-required"):
            t.watch().observe("timeout")
        del t.source["holder"]
        t.fragments["goal"], t.link = wire(t.source), h(t.source)
        with self.assertRaisesRegex(Blocked, "goal-first-batch-required"):
            t.watch().observe("entrusted")
        self.assertFalse((t.home / "continuity").exists())

    def test_no_work_by_read_receipt_liveness_expiry_or_release(self):
        assigned = self.worker()
        row, show = self.workers["ctx_1"]
        for subject, change in ((row, dict(created_by_run_generation=2)), (row, dict(spec="monitor")),
                                (show["observation"], dict(addressable=False)),
                                (show["worker"], dict(stage="waiting")),
                                (show["dispatch"], dict(capabilityRevokedAt=fixture.iso(self.t.now))),
                                (show["worker"]["startOptions"]["runtime"], dict(source="configured")),
                                (show["terminalResource"], dict(ownerDispatchId="ctx_other"))):
            with self.subTest(change=change), patch.dict(subject, change), self.assertRaises(Blocked):
                self.read()
        self.record("released", 500, ref=assigned, reason="exited")
        with self.assertRaisesRegex(Blocked, "goal-uncovered"):
            self.read()
        self.worker(2, 600, until=700)
        with self.assertRaisesRegex(Blocked, "goal-uncovered"):
            self.read()
        self.worker(3, 701)
        self.assertEqual(len(self.read().observations), 3)

    def test_only_genuine_wait_covers_its_blocked_step_and_writes_must_be_known(self):
        blocker = self.record("blocked", 0, stage="intake", reason="dependency",
                              resolver=fixture.actor(11), condition="finish")
        waiting = self.worker(ms=10, blocker=blocker)
        with self.assertRaisesRegex(Blocked, "goal-uncovered"):
            self.read()  # other/verify is still available
        self.record("stage-done", 20, stage="other")
        self.assertEqual(frame(self.read().observations[0])["ref"], waiting)
        with patch.dict(self.batch, pending=[h("old write")]), self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        self.record("blocked", 100, stage="intake", reason="write-unknown",
                    resolver=fixture.actor(11), condition="read-original")
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()

    def test_protected_foreground_and_delegated_holder_are_exclusive(self):
        self.worker()
        ref = self.worker(2)
        attestation = frame(self.t.fragments["goal-fact-"+ref[7:]])
        identity = frame(self.read().observations[1])["identity"]
        self.holder.update({k: attestation[k] for k in ("at", "until", "spec", "session", "taskId", "dispatchId")},
                           identity=identity)
        self.pin()
        with self.assertRaisesRegex(Blocked, batch.HOLDER):
            self.read()  # an observer cannot count itself as work
        self.batch["originals"].remove(ref)
        self.assertEqual(len(self.read().observations), 1)
        with patch.dict(self.workers["ctx_2"][1]["observation"], status="lost"), self.assertRaises(Blocked):
            self.read()
        fd = os.open(self.t.home, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(Blocked, "goal-busy"):
                self.read()
        finally:
            os.close(fd)

    def test_original_intent_requires_accounting_and_current_head_without_replay(self):
        t = self.t
        ref = self.worker(ms=1_900_000)
        ctx = goal.Goal(t.home, t.source["anchor"])
        key = h([self.config["goal"], "origin", self.config["received_at"]])
        issue = dict(goal=self.config["goal"], key=key, to=self.config["origin"], level="origin",
                     issued_at=fixture.START + 1_805_000, gap_since=self.config["received_at"], plan={})
        with ctx.journal() as log:
            ctx.ingest(log, [(ref, t.fragments["goal-fact-"+ref[7:]])])
            goal.append(log, "issue", issue)
            self.batch["head"] = log.head
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        with ctx.journal() as log:
            goal.append(log, "unknown", dict(key=key, request="req_example"))
            self.batch["head"] = log.head
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        receipt = dict(message="msg_scoped", source=h("original synthetic readback"), key=key, via="inbox")
        with ctx.journal() as log:
            for status in ("absent", "pending", "completed"):
                advisory = dict(request="req_example", status=status, source=h(status))
                with patch.object(goal.native, "request_status", return_value=advisory), \
                        patch.object(goal.native, "reconcile", side_effect=Blocked("missing-receipt")):
                    ctx.resolve(log, [issue], set())
            self.batch["head"] = log.head
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        with ctx.journal() as log:
            # A historical digest-only receipt, with no original available.
            goal.append(log, "receipt", receipt)
            latest = log.head
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.batch["head"] = latest
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        attempt = wire(dict(key=key, at=issue["issued_at"], issue=h(issue), level="origin", status="receipt",
                            evidence=h(receipt)))
        self.batch["attempts"] = [sha256(attempt)]
        before = (t.home / "continuity/events").read_bytes()
        with patch.object(goal.native, "reconcile", side_effect=Blocked(batch.UNKNOWN)), \
                self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.read()
        self.assertEqual((t.home / "continuity/events").read_bytes(), before)

    def check_accounted_gap(self, attempt, before):
        t = self.t
        verified = self.read()
        self.assertEqual(verified.attempts, (attempt,))
        self.assertEqual([frame(a)["level"] for a in verified.missed], ["owner"])
        self.assertEqual(self.read(), verified)
        self.assertEqual((t.home / "continuity/events").read_bytes(), before)
        # A later-proven recovery splits the old gap. This origin attempt
        # preceded the new deadline and cannot erase that segment's deficit.
        self.worker(2, 1)
        fixture.Continuity.exit(self, 2, 10000)
        amended = self.read()
        self.assertEqual(amended.attempts, (attempt,))
        self.assertEqual([frame(a)["earliest"] for a in amended.missed],
                         [fixture.START+910000, fixture.START+1810000])
        self.assertEqual((t.home / "continuity/events").read_bytes(), before)

    def legacy_receipt(self, mode):
        t, c = self.t, self.config
        ref = self.worker(ms=1_900_000)
        ctx = goal.Goal(t.home, t.source["anchor"])
        key = h([c["goal"], "origin", c["received_at"]])
        issue = dict(goal=c["goal"], key=key, to=c["origin"], level="origin", gap_since=c["received_at"],
                     issued_at=fixture.START+1_805_000, plan=dict(available=[], blocked={}, recovery=None))
        message = dict(id="msg_scoped", from_handle=c["coordinator"], created_at=fixture.iso(issue["issued_at"]),
                       requestId="req_original")
        if mode == "null-status":
            message.update(status=None, queued=True, delivered_at=None)
        if mode == "delivery-conflict":
            message.update(queued=True, delivered=True)
        if mode == "regression":
            message.update(status="delivered")
        if mode == "queued":
            message.update(status="queued")
        raw = wire(dict(ok=True, result=dict(message=message)))
        with ctx.journal() as log:
            goal.append(log, "issue", issue)
            if mode in ("direct", "queued"):
                receipt = dict(goal.native.send_bytes(raw, mapped=False, binding=(c, issue)), key=key)
                self.assertEqual(receipt["echoes"]["request"], "req_original")
                self.assertIsNone(receipt["request"])  # An echo never grants request-show.
                self.assertIs(receipt["queued"], mode == "queued")
            else:
                with self.assertRaises(Blocked) as lost:
                    goal.native.send_bytes(raw, mapped=False, binding=(c, issue),
                                           failed=mode not in ("null-status", "delivery-conflict"))
                pending = goal.notice_record(key, lost.exception.details, "send-unconfirmed")
                if mode == "null-status":
                    self.assertEqual(pending["delivery"], dict(queued=True, delivered=False))
                if mode == "delivery-conflict":
                    self.assertEqual(pending["reason"], "conflicting-delivery")
                if mode == "invalid-flag":
                    pending["delivery"] = dict(delivered=0)
                if mode == "conflict":
                    pending["reason"] = "conflicting-identifiers"
                goal.append(log, "unknown", pending)
                receipt = dict(key=key, source=h("unique original"), message=message["id"], via="inbox")
                if mode in ("reconciled", "null-status"):
                    subject, body = goal.native.notice(issue)
                    original = dict(id="msg_scoped", type="question", run_id=c["run"], from_handle=c["coordinator"],
                                    to_handle=issue["to"], subject=subject, body=body,
                                    created_at=fixture.iso(issue["issued_at"]), delivered_at=fixture.iso(t.now-1))
                    receipt.update(source=h(original), clock=original["created_at"])
                if mode == "regression":
                    receipt["queued"] = True
                if mode == "wrong-message":
                    receipt["message"] = "msg_other"
                if mode == "wrong-sender":
                    receipt["echoes"] = dict(from_handle=c["origin"])
                if mode == "wrong-clock":
                    receipt["echoes"] = dict(created_at=fixture.iso(issue["issued_at"] + 1))
            goal.append(log, "receipt", receipt)
            ctx.ingest(log, [(ref, t.fragments["goal-fact-"+ref[7:]])])
            self.batch["head"] = log.head
        attempt = wire(dict(key=key, level="origin", at=issue["issued_at"], issue=h(issue),
                            status="receipt", evidence=h(receipt)))
        self.batch["attempts"] = [sha256(attempt)]
        original = t.home / "continuity/events"
        before = original.read_bytes()
        for _ in range(2):
            if mode in ("direct", "queued") or (
                    mode in ("reconciled", "null-status") and hasattr(goal.Goal, "check_local_mail")):
                self.assertEqual(self.read().attempts, (attempt,))
            else:
                with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                    self.read()
        self.assertEqual(original.read_bytes(), before)
        if mode == "direct":
            self.check_accounted_gap(attempt, before)

    def test_legacy_receipt_keeps_sender_evidence_and_blocks_disputed_recovery(self):
        for mode in ("direct", "reconciled", "wrong-message", "wrong-sender", "wrong-clock", "conflict",
                     "queued", "null-status", "delivery-conflict", "regression", "invalid-flag"):
            with self.subTest(mode=mode):
                f = FirstBatch()
                try:
                    f.setUp()
                    f.legacy_receipt(mode)
                finally:
                    f.doCleanups()

    def test_full_mandate_precedes_manifest_and_external_pin(self):
        ref = self.worker()
        original = (self.t.home / "mandate.json").read_bytes()
        ctx = goal.Goal(self.t.home, sha256(original))
        with ctx.journal() as log:
            ctx.ingest(log, [(ref, self.t.fragments["goal-fact-"+ref[7:]])])
            self.batch["head"] = log.head
        checked = self.read()
        core = checked.commitments()
        self.assertEqual(core["anchor"], sha256(original))
        self.assertEqual(core["originals"], [ref])
        self.assertEqual(core["observations"], [sha256(checked.observations[0])])
        # A byte-order witness only. No new monitor API or real registration.
        raw = wire(dict(core, context=self.batch["link"], location=ctx.config["location"],
                        coverage=sha256(wire(self.batch)), at=self.batch["at"], through=checked.through))
        expected = sha256(raw)
        binding = wire(dict(anchor=ctx.anchor, holder=checked.holder, head=checked.head, expected=expected))
        self.assertEqual(frame(binding)["expected"], sha256(wire(frame(raw))))
        self.assertNotEqual(frame(binding)["expected"], sha256(wire(dict(frame(raw), through=checked.through+1))))
        # Writing the final expected back would change the mandate anchor already in the raw bytes.
        rewritten = wire(dict(frame(original), handover=expected))
        self.assertNotEqual(sha256(rewritten), frame(raw)["anchor"])
        self.assertNotEqual(sha256(wire(dict(frame(raw), anchor=sha256(rewritten)))), expected)

    def test_revocation_partial_listing_and_late_exit_during_read(self):
        self.worker()
        before = self.ports.identity.return_value
        with patch.object(self.ports, "identity", side_effect=[before, dict(before, subject=h("revoked"))]), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        with patch.object(orca, "call", return_value=dict(runId=self.config["run"], tasks=[], next_cursor="more")), \
                self.assertRaisesRegex(Blocked, batch.MISSING):
            self.read()
        reads = 0

        def late(*args, **kwargs):
            nonlocal reads
            if args[1] == "task-list":
                reads += 1
                if reads == 2:
                    fixture.Continuity.exit(self, 1, 500)
            return self.native(*args, **kwargs)

        with patch.object(orca, "call", side_effect=late), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.assertFalse((self.t.home / "continuity").exists())

    def test_lost_observation_requires_fresh_assignment_and_unmodified_original(self):
        ref = self.worker()
        raw = self.t.fragments["goal-fact-"+ref[7:]]
        ctx = goal.Goal(self.t.home, self.t.source["anchor"])
        with ctx.journal() as log:
            ctx.ingest(log, [(ref, raw)])
            goal.append(log, "observation", dict(state="active", at=fixture.START, ref=ref))
            goal.append(log, "observation", dict(state="lost", at=fixture.START+500, ref=ref))
            self.batch["head"] = log.head
        with self.assertRaisesRegex(Blocked, "goal-uncovered"):
            self.read()
        self.worker(2, 700)
        self.assertEqual(len(self.read().originals), 2)
        with patch.dict(self.t.fragments, {"goal-fact-"+ref[7:]: raw.rstrip()}), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        with patch.dict(self.batch, originals=self.batch["originals"][1:]), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
