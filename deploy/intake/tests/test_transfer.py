"""One synthetic reassignment. No Run switching, import, notification or original-inbox access."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_batch
import test_handoff
import test_intake_route
import test_supervised
from delivery import goal, orca
from delivery.common import Blocked, canonical, fingerprint as h, sha256
from delivery.flow import frame, wire
from delivery.goal_native import notify
from delivery.journal import locked
from intake import batch, handoff, issuer, origin, sources
from intake.sources import Sources

READER = "orca_session_id:30000000-0000-4000-8000-000000000000"


def transfer(case, *, same_run=False, direct=False):
    t, index = case.t, case.batch
    mail = t.mail
    actor = READER.split(":")[1]
    os.environ["ORCA_AGENT_SESSION_ID"] = READER
    case.ports.identity.return_value.update(session=READER, through=t.now // 1000 + 60)
    mail.chat.update(orcaSessionId=actor)
    run = mail.run["id"] if same_run else "run_reader"
    mail.run = mail.shown = dict(mail.run, id=run, consumer_generation=7, coordinator_handle=READER)
    mail.request = dict(mail.request, run=mail.run["id"], generation=7, updates=["msg_transfer"])
    mail.route = dict(mail.route, session=READER, request=mail.request)
    stamp = test_batch.fixture.iso(t.now - 2)
    payload = dict(botRequest={**mail.recent["payload"]["botRequest"], "for": "someone Orca cannot name"})
    row = dict(mail.row, id="msg_transfer", run_id=run, to_handle="run:" + run,
               created_at=stamp, delivered_at=stamp, payload=canonical(payload).decode())
    check = dict(mail.recent, id=row["id"], payload=payload)
    if direct:
        # The sender delivered to the chat before the recipient created its work Run.
        stamp = test_batch.fixture.iso(t.now-30000)
        row.update(to_handle=READER, run_id="run_upstream", thread_id=None, created_at=stamp, delivered_at=stamp)
        mail.run["updated_at"] = mail.run["created_at"] = test_batch.fixture.iso(t.now-5000)[:19].replace("T", " ")
        mail.mail, mail.check = [], []
        mail.rows[-1].update(actor=dict(mail.bot, chatId=actor), at=t.now-20000, data=dict(text="Progress"))
        side = dict(kind="bot", botId=mail.bot["botId"], name="Example Bot")
        data = {"from": dict(side), "to": dict(side), "note": "Progress"}
        address = {k: row[k] for k in ("id", "type", "run_id", "to_handle", "from_handle",
                                       "created_at", "delivered_at")}
        envelope = h([address, sha256(row["payload"].encode()), row["subject"], row["body"]])
        case.direct_mail = dict(count=1, messages=[row])
        case.direct_check = dict(messages=[check])

        def local(ctx, name, args):
            if args[2:4] != ["--terminal", READER]:
                return mail.invoke(ctx, name, args)
            mail.calls.append(args)
            case.assertEqual((name, args[0]), ("orca", "orchestration"))
            case.assertEqual(args[-3:], ["--environment", "local", "--json"])
            if args[1] == "inbox":
                case.assertEqual(args[4:-3], ["--limit", "1000", "--full"])
                result = case.direct_mail
            else:
                case.assertEqual((args[1], args[4:-3]), ("check", ["--all", "--types", "handoff"]))
                result = case.direct_check
            return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

        mock = patch.object(origin, "invoke", side_effect=local)
        mock.start()
        case.addCleanup(mock.stop)
    else:
        mail.mail, mail.check = ([mail.row, row], [mail.recent, check]) if same_run else ([row], [check])
        envelope = handoff.envelope(row, check, mail.request, initial=False)["envelope"]
        data = {}
    index["series"].append(dict(id=row["id"], envelope=envelope))
    mail.rows.append(dict(id="e105", kind="reassigned", actor=dict(mail.bot, chatId=actor),
                          at=t.now-(10000 if direct else 1), data=data))
    mail.page_change = lambda start, page: page["item"].update(uid="example-item", version=105)
    binding = h([run, 7, READER, mail.run["legacy"], mail.run["created_at"]])
    index.update(at=t.now, through=t.now + 5000, decision=dict(route=mail.route, expected=issuer.mandate(
        ["read-goal-history", t.link, mail.route, binding, index["series"], dict(uid="example-item"), mail.rows])))
    mail.calls.clear()


class Original(unittest.TestCase):
    setup_target = test_batch.FirstBatch.setup_target
    read = test_batch.FirstBatch.read

    def setUp(self):
        t = self.t = self.setup_target(upstream=test_handoff.SENDER)
        t.prior()
        self.start = t.now
        t.now += 900001
        t.watch().observe("resume")
        self.path = t.home / "continuity"
        with locked(self.path) as log:
            records, = goal.history(log, "facts")
            for key, record in records.items():
                t.fragments["goal-fact-" + key[7:]] = wire(record)
            attempts, _ = batch.ordinary_attempts(goal.Goal(t.home, t.source["anchor"]), log.events)
            holder = dict(key=h(["ae-orca-owner-handoff-v1", t.source["request"]["handoff"]]),
                          anchor=t.source["anchor"], session=t.caller)
            self.batch = dict(holder=holder, link=t.link, head=log.head, originals=list(records),
                              series=[dict(id=t.mail.row["id"], envelope=t.source["envelope"])],
                              attempts=list(map(sha256, attempts)), pending=[])
        t.now += 900001

    def test_direct_handoff_before_work_run_is_read_only_and_keeps_the_original_sender(self):
        transfer(self, direct=True)
        before = (self.path / "events").read_bytes()
        code, view = self.read(cli=True)
        self.assertEqual(code, 0, view)
        self.assertEqual((code, view), self.read(cli=True))
        self.assertEqual((view["result"], view["received_at"], view["gap_since"]),
                         ("original-history", self.start, self.start))
        self.assertEqual(view["pending"], [dict(level="origin", due_at=self.start+1800000)])
        self.assertFalse(view["admitted"] or view["can_return"] or view["imported"])
        self.assertFalse(any("run_upstream" in args or "run_origin" in args for args in self.t.mail.calls))
        self.assertEqual((self.path / "events").read_bytes(), before)
        with self.assertRaisesRegex(Blocked, "wrong-intake-goal"):
            self.t.watch()

    def test_direct_address_alone_cannot_replace_a_scoped_receipt_or_approval(self):
        transfer(self, direct=True)
        row = self.direct_mail["messages"][0]
        for target, changed in ((row, dict(from_handle=READER)), (row, dict(to_handle=self.t.caller)),
                                (row, dict(run_id="run_other")), (row, dict(thread_id="thread_other")),
                                (self.direct_mail, dict(hasMore=True)), (self.direct_check, dict(messages=[])),
                                (self.direct_check["messages"][0], dict(to=self.t.caller)),
                                (self.t.mail.metadata, dict(truncated=True)),
                                (self.t.mail.run, dict(consumer_generation=8)),
                                (self.batch["decision"], dict(expected=h("unapproved"))),
                                (self.t.mail.rows[-1], dict(kind="commented"))):
            with self.subTest(changed=changed), patch.dict(target, changed):
                self.assertEqual(self.read(cli=True)[0], 1)
        # A conflicting Run row cannot be discarded in favor of the approved chat receipt.
        self.t.mail.mail.append(dict(row, run_id="run_reader"))
        self.assertEqual(self.read(cli=True)[0], 1)

    def test_new_chat_reads_original_gap_without_becoming_a_writer(self):
        transfer(self)
        t = self.t
        before = {p: p.read_bytes() for p in t.home.rglob("*") if p.is_file()}
        with patch.object(goal.Goal, "check", side_effect=AssertionError("no new tick")):
            code, result = self.read(cli=True)
            self.assertEqual(code, 0, result)
            self.assertEqual((code, result), self.read(cli=True))
            self.assertEqual(result["result"], "original-history")
            self.assertFalse(result["can_return"] or result["admitted"] or result["imported"])
            self.assertEqual(result["order_evidence"], "unknown")
            self.assertEqual(result["received_at"], self.start)
            self.assertEqual(result["checked_at"], self.start + 900001)
            self.assertEqual(result["gap_since"], self.start)
            self.assertEqual(result["pending"], [dict(level="origin", due_at=self.start + 1800000)])
            self.assertEqual([(r["level"], r["status"]) for r in result["notices"]], [("owner", "foreground")])
            self.assertNotIn(READER.encode(), wire(result))
            with self.assertRaisesRegex(Blocked, "wrong-intake-goal"):
                t.watch()
            with self.assertRaisesRegex(Blocked, "wrong-intake-goal"):
                self.read()
        self.assertEqual(before, {p: p.read_bytes() for p in t.home.rglob("*") if p.is_file()})
        self.assertTrue(t.mail.calls)
        self.assertFalse(any("run_origin" in args for args in t.mail.calls))
        self.ports.ask.assert_not_called()

    def test_intent_and_advisory_are_never_a_receipt_or_a_retry(self):
        transfer(self)
        c = self.t.config
        key = h([c["goal"], "origin", self.start])
        issue = dict(level="origin", key=key, goal=c["goal"], to=c["origin"],
                     issued_at=self.t.now, plan={}, gap_since=self.start)
        self.batch["pending"] = [key]
        for action, row in (("issue", issue), ("unknown", dict(key=key, request="req_test")),
                            ("request-status", dict(key=key, request="req_test", status="completed", source=h("test")))):
            with locked(self.path) as log:
                goal.append(log, action, row)
                self.batch["head"] = log.head
            before = (self.path / "events").read_bytes()
            code, view = self.read(cli=True)
            self.assertEqual(code, 0, view)
            self.assertEqual(view["pending"], [])
            self.assertEqual(view["unknown_notices"], 1)
            self.assertEqual(view["notices"][-1]["status"], "unknown")
            self.assertEqual(view["pending_originals"], 1)
            self.assertNotIn(b"req_test", wire(view))
            self.assertEqual(before, (self.path / "events").read_bytes())
        receipt = dict(key=key, via="inbox", clock=test_batch.fixture.iso(self.t.now),
                       message="msg_verified", source=h("original inbox row"))
        with locked(self.path) as log:
            goal.append(log, "receipt", receipt)
            self.batch.update(head=log.head, pending=[])
        self.batch["attempts"].append(sha256(wire(dict(key=key, level="origin", at=self.t.now,
            issue=h(issue), status="receipt", evidence=h(receipt)))))
        code, view = self.read(cli=True)
        self.assertEqual(code, 0, view)
        self.assertEqual((view["notices"][-1]["status"], view["unknown_notices"], view["pending"]), ("inbox", 0, []))

    def test_old_writer_advancing_the_head_invalidates_the_read_only_view(self):
        t, old_run = self.t, self.t.mail.run
        ctx = goal.Goal(t.home, t.source["anchor"])
        transfer(self)
        attempts = []

        def intercepted(context, name, args, **kwargs):
            if args[1] != "send":
                return t.native(context, name, args, **kwargs)
            kwargs["issue"]()  # Exercise the last local send guard, without invoking Orca.
            attempts.append(args[args.index("--to") + 1])
            raise Blocked("unconfirmed")

        # The original writer retains its own binding even after the item moves.
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=t.caller), patch.object(t.mail, "run", old_run), \
                patch.object(goal.native, "notify", notify), patch.object(orca, "invoke", side_effect=intercepted):
            state = ctx.check("resume")
            self.assertEqual(attempts, [test_handoff.SENDER])
        self.assertEqual(self.read(cli=True)[0], 1)
        self.batch.update(head=state["head"], pending=state["unresolved"])
        before = (self.path / "events").read_bytes()
        with patch.object(goal.Goal, "resolve", side_effect=AssertionError("no sender recovery")):
            code, view = self.read(cli=True)
            self.assertEqual(code, 0, view)
            self.assertEqual(view["unknown_notices"], 1)
            self.assertEqual(view["pending"], [])
            self.assertEqual([(n["level"], n["status"]) for n in view["notices"]],
                             [("owner", "foreground"), ("origin", "unknown")])
        self.assertEqual(before, (self.path / "events").read_bytes())

    def test_changed_assignment_across_pages_or_reads_is_not_approval(self):
        transfer(self)
        m = self.t.mail
        for changed in (dict(chat=dict(id=self.t.caller.split(":")[1])),
                        dict(assignee=dict(kind="owner")), dict(botId="other"), dict(version=106)):
            with self.subTest(changed=changed):
                def move(start, page):
                    page["item"].update(uid="example-item", version=105)
                    if start:
                        page["item"].update(changed)
                with patch.object(m, "page_change", side_effect=move):
                    self.assertEqual(self.read(cli=True)[0], 1)
        versions = iter([105]*3 + [106]*3)
        def after(start, page):
            page["item"].update(uid="example-item", version=next(versions))
        with patch.object(m, "page_change", side_effect=after):
            self.assertEqual(self.read(cli=True)[0], 1)

    def test_forged_or_partial_history_and_stale_binding_fail(self):
        transfer(self)
        m = self.t.mail
        for subject, change in ((m.run, dict(consumer_generation=8)), (m.mail[0], dict(from_handle=READER)),
                                (m.rows[0]["actor"], dict(chatId=m.chat["orcaSessionId"])),
                                (m.rows[-1], dict(kind="commented")), (m.rows[51]["data"], dict(text="changed")),
                                (self.batch["series"][0], dict(envelope=h("different"))),
                                (self.batch, dict(head=h("older"))), (self.batch, dict(head=None)),
                                (self.batch["decision"], dict(expected=h("self-approved")))):
            with self.subTest(change=change), patch.dict(subject, change):
                self.assertEqual(self.read(cli=True)[0], 1)
        with patch.object(m, "page_change", side_effect=lambda start, page: page.update(hasMore=False)):
            self.assertEqual(self.read(cli=True)[0], 1)
        (self.path / "events").write_bytes((self.path / "events").read_bytes().split(b"\n", 1)[1])
        self.assertEqual(self.read(cli=True)[0], 1)

    def test_original_run_requires_both_receipts_and_the_current_generation(self):
        transfer(self, same_run=True)
        m = self.t.mail
        with patch.object(batch, "invoke", side_effect=m.invoke):
            self.assertEqual(self.read(cli=True)[0], 0)
            with patch.dict(m.run, consumer_generation=4):
                self.assertEqual(self.read(cli=True)[0], 1)
            with patch.dict(m.row, delivered_at=m.row["created_at"]):
                self.assertEqual(self.read(cli=True)[0], 1)
            m.mail.pop(0)
            self.assertEqual(self.read(cli=True)[0], 1)

    def test_current_launch_is_required_through_the_last_read(self):
        transfer(self)
        t = self.t
        sec, pid = t.now // 1000, os.getpid()
        t.fragments["roles"] = wire(dict(scope=t.link, subjects=dict(origin=t.source["subject"])))
        key = "launch-" + str(pid)
        launch = dict(role="origin", session=READER, pid=pid, subject=t.source["subject"], scope=t.link,
                      launch=h("authorized reader"), dispatch=None, at=sec, through=sec+30)
        with patch.object(sources, "Sources", Sources), patch.object(sources, "protected"), \
                patch.object(sources, "time", SimpleNamespace(time=lambda: sec)):
            t.fragments[key] = wire(launch)
            self.assertEqual(self.read(cli=True)[0], 0)
            for bad in (dict(session=t.caller), dict(scope=h("elsewhere")), dict(role="coordinator"),
                        dict(dispatch="ctx_worker"), dict(through=sec)):
                with patch.dict(t.fragments, {key: wire(dict(launch, **bad))}):
                    self.assertEqual(self.read(cli=True)[0], 1)
            def expire(start, page):
                page["item"].update(uid="example-item", version=105)
                t.fragments[key] = wire(dict(launch, through=sec))
            with patch.object(t.mail, "page_change", side_effect=expire):
                self.assertEqual(self.read(cli=True)[0], 1)

    def test_existing_order_can_only_be_read_under_its_own_key(self):
        t = self.t
        t.approved(self.batch["holder"]["key"], h("original order"), h("original ready"))
        raw = t.fragments["goal-admitted"]
        ref = sha256(raw)
        t.fragments["goal-fact-" + ref[7:]] = raw
        self.batch["originals"].append(ref)
        ctx = goal.Goal(t.home, t.source["anchor"])
        with ctx.journal() as log:
            ctx.ingest(log, [(ref, raw)])
            self.batch["head"] = log.head
        transfer(self)
        before = (self.path / "events").read_bytes()
        code, view = self.read(cli=True)
        self.assertEqual(code, 0, view)
        self.assertEqual(view["order_evidence"], "recorded")
        self.assertFalse(view["admitted"])
        self.assertNotIn(h("original order").encode(), wire(view))
        admission = frame(t.fragments["goal-admission"])
        t.fragments["goal-admission"] = wire(dict(admission, key=h("substitute")))
        self.assertEqual(self.read(cli=True)[0], 1)
        self.assertEqual(before, (self.path / "events").read_bytes())


class Delegated(unittest.TestCase):
    def test_mapped_attempt_uses_only_its_recorded_result_and_keeps_the_unverified_prefix(self):
        route = test_intake_route.Route()
        self.addCleanup(route.doCleanups)
        route.setUp()
        route.limited()
        case, t = route.x, route.t
        gap = t.config["received_at"] + 999
        prior = wire(dict(goal=t.config["goal"], level="owner", key=h([t.config["goal"], "owner", gap]),
                          gap_since=gap, issued_at=gap+900000, status="unknown", request="req_original",
                          proof=route.proof(b"synthetic earlier attempt")))
        ref = sha256(prior)
        t.fragments["goal-attempt-" + ref[7:]] = prior
        case.batch["attempts"] = [ref]
        case.batch["segment"]["epochs"] = [dict(run="run_previous", generation=2, attempts=[ref],
            retired_at=gap+900001, **route.proofs("grant send reopen recover", "retired"))]
        route.b = case.stage()
        route.publish()
        case.accept()
        state = case.tick("resume")
        before = route.actions.read_bytes()
        transfer(case)
        with patch.object(goal.Goal, "recover", side_effect=AssertionError("cannot recover at a new address")):
            code, view = case.read(cli=True)
            self.assertEqual(code, 0, view)
            self.assertEqual(view["unverified"], state["segment"]["unverified"])
            self.assertEqual(view["unknown_notices"], 1)
            self.assertEqual(view["notices"][0]["status"], "unknown")
            self.assertFalse(view["missed"])
        self.assertEqual(before, route.actions.read_bytes())

    def test_checkpoint_still_belongs_to_the_enrolled_observer(self):
        case = test_supervised.Delegated()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.stage()
        case.accept()
        case.tick("resume")
        pin = frame(case.t.fragments["goal-checkpoint"])
        transfer(case)
        code, view = case.read(cli=True)
        self.assertEqual(code, 0, view)
        self.assertEqual(view["checked_at"], case.t.now)
        self.assertFalse(view["can_return"])
        for key in ("holder", "head", "imported"):
            case.t.fragments["goal-checkpoint"] = wire(dict(pin, **{key: h("changed")}))
            self.assertEqual(case.read(cli=True)[0], 1)
