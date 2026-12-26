"""One foreground owner, an approved historical cut, and isolated native ports."""
import os
import subprocess
import sys
import unittest
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_goal as sample
import test_delivery_goal_ports as ports
from delivery import goal, goal_access as access, goal_handover as handover, orca
from delivery.common import Blocked, fingerprint, sha256
from delivery.flow import directory, frame, wire

START, actor, iso, sha = sample.START, sample.actor, sample.iso, sample.sha


class Handover(unittest.TestCase):
    def setUp(self):
        self.p = ports.Ports()
        self.p.setUp()
        self.addCleanup(self.p.doCleanups)
        self.g, self.c = self.p.g, self.p.c
        self.parent = self.g.root
        self.g.root = self.parent / "location"
        self.g.root.mkdir(mode=0o700)
        self.c["location"] = directory(self.g.root)
        for name in ("original", "mandate.json", "proofs"):
            (self.parent / name).rename(self.g.root / name)
        self.seats = self.p.delegate()

    def proof(self, raw):
        key = sha256(raw)
        path = self.g.root / "proofs" / key[7:]
        if not path.exists():
            sample.store(path, raw)
        return key

    def seal(self, originals, observations=(), attempts=(), *, at=1000, until=2000, received=None, pin=True):
        self.c["handover"] = dict(registry=directory(self.parent), holder=sha("holder"))
        self.p.pin()
        self.batch = SimpleNamespace(goal=self.c["goal"], anchor=self.g.anchor, head=sha("source"),
                                     holder=sha("holder"), received=received or iso(START),
                                     originals=tuple(originals), observations=tuple(observations),
                                     attempts=tuple(attempts))
        self.coverage = self.proof(b"independently verified source coverage")
        self.raw = handover.manifest(self.c, self.g.root, self.batch, at=START + at,
                                     until=START + until, proof=self.coverage)
        self.expected = sha256(self.raw)
        self.keyfile = self.parent / ("goal-holder-" + self.c["goal"][7:])
        if pin:
            name, commitment = handover.commitment(self.c, self.raw)
            self.assertEqual(self.keyfile.name, name)
            sample.store(self.keyfile, commitment)
        self.g.now = START + at

    def accept(self, **override):
        args = {k: getattr(self.batch, k) for k in ("originals", "observations", "attempts")}
        args.update(override)
        return self.p.goal().handover(self.expected, self.raw, **args)

    def ended(self, at=200):
        work = self.g.worker(8)
        self.g.exit(8, at)
        obs = access.project(self.c, work[1], *self.g.workers["ctx_8"], START + at + 1, START + at + 2)
        return [work], [obs]

    def test_history_only_skips_elapsed_level_without_resetting_the_next(self):
        self.seal(*self.ended(), at=900200, until=900500)
        with self.assertRaises(Blocked):
            self.g.check(900200)
        first = self.accept()
        self.assertEqual(first["holder"], self.batch.holder)
        self.assertEqual(first["cutoff"], START + 900200)
        self.assertFalse(self.g.sent)
        resumed = self.g.check(900600)
        self.assertEqual((resumed["gap_since"], resumed["next_at"]), (START + 200, START + 1800200))
        self.assertEqual([m["level"] for m in resumed["missed"]], ["owner"])
        missed, = resumed["missed"]
        self.assertIsNone(missed["ended_at"])
        self.assertEqual(missed["audit_through"], first["cutoff"])
        self.assertFalse(self.g.sent)
        self.assertEqual(self.accept(), first)
        self.assertEqual(self.g.check(1800200)["issued"], ["origin"])
        self.assertEqual(self.accept(), first)
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.events("handover")), 1)
        self.assertEqual(len(self.g.sent), 1)

    def test_missing_conflicting_or_expired_initial_evidence_cannot_start(self):
        self.seal(*self.ended())
        for bad in (dict(originals=()), dict(observations=()), dict(attempts=(wire({}),)),
                    dict(observations=self.batch.observations * 2)):
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                self.accept(**bad)
        with self.assertRaises(Blocked):
            self.p.goal().handover(sha("other"), self.raw, originals=self.batch.originals)
        self.g.now = START + 2000
        with self.assertRaises(Blocked):
            self.accept()
        self.assertFalse((self.g.root / "continuity").exists())
        with self.assertRaises(Blocked):
            self.g.check(1850000)
        self.assertFalse(self.g.sent)

    def test_incomplete_observation_or_coverage_cannot_start_even_if_listed(self):
        self.seal([self.g.worker(8)])
        with self.assertRaises(Blocked):
            self.accept()
        self.keyfile.unlink()
        self.seal(*self.ended())
        (self.g.root / "proofs" / self.coverage[7:]).unlink()
        with self.assertRaises(Blocked):
            self.accept()
        with self.assertRaises(Blocked):
            self.g.check(1800500)
        self.assertFalse(self.g.sent)

    def test_blank_root_to_approved_import_has_no_circular_digest_or_rewrite(self):
        # The fixture only supplies a synthetic native seat. Start with a new,
        # empty goal directory, with no pre-populated mandate or journal.
        root = self.parent / "uninitialized"
        root.mkdir(mode=0o700)
        self.assertEqual(list(root.iterdir()), [])
        self.g.root = root
        (root / "proofs").mkdir(mode=0o700)
        self.c["location"] = directory(root)
        self.c["goal"] = sample.store(root / "original", b"another isolated mandate")
        self.c["supervision"]["goal"] = self.c["goal"]
        holder = sha("existing-ownership")
        self.c["handover"] = dict(registry=directory(self.parent), holder=holder)
        mandate = wire(self.c)
        self.g.anchor = sample.store(root / "mandate.json", mandate)
        originals, projections = self.ended()
        self.batch = SimpleNamespace(goal=self.c["goal"], anchor=self.g.anchor, head=sha("source head"),
                                     holder=holder, received=iso(START), originals=tuple(originals),
                                     observations=tuple(projections), attempts=())
        self.raw = handover.manifest(self.c, root, self.batch, at=START + 1000, until=START + 2000,
                                     proof=self.proof(b"authorized first batch"))
        self.g.now = START + 1100
        self.expected = sha256(self.raw)
        self.assertEqual(frame(self.raw)["anchor"], sha256(mandate))
        name, seal = handover.commitment(self.c, self.raw)
        pinned = self.parent / name
        self.assertFalse(pinned.exists())
        with self.assertRaises(Blocked):
            self.accept()
        self.assertFalse((root / "continuity").exists())
        self.assertFalse(pinned.exists())
        self.assertEqual(frame(seal), dict(holder=holder, anchor=self.g.anchor, head=self.batch.head,
                                            expected=self.expected))
        sample.store(pinned, seal)
        with self.assertRaises(FileExistsError):
            sample.store(pinned, seal)
        first = self.accept()
        self.assertEqual(first, self.accept())
        self.assertEqual(self.g.check(1200)["gap_since"], START + 200)
        self.assertEqual(pinned.read_bytes(), seal)
        self.assertEqual((root / "mandate.json").read_bytes(), mandate)
        self.assertFalse(self.g.sent)

    def test_restart_preserves_cutoff_and_excludes_a_second_enrollment(self):
        self.seal(*self.ended())
        original = goal.append

        def stop(log, action, data, **kwargs):
            if action == "handover":
                raise InterruptedError
            original(log, action, data, **kwargs)

        with patch.object(goal, "append", side_effect=stop), self.assertRaises(InterruptedError):
            self.accept()
        with self.assertRaises(Blocked):
            self.g.check(1100)
        receipt = self.accept()
        self.assertEqual(receipt["cutoff"], START + 1100)
        self.assertEqual(self.accept(), receipt)
        first = self.g.root
        self.g.root = self.parent / "second"
        self.g.root.mkdir(mode=0o700)
        self.c["location"] = directory(self.g.root)
        (self.g.root / "proofs").mkdir(mode=0o700)
        sample.store(self.g.root / "original", (first / "original").read_bytes())
        self.seal(*self.ended(), at=1100, pin=False)
        mandate = self.g.root / "mandate.json"
        self.assertEqual(mandate.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(Blocked, "native-original-conflict|goal-holder"):
            self.accept()
        mandate.chmod(0o644)
        with self.assertRaisesRegex(Blocked, "unsafe-state"):
            self.accept()
        self.assertFalse(self.g.sent)

    def test_self_selected_expected_changed_custody_or_missing_proof_on_reopen(self):
        self.seal(*self.ended())
        value = self.keyfile.read_bytes()
        for change in (dict(holder=sha("other")), dict(anchor=sha("other")), dict(head=sha("another")),
                       dict(received=iso(START - 1)), dict(proof=sha("unknown"))):
            other = wire(dict(frame(self.raw), **change))
            with self.subTest(change=change), self.assertRaises(Blocked):
                self.p.goal().handover(sha256(other), other, originals=self.batch.originals,
                                       observations=self.batch.observations)
        self.assertFalse((self.g.root / "continuity").exists())
        self.accept()
        self.keyfile.write_bytes(wire(dict(frame(value), head=sha("other"))))
        with self.assertRaisesRegex(Blocked, "wrong-goal-holder"):
            self.g.check(900200)
        self.keyfile.write_bytes(value)
        (self.g.root / "proofs" / self.coverage[7:]).unlink()
        with self.assertRaisesRegex(Blocked, "missing-goal-proof"):
            self.g.check(900201)
        self.assertFalse(self.g.sent)

    def test_revocation_at_adapter_boundary_stops_before_first_write(self):
        self.seal(*self.ended())
        self.accept()

        def adapter(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.keyfile.unlink()
                kwargs["issue"]()
                self.fail("a revoked external commitment reached send")
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=adapter), self.assertRaisesRegex(
                Blocked, "missing-goal-holder"):
            self.g.check(900200)
        self.assertEqual(len(self.g.events("suppressed")), 1)
        self.assertFalse(self.g.events("unknown"))
        self.assertFalse(self.g.sent)

    def test_newly_imported_active_work_can_end_after_import(self):
        work = self.g.worker(8)
        obs = access.project(self.c, work[1], *self.g.workers["ctx_8"], START + 900, START + 1200)
        self.seal([work], [obs])
        self.accept()
        self.assertTrue(self.g.check(1100)["can_return"])
        self.assertTrue(self.g.check(1200)["indeterminate"])
        self.g.exit(8, 1150)
        end = access.project(self.c, work[1], *self.g.workers["ctx_8"], START + 1300, START + 1400)
        row = self.p.evidence(end, kind="observed", ref=work[0], at=START + 1300, by=actor(1))
        self.assertEqual(self.g.check(1300, originals=[row])["gap_since"], START + 1150)
        self.assertEqual(self.g.check(901150)["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)

    def test_same_instant_readings_share_shorter_deadline_on_import_and_refresh(self):
        for split in (False, True):
            for order in ((2500, 1200), (1200, 2500)):
                with self.subTest(split=split, order=order):
                    f = Handover()
                    f.setUp()
                    self.addCleanup(f.doCleanups)
                    work = f.g.worker(8)

                    def observe(at, until):
                        return access.project(f.c, work[1], *f.g.workers["ctx_8"], START+at, START+until)

                    def entry(raw):
                        f.proof(raw)
                        item = handover.observation(raw)
                        return sha256(item), item

                    one, two = (observe(900, t) for t in order)
                    f.seal([work], [one] if split else [one, two])
                    first = f.accept()
                    f.g.check(1000)
                    older = entry(observe(800, 3000))
                    extra = [older, entry(two)] if split else [older]
                    state = f.g.check(1199, "before-return", originals=extra)
                    self.assertTrue(state["can_return"])
                    self.assertEqual(state["next_at"], START+1200)
                    for t in (1200, 1300):
                        self.assertEqual(f.accept(), first)
                        state = f.g.check(t, "before-return", originals=extra)
                        self.assertEqual((state["active"], state["can_return"], state["indeterminate"],
                                          state["gap_since"], state["wake"]), ([], False, True, None, "read-original"))
                    renewal = entry(observe(1301, 2100))
                    renewed = f.g.check(1301, originals=[renewal, *extra])
                    self.assertEqual((renewed["active"], renewed["next_at"]), ([work[0]], START+2100))
                    f.g.exit(8, 1400)
                    end = entry(observe(1500, 1501))
                    self.assertEqual(f.g.check(1502, originals=[end])["gap_since"], START+1400)
                    self.assertFalse(f.g.sent)
                    self.assertEqual(f.g.check(901400)["issued"], ["owner"])
                    self.assertFalse(f.g.check(901401, originals=[end])["issued"])
                    self.assertEqual(len(f.g.sent), 1)

    def test_observation_expires_between_refresh_and_return_decision(self):
        work = self.g.worker(8)
        readings = [access.project(self.c, work[1], *self.g.workers["ctx_8"], START + 900, START + until)
                    for until in (2500, 1200)]
        self.seal([work], readings)
        self.accept()
        refresh = goal.refresh

        def crossing(*args, **kwargs):
            observed = refresh(*args, **kwargs)
            self.g.now = START + 1200
            return observed

        with patch.object(goal, "refresh", side_effect=crossing):
            state = self.g.check(1199, "before-return")
        self.assertEqual((state["can_return"], state["active"], state["indeterminate"],
                          state["gap_since"], state["wake"]), (False, [], True, None, "read-original"))
        self.assertFalse(self.g.sent)

    def test_first_import_cannot_choose_a_longer_observation_over_an_expired_latest_one(self):
        for earlier in (899, 900):
            with self.subTest(earlier=earlier):
                f = Handover()
                f.setUp()
                self.addCleanup(f.doCleanups)
                work = f.g.worker(8)
                readings = [access.project(f.c, work[1], *f.g.workers["ctx_8"], START+at, START+until)
                            for at, until in ((earlier, 2500), (900, 1200))]
                f.seal([work], readings)
                f.g.now = START+1200
                with self.assertRaisesRegex(Blocked, "stale-goal-batch"):
                    f.accept()
                self.assertFalse(f.g.events("handover") or f.g.sent)

    def attempt(self, status, **extra):
        gap = START + 200
        key = fingerprint([self.c["goal"], "owner", gap])
        data = dict(goal=self.c["goal"], level="owner", key=key, gap_since=gap,
                    issued_at=gap + 900000, status=status, proof=self.proof(b"original notice"))
        return wire(dict(data, **extra))

    def test_imported_refusal_and_unknown_have_distinct_stops_without_replay(self):
        for status in ("unknown", "rejected", "accepted", "queued"):
            with self.subTest(status=status):
                f = Handover()
                f.setUp()
                try:
                    fields = dict(message="msg_prior") if status in ("accepted", "queued") else {}
                    prior = f.attempt(status, request="req_prior", **fields)
                    f.seal(*f.ended(), [prior], at=900500, until=900600)
                    f.accept()
                    state = f.g.check(900601)
                    self.assertFalse(state["issued"])
                    self.assertEqual([row["status"] for row in state["notices"].values()], [status])
                    self.assertTrue(all(row["historical"] for row in state["notices"].values()))
                    self.assertEqual(bool(state["unresolved"]), status == "unknown")
                    self.assertEqual(bool(state["rejected"]), status == "rejected")
                    self.assertFalse(state["missed"])
                    later = f.g.check(1800200)
                    self.assertEqual(later["issued"], [] if status == "unknown" else ["origin"])
                    if status == "unknown":
                        self.assertEqual(later["wake"], "read-original")
                    self.assertFalse(any(v == "request-show" for v, *_ in f.g.calls))
                    self.assertFalse(f.g.check(1800201)["issued"])
                    self.assertEqual(len(f.g.sent), int(status != "unknown"))
                finally:
                    f.doCleanups()

    def test_attempt_wrong_goal_or_deadline_or_conflicting_status_denied(self):
        for rows in ([self.attempt("accepted")], [self.attempt("unknown", message="msg_bad")],
                     [self.attempt("accepted", message="msg_x", goal=sha("wrong"))],
                     [self.attempt("rejected", issued_at=START + 900199)],
                     [self.attempt("rejected"), self.attempt("unknown")]):
            with self.subTest(rows=rows):
                self.seal(*self.ended(), rows, at=901000, until=902000)
                with self.assertRaises(Blocked):
                    self.accept()
                self.keyfile.unlink()
        self.assertFalse(self.g.sent)

    def test_only_independent_original_result_can_resolve_prior_unknown(self):
        prior = self.attempt("unknown", request="req_existing")
        key = frame(prior)["key"]
        self.seal(*self.ended(), [prior], at=900510, until=900550)
        self.accept()
        self.assertEqual(self.g.check(900551)["unresolved"], [key])
        result = dict(ref=sha256(prior), status="accepted", request="req_existing", message="msg_past")
        for changed in (dict(by=actor(11)), dict(ref=sha("wrong")), dict(status="absent"),
                        dict(request="req_other"), dict(status="rejected")):
            row = self.g.record("notice-result", 900560, **dict(result, **changed))
            with self.subTest(changed=changed), self.assertRaises(Blocked):
                self.g.check(900560, originals=[row])
        record = self.g.record("notice-result", 900561, **result)
        resolved = self.g.check(900562, originals=[record, record])
        self.assertFalse(resolved["unresolved"])
        self.assertEqual(resolved["notices"][key]["status"], "accepted")
        self.assertIn("unknown", resolved["notices"][key])
        self.assertFalse(self.g.events("received"))
        self.assertFalse(self.g.events("handled"))
        self.assertFalse(self.g.sent)
        self.assertFalse(self.g.check(900563, originals=[record])["issued"])
        replacement = self.g.record("notice-result", 900564, **dict(result, message="msg_other"))
        with self.assertRaises(Blocked):
            self.g.check(900564, originals=[replacement])
        self.assertEqual(self.g.check(1800200)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 1)

    def test_earlier_batched_exit_keeps_real_attempt_key_and_later_deadline(self):
        gap = START + 500
        key = fingerprint([self.c["goal"], "owner", gap])
        sent = self.attempt("accepted", gap_since=gap, key=key, issued_at=gap + 900000, message="msg_first")
        self.seal(*self.ended(200), [sent], at=900510, until=900550)
        self.accept()
        state = self.g.check(900600)
        self.assertEqual((state["gap_since"], state["next_at"]), (START + 200, START + 1800200))
        self.assertEqual(state["notices"][key]["gap_since"], gap)
        self.assertFalse(state["missed"])
        self.assertFalse(self.g.sent)
        self.assertEqual(self.g.check(1800200)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 1)

    def test_historical_attempt_cannot_follow_a_closed_goal(self):
        originals, observations = self.ended()
        closed = self.g.record("cancelled", 900199, target=self.c["target"])
        self.seal([*originals, closed], observations, [self.attempt("rejected")], at=900300, until=900500)
        with self.assertRaises(Blocked):
            self.accept()
        self.assertFalse(self.g.sent)

    def test_newly_missing_task_proof_or_historical_receipt_blocks_reopen(self):
        work, observations = self.ended()
        past = self.attempt("accepted", message="msg_prior")
        self.seal(work, observations, [past], at=900500, until=900700)
        self.accept()
        for proof in (frame(past)["proof"], frame(work[0][1])["proof"], sha256(observations[0])):
            path = self.g.root / "proofs" / proof[7:]
            original = path.read_bytes()
            path.unlink()
            with self.subTest(proof=proof), self.assertRaises(Blocked):
                self.g.check(1800200)
            sample.store(path, original)
        self.assertFalse(self.g.sent)
        self.assertEqual(self.g.check(1800200)["issued"], ["origin"])

    def test_both_original_recipients_read_only_their_own_message(self):
        self.seal(*self.ended())
        self.accept()
        self.assertEqual(self.g.check(1800200)["issued"], ["owner", "origin"])
        self.assertFalse(self.g.events("handled"))
        for n, role in enumerate(("owner", "origin"), 1):
            mail = dict(self.p.mail(n), from_handle=self.seats["observer"]["handle"])
            self.g.received[:] = [mail]
            with self.assertRaises(Blocked):
                self.p.goal().receive(mail["id"])
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.c[role]):
                for field in ("to_handle", "created_at", "from_handle", "body", "subject", "type", "run_id", "id"):
                    with self.subTest(role=role, missing=field), patch.dict(mail):
                        del mail[field]
                        with self.assertRaises(Blocked):
                            self.p.goal().receive("msg_sample%d" % n)
                        self.assertEqual(len(self.g.events("received")), n - 1)
                for wrong in (dict(type="status"), dict(to_handle=actor(11)), dict(from_handle=actor(1)),
                              dict(body="wrong goal"), dict(run_id="run_wrong"), dict(created_at=iso(START))):
                    with patch.dict(mail, wrong), self.assertRaises(Blocked):
                        self.p.goal().receive(mail["id"])
                received = self.p.goal().receive(mail["id"])
                self.assertEqual(received["level"], role)
                self.assertFalse(received["duplicate"])
                self.assertTrue(self.p.goal().receive(mail["id"])["duplicate"])
                self.assertFalse(self.p.goal().handle(mail["id"])["duplicate"])
                self.assertTrue(self.p.goal().handle(mail["id"])["duplicate"])
            self.assertEqual(len(self.g.events("handled")), n)
        reads = [args for verb, args, _ in self.g.calls if verb == "check"]
        self.assertEqual(set(reads), {("--run", "run_sample", "--all", "--types", "question"),
                                      ("--all", "--types", "question")})
        self.assertFalse(any(verb == "inbox" for verb, *_ in self.g.calls))
        self.assertFalse(self.g.check(1800201)["issued"])
        self.assertEqual(len(self.g.sent), 2)

    def test_unmapped_send_and_reconciliation_share_one_identity(self):
        for mode in ("ordinary", "receipt-test", "original"):
            for disputed, shape in product((0, 1, 2), ("echo", "null", "duplicate")):
                partial = shape != "echo"
                with self.subTest(mode=mode, disputed=disputed, shape=shape):
                    if mode == "original":
                        h = Handover()
                        h.setUp()
                        self.addCleanup(h.doCleanups)
                        h.seal(*h.ended())
                        h.accept()
                        p = h.p
                    else:
                        p = ports.Ports()
                        p.setUp()
                        self.addCleanup(p.doCleanups)
                        if mode == "receipt-test":
                            p.delegate(mode)
                    g, rows = p.g, []

                    def send(ctx, name, args, **kw):
                        if args[1] == "request-show":
                            self.assertNotEqual(shape, "duplicate")
                            self.assertFalse(partial and args[5] in ("req_other", "req_%d" % disputed))
                            return SimpleNamespace(returncode=0, stdout=wire(dict(
                                ok=True, result=dict(requestId=args[5], state="completed"))))
                        if args[1] != "send":
                            return g.invoke(ctx, name, args, **kw)
                        g.sent.append(args)
                        n = len(g.sent)
                        if mode == "ordinary":
                            row = dict(id="msg_sample%d" % n, from_handle=actor(1), run_id=p.c["run"],
                                       to_handle=args[args.index("--to")+1], type="question",
                                       subject=args[args.index("--subject")+1], body=args[args.index("--body")+1])
                        else:
                            row = p.mail(n)
                        rows.append(row)
                        if partial:
                            request = "req_%d" % n
                            msg = dict(row, requestId="req_other" if disputed == n else request)
                            data = dict(ok=True, requestId=request, result=dict(message=msg))
                            if shape == "duplicate":
                                raw = ports.repeat_member(data, msg, "subject", msg["subject"], msg["subject"])
                            else:
                                data["result"]["mutation"] = None
                                raw = wire(data)
                            return SimpleNamespace(returncode=0, stdout=raw)
                        result = dict(message=row, mutation=dict(requestId="req_%d" % n))
                        echo = dict(row, id="msg_other" if disputed == n else row["id"])
                        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, message=echo, result=result)))

                    with patch.object(orca, "invoke", side_effect=send):
                        for n, role in enumerate(("owner", "origin"), 1):
                            t = n * 900000 + 200
                            conflict = disputed == n
                            state = g.check(t)
                            key = g.events("issue")[-1]["key"]
                            notice = state["notices"][key]
                            self.assertEqual(notice["status"], "unknown" if conflict or partial else "accepted")
                            row = rows[-1]
                            if partial:
                                unknown = notice["unknown"]
                                self.assertEqual(unknown["message"], row["id"])
                                expected_request = "req_%d" % n if not conflict and shape == "null" else None
                                self.assertEqual(unknown["request"], expected_request)
                                if shape == "duplicate" and not conflict:
                                    self.assertEqual(unknown["echoes"]["request"], "req_%d" % n)
                                self.assertEqual(unknown["reason"] == "conflicting-identifiers", conflict)
                            if mode == "ordinary":
                                row["created_at"] = iso(START + t)
                            g.received[:] = [row]
                            if mode == "ordinary" and partial:
                                for updates in (dict(id="msg_else"), dict(requestId="req_wrong")):
                                    with patch.dict(row, updates):
                                        self.assertIn(key, g.check(t)["unresolved"])
                            elif mode != "ordinary":
                                who = (p.c[role] if mode == "original"
                                       else p.c["supervision"]["seats"][role]["session"])
                                with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=who):
                                    for updates in (dict(requestId="req_wrong"), dict(message_id="msg_else"),
                                                    dict(request_id="req_%d" % n, requestId="req_else"),
                                                    {"to": actor(99)}, dict(fromHandle=actor(99))):
                                        with patch.dict(row, updates), self.assertRaises(Blocked):
                                            p.goal().receive(row["id"])
                                    if conflict:
                                        for updates in ({}, dict(requestId="req_%d" % n)):
                                            with patch.dict(row, updates), self.assertRaises(Blocked):
                                                p.goal().receive(row["id"])
                                        with self.assertRaises(Blocked):
                                            p.goal().handle(row["id"])
                                    else:
                                        if n == 2:
                                            row.update(request_id="req_2", requestId="req_2")
                                        self.assertFalse(p.goal().receive(row["id"])["duplicate"])
                                        self.assertFalse(p.goal().handle(row["id"])["duplicate"])
                                        self.assertTrue(p.goal().receive(row["id"])["duplicate"])
                                        self.assertTrue(p.goal().handle(row["id"])["duplicate"])
                            again = g.check(t + 1)
                            self.assertFalse(again["issued"])
                            self.assertEqual(len(g.sent), n)
                            self.assertEqual(key in again["unresolved"], conflict)
                            if conflict:
                                proof = g.events("receipt") + g.events("received")
                                self.assertNotIn(key, [r["key"] for r in proof])
                                if mode == "original":
                                    self.assertFalse(g.check(1800202)["issued"])
                                    break

    def test_uncertain_nested_request_readback_cannot_sign_for_recipient(self):
        self.seal(*self.ended())
        self.accept()

        def adapter(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                return SimpleNamespace(returncode=0, stdout=wire(dict(
                    ok=True, result=dict(mutation=dict(requestId="req_one")))))
            if args[1] == "request-show":
                self.assertEqual(args[4:-2], ["--request", "req_one"])
                return SimpleNamespace(returncode=0, stdout=wire(dict(
                    ok=True, result=dict(requestId="req_one", status="completed"))))
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=adapter):
            state = self.g.check(900200)
            self.assertEqual(len(state["unresolved"]), 1)
            self.assertFalse(self.g.check(1800200)["issued"])
        self.assertEqual(self.g.events("request-status")[0]["status"], "completed")
        self.assertFalse(self.g.events("received"))
        self.assertEqual(len(self.g.sent), 1)
        self.g.received[:] = [self.p.mail(1)]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(1)):
            self.p.goal().receive("msg_sample1")
        self.assertFalse(self.g.events("handled"))
        self.assertEqual(self.g.check(1800201)["issued"], ["origin"])
        self.assertEqual(len(self.g.sent), 2)

    def test_second_precision_original_is_preserved_and_cannot_send_early(self):
        start = START - START % 1000
        self.c["received_at"] = start
        received = iso(start).split(".")[0].replace("T", " ")
        self.seal([self.g.record("stage-done", 900, stage="check")], received=received)
        self.accept()
        self.assertEqual(self.g.events("handover")[0]["manifest"]["received"], received)
        state = self.g.check(900000)
        self.assertEqual(state["gap_since"], start + 999)
        self.assertFalse(state["issued"])
        self.assertEqual(self.g.check(900488)["issued"], ["owner"])
        self.assertFalse(self.g.check(1800487)["issued"])
        self.assertEqual(self.g.check(1800488)["issued"], ["origin"])

    def test_second_precision_exit_capped_by_first_observation_survives_more_indexing(self):
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]
        self.g.exit(8, 200)
        clock = iso(START).split(".")[0] + "Z"
        show["dispatch"]["completedAt"] = task["completed_at"] = clock
        first = access.project(self.c, work[1], task, show, START + 250, START + 500)
        later = access.project(self.c, work[1], task, show, START + 900, START + 1100)
        self.assertEqual(frame(first)["observation"]["at"], START + 250)
        self.assertEqual(frame(later)["observation"]["at"], START + 488)
        self.seal([work], [later, first])
        self.accept()
        self.assertEqual(self.g.check(1200)["gap_since"], START + 250)
        self.g.assert_deadlines(250)

    def test_exact_fractional_clock_keeps_original_and_ceil_not_discovery(self):
        work = self.g.worker(8)
        task, show = self.g.workers["ctx_8"]
        self.g.exit(8, 200)
        show["dispatch"]["completedAt"] = iso(START + 200)[:-1] + "000001Z"
        obs = access.project(self.c, work[1], task, show, START + 900, START + 1100)
        self.seal([work], [obs])
        self.accept()
        self.assertEqual(self.g.check(1400)["gap_since"], START + 201)
        self.assertFalse(self.g.check(900200)["issued"])
        self.assertEqual(self.g.check(900201)["issued"], ["owner"])

    def authorized(self):
        admitted = self.g.record("admitted", 1100, order=sha("order"))
        bound = self.g.record("execution-bound", 1101, order=sha("order"), run="run_execution",
                              coordinator=actor(5), generation=2)
        claim = frame(self.g.worker(9, 1102)[1])
        claim.pop("proof")
        claim.pop("goal")
        work = self.p.evidence(b"authorized assignment", authority=bound[0], **claim)
        task, show = self.g.workers["ctx_9"]
        task.update(run_id="run_execution", created_by_run_generation=2)
        show["dispatch"]["runId"] = "run_execution"
        return admitted, bound, work

    def test_authorized_execution_run_requires_origin_and_own_coordinator_evidence(self):
        self.seal(*self.ended())
        self.accept()
        admitted, bound, work = self.authorized()
        task, show = self.g.workers["ctx_9"]

        def evidence(at, by=actor(5)):
            projected = access.project(self.c, work[1], task, show, START + at, START + at + 500,
                                       authority=bound[1])
            self.assertNotIn(task["spec"].encode(), projected)
            return self.p.evidence(projected, kind="observed", ref=work[0], at=START + at, by=by)

        initial = evidence(1200)
        with self.assertRaises(Blocked):
            self.g.check(1200, originals=[bound, work, initial])
        for actor_id in (1, 11):
            with self.assertRaises(Blocked):
                self.g.check(1200, originals=[admitted, bound, work, evidence(1200, by=actor(actor_id))])
        state = self.g.check(1200, originals=[initial, work, bound, admitted])
        self.assertEqual((state["active"], state["order"]), ([work[0]], sha("order")))
        self.assertTrue(self.g.check(1300, originals=[bound, admitted, initial])["covered"])
        self.g.exit(9, 1500)
        ended = evidence(1600)
        self.assertEqual(self.g.check(1600, originals=[ended])["gap_since"], START + 1500)
        self.assertEqual(self.g.check(901500)["issued"], ["owner"])
        self.assertTrue(all(args[1] == "ctx_1" for v, args, _ in self.g.calls if v == "worker-show"))
        self.assertFalse(any(v in ("task-list", "inbox", "run-current") for v, *_ in self.g.calls))

    def test_run_order_generation_and_observer_substitution_fail_closed(self):
        self.seal(*self.ended())
        self.accept()
        admitted, bound, work = self.authorized()
        task, show = self.g.workers["ctx_9"]
        for changes in (dict(run_id="run_sample"), dict(created_by_run_generation=1)):
            with patch.dict(task, changes), self.assertRaises(Blocked):
                access.project(self.c, work[1], task, show, START + 1200, START + 1300, authority=bound[1])
        with self.assertRaises(Blocked):
            access.project(self.c, work[1], task, show, START + 1200, START + 1300)
        for diff in (dict(order=sha("other")), dict(coordinator=actor(11)), dict(run="run_sample"),
                     dict(generation=0), dict(by=actor(11)), dict(at=START + 1099)):
            data = dict(frame(bound[1]), **diff)
            row = self.p.evidence(wire(diff), **{k: v for k, v in data.items() if k not in ("proof", "goal")})
            with self.subTest(diff=diff), self.assertRaises(Blocked):
                self.g.check(1200, originals=[admitted, row])
        self.g.check(1200, originals=[admitted, bound])
        changed = self.g.record("execution-bound", 1201, order=sha("order"), run="run_replacement",
                                coordinator=actor(5), generation=3)
        with self.assertRaises(Blocked):
            self.g.check(1201, originals=[changed])
        self.assertFalse(self.g.sent)

    def test_reopening_without_post_admission_authority_cannot_issue(self):
        self.seal(*self.ended())
        self.accept()
        admitted, bound, work = self.authorized()
        self.g.exit(9, 1500)
        projection = access.project(self.c, work[1], *self.g.workers["ctx_9"], START + 1600,
                                    START + 1700, authority=bound[1])
        observed = self.p.evidence(projection, kind="observed", ref=work[0], at=START + 1600, by=actor(5))
        self.g.check(1600, originals=[admitted, bound, work, observed])
        for _, raw in (admitted, bound, work, observed):
            path = self.g.root / "proofs" / frame(raw)["proof"][7:]
            proof = path.read_bytes()
            path.unlink()
            with self.subTest(kind=frame(raw)["kind"]), self.assertRaises(Blocked):
                self.g.check(901500)
            sample.store(path, proof)
        self.assertFalse(self.g.sent)
        self.assertEqual(self.g.check(901500)["issued"], ["owner"])

    def test_observer_terminal_cannot_appear_under_different_business_ids(self):
        originals, observations = self.ended()
        projection = frame(observations[0])
        projection["observation"]["handle"] = fingerprint(self.seats["observer"]["handle"])
        self.seal(originals, [wire(projection)])
        with self.assertRaisesRegex(Blocked, "supervision-is-not-work"):
            self.accept()
        with self.assertRaises(Blocked):
            self.g.check(1800200)
        self.assertFalse(self.g.sent)

    def wait(self, **overrides):
        blocked = self.g.record("blocked", 20, stage="check", reason="permission", resolver=actor(1),
                                condition="owner-release")
        data = dict(stage="check", blocker=blocked[0], holder=sha("holder"),
                    channel="dispatch:ctx_1", trigger="handoff", until=START + 2000)
        return blocked, self.g.record("holder-wait", 40, **dict(data, **overrides))

    def past_wait(self, through=600):
        block = self.g.record("blocked", 300, stage="check", reason="permission", resolver=actor(1),
                              condition="owner-release")
        wait = self.g.record("holder-wait", 310, stage="check", blocker=block[0], holder=sha("holder"),
                             channel="dispatch:ctx_1", trigger="handoff", until=START + 700)
        release = self.g.record("released", through, ref=block[0], reason="resolved")
        return block, wait, release

    def test_late_wait_without_observation_splits_live_attempts_on_reopen(self):
        self.seal(*self.ended())
        self.accept()
        old = self.g.check(900200)
        self.assertEqual(old["issued"], ["owner"])
        block, wait, release = self.past_wait()
        updated = self.g.check(900210, originals=[release, wait, block, release])
        self.assertEqual((updated["gap_since"], updated["next_at"]), (START + 600, START + 900600))
        self.assertEqual(updated["notices"], old["notices"])
        self.assertFalse(self.g.check(900599, originals=[block, wait])["issued"])
        self.assertEqual(self.g.check(900600)["issued"], ["owner"])
        self.assertFalse(self.g.check(900600, originals=[release])["issued"])
        self.assertFalse(self.g.check(1800200)["issued"])
        self.assertEqual(self.g.check(1800600)["issued"], ["origin"])
        self.assertEqual([(r["level"], r["gap_since"] - START) for r in self.g.events("issue")],
                         [("owner", 200), ("owner", 600), ("origin", 600)])
        self.assertEqual(len(self.g.sent), 3)

    def test_late_wait_retimes_a_new_segment_without_redelivering_old_attempts_at_close(self):
        self.seal(*self.ended())
        self.accept()
        self.assertEqual(self.g.check(900200)["issued"], ["owner"])
        old = self.g.check(1800200)
        self.assertEqual(old["issued"], ["origin"])
        block, wait, release = self.past_wait()
        self.g.check(1800201, originals=[release])
        close = self.g.record("cancelled", 1800601, target=self.c["target"])
        result = self.g.check(1800700, originals=[close, wait, block])
        self.assertEqual([(m["level"], m["gap_since"] - START) for m in result["missed"]],
                         [("owner", 600), ("origin", 600)])
        self.assertEqual(result["notices"], old["notices"])
        self.assertEqual(self.g.check(1800701, originals=[wait, release])["missed"], result["missed"])
        self.assertEqual(len(self.g.sent), 2)

    def test_new_wait_segment_cannot_unlock_an_unconfirmed_issue(self):
        self.seal(*self.ended())
        self.accept()

        def interrupted(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                raise OSError("lost reply")
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=interrupted):
            first = self.g.check(900200)
        mail = self.p.mail(1)
        self.assertEqual(len(first["unresolved"]), 1)
        state = self.g.check(900600, originals=self.past_wait())
        self.assertEqual((state["wake"], state["issued"], state["unresolved"]),
                         ("read-original", [], first["unresolved"]))
        self.assertFalse(self.g.check(900601)["issued"])
        self.g.received[:] = [mail]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(1)):
            receipt = self.p.goal().receive(mail["id"])
            self.assertEqual(receipt["key"], first["unresolved"][0])
        self.assertEqual(self.g.check(900602)["issued"], ["owner"])
        self.assertFalse(self.g.check(900603)["issued"])
        self.assertEqual([a["gap_since"] - START for a in self.g.events("issue")], [200, 600])
        self.assertEqual(len(self.g.sent), 2)

    def test_late_wait_accounts_only_for_reminders_already_due_when_actually_issued(self):
        self.seal(*self.ended())
        self.accept()
        self.assertEqual(self.g.check(1800200)["issued"], ["owner", "origin"])
        # The actual owner attempt met the new deadline. The origin attempt
        # was 400 ms too early for the independently recovered segment.
        state = self.g.check(1800201, originals=self.past_wait())
        self.assertEqual((state["issued"], state["next_at"]), ([], START + 1800600))
        self.assertFalse(self.g.check(1800599)["issued"])
        self.assertEqual(self.g.check(1800600)["issued"], ["origin"])
        self.assertFalse(self.g.check(1800601)["issued"])
        self.assertEqual(len(self.g.sent), 3)

    def test_historical_key_conflicts_equally_with_combined_and_late_wait_only_evidence(self):
        work, evidence = self.ended()
        old = self.attempt("rejected")
        block, wait, release = self.past_wait()
        self.seal([*work, block, wait, release], evidence, [old], at=900210, until=901000)
        with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
            self.accept()
        self.keyfile.unlink()
        self.seal(work, evidence, [old], at=900210, until=901000)
        self.accept()
        original = self.g.check(900211)
        for batch in ([release, wait, block], [block, wait, release]):
            with self.assertRaisesRegex(Blocked, "conflicting-goal-attempt"):
                self.g.check(900212, originals=batch)
        self.assertEqual(self.g.check(900213)["notices"], original["notices"])
        self.assertEqual(len(self.g.events("facts")), 1)
        self.assertFalse(self.g.sent)

    def test_sibling_done_does_not_cover_the_observer_even_in_attempt_replay(self):
        block = self.g.record("blocked", stage="check", reason="dependency", resolver=actor(18),
                              condition="return")
        wait = self.g.worker(8, blocker=block[0])
        observed = access.project(self.c, wait[1], *self.g.workers["ctx_8"], START + 20, START + 2500000)
        prior = self.attempt("accepted", gap_since=START, key=fingerprint([self.c["goal"], "owner", START]),
                             issued_at=START + 900000, message="msg_prior")
        self.seal([wait, block], [observed], [prior], at=900010, until=901000)
        self.accept()
        for event in ("entrusted", "before-return", "resume"):
            state = self.g.check(900011, event)
            self.assertEqual((state["waiting"], state["active"], state["can_return"]), ({}, [], False))
            self.assertEqual((state["gap_since"], state["next_at"]), (START, START + 1800000))
            self.assertFalse(state["missed"])
        self.assertFalse(any(verb == "check" for verb, *_ in self.g.calls))
        self.assertFalse(self.g.sent)

    def test_holder_wait_must_cover_entrusted_and_before_return_on_its_own_channel(self):
        block, wait = self.wait()
        self.seal([block, wait])
        self.accept()
        native = self.g.native

        def peek(ctx, verb, *args, **kwargs):
            if verb == "check":
                self.assertEqual(args, ("--dispatch", "ctx_1", "--peek", "--types", "handoff"))
                return dict(messages=[])
            return native(ctx, verb, *args, **kwargs)

        with patch.object(self.g, "native", side_effect=peek) as calls:
            for event in ("entrusted", "before-return", "resume"):
                state = self.g.check(1001, event)
                self.assertEqual((state["waiting"], state["active"], state["can_return"]),
                                 ({block[0]: wait[0]}, [], True))
            self.assertEqual(sum(c.args[1] == "check" for c in calls.call_args_list), 3)
            expired = self.g.check(2000, "before-return")
            self.assertFalse(expired["can_return"])
            self.assertEqual(expired["gap_since"], START + 2000)

    def test_wake_on_bound_dispatch_does_not_release_or_read_the_other_run(self):
        block, wait = self.wait()
        self.seal([wait, block])
        self.accept()
        original = self.g.native

        def peek(ctx, verb, *args, **kwargs):
            if verb == "check":
                self.assertEqual(args[:3], ("--dispatch", "ctx_1", "--peek"))
                self.assertIn("handoff", args[args.index("--types") + 1].split(","))
                return dict(messages=[dict(type="handoff", body="resolved")] if "--wait" in args else [])
            return original(ctx, verb, *args, **kwargs)

        with patch.object(self.g, "native", side_effect=peek) as calls:
            state = self.g.check(1050, wait_ms=500)
            self.assertEqual((state["wake"], state["waiting"]), ("unread", {block[0]: wait[0]}))
            self.assertTrue(state["can_return"])
            self.assertEqual(sum("--wait" in c.args for c in calls.call_args_list), 1)
            self.assertEqual(state["next_at"], START + 2000)
            self.assertFalse(self.g.sent)
            released = self.g.record("released", 1100, ref=block[0], reason="resolved")
            self.assertEqual(self.g.check(1200, originals=[released])["gap_since"], START + 1100)

    def test_unavailable_holder_route_cannot_cover_forever(self):
        self.seal(self.wait())
        self.accept()
        original = self.g.native

        def unavailable(ctx, verb, *args, **kwargs):
            if verb == "check":
                raise OSError("observation unavailable")
            return original(ctx, verb, *args, **kwargs)

        with patch.object(self.g, "native", side_effect=unavailable):
            state = self.g.check(1001)
            self.assertTrue(state["indeterminate"])
            self.assertEqual(state["next_at"], START + 2000)
            self.assertFalse(state["can_return"])
            self.assertFalse(state["issued"])
            self.assertEqual(self.g.check(2200)["gap_since"], START + 2000)
            self.assertFalse(self.g.check(901999)["issued"])
            self.assertEqual(self.g.check(902000)["issued"], ["owner"])
        self.assertEqual(len(self.g.sent), 1)

    def test_holder_probe_needs_a_clean_read_and_recovers_without_renewal(self):
        block, wait = self.wait()
        self.seal([wait, block])
        self.accept()
        empty = dict(messages=[])
        valid = dict(ok=True, result=dict(empty, mutation=dict(error=None)),
                     metadata=dict(error="quoted", status="rejected"))
        bad = [dict(ok=True, error="denied", result=empty), dict(valid, mutation=dict(error="denied")),
               dict(ok=True, result=dict(empty, error="denied")),
               dict(ok=True, result=dict(empty, mutation=dict(error="denied"))),
               dict(ok=True, result=dict(empty, mutation=dict(ok=False))),
               dict(ok=True, result=dict(empty, mutation=dict(status="rejected"))),
               dict(ok=True, refused=True, result=empty), dict(valid, mutation=dict(accepted=False)),
               *(dict(ok=True, result=r) for r in (dict(messages=[None]), dict(messages=[{}, "invalid"]),
                                                    {}, dict(messages=None)))]

        def probe(ctx, name, args, **kwargs):
            if args[1] == "check":
                self.assertNotIn("--wait", args)
                return SimpleNamespace(returncode=0, stdout=wire(reply))
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=probe):
            for n, reply in enumerate(bad):
                with self.subTest(reply=reply):
                    state = self.g.check(1001 + 2*n, "before-return")
                    self.assertEqual((state["can_return"], state["indeterminate"], state["wake"]),
                                     (False, True, "read-original"))
                    self.assertFalse(state["waiting"] or state["issued"] or state["gap_since"])
                reply = valid
                restored = self.g.check(1002 + 2*n, "resume")
                self.assertEqual((restored["can_return"], restored["waiting"], restored["next_at"]),
                                 (True, {block[0]: wait[0]}, START + 2000))
            self.assertEqual(self.g.check(2000)["gap_since"], START + 2000)
        self.assertFalse(self.g.sent)

    def test_holder_listener_rejects_a_mixed_wake_without_busy_wait(self):
        self.seal(self.wait())
        self.accept()
        peeks = []

        def peek(ctx, name, args, **kwargs):
            if args[1] == "check":
                peeks.append("--wait" in args)
                result = dict(messages=[])
                if peeks[-1]:
                    result.update(messages=[dict(type="handoff")], mutation=dict(error="denied"))
                return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=peek):
            state = self.g.check(1001, "before-return", wait_ms=500)
        self.assertEqual((peeks, state["wake"], state["can_return"]), ([False, True], "listener-unavailable", False))
        self.assertFalse(state["waiting"] or self.g.sent)

    def test_only_owner_can_match_lost_advice_by_actual_trigger_scope(self):
        self.c["stages"]["audit"] = dict(needs=[], next="verify")
        self.seal(*self.ended())
        self.accept()
        block = self.g.record("blocked", 1200, stage="check", reason="permission",
                              resolver=actor(1), condition="check-ledger")

        def interrupted(ctx, name, args, **kwargs):
            if args[1] == "send":
                self.g.sent.append(args)
                raise OSError("lost reply")
            return self.g.invoke(ctx, name, args, **kwargs)

        with patch.object(orca, "invoke", side_effect=interrupted):
            first = self.g.check(1200, originals=[block])
        self.assertEqual(first["issued"], ["blocked"])
        self.assertEqual(first["unresolved"], [fingerprint([self.c["goal"], "blocked", [block[0]]])])
        mail = self.p.mail(1)
        self.g.received[:] = [mail]
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(3)), self.assertRaises(Blocked):
            self.p.goal().receive(mail["id"])
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=actor(1)):
            received = self.p.goal().receive(mail["id"])
            self.assertEqual(received["level"], "blocked")
            self.assertTrue(self.p.goal().receive(mail["id"])["duplicate"])
            self.assertFalse(self.p.goal().handle(mail["id"])["duplicate"])
        self.assertFalse(self.g.check(1500)["unresolved"])
        self.assertEqual(len(self.g.sent), 1)

    def test_no_unbound_trigger_or_substitute_holder_can_cover(self):
        for diff in (dict(channel="dispatch:ctx_2"), dict(holder=sha("other")), dict(trigger="status"),
                     dict(trigger="worker_done"), dict(by=actor(11)), dict(until=START + 4000000)):
            self.seal(self.wait(**diff))
            with self.subTest(diff=diff), self.assertRaises(Blocked):
                self.accept()
            self.keyfile.unlink()
        self.assertFalse(self.g.sent)

    def test_history_of_resolved_wait_and_active_work_is_audited_without_late_advice(self):
        block, wait = self.wait()
        release = self.g.record("released", 300, ref=block[0], reason="resolved")
        self.seal([release, wait, block])
        self.accept()
        state = self.g.check(1100)
        self.assertEqual(state["gap_since"], START + 300)
        self.assertEqual(state["gaps"], [(START, START + 40)])
        self.assertFalse(state["issued"])
        self.assertFalse(any(v == "check" for v, *_ in self.g.calls))
        self.assertEqual(self.g.check(900300)["issued"], ["owner"])

    def test_import_and_audit_survive_a_new_interpreter_without_reenrollment(self):
        self.seal(*self.ended(), at=900200, until=900500)
        first = self.accept()
        script = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1]) / 'test'))
import test_delivery_goal_ports as ports
from delivery.common import Blocked
from delivery.flow import frame, wire
fixture = ports.Ports()
fixture.setUp()
try:
    fixture.delegate()
    g = fixture.g
    g.root, g.anchor = Path(sys.argv[2]), sys.argv[3]
    g.config = frame((g.root / 'mandate.json').read_bytes())
    if sys.argv[5] == 'replaced':
        g.workers['ctx_1'][0]['created_by_run_generation'] += 1
    try:
        state = g.check(int(sys.argv[4]))
        result = dict(issued=state['issued'], missed=[m['level'] for m in state['missed']])
    except Blocked as error:
        result = dict(blocked=error.reason)
    sys.stdout.buffer.write(wire(dict(result, sends=len(g.sent))))
finally:
    fixture.doCleanups()
"""
        def run(ms, condition="same"):
            result = subprocess.run([sys.executable, "-IBS", "-c", script, str(sample.DEPLOY),
                                     str(self.g.root), self.g.anchor, str(ms), condition],
                                    env=dict(HOME=str(self.g.root), TMPDIR=str(self.parent)),
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return frame(result.stdout)

        self.assertEqual(run(1800199), dict(issued=[], missed=["owner"], sends=0))
        self.assertEqual(run(1800200, "replaced"), dict(blocked="wrong-goal-membership", sends=0))
        self.assertEqual(run(1800200), dict(issued=["origin"], missed=["owner"], sends=1))
        self.assertEqual(run(1800200), dict(issued=[], missed=["owner"], sends=0))
        self.g.now = START + 1800201
        self.assertEqual(self.accept(), first)
        self.assertEqual(run(3000000), dict(blocked="wrong-goal-delegation", sends=0))
        self.assertEqual(len(self.g.events("issue")), 1)
