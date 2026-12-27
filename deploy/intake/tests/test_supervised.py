"""Real receipt, handover and journal code with mutually exclusive fictional native contexts."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_batch
import test_cli
import test_handoff
from delivery import goal, goal_access, goal_handover, goal_segment, orca
from delivery.common import Blocked, fingerprint as h, sha256
from delivery.flow import directory, frame, wire
from delivery.journal import locked
from delivery.private_order import put
from intake import batch, goal_link, relay, seed, supervised

sample = test_batch.fixture


class Delegated(unittest.TestCase):
    setup_target = test_batch.FirstBatch.setup_target
    record = test_batch.FirstBatch.record
    worker = test_batch.FirstBatch.worker
    pin = test_batch.FirstBatch.pin
    read = test_batch.FirstBatch.read

    def setup_seat(self, t):
        self.config, self.workers = c, workers = t.config, {}
        synthetic = SimpleNamespace(config=c, workers=workers, record=lambda *a, **k: None)
        sample.Continuity.worker(synthetic, 9, stage="intake")
        row, show = workers["ctx_9"]
        row.update(run_id=c["run"], created_by_run_generation=c["generation"])
        show["dispatch"]["runId"] = c["run"]
        seat = self.seat = goal_access.seat(c, "observer", sample.actor(19), t.mail.run, row, show)
        at, until = sample.START, sample.START + 4_000_000
        key = h(["ae-orca-owner-handoff-v1", t.mail.request["handoff"]])
        self.holder = dict(key=key, at=at, until=until, **{k: seat[k] for k in
                           ("taskId", "dispatchId", "identity", "session", "spec")})
        c["supervision"] = dict(mode="original", goal=c["goal"], target=c["target"], coordinator=t.caller,
                                at=at, until=until, seats=dict(observer=seat))
        c["handover"] = dict(registry=directory(t.home.parent), holder=h(self.holder))
        self.assertFalse((t.home / "mandate.json").exists())

    def setUp(self):
        t = self.t = self.setup_target(upstream=test_handoff.SENDER, before_anchor=self.setup_seat)
        self.mandate = (t.home / "mandate.json").read_bytes()
        t.now = sample.START + 2_000_000
        self.ports.identity.return_value.update(session=t.caller, through=t.now // 1000 + 90)
        for p in (patch.object(batch, "invoke", side_effect=t.mail.invoke),
                  patch.object(orca, "invoke", side_effect=self.local),
                  patch.object(orca, "call", side_effect=self.native)):
            p.start()
            self.addCleanup(p.stop)
        coverage = b"synthetic independent source coverage"
        put(t.proofs / sha256(coverage)[7:], coverage)
        with locked(t.root / "synthetic-source", create=True) as log:
            log.append("original", dict(anchor=sha256(self.mandate), holder=h(self.holder)), at=t.now)
            head = log.head
        self.batch = dict(holder=self.holder, series=[dict(id=t.mail.row["id"], envelope=t.source["envelope"])],
                          at=t.now, through=t.now+10000, head=head, coverage=sha256(coverage),
                          originals=[], attempts=[], observations=[], pending=[], decision=None)
        self.pin()
        self.ref = self.worker(ms=1_900_000)

    def local(self, ctx, name, args, **kwargs):
        self.assertEqual((name, args[0], args[2:4], args[-2:]),
                         ("orca", "orchestration", ["--environment", "local"], ["--json", "--full"]))
        result = orca.call(ctx, args[1], *args[4:-2])
        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

    def native(self, ctx, verb, *args, **kw):
        uid = os.environ["ORCA_AGENT_SESSION_ID"]
        if uid == self.t.caller:
            if verb == "dispatch-show":
                self.assertEqual(args[0], "--task")
                show, = [s for _, s in self.workers.values() if s["dispatch"]["taskId"] == args[1]]
                return {"dispatch": self.dispatch(show)}
            return test_batch.FirstBatch.native(self, ctx, verb, *args, **kw)
        self.assertEqual(uid, self.seat["session"])
        seat = self.seat
        show = self.workers["ctx_9"][1]
        d = show["dispatch"]
        if verb == "worker-show":
            self.assertEqual(args, ("--dispatch", seat["dispatchId"]))
            return show
        self.assertEqual((verb, *args), ("dispatch-show", "--task", seat["taskId"]))
        return dict(dispatch=dict(run_id=seat["run"], consumer_generation=seat["generation"], id=seat["dispatchId"],
                    task_id=seat["taskId"], assignee_handle=seat["handle"], host_scope=d["hostScope"],
                    creator_orca_session_id=self.t.caller, assignee_orca_session_id=seat["session"],
                    process_incarnation=d["processIncarnation"], status="dispatched", completed_at=None,
                    capability_revoked_at=None, termination_reason=None, dispatched_at=d["dispatchedAt"]))

    def dispatch(self, show):
        d = show["dispatch"]
        return dict(run_id=self.config["run"], consumer_generation=self.config["generation"],
                    id=d["id"], task_id=d["taskId"], assignee_handle=d["assigneeHandle"],
                    host_scope=d["hostScope"], creator_orca_session_id=self.config["coordinator"],
                    assignee_orca_session_id=d["processIncarnation"].split(":")[1],
                    process_incarnation=d["processIncarnation"], status=d["status"],
                    completed_at=d["completedAt"], capability_revoked_at=d.get("capabilityRevokedAt"),
                    termination_reason=d.get("terminationReason"), dispatched_at=d["dispatchedAt"])

    def observer(self):
        return patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.seat["session"])

    def stage(self, *, commit=True):
        t = self.t
        prepared = self.read()
        raw = prepared.manifest
        kwargs = dict(at=prepared.checked_at, until=prepared.through, proof=self.batch["coverage"])
        if "segment" in self.batch:
            self.assertEqual(raw, goal_segment.manifest(t.config, t.home, prepared, **kwargs,
                                                       boundary=prepared.boundary))
            put(t.proofs / sha256(prepared.boundary)[7:], prepared.boundary)
        else:
            self.assertIsNone(prepared.boundary)
            self.assertEqual(raw, goal_handover.manifest(t.config, t.home, prepared, **kwargs))
        self.assertEqual(sha256(self.mandate), prepared.anchor)
        self.assertEqual(prepared.holder, h(self.holder))
        self.assertNotIn("anchor", self.holder)
        for k, v in prepared.commitments().items():
            self.assertEqual(frame(raw)[k], v)
        self.name, self.binding = goal_handover.commitment(t.config, raw)
        self.assertEqual(self.binding, wire(dict(anchor=prepared.anchor, holder=prepared.holder,
                                                head=prepared.head, expected=sha256(raw))))
        self.path = t.home.parent / self.name
        self.assertFalse(self.path.exists())
        if commit:
            put(self.path, self.binding)  # fixture only, outside both roles
        t.fragments["goal-import"] = wire(dict(root=str(t.home), anchor=prepared.anchor, expected=sha256(raw)))
        t.fragments["goal-manifest"] = raw
        for observation in prepared.observations:
            t.fragments["goal-observation-"+sha256(observation)[7:]] = observation
        return prepared

    def accept(self):
        with self.observer():
            self.receipt = supervised.import_bound(self.t.trust)
            self.assertEqual(self.receipt, supervised.import_bound(self.t.trust))
            self.assertEqual(self.receipt["holder"], h(self.holder))
        self.assertEqual(self.mandate, (self.t.home / "mandate.json").read_bytes())

    def tick(self, event, originals=()):
        t = self.t
        with self.observer():
            state = goal.Goal(t.home, t.source["anchor"]).check(event, originals=originals)
        self.assertFalse(state["issued"])
        t.fragments["goal-checkpoint"] = wire(dict(link=t.link, holder=h(self.holder),
                                                  imported=self.receipt["head"], head=state["head"]))
        return state

    def gate(self, event):
        watch = self.t.watch()
        def ask(action, query):
            self.assertEqual(action, "goal-check")
            return watch.answer(self.ports, query)
        permit = dict(goal=watch.link, origin=dict(key=watch.key), coordinator=sample.actor(5),
                      binding=dict(id="run_execution"), binaries=self.config["binaries"])
        return goal_link.check(SimpleNamespace(ask=ask), permit, event, starting=True)

    def test_initial_zero_length_and_later_progress_at_the_same_end(self):
        start = 1_900_100
        ref = self.worker(2, start)
        self.workers["ctx_2"][1]["dispatch"]["dispatchedAt"] = sample.iso(
            sample.START+start-1).replace("T", " ").removesuffix("Z")
        sample.Continuity.exit(self, 2, start)
        initial = self.read()
        end, = (frame(o) for o in initial.observations if frame(o)["ref"] == ref)
        self.assertEqual(end["observation"]["at"], sample.START+start)
        # Only the first assignment may start at the exit.
        row = frame(self.t.fragments["goal-fact-" + ref[7:]])
        earlier = {k: row[k] for k in ("stage", "session", "taskId", "dispatchId", "spec", "until", "next")}
        self.record("assigned", start-1, **earlier)
        with self.assertRaisesRegex(Blocked, "closed-goal-dispatch"):
            self.read()

    def test_expanded_handoff_is_rechecked_by_the_owner_not_the_observer(self):
        t = self.t
        self.stage()
        self.accept()
        head = self.tick("resume")["head"]
        path = t.home / "continuity/events"
        before = path.read_bytes()
        original = supervised.observe_bound(t.trust, self.ref)
        index = t.mail.expanded_mail(t.now)
        t.fragments["handoff-window"] = wire(index)
        t.mail.calls.clear()
        self.assertEqual(supervised.observe_bound(t.trust, self.ref), original)
        self.assertEqual(t.mail.limits(), ["500", "1000", "2000"] * 2)
        self.assertEqual(self.gate("resume")["head"], head)
        watch = t.watch()
        t.fragments["handoff-window"] = wire(dict(index, changes=1))
        with self.assertRaisesRegex(Blocked, "truncated-native-handoff"):
            supervised.checkpoint(watch, "resume")
        self.assertEqual(path.read_bytes(), before)

    def test_live_read_cannot_replace_missing_projected_evidence_on_reopen(self):
        self.stage()
        self.accept()
        head = self.tick("resume")["head"]
        path = self.t.home / "continuity/events"
        before = path.read_bytes()
        projections = goal.projections

        for absent in (None, {}):
            def missing(*args, **kw):
                projections(*args, **kw)  # Preserve the monitor's other checks.
                return absent

            with self.subTest(absent=absent), patch.object(goal, "projections", missing), \
                    patch.object(supervised, "current_steps", side_effect=AssertionError("live read")), \
                    self.assertRaisesRegex(Blocked, supervised.STALE):
                self.gate("resume")
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.gate("resume")["head"], head)
        self.assertEqual(path.read_bytes(), before)

    def test_live_step_rechecked_even_with_a_fresh_observer_head(self):
        self.stage()
        self.accept()
        row, show = self.workers["ctx_1"]
        for event in ("entrusted", "resume"):
            head = self.tick(event)["head"]
            self.t.now += 2
            events = self.t.home / "continuity/events"
            before = events.read_bytes()
            with patch.object(orca, "call", side_effect=self.native) as reads:
                self.assertEqual(self.gate(event)["head"], head)
                self.assertEqual({a.args[-1] for a in reads.call_args_list if a.args[1] == "worker-show"},
                                 {"ctx_1", "ctx_9"})
            for obj, change in ((show["observation"], dict(addressable=False)),
                                (row, dict(dispatch_id="ctx_other")), (row, dict(id="task_other")),
                                (show["worker"]["startOptions"]["runtime"], dict(model="model-b")),
                                (show["terminalResource"], dict(ownerDispatchId="ctx_9")),
                                (show["dispatch"], dict(capabilityRevokedAt=sample.iso(self.t.now-1)))):
                with self.subTest(event=event, change=change), patch.dict(obj, change), self.assertRaises(Blocked):
                    self.gate(event)
            with patch.dict(row, status="completed", completed_at=sample.iso(self.t.now)), \
                    patch.dict(show["dispatch"], status="completed", completedAt=sample.iso(self.t.now-1)), \
                    self.assertRaises(Blocked):
                self.gate(event)
            self.assertEqual(events.read_bytes(), before)
        sample.Continuity.exit(self, 1, self.t.now-sample.START-1)
        row["completed_at"] = sample.iso(self.t.now)
        raw = goal_access.project(self.config, self.t.fragments["goal-fact-"+self.ref[7:]], row, show,
                                  self.t.now, self.t.now+1000)
        put(self.t.proofs / sha256(raw)[7:], raw)
        fact = goal_handover.observation(raw)
        state = self.tick("resume", [(sha256(fact), fact)])
        self.assertFalse(state["covered"])
        self.assertEqual(state["gap_since"], self.t.now-1)
        with self.assertRaises(Blocked):
            self.gate("resume")

    def test_recheck_only_credits_the_stage_with_a_current_executor(self):
        other = self.worker(2, 900, stage="other")
        _, show = self.workers["ctx_2"]
        self.stage()
        self.accept()
        self.tick("resume")
        with patch.dict(show["observation"], addressable=False):
            self.assertTrue(self.gate("resume")["available"])
            self.assertEqual(self.t.watch().observe("resume")["active"], [self.ref])
        with patch.dict(self.workers["ctx_1"][1]["observation"], addressable=False):
            state = self.t.watch().observe("resume")
            self.assertEqual(state["active"], [other])
            self.assertIn(self.ref, state["unverified"])
            self.assertEqual(state["plan"]["available"], ["other/verify"])
            with self.assertRaisesRegex(Blocked, "goal-not-available"):
                self.gate("resume")

    def test_new_observer_head_during_live_read_invalidates_the_gate(self):
        self.stage()
        self.accept()
        self.tick("entrusted")
        def native(ctx, verb, *args, **kwargs):
            if (verb, *args) == ("worker-show", "--dispatch", "ctx_1"):
                self.tick("resume")
            return self.native(ctx, verb, *args)
        with patch.object(orca, "call", side_effect=native), self.assertRaisesRegex(Blocked, supervised.STALE):
            self.gate("entrusted")
        self.assertTrue(self.gate("resume")["available"])

    def test_another_dispatch_cannot_wake_the_observer(self):
        self.batch["originals"].remove(self.ref)
        block = self.record("blocked", 0, stage="intake", reason="dependency", resolver=sample.actor(12),
                            condition="finish")
        self.worker(2, 4000, blocker=block)
        self.record("stage-done", 25, stage="other")
        code, result = self.read(cli=True)
        self.assertEqual(code, 1)
        self.assertEqual(result["reason"], "goal-uncovered")
        self.assertFalse((self.t.home / "continuity").exists())

    def test_only_a_bound_observer_wait_can_cover_a_return(self):
        self.batch["originals"].remove(self.ref)
        block = self.record("blocked", 0, stage="intake", reason="dependency", resolver=self.config["owner"],
                            condition="finish")
        self.record("stage-done", 25, stage="other")
        data = dict(stage="intake", blocker=block, channel="dispatch:ctx_9", trigger="handoff",
                    until=self.t.now+200)
        wrong = self.record("holder-wait", 4000, holder=h("other-holder"), **data)
        with self.assertRaisesRegex(Blocked, "wrong-goal-holder"):
            self.read()
        self.batch["originals"].remove(wrong)
        waiting = self.record("holder-wait", 4000, holder=h(self.holder), **data)
        self.stage()
        self.accept()
        def listener(ctx, verb, *args, **kwargs):
            if verb == "check":
                self.assertEqual(os.environ["ORCA_AGENT_SESSION_ID"], self.seat["session"])
                if "--wait" in args:
                    self.assertEqual(args[:4], ("--dispatch", "ctx_9", "--peek", "--wait"))
                    self.assertIn("handoff", args[args.index("--types")+1].split(","))
                    return dict(messages=[dict(type="handoff")])
                self.assertEqual(args, ("--dispatch", "ctx_9", "--peek", "--types", "handoff"))
                return dict(messages=[])
            return self.native(ctx, verb, *args)
        with patch.object(orca, "call", side_effect=listener) as calls:
            self.assertEqual(self.tick("entrusted")["waiting"], {block: waiting})
            with self.assertRaisesRegex(Blocked, "goal-not-available"):
                self.gate("entrusted")
            with self.observer():
                state = goal.Goal(self.t.home, self.t.source["anchor"]).check("native", wait_ms=1000)
            self.assertEqual(sum("--wait" in call.args for call in calls.call_args_list), 1)
            self.assertEqual((state["wake"], state["waiting"], state["issued"]), ("unread", {block: waiting}, []))
            self.tick("before-return")
            self.assertTrue(self.t.watch().observe("before-return")["can_return"])
            with patch.object(self.t, "now", data["until"]), self.assertRaises(Blocked):
                self.t.watch().observe("before-return")
            with patch.object(goal.native, "probe", side_effect=Blocked("goal-listener-unavailable")):
                self.assertFalse(self.tick("resume")["covered"])
                with self.assertRaises(Blocked):
                    self.t.watch().observe("resume")

    def test_lost_listener_cannot_block_a_different_live_step(self):
        block = self.record("blocked", 0, stage="other", reason="dependency", resolver=self.config["owner"],
                            condition="finish")
        self.record("holder-wait", 4000, holder=h(self.holder), stage="other", blocker=block,
                    channel="dispatch:ctx_9", trigger="handoff", until=self.t.now+200)
        self.stage()
        self.accept()
        with patch.object(goal.native, "probe", side_effect=Blocked("native-read-unavailable")):
            self.assertFalse(self.tick("resume")["waiting"])
        state = self.t.watch().observe("resume")
        self.assertEqual(state["plan"]["available"], ["intake/check"])
        self.assertTrue(self.gate("resume")["available"])

    def test_task_and_dispatch_keep_their_own_original_submillisecond_clocks(self):
        ref = self.worker(2)
        sample.Continuity.exit(self, 2, 4000)
        row, show = self.workers["ctx_2"]
        dispatch = show["dispatch"]
        prefix = sample.iso(sample.START+4000).split(".")[0]
        dispatch["completedAt"], row["completed_at"] = prefix+".510900Z", prefix+".510100Z"
        claim = self.t.fragments["goal-fact-"+ref[7:]]
        previous = goal_access.project(self.config, claim, row, show, self.t.now-1, self.t.now+1000)
        self.t.fragments["goal-observation-"+sha256(previous)[7:]] = previous
        self.batch["observations"] = [sha256(previous)]
        for obj, key in ((row, "completed_at"), (dispatch, "completedAt")):
            with self.subTest(key=key), patch.dict(obj, {key: prefix+".510500Z"}), \
                    self.assertRaisesRegex(Blocked, batch.DRIFT):
                self.read()
        prepared = self.stage()
        terminal, = map(frame, prepared.terminal_sources)
        self.assertEqual(terminal, dict(ref=ref, source=frame(previous)["observation"]["source"],
                                        started=dispatch["dispatchedAt"], completed=dispatch["completedAt"],
                                        task_completed=row["completed_at"]))
        self.accept()
        self.assertTrue(self.tick("resume")["covered"])
        self.assertTrue(self.gate("resume")["available"])

    def test_earlier_task_only_clock_is_compared_to_the_task_on_reopen(self):
        ref = self.worker(2)
        row, show = self.workers["ctx_2"]
        prefix = sample.iso(sample.START+4000).split(".")[0]
        row.update(status="completed", completed_at=prefix+".510900Z")
        claim = self.t.fragments["goal-fact-"+ref[7:]]
        raw = goal_access.project(self.config, claim, row, show, self.t.now-1, self.t.now+1000)
        self.assertEqual(frame(raw)["observation"]["state"], "task-ended")
        self.t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.batch["observations"] = [sha256(raw)]
        # The terminal index already closes this claim. It cannot certify active work.
        self.assertIn(raw, self.read().observations)
        show["dispatch"].update(status="completed", completedAt=prefix+".510100Z")
        with patch.dict(row, completed_at=prefix+".510800Z"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        with patch.dict(row, status="failed"), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.stage()
        self.accept()
        self.assertTrue(self.tick("resume")["covered"])

    def observed(self, raw):
        put(self.t.proofs / sha256(raw)[7:], raw)
        fact = goal_handover.observation(raw)
        return sha256(fact), fact

    def completed_step(self, *, task_first=True):
        # Recovery exactly on the first deadline. Moving the earlier source
        # by even one millisecond changes the accounting of the closed gap.
        self.batch["originals"].remove(self.ref)
        self.ref = self.worker(1, 904000)
        ref = self.worker(2, stage="other")
        sample.Continuity.exit(self, 2, 4000)
        task, show = self.workers["ctx_2"]
        dispatch = show["dispatch"]
        later = sample.iso(sample.START+4001)
        if task_first:
            dispatch["completedAt"] = later
        else:
            task["completed_at"] = later
        return self.t.fragments["goal-fact-"+ref[7:]], task, show

    def amended_step(self, *, task_first, change, another_ref=False, archived=False):
        t = self.t
        original, task, show = self.completed_step(task_first=task_first)
        row, field = (task, "completed_at") if task_first else (show["dispatch"], "completedAt")
        def project():
            return goal_access.project(self.config, original, task, show, t.now, t.now+5000)
        first = project()
        t.fragments["goal-observation-"+sha256(first)[7:]] = first
        self.batch["observations"] = [sha256(first)]
        with patch.dict(row, {field: change}), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.stage()
        self.accept()
        initial = self.tick("entrusted")
        self.assertFalse(initial["missed"])
        self.assertTrue(self.gate("entrusted")["available"])
        t.now += 1
        additions = []
        if another_ref:
            claim = frame(original)
            with patch.object(t, "now", claim["at"]+1):
                new = t.record("assigned", **{k: claim[k] for k in
                               ("session", "taskId", "dispatchId", "stage", "next", "spec", "until")})
            additions.append(new)
            original = new[1]
        previous, row[field] = row[field], change
        additions.append(self.observed(project()))
        if archived:
            self.workers.pop("ctx_2")
        journal = t.home / "continuity"
        def snapshot():
            return ((journal / "events").read_bytes(), (journal / "head").read_bytes(),
                    t.fragments["goal-checkpoint"])
        before, staged = snapshot(), None
        for event in ("resume", "before-return", "resume"):
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                self.tick(event, additions)
            # A failed tick cannot yield a checkpoint for the new event,
            # nor can the last valid tick certify the rejected originals.
            with self.assertRaisesRegex(Blocked, supervised.STALE):
                self.gate(event)
            with self.assertRaisesRegex(Blocked, supervised.STALE):
                t.watch().observe("entrusted", originals=additions)
            self.accept()
            # A rejected presentation is now durable. It cannot advance a
            # check or be mistaken for admitted facts, even on resubmission.
            if staged is None:
                staged = snapshot()
                self.assertEqual(staged[2], before[2])
                self.assertNotEqual(staged[1], before[1])
                self.assertTrue(staged[0].startswith(before[0]))
                entry = frame(staged[0][len(before[0]):])
                self.assertEqual(entry["action"], "segment-input")
                self.assertEqual(set(entry["data"]), {ref for ref, _ in additions})
            self.assertEqual(snapshot(), staged)
            t.now += 1
        row[field] = previous
        restored = self.tick("resume")
        if another_ref:
            self.assertIn(additions[0][0], restored["pending_inputs"])
            self.assertTrue(restored["indeterminate"])
            with self.assertRaisesRegex(Blocked, supervised.STALE):
                self.gate("resume")
            return
        for key in ("gaps", "missed", "notices"):
            self.assertEqual(restored[key], initial[key])
        self.assertTrue(self.gate("resume")["available"])

    def test_changed_task_clock_cannot_pass_a_new_checkpoint(self):
        self.amended_step(task_first=True, change=sample.iso(sample.START+3999), archived=True)

    def test_changed_dispatch_clock_across_two_progress_records(self):
        self.amended_step(task_first=False, change=sample.iso(sample.START+3999), another_ref=True)

    def test_later_task_clock_equal_to_dispatch_is_not_a_new_source(self):
        self.amended_step(task_first=True, change=sample.iso(sample.START+4001))

    def test_later_dispatch_clock_invalidates_history_even_when_gap_is_unchanged(self):
        self.amended_step(task_first=False, change=sample.iso(sample.START+4002))

    def test_shift_within_the_same_ceiling_millisecond_cannot_reopen(self):
        self.amended_step(task_first=True, change=sample.iso(sample.START+3999)[:-1]+"999999Z")

    def old_checkpoint_conflict(self, field):
        t = self.t
        claim, task, show = self.completed_step(task_first=False)
        if field == "capabilityRevokedAt":
            show["dispatch"][field] = show["dispatch"]["completedAt"]
        self.stage()
        self.accept()
        self.tick("resume")
        t.now += 1
        show["dispatch"][field] = sample.iso(sample.START+3999)
        extra = self.observed(goal_access.project(self.config, claim, task, show, t.now, t.now+5000))
        self.workers.pop("ctx_2")
        # Synthetic pre-upgrade journal. Retain both immutable originals and
        # an otherwise usable check, even when the worker has been archived.
        with locked(t.home / "continuity") as log:
            check = log.events[-1]["data"]
            goal.append(log, "facts", {extra[0]: frame(extra[1])})
            goal.append(log, "check", check)
            t.fragments["goal-checkpoint"] = wire(dict(frame(t.fragments["goal-checkpoint"]), head=log.head))
        before = (t.home / "continuity/events").read_bytes()
        for check in (self.accept, lambda: self.tick("resume"), lambda: self.gate("resume")):
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                check()
            self.assertEqual((t.home / "continuity/events").read_bytes(), before)

    def test_old_checkpoint_with_conflicting_terminal_originals_cannot_be_reused(self):
        self.old_checkpoint_conflict("completedAt")

    def test_old_checkpoint_with_conflicting_revocations_cannot_be_reused(self):
        self.old_checkpoint_conflict("capabilityRevokedAt")

    def test_new_revocation_and_later_conflict_in_the_same_rounded_millisecond(self):
        t = self.t
        claim, task, show = self.completed_step()
        self.stage()
        self.accept()
        self.tick("entrusted")
        d = show["dispatch"]
        prefix = d["completedAt"].split(".")[0]
        def observation(suffix):
            t.now += 1
            d["capabilityRevokedAt"] = prefix+suffix
            return self.observed(goal_access.project(self.config, claim, task, show, t.now, t.now+5000))

        initial = self.tick("resume", [observation(".510100Z")])
        self.assertTrue(self.gate("resume")["available"])
        before = (t.home / "continuity/events").read_bytes()
        changed = observation(".510900Z")
        self.workers.pop("ctx_2")
        for event in ("resume", "before-return"):
            with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                self.tick(event, [changed])
            self.accept()
            after = (t.home / "continuity/events").read_bytes()
            self.assertEqual(frame(after[len(before):])["action"], "segment-input")
        # The former check is now stale. Before durable staging, the
        # original custodian must also withhold an otherwise fresh pin.
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            t.watch().observe("resume", originals=[changed])
        with patch.dict(t.fragments):
            t.fragments.pop("goal-checkpoint")
            with self.assertRaisesRegex(Blocked, supervised.STALE):
                self.gate("resume")
        pending = wire(dict(self.batch, pending=[changed[0]]))
        with patch.dict(t.fragments, {"goal-batch": pending}), self.assertRaisesRegex(Blocked, supervised.STALE):
            self.gate("resume")
        self.assertEqual(self.tick("before-return")["missed"], initial["missed"])

    def test_partial_terminal_preserves_primary_and_companion_loss_without_filling_it_in(self):
        t = self.t
        ref = self.worker(2, stage="other")
        claim = t.fragments["goal-fact-"+ref[7:]]
        task, show = self.workers["ctx_2"]
        d = show["dispatch"]
        def project(ms):
            return goal_access.project(self.config, claim, task, show, sample.START+ms, self.batch["through"])

        active = project(50)
        d["capabilityRevokedAt"] = revoked = sample.iso(sample.START+2000)
        loss = project(2001)
        task.update(status="completed", completed_at=sample.iso(sample.START+4000))
        index = project(4001)
        d.update(status="completed", completedAt=sample.iso(sample.START+4002))
        both = project(4003)
        with patch.dict(d, capabilityRevokedAt=sample.iso(sample.START+1999)):
            conflict = project(4004)
        d.pop("capabilityRevokedAt")
        for raw in (active, loss, index, both):
            t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.batch["observations"] = list(map(sha256, (active, loss, index, both)))
        invalid = frame(loss)
        invalid["observation"]["source"] = h("unrelated source")
        for raw in (conflict, wire(invalid)):
            t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
            with patch.dict(self.batch, observations=self.batch["observations"]+[sha256(raw)]), \
                    self.assertRaisesRegex(Blocked, batch.DRIFT):
                self.read()
        prepared = self.stage()
        self.assertEqual(prepared.observations[:4], (active, loss, index, both))
        self.assertIn(project(t.now-sample.START), prepared.observations)
        partial, = [frame(p)["observation"] for p in prepared.observations[4:] if frame(p)["ref"] == ref]
        self.assertEqual(partial["also"], {"task-ended": task["completed_at"]})
        self.accept()
        initial = self.tick("entrusted")
        self.assertEqual(initial["gaps"][0][0], sample.START+2000)
        self.assertTrue(self.gate("entrusted")["available"])
        with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
            self.tick("resume", [self.observed(conflict)])
        t.now += 1
        d["capabilityRevokedAt"] = revoked
        restored = self.tick("resume", [self.observed(project(t.now-sample.START))])
        self.accept()
        for key in ("active", "gaps", "missed", "notices"):
            self.assertEqual(restored[key], initial[key])
        self.assertTrue(self.gate("resume")["available"])

    def test_omitted_loss_still_requires_the_original_assignment_window(self):
        ref = self.worker(2, ms=1, stage="other")
        task, show = self.workers["ctx_2"]
        d = show["dispatch"]
        d["dispatchedAt"] = sample.iso(sample.START).replace("T", " ")[:-1]
        claim = self.t.fragments["goal-fact-"+ref[7:]]
        d["capabilityRevokedAt"] = sample.iso(sample.START)[:-1]+"999999Z"
        raw = goal_access.project(self.config, claim, task, show, sample.START+10, self.t.now+1000)
        self.assertEqual(frame(raw)["observation"]["at"], frame(claim)["at"])
        self.t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.batch["observations"] = [sha256(raw)]
        sample.Continuity.exit(self, 2, 4000)
        for loss in (d["capabilityRevokedAt"], None):
            with patch.dict(d, capabilityRevokedAt=loss), self.assertRaisesRegex(Blocked, batch.INVALID):
                self.read()

    def test_whole_second_loss_can_narrow_only_with_its_original_witness(self):
        t = self.t
        ref = self.worker(2, stage="other")
        claim = t.fragments["goal-fact-"+ref[7:]]
        task, show = self.workers["ctx_2"]
        wall = (sample.START // 1000+4)*1000
        revoked = sample.iso(wall).split(".")[0]+"Z"
        show["dispatch"]["capabilityRevokedAt"] = revoked
        first = goal_access.project(self.config, claim, task, show, wall+200, wall+2000)
        sample.Continuity.exit(self, 2, 5000)
        t.fragments["goal-observation-"+sha256(first)[7:]] = first
        with patch.dict(self.batch, observations=[sha256(first)]):
            together = self.read()
        self.stage()
        self.accept()
        self.assertEqual(self.tick("entrusted")["gaps"][0][0], wall+999)
        t.now += 1
        narrowed = self.tick("resume", [self.observed(first)])
        self.assertEqual(narrowed["gaps"][0][0], wall+200)
        self.assertEqual([r["due_at"] for r in narrowed["missed"]], [frame(v)["due_at"] for v in together.missed])
        self.accept()
        self.assertEqual(t.watch().observe("resume")["missed"], narrowed["missed"])
        self.assertEqual(self.tick("before-return")["gaps"], narrowed["gaps"])

    def test_dispatch_only_original_can_precede_the_independent_index(self):
        claim, task, show = self.completed_step(task_first=False)
        t = self.t
        with patch.dict(task, status="dispatched", completed_at=None):
            first = goal_access.project(self.config, claim, task, show, t.now-1, t.now+1000)
            with self.assertRaisesRegex(Blocked, batch.INVALID):
                self.read()  # A current contradiction still blocks preparation.
        self.assertNotIn("also", frame(first)["observation"])
        t.fragments["goal-observation-"+sha256(first)[7:]] = first
        self.batch["observations"] = [sha256(first)]
        with patch.dict(show["dispatch"], completedAt=sample.iso(sample.START+3999)), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        self.assertIn(first, self.stage().observations)
        self.accept()
        self.assertFalse(self.tick("entrusted")["missed"])
        self.assertTrue(self.gate("entrusted")["available"])
        # An archived Task need not still be listed. The same Task
        # resurfacing under another Dispatch is not archival.
        self.workers.pop("ctx_2")
        self.tick("resume")
        self.assertTrue(self.gate("resume")["available"])
        self.workers["ctx_other"] = (dict(task, dispatch_id="ctx_other", completed_at=None), {})
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.gate("resume")
        with patch.dict(self.workers["ctx_other"][0], id="task_unrelated"):
            self.assertTrue(self.gate("resume")["available"])

    def test_matching_clocks_can_be_listed_both_ways_without_inference(self):
        claim, task, show = self.completed_step()
        t = self.t
        task["completed_at"] = show["dispatch"]["completedAt"]
        # Reproduce the legacy wire form from this synthetic equal-clock pair.
        # Only the explicit companion attests the Task.
        projection = frame(goal_access.project(self.config, claim, task, show, t.now-1, t.now+1000))
        obs = projection["observation"]
        pair = wire(projection)
        self.assertEqual(obs.pop("also"), {"task-ended": task["completed_at"]})
        old = wire(projection)
        for raw in (old, pair):
            t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.batch["observations"] = [sha256(old), sha256(pair)]
        prepared = self.stage()
        self.assertTrue({old, pair} <= set(prepared.observations))
        self.accept()
        self.assertFalse(self.tick("entrusted")["missed"])
        self.assertTrue(self.gate("entrusted")["available"])
        with patch.dict(task, completed_at=sample.iso(sample.START+3999)), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.gate("entrusted")
        with patch.dict(self.workers, {"duplicate": (task, show)}), self.assertRaises(Blocked):
            self.gate("entrusted")
        with patch.dict(task, created_by_run_generation=99), self.assertRaises(Blocked):
            self.gate("entrusted")

    def test_old_equal_digest_only_proves_the_listed_dispatch(self):
        claim, task, show = self.completed_step(task_first=False)
        t = self.t
        dispatch = show["dispatch"]["completedAt"]
        with patch.dict(task, completed_at=dispatch):
            pair = goal_access.project(self.config, claim, task, show, t.now-1, t.now+5000)
        single = frame(pair)
        self.assertEqual(single["observation"].pop("also"), {"task-ended": dispatch})
        old = wire(single)
        changed = frame(old)
        changed["observation"]["source"] = h("unrelated digest")
        for raw in (pair, wire(changed), old):
            t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
            self.batch["observations"] = [sha256(raw)]
            if raw != old:
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    self.read()
        prepared = self.stage()
        self.assertIn(old, prepared.observations)
        self.assertNotEqual(task["completed_at"], dispatch)
        self.accept()
        self.assertFalse(self.tick("resume")["missed"])
        self.assertTrue(self.gate("resume")["available"])
        with patch.dict(task, completed_at=dispatch), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.gate("resume")  # The newly explicit Task is now pinned.

    def terminal_history(self, *, split, precise=False, prior=False):
        """Keep the two actual observation times, including the original pre-issue index."""
        t = self.t
        ref = self.worker(2, stage="other")
        original = t.fragments["goal-fact-"+ref[7:]]
        row, show = self.workers["ctx_2"]
        gap = (sample.START // 1000 + 4) * 1000 + 511
        indexed = sample.iso(gap)
        row.update(status="completed", completed_at=indexed)
        first = goal_access.project(self.config, original, row, show, gap+1000, gap+2000)
        dispatch = indexed[:-1]+"001Z" if precise else indexed.split(".")[0]+"Z"
        def complete():
            show["dispatch"].update(status="completed", completedAt=dispatch)
        if not split:
            complete()
        if prior:
            key = h([self.config["goal"], "owner", gap])
            proof = b"synthetic original owner attempt with receipt"
            put(t.proofs / sha256(proof)[7:], proof)
            attempt = wire(dict(goal=self.config["goal"], key=key, level="owner", gap_since=gap,
                                issued_at=gap+900000, status="accepted", proof=sha256(proof), message="msg_prior"))
            t.fragments["goal-attempt-"+sha256(attempt)[7:]] = attempt
            self.batch["attempts"] = [sha256(attempt)]
            if not split:
                with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
                    self.read()  # The later combined snapshot cannot stand in for an earlier observation.
            t.fragments["goal-observation-"+sha256(first)[7:]] = first
            self.batch["observations"] = [sha256(first)]
        prepared = self.stage()
        self.accept()
        state = self.tick("entrusted")
        self.assertEqual([frame(v)["due_at"] for v in prepared.missed], [v["due_at"] for v in state["missed"]])
        self.assertEqual(state["gaps"][0][0], gap + int(precise and not split))
        if split:
            complete()
            t.now += 1
            full = goal_access.project(self.config, original, row, show, t.now, t.now+5000)
            later = self.observed(full)
            state = self.tick("native", [later, later])
        else:
            full = next(v for v in prepared.observations if frame(v)["ref"] == ref
                        and frame(v)["observation"]["state"] == "exited")
        obs = frame(full)["observation"]
        self.assertEqual((obs["clock"], obs["also"]["task-ended"]), (dispatch, indexed))
        corrected = gap + int(precise)
        restored = sample.START+1_900_000
        expected = [dict(level=level, gap_since=corrected, due_at=corrected+delay, ended_at=restored)
                    for level, delay in goal.native.LEVELS if not prior or level != "owner"]
        for event in ("before-return", "resume"):
            t.now += 1
            state = self.tick(event)
            self.assertEqual(state["gaps"], [(corrected, restored)])
            self.assertEqual(state["missed"], expected)
            checked = self.t.watch().observe(event)
            self.assertEqual(checked["missed"], expected)
            self.assertEqual(checked["plan"]["available"], ["intake/check"])
            if prior:
                self.assertEqual(list(state["notices"]), [key])
                notice = state["notices"][key]
                self.assertEqual((notice["gap_since"], notice["issued_at"], notice["due_at"], notice["status"]),
                                 (gap, gap+900000, gap+900000, "accepted"))
        if prior:
            before = (t.home / "continuity/events").read_bytes()
            t.now += 1
            with patch.dict(row, completed_at=sample.iso(gap-1)):
                changed = goal_access.project(self.config, original, row, show, t.now, t.now+5000)
                with self.assertRaisesRegex(Blocked, "conflicting-goal-clock"):
                    self.tick("resume", [self.observed(changed)])
                with self.assertRaisesRegex(Blocked, supervised.STALE):
                    self.gate("resume")
                # Read the index after an independent new tick too.
                self.tick("resume")
                with self.assertRaisesRegex(Blocked, batch.DRIFT):
                    self.gate("resume")
            after = (t.home / "continuity/events").read_bytes()
            self.assertTrue(after.startswith(before))
            self.assertEqual(frame(after[len(before):].splitlines(keepends=True)[0])["action"], "segment-input")
            self.assertEqual(t.watch().observe("resume")["notices"], state["notices"])
        self.accept()
        t.now += 1
        closed = t.record("cancelled", target=self.config["target"], by=self.config["origin"])
        with self.observer():
            for _ in range(2):
                result = goal.Goal(t.home, t.source["anchor"]).check("resume", originals=[closed])
                self.assertEqual(result["closed"], "cancelled")
                self.assertEqual(result["missed"], expected)
                self.assertEqual(result["notices"], state["notices"])

    def test_whole_second_dispatch_and_index_in_one_batch(self):
        self.terminal_history(split=False)

    def test_whole_second_dispatch_after_task_only_batch(self):
        self.terminal_history(split=True)

    def test_original_issue_with_both_observations_in_first_batch(self):
        self.terminal_history(split=False, precise=True, prior=True)

    def test_original_issue_survives_a_later_dispatch_refinement(self):
        self.terminal_history(split=True, precise=True, prior=True)

    def test_combined_digest_cannot_be_presented_as_a_preceding_task(self):
        ref = self.worker(2)
        task, show = self.workers["ctx_2"]
        task.update(status="completed", completed_at=sample.iso(sample.START+4000))
        claim = self.t.fragments["goal-fact-"+ref[7:]]
        only = frame(goal_access.project(self.config, claim, task, show, self.t.now-1, self.t.now+1000))
        show["dispatch"].update(status="completed", completedAt=sample.iso(sample.START+4001))
        full = frame(goal_access.project(self.config, claim, task, show, self.t.now, self.t.now+1000))
        only["observation"]["source"] = full["observation"]["source"]
        raw = wire(only)
        self.t.fragments["goal-observation-"+sha256(raw)[7:]] = raw
        self.batch["observations"] = [sha256(raw)]
        with self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()

    def test_revocation_is_a_separate_witness_before_and_after_completion(self):
        ref = self.worker(2)
        task, show = self.workers["ctx_2"]
        task.update(status="completed", completed_at=sample.iso(sample.START+4000))
        claim = self.t.fragments["goal-fact-"+ref[7:]]
        revoked = sample.iso(sample.START+2000)
        show["dispatch"]["capabilityRevokedAt"] = revoked
        first = goal_access.project(self.config, claim, task, show, self.t.now-1, self.t.now+1000)
        show["dispatch"].update(status="completed", completedAt=sample.iso(sample.START+4001))
        self.t.fragments["goal-observation-"+sha256(first)[7:]] = first
        self.batch["observations"] = [sha256(first)]
        with patch.dict(show["dispatch"], capabilityRevokedAt=sample.iso(sample.START+2001)), \
                self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        prepared = self.stage()
        full = next(frame(raw)["observation"] for raw in prepared.observations
                    if frame(raw)["observation"]["state"] == "exited")
        self.assertEqual(full["also"], {"task-ended": task["completed_at"], "lost": revoked})
        self.assertEqual(frame(prepared.missed[0])["due_at"], sample.START+902000)
        self.accept()
        self.assertEqual(self.tick("resume")["gaps"][0][0], sample.START+2000)

    def test_revocation_alone_cannot_cover_work_or_erase_a_later_completion(self):
        t = self.t
        old = self.worker(2, stage="other")
        claim = t.fragments["goal-fact-"+old[7:]]
        task, show = self.workers["ctx_2"]
        initial = goal_access.project(self.config, claim, task, show, sample.START+500, sample.START+1500)
        t.fragments["goal-observation-"+sha256(initial)[7:]] = initial
        self.batch["observations"] = [sha256(initial)]
        revoked = sample.iso(sample.START+2000)
        show["dispatch"]["capabilityRevokedAt"] = revoked
        with patch.dict(self.batch, originals=[old]), self.assertRaisesRegex(Blocked, "goal-uncovered"):
            self.read()
        with patch.dict(self.workers["ctx_9"][1]["dispatch"], capabilityRevokedAt=revoked), \
                self.assertRaises(Blocked):
            self.read()  # The observer must itself still be authorized.
        prepared = self.stage()
        self.assertFalse(prepared.terminal_sources)
        self.accept()
        before = self.tick("entrusted")
        self.assertEqual(before["active"], [self.ref])
        self.assertEqual(before["gaps"][0][0], sample.START+2000)
        self.assertEqual(t.watch().observe("entrusted")["plan"]["available"], ["intake/check"])
        sample.Continuity.exit(self, 2, 4000)
        show["dispatch"]["completedAt"] = sample.iso(sample.START+4001)
        t.now += 1
        full = goal_access.project(self.config, claim, task, show, t.now, t.now+5000)
        self.assertEqual(frame(full)["observation"]["also"], {"lost": revoked, "task-ended": task["completed_at"]})
        after = self.tick("resume", [self.observed(full)])
        self.accept()
        for key in ("active", "gaps", "missed", "notices"):
            self.assertEqual(after[key], before[key])
        self.assertTrue(self.gate("resume")["available"])

    def test_execution_projection_does_not_authorize_an_origin_step(self):
        t = self.t
        self.stage()
        self.accept()
        self.tick("entrusted")
        self.assertTrue(self.gate("entrusted")["available"])
        t.now += 1
        watch, order, ready = t.watch(), h("one order"), h("read opening")
        t.approved(watch.key, order, ready)
        raw = t.fragments["goal-admitted"]
        admitted = sha256(raw), raw
        self.ports.ask.return_value = dict(order=order, ready=ready, opened_at=t.now)
        t.now += 1
        bound = t.record("execution-bound", order=order, coordinator=sample.actor(5),
                         run="run_execution", generation=2)
        execution = SimpleNamespace(config=self.config, workers={},
                                    record=lambda kind, ms, **kw: t.record(kind, authority=bound[0], **kw))
        work = sample.Continuity.worker(execution, 6, t.now-sample.START, stage="other")
        task, show = execution.workers["ctx_6"]
        task.update(run_id="run_execution", created_by_run_generation=2)
        show["dispatch"].update(runId="run_execution")
        def project():
            return goal_access.project(self.config, work[1], task, show, t.now, t.now+2000, authority=bound[1])
        with patch.dict(task, created_by_run_generation=1), self.assertRaises(Blocked):
            project()
        with self.assertRaises(Blocked):
            goal_access.project(self.config, work[1], task, show, t.now, t.now+2000)
        live = self.observed(project())
        with self.assertRaisesRegex(Blocked, "wrong-goal-authority"):
            self.tick("admitted", [bound, work, live])
        state = self.tick("admitted", [admitted, bound, work, live])
        self.assertEqual(set(state["active"]), {self.ref, work[0]})
        request = dict(event="admitted", order=order)
        permit = dict(goal=watch.link, origin=dict(key=watch.key), coordinator=sample.actor(5),
                      binding=dict(id="run_execution"), binaries=self.config["binaries"])
        ports = SimpleNamespace(ask=lambda action, query: watch.answer(self.ports, query))
        with patch.object(orca, "call", side_effect=self.native) as reads:
            self.assertEqual(relay.forward(ports, permit, order, request, False)["request"], h(request))
            self.assertEqual(watch.observe("admitted")["active"], [self.ref])
            with patch.dict(self.workers["ctx_1"][1]["observation"], addressable=False), self.assertRaises(Blocked):
                relay.forward(ports, permit, order, request, False)
            self.assertEqual({a.args[-1] for a in reads.call_args_list if a.args[1] == "worker-show"},
                             {"ctx_1", "ctx_9"})
        t.now += 2
        sample.Continuity.exit(execution, 6, t.now-sample.START)
        task["completed_at"] = sample.iso(t.now-1)
        ended = self.observed(project())
        self.assertEqual(self.tick("resume", [ended])["active"], [self.ref])
        self.assertEqual(watch.observe("resume")["order"], order)
        with self.assertRaisesRegex(Blocked, "goal-already-admitted"):
            self.gate("resume")

    def test_original_to_observer_without_backfill_or_second_holder(self):
        t = self.t
        self.stage(commit=False)
        with self.observer(), self.assertRaisesRegex(Blocked, "missing-goal-holder"):
            supervised.import_bound(t.trust)
        self.assertFalse((t.home / "continuity").exists())
        put(self.path, self.binding)
        with self.assertRaises(Blocked):
            supervised.import_bound(t.trust)
        self.accept()
        with self.assertRaisesRegex(Blocked, "recover-original-handover"):
            self.read()
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            t.watch().gate("entrusted")
        for event in ("entrusted", "before-return", "resume"):
            current = self.tick(event)
            view = t.watch().observe(event)
            self.assertEqual(current["head"], view["head"])
            self.assertTrue(view["can_return"])
            self.assertEqual(len(view["missed"]), 2)
        with self.observer():
            code, raw = test_cli.invoke([str(seed.ENTRY), "import-batch", "--trust", str(t.trust)])
        self.assertEqual(code, 0, raw)
        self.assertTrue(frame(raw)["imported"])
        self.assertNotIn(self.seat["session"].encode(), raw)
        self.assertEqual(self.mandate, (t.home / "mandate.json").read_bytes())

    def test_prior_unknown_only_advances_on_independent_exact_readback(self):
        t = self.t
        gap = self.config["received_at"] + 999
        key = h([self.config["goal"], "owner", gap])
        proof = b"synthetic unknown write"
        put(t.proofs / sha256(proof)[7:], proof)
        raw = wire(dict(key=key, goal=self.config["goal"], level="owner", request="req_prior", gap_since=gap,
                        issued_at=gap+900000, status="unknown", proof=sha256(proof)))
        t.fragments["goal-attempt-"+sha256(raw)[7:]] = raw
        self.batch["attempts"] = [sha256(raw)]
        self.assertEqual(self.read(cli=True)[1]["result"], "read-original")
        self.stage()
        self.accept()
        self.assertEqual(self.tick("resume")["wake"], "read-original")
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            t.watch().gate("resume")
        # A clear summary alone cannot discharge a missing receipt.
        with patch.object(goal.Goal, "resolve", return_value=[]):
            self.tick("resume")
        with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
            self.gate("resume")
        t.now += 1
        answer = dict(ref=sha256(raw), status="accepted", message="msg_actual")
        with self.assertRaises(Blocked):
            self.tick("resume", [t.record("notice-result", request="req_other", **answer)])
        valid = t.record("notice-result", request="req_prior", **answer)
        state = self.tick("resume", [valid, valid])
        self.assertFalse(state["unresolved"])
        t.watch().gate("resume")
        self.assertEqual(state["notices"][key]["status"], "accepted")
        self.assertIn("unknown", state["notices"][key])
        # Model a disputed observer-side original. The owner cannot clear the
        # dispute from an older journal receipt or run the sender's recovery.
        with patch.object(goal.Goal, "resolve", return_value=[key]):
            held = self.tick("resume")
        self.assertEqual(held["unresolved"], [key])
        path = t.home / "continuity/events"
        before = path.read_bytes()
        with patch.object(goal.Goal, "resolve", side_effect=AssertionError("owner attempted recovery")):
            with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                t.watch().observe("resume")
            with self.assertRaisesRegex(Blocked, batch.UNKNOWN):
                self.gate("resume")
        self.assertEqual(path.read_bytes(), before)
        self.accept()
        for event in ("before-return", "resume"):
            t.now += 1
            reread = self.tick(event, [valid])
            verified = t.watch().observe(event)
            for k in ("notices", "missed", "unresolved"):
                self.assertEqual(reread[k], state[k])
                self.assertEqual(verified[k], state[k])
        with locked(t.home / "continuity") as log:
            self.assertEqual(len(goal.history(log, "issue")), 1)
            self.assertFalse(any(entry["action"] == "issue" for entry in log.events))

    def test_independent_stop_with_a_dispute_keeps_the_original_unresolved_attempt(self):
        t, c = self.t, self.config
        claim = self.worker(2, stage="other")
        sample.Continuity.exit(self, 2, 4000)
        task, show = self.workers["ctx_2"]
        gap = sample.START + 4000
        key = h([c["goal"], "owner", gap])
        proof = b"anonymous unresolved notice"
        put(t.proofs / sha256(proof)[7:], proof)
        raw = wire(dict(key=key, goal=c["goal"], level="owner", request="req_prior", gap_since=gap,
                        issued_at=gap+900000, status="unknown", proof=sha256(proof)))
        t.fragments["goal-attempt-"+sha256(raw)[7:]] = raw
        self.batch["attempts"] = [sha256(raw)]
        self.stage()
        self.accept()
        before = self.tick("resume")
        self.assertEqual(before["unresolved"], [key])
        self.assertEqual([a["level"] for a in before["missed"]], ["origin"])
        journal = t.home / "continuity/events"
        prefix = journal.read_bytes()
        t.now += 1
        stop = t.record("cancelled", by=c["origin"], target=c["target"])
        with patch.dict(task, status="failed"):
            bad = self.observed(goal_access.project(c, t.fragments["goal-fact-"+claim[7:]], task, show,
                                                    t.now, t.now+5000))
        with self.assertRaisesRegex(Blocked, "conflicting-goal-task-status"):
            self.tick("resume", [bad, stop])
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            self.gate("resume")  # The old protected tick cannot stand in for the failed one.
        for event in ("resume", "before-return"):
            self.accept()
            state = self.tick(event)
            self.assertEqual((state["closed"], state["original"]), ("cancelled", stop[0]))
            # The pending projection affects the start of this gap. Its
            # accounting is deferred, while the earlier ledger stays intact.
            self.assertTrue(state["indeterminate"])
            self.assertEqual((state["unresolved"], state["missed"]), ([key], []))
            self.assertIn(bad[0], state["pending_inputs"])
            self.assertTrue(journal.read_bytes().startswith(prefix))
            with self.assertRaises(Blocked):
                self.gate(event)
        with locked(t.home / "continuity") as log:
            self.assertEqual([a["key"] for a in goal.history(log, "issue")], [key])
            self.assertFalse(any(e["action"] == "issue" for e in log.events))

    def test_protected_checkpoint_rechecks_holder_scope_and_readiness(self):
        t = self.t
        self.record("blocked", 1, stage="other", reason="dependency", resolver=t.caller, condition="recover")
        self.stage()
        self.accept()
        state = self.tick("entrusted")
        self.assertEqual(state["plan"]["available"], ["intake/check"])
        watch = t.watch()
        watch.gate("entrusted", starting=True)
        previous = t.fragments["goal-checkpoint"]
        self.tick("before-return")
        with patch.dict(t.fragments, {"goal-checkpoint": previous}), self.assertRaises(Blocked):
            watch.observe("before-return")
        self.assertTrue(watch.observe("before-return")["can_return"])
        before = (t.home / "continuity/events").read_bytes()
        with patch.dict(self.workers["ctx_9"][1]["observation"], status="lost"), self.assertRaises(Blocked):
            watch.observe("before-return")
        with patch.dict(t.mail.run, consumer_generation=77), self.assertRaises(Blocked):
            watch.observe("before-return")
        with patch.object(t, "now", self.batch["through"]), self.assertRaisesRegex(Blocked, supervised.STALE):
            watch.observe("before-return")
        with patch.dict(t.fragments, {"goal-checkpoint": wire(dict(frame(t.fragments["goal-checkpoint"]),
                                                                  holder=h("another")))}), self.assertRaises(Blocked):
            watch.observe("before-return")
        self.assertEqual((t.home / "continuity/events").read_bytes(), before)

    def test_other_work_cannot_authorize_blocked_intake(self):
        t = self.t
        self.record("blocked", 0, stage="intake", reason="dependency", resolver=t.caller, condition="read")
        self.worker(2, 900, stage="other")
        self.stage()
        self.accept()
        state = self.tick("entrusted")
        self.assertEqual(state["plan"]["available"], ["other/verify"])
        with self.assertRaisesRegex(Blocked, "goal-not-available"):
            t.watch().gate("entrusted", starting=True)

    def test_pinned_historical_exit_keeps_both_source_clocks(self):
        ref = self.worker(2, 0)
        sample.Continuity.exit(self, 2, 4000)
        row, show = self.workers["ctx_2"]
        row["completed_at"] = sample.iso(sample.START + 4001)
        original = self.t.fragments["goal-fact-"+ref[7:]]
        old = goal_access.project(self.config, original, row, show, self.t.now-10, self.t.now+100)
        self.t.fragments["goal-observation-"+sha256(old)[7:]] = old
        self.batch["observations"] = [sha256(old)]
        with patch.dict(row, completed_at=sample.iso(sample.START+4002)), self.assertRaisesRegex(Blocked, batch.DRIFT):
            self.read()
        with patch.dict(row, status="dispatched"), self.assertRaisesRegex(Blocked, batch.INVALID):
            self.read()
        self.stage()
        self.accept()
        self.assertTrue(self.tick("resume")["covered"])

    def test_admission_requires_the_same_custodian_opening_and_observer_tick(self):
        t = self.t
        self.stage()
        self.accept()
        self.tick("entrusted")
        watch = t.watch()
        watch.gate("entrusted", starting=True)
        order, ready = h("one synthetic order"), h("one opening")
        self.ports.ask.return_value = dict(order=order, ready=ready, opened_at=t.now)
        query = dict(key=watch.key, event="admitted", order=order, link=t.link)
        t.approved(watch.key, order, ready)
        with self.assertRaisesRegex(Blocked, supervised.STALE):
            watch.answer(self.ports, query)
        raw = t.fragments["goal-admitted"]
        self.tick("admitted", [(sha256(raw), raw)])
        self.assertEqual(watch.answer(self.ports, query)["order"], order)
        def ask(action, message):
            self.assertEqual(action, "goal-check")
            return watch.answer(self.ports, message)
        client = SimpleNamespace(ask=ask)
        permit = dict(goal=watch.link, origin=dict(key=watch.key), coordinator=sample.actor(5),
                      binding=dict(id="run_execution"), binaries=self.config["binaries"])
        request = dict(event="admitted", order=order)
        self.assertEqual(relay.forward(client, permit, order, request, False)["request"], h(request))
        with self.assertRaises(Blocked):
            relay.forward(client, permit, order, dict(request, order=h("replacement")), False)
        with self.assertRaises(Blocked):
            relay.forward(client, dict(permit, coordinator=t.caller), order, request, False)
        with patch.dict(self.ports.ask.return_value, ready=h("other")), self.assertRaises(Blocked):
            watch.answer(self.ports, query)
        self.tick("resume")
        with self.assertRaisesRegex(Blocked, "goal-already-admitted"):
            t.watch().gate("resume", starting=True)
        self.assertEqual(t.watch().observe("resume")["order"], order)
