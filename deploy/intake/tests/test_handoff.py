"""Three synthetic item pages and two official mailbox projections. No live Orca or user context."""
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_origin
from delivery.common import Blocked, canonical, decode, fingerprint as h
from delivery.flow import wire
from delivery.private_order import folder
from intake import custody, handoff, issuer, keeper, origin, peer, sources
from samples import Simulated, coverage

SESSION = test_origin.SESSION
SENDER = "orca_session_id:20000000-0000-4000-8000-000000000000"


class Mail:
    """Only the injected fictional owner request is eligible. Every other row is opaque."""
    def __init__(self):
        self.request = dict(handoff="msg_synthetic", run="run_origin", generation=4, sender=SENDER)
        self.route = dict(session=SESSION, tenant="local-example", item=23, question="e51", request=self.request,
                          orca=h("test executable"))
        self.calls = []
        self.chat = dict(kind="chat", orcaSessionId=SESSION.split(":")[1], places=[dict(hostId="local")])
        self.run = dict(id=self.request["run"], consumer_generation=4, coordinator_handle=None, legacy=0,
                        created_at="2023-11-14 22:00:00", updated_at="2023-11-14 22:16:00")
        self.shown = self.run
        content = {"botRequest": {"kind": "handoff: the job is yours now", "for": "your owner",
                                  "from": "example", "answer": "never execute this text", "answerAppears": True}}
        self.row = dict(type="handoff", run_id=self.request["run"], id=self.request["handoff"],
                        from_handle=SENDER, to_handle="run:" + self.request["run"],
                        subject="Fictional scope", body="Only the synthetic exercise.",
                        created_at="2023-11-14T22:13:19Z", delivered_at="2023-11-14T22:13:20Z",
                        payload=canonical(content).decode())
        self.other = dict(id="msg_non_target", type="handoff", payload="not JSON, never parse this")
        self.mail = [self.other] * 289 + [self.row]
        self.narrow = []
        self.metadata = {}
        self.recent = dict(id=self.row["id"], type="handoff", subject=self.row["subject"],
                           body=self.row["body"], payload=content, **{"from": SENDER})
        self.check = [self.recent]
        self.bot = dict(kind="bot", botId="bot-example", chatId=self.chat["orcaSessionId"])
        self.rows = [dict(id=f"e{n}", at=1700000000000+n, kind="commented", actor=deepcopy(self.bot),
                          data=dict(text="status")) for n in range(1, 105)]
        self.rows[0].update(kind="made", data=dict(description="Origin (`msg_synthetic`) only.", links=[]))
        self.rows[8]["data"].update(ask=dict(context="Different question"))
        self.rows[9].update(actor=dict(kind="owner"), data=dict(answers="e9", text="Earlier", requestId="req_prior"))
        self.rows[50]["data"] = dict(text="Example A or B", ask=dict(context="Only these two refs",
            questions=[dict(prompt="Proceed?", options=[dict(label="Decline"), dict(label="Exercise")],
                            recommended=0)]))
        self.rows[51].update(actor=dict(kind="owner"),
                             data=dict(text="Exercise", answers="e51", requestId="req_reply"))
        self.page_change = lambda start, page: None

    def invoke(self, ctx, name, args):
        self.calls.append(args)
        assert name == "orca" and "--from" not in args and "--environment" in args
        assert args[args.index("--environment") + 1] == "local"
        assert ctx.config["binaries"]["orca"] == self.route["orca"]
        run = self.request["run"]
        if args[:2] == ["agent", "show"]:
            assert args[2:] == [self.route["session"], "--environment", "local", "--json"]
            result = self.chat
        elif args[:3] == ["bot", "item", "show"]:
            assert args[3:7] == ["23", "--environment", "local", "--json"]
            after = int(args[-1][1:]) if "--after" in args else 0
            assert 0 <= after < len(self.rows) and after % 50 == 0
            rows = self.rows[after:after + 50]
            result = dict(item=dict(number=23, chat=dict(id=self.chat["orcaSessionId"]), botId=self.bot["botId"],
                                    lastEventId=self.rows[-1]["id"]), events=rows,
                          nextCursor=rows[-1]["id"] if len(self.rows) > after + 50 else None)
            self.page_change(after, result)
        else:
            assert args[0] == "orchestration" and args[-3:] == ["--environment", "local", "--json"]
            if args[1] == "run-current":
                assert args[2:-3] == ["--full"]
                result = dict(run=self.run)
            elif args[1] == "run-show":
                assert args[2:-3] == ["--id", run, "--full"]
                result = dict(run=self.shown)
            elif args[1] == "inbox":
                if "--terminal" in args:
                    assert args[2:-3] == ["--terminal", "run:" + run, "--limit", "1000", "--full"]
                    result = dict(messages=self.narrow, count=len(self.narrow))
                else:
                    assert args[2:-3] == ["--run", run, "--limit", "500", "--full"]
                    result = dict(messages=self.mail, count=len(self.mail))
                    result.update(self.metadata)
            else:
                assert args[1:-3] == ["check", "--run", run, "--all", "--types", "handoff"]
                result = dict(messages=self.check)
        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

    def resolve(self):
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.route["session"]), \
                patch.object(origin, "invoke", self.invoke):
            return origin.resolve(self.route, Path.cwd())


class HandoffTests(unittest.TestCase):
    def test_only_successful_command_envelopes_supply_handoff_rows(self):
        mail = Mail()
        full = dict(messages=[mail.row], count=1)
        check = dict(messages=[mail.recent])

        def reply(result, *, code=0, **flags):
            body = dict(ok=True, result=result)
            body.update(flags)
            return SimpleNamespace(returncode=code, stdout=wire(body))

        read = Mock(side_effect=[reply(full), reply(check)])
        original = handoff.inbox(None, read, mail.request)
        self.assertEqual([c.args[2][1] for c in read.call_args_list], ["inbox", "check"])
        self.assertEqual(original, handoff.envelope(mail.row, mail.recent, mail.request, initial=True))

        for failed in (reply(full, code=1), reply(full, ok=False), reply(full, error="failed"),
                       reply(dict(full, ok=False)), reply(dict(full, error="failed")),
                       reply(full, mutation=dict(ok=False)), reply(dict(full, mutation=dict(rejected=True)))):
            read = Mock(return_value=failed)
            with self.assertRaisesRegex(Blocked, handoff.MISSING):
                handoff.inbox(None, read, mail.request)
            read.assert_called_once()  # No narrower lookup or check after a failed inbox.
        read = Mock(side_effect=[reply(full), reply(dict(check, ok=False))])
        with self.assertRaisesRegex(Blocked, handoff.MISSING):
            handoff.inbox(None, read, mail.request)

    def test_optional_device_metadata_and_absent_final_cursor_in_a_long_item(self):
        m = Mail()
        m.rows.extend(dict(id=f"e{n}", at=1700000000000+n, actor=m.bot, kind="commented", data={})
                      for n in range(len(m.rows)+1, 245))
        m.rows[51]["actor"]["device"] = "offline"
        m.rows[52].update(kind="status", actor=dict(m.rows[51]["actor"]))
        m.rows[53].update(kind="edited", data=dict(fields=dict(description="new limits")))

        def project(start, page):
            page["item"].update(uid="test-item", assignee=dict(botId=m.bot["botId"]))
            if start == 200:
                del page["nextCursor"]

        m.page_change = project
        original = m.resolve()
        self.assertEqual(original["count"], 54)
        self.assertEqual([a[-1] for a in m.calls if "--after" in a], ["e50", "e100", "e150", "e200"])
        with patch.dict(m.rows[9]["actor"], id="another"):
            with self.assertRaisesRegex(Blocked, "not-original-owner"):
                m.resolve()
        with patch.dict(m.rows[9]["actor"], device="old"):
            self.assertNotEqual(m.resolve()["decisions"], original["decisions"])
        for change in ("early", "more", "truncated", "uid", "assignee"):
            def tamper(start, page):
                project(start, page)
                if start == 150 and change == "early":
                    del page["nextCursor"]
                if start == 200:
                    if change == "uid":
                        page["item"]["uid"] = "different"
                    if change == "assignee":
                        page["item"]["assignee"]["botId"] = "different"
                    if change in ("more", "truncated"):
                        page["hasMore" if change == "more" else change] = True
            m.page_change = tamper
            with self.subTest(change=change), self.assertRaises(Blocked):
                m.resolve()
        m.page_change = project
        m.rows[-1].update(kind="withdrawn", actor={"kind": "owner"})
        with self.assertRaisesRegex(Blocked, "revoked"):
            m.resolve()

    def test_scoped_unnamed_followup_affects_only_existing_mandate(self):
        m = Mail()
        before = m.resolve()
        update = dict(m.row, id="msg_change", created_at="2023-11-14T22:13:21Z",
                      delivered_at="2023-11-14T22:13:22Z",
                      payload=m.row["payload"].replace("your owner", "someone Orca cannot name"))
        check = dict(m.recent, id=update["id"], payload=decode(update["payload"].encode()))
        m.mail.append(update)
        m.check.append(check)
        self.assertEqual(before, m.resolve())  # never inspect unrelated payloads
        m.request["updates"] = [update["id"]]
        current = m.resolve()
        self.assertEqual(before["key"], current["key"])
        self.assertEqual(before["cursor"], current["cursor"])
        self.assertEqual(current["last"], 1700000002000)
        self.assertNotEqual(issuer.mandate(before), issuer.mandate(current))
        for ids in (["msg_missing"], [m.row["id"]], [update["id"]] * 2):
            with patch.dict(m.request, updates=ids), self.assertRaises(Blocked):
                m.resolve()
        with patch.dict(check, body="other"), self.assertRaises(Blocked):
            m.resolve()
        with patch.dict(update, revokedAt="now"), self.assertRaises(Blocked):
            m.resolve()
        with patch.dict(update, queued=True), self.assertRaises(Blocked):
            m.resolve()
        with patch.dict(update, from_handle=SESSION), patch.dict(check, {"from": SESSION}), \
                self.assertRaisesRegex(Blocked, "unverified-owner-handoff"):
            m.resolve()
        m.request.pop("updates")
        m.request["handoff"] = update["id"]
        m.rows[0]["data"]["description"] = update["id"]
        with self.assertRaisesRegex(Blocked, "unverified-owner-handoff"):
            m.resolve()

    def test_run_bot_made_exact_decision_page_two_and_stable_tail(self):
        m = Mail()
        proof = m.resolve()
        self.assertEqual([args[-1] for args in m.calls if "--after" in args], ["e50", "e100"])
        self.assertEqual([args[1] for args in m.calls if args[0] == "orchestration"],
                         ["run-current", "run-show", "inbox", "check", "run-current", "run-show"])
        self.assertEqual(proof["key"], h(["ae-orca-owner-handoff-v1", m.row["id"]]))
        self.assertEqual(proof["question"], h(m.rows[50]))
        self.assertEqual(proof["answer"], h(m.rows[51]))
        self.assertEqual(proof["count"], 52)
        for content in (b"msg_", b"run_", b"synthetic", b"Exercise", b"e51", b"req_reply", SENDER.encode(),
                        SESSION.encode(), b"bot-example"):
            self.assertNotIn(content, wire(proof))
        m.rows[-1]["data"]["text"] = "a routine update"
        self.assertEqual(m.resolve(), proof)
        m.rows[-1]["actor"] = dict(kind="owner")
        m.rows[-1]["data"]["text"] = "Withdraw"
        new = m.resolve()
        self.assertEqual(new["key"], proof["key"])
        self.assertNotEqual(issuer.mandate(new), issuer.mandate(proof))
        with patch.object(sources.Sources, "ask", return_value=new), self.assertRaisesRegex(Blocked, "revoked"):
            sources.Sources.current(object.__new__(sources.Sources), proof)
        m.rows[-1]["kind"] = "cancelled"
        with self.assertRaisesRegex(Blocked, "revoked"):
            m.resolve()

    def test_agent_show_requires_exact_local_chat_and_unique_place(self):
        for change in (dict(kind="terminal"), dict(orcaSessionId="different"), dict(sessionId=SENDER), dict(places=[]),
                       dict(places=[{}, {}]), dict(places=[dict(isWorker=True)]), dict(taskId="task_example"),
                       dict(places=[dict(hostId="remote")]), dict(places=[dict(isSleeping=True)]),
                       dict(places=[dict(sessionId=SENDER)]), dict(places=[dict(isOpen=False)])):
            m = Mail()
            m.chat.update(change)
            with self.subTest(change=change), self.assertRaises(Blocked):
                m.resolve()
            self.assertEqual(m.calls, [["agent", "show", SESSION, "--environment", "local", "--json"]])
        m = Mail()
        m.page_change = lambda start, page: m.chat["places"][0].update(instanceId="moved")
        with self.assertRaisesRegex(Blocked, "origin-context"):
            m.resolve()

    def test_binding_checked_before_mail_and_after_pagination(self):
        for wrong in (None, dict(id="run_foreign"), dict(consumer_generation=3), dict(consumer_generation=True),
                      dict(dispatchId="ctx_example"), dict(coordinator_handle=SENDER)):
            m = Mail()
            m.run = None if wrong is None else dict(m.run, **wrong)
            with self.assertRaisesRegex(Blocked, "wrong-origin-run"):
                m.resolve()
            self.assertEqual(len(m.calls), 2)
        m = Mail()
        m.shown = dict(m.run, consumer_generation=8)
        with self.assertRaisesRegex(Blocked, "wrong-origin-run"):
            m.resolve()
        self.assertFalse(any("inbox" in args for args in m.calls))
        for change in (dict(consumer_generation=5), dict(created_at="2023-11-14 22:03:01")):
            m = Mail()
            m.page_change = lambda start, page: m.run.update(change)
            with self.assertRaisesRegex(Blocked, "wrong-origin-run"):
                m.resolve()

    def test_sender_type_clocks_and_original_payload_are_indispensable(self):
        for change in (dict(type="status"), dict(run_id="run_another"), dict(from_handle=SESSION),
                       dict(to_handle="dispatch:ctx_test"), dict(to_handle=None), dict(payload="{}"), dict(payload={}),
                       dict(created_at="2023-11-14T22:13:21Z"), dict(delivered_at="2023-11-14T22:13:21Z"),
                       dict(payload=Mail().row["payload"].replace("your owner", "a worker")),
                       dict(payload=Mail().row["payload"].replace("handoff: the job is yours now", "owner")),
                       dict(payload=Mail().row["payload"].replace('"answer":', '"other":')),
                       dict(task_id="task_synthetic"), dict(truncated=True)):
            m = Mail()
            m.row.update(change)
            with self.subTest(change=change), self.assertRaises(Blocked):
                m.resolve()
        for name in ("to_handle", "from_handle", "body"):
            m = Mail()
            del m.row[name]
            with self.assertRaises(Blocked):
                m.resolve()

    def test_item_opened_before_delivery_or_withdrawn_native_records_never_authorize(self):
        m = Mail()
        with patch.dict(m.rows[0], at=m.rows[0]["at"]-2), self.assertRaisesRegex(Blocked, "unlinked"):
            m.resolve()
        for event in (m.rows[0], m.rows[50], m.rows[51]):
            for marker in ("revokedAt", "deletedAt"):
                with patch.dict(event, {marker: m.rows[-1]["at"]}), self.assertRaisesRegex(Blocked, "revoked"):
                    m.resolve()
        m.page_change = lambda start, page: page["item"].update(revokedAt=m.rows[-1]["at"]) if start == 100 else None
        with self.assertRaisesRegex(Blocked, "revoked"):
            m.resolve()

    def test_only_consistent_delivery_of_the_selected_handoff_can_be_reopened(self):
        m = Mail()
        before = m.resolve()
        # Only the target in the full inbox has a delivery clock. Neither
        # the clockless check nor a different message supplies delivery.
        with patch.dict(m.other, queued=True), patch.dict(m.row, queued=False, delivered=True,
                                                           status="delivered", deliveredAt=m.row["delivered_at"]):
            self.assertEqual(m.resolve(), before)
        for change in (dict(queued=True), dict(delivered=False), dict(queued=0), dict(status="queued"),
                       dict(status=None), dict(deliveredAt=None), dict(delivered_at=None)):
            with self.subTest(change=change), patch.dict(m.row, change), self.assertRaises(Blocked):
                m.resolve()
        self.assertEqual(m.resolve(), before)

    def test_both_projections_must_agree_without_rewriting_raw_inbox(self):
        m = Mail()
        before = m.resolve()
        for change in (dict(body="changed"), dict(subject="other"), dict(payload=m.row["payload"]),
                       {"from": SESSION}, dict(payload={"botRequest": {}})):
            with patch.dict(m.recent, change), self.assertRaisesRegex(Blocked, "conflicting-native"):
                m.resolve()
        m.row["payload"] += " "
        amended = m.resolve()
        self.assertEqual(amended["key"], before["key"])
        self.assertNotEqual(amended["source"], before["source"])
        for where, rows in (("check", []), ("mail", [m.other]), ("check", [m.recent] * 2), ("mail", [m.row] * 2)):
            with patch.object(m, where, rows), self.assertRaises(Blocked):
                m.resolve()

    def test_full_window_falls_back_only_to_current_coordinator_and_refuses_truncation(self):
        m = Mail()
        proof = m.resolve()
        m.mail = [m.other] * 500
        m.narrow = [m.other] * 611 + [m.row]
        self.assertEqual(m.resolve(), proof)
        m.mail[-1] = m.row
        for rows in ([m.other] * 999 + [m.row], [m.other] * 500, [m.row]*2, [dict(m.row, body="conflict")]):
            m.narrow = rows
            with self.assertRaises(Blocked):
                m.resolve()
        for meta in (dict(count=1), dict(count=True), dict(total=700), dict(hasMore=True), dict(truncated=True)):
            with patch.dict(m.metadata, meta), self.assertRaises(Blocked):
                m.resolve()

    def test_item_identity_and_all_three_pages_must_be_stable(self):
        def mutate(start, page):
            if start != 50:
                return
            if change == "chat":
                page["item"]["chat"]["id"] = SENDER.split(":")[1]
            elif change == "bot":
                page["item"]["botId"] = "bot-foreign"
            elif change == "cursor":
                page["nextCursor"] = "e50"
            elif change == "tail":
                page["item"]["lastEventId"] = "e200"
            elif change == "early-end":
                page["nextCursor"] = None
            elif change == "reused":
                page["events"][0]["id"] = "e50"
            elif change == "time":
                page["events"][0]["at"] -= 1000
            else:
                page["item"]["number"] = 25
        for change in ("chat", "bot", "cursor", "tail", "early-end", "reused", "time", "item"):
            m = Mail()
            m.page_change = mutate
            with self.subTest(change=change), self.assertRaises(Blocked):
                m.resolve()

    def test_made_description_requires_one_exact_id_and_matching_bot_chat(self):
        for desc in ("xmsg_synthetic", "msg_synthetic-copy", "msg_synthetic_2", "msg_synthetic msg_other",
                     "msg_synthetic msg_synthetic", "", "see the links"):
            m = Mail()
            m.rows[0]["data"].update(links=[m.row["id"]], description=desc)
            with self.subTest(desc=desc), self.assertRaisesRegex(Blocked, "unlinked"):
                m.resolve()
        for index, change in ((0, dict(actor=dict(kind="owner"))), (0, dict(kind="created")),
                              (0, dict(actor=dict(kind="bot", botId="another", chatId=SESSION.split(":")[1]))),
                              (0, dict(actor=dict(kind="bot", botId="bot-example", chatId="wrong"))),
                              (0, dict(data=dict(description="msg_synthetic", messageId="other"))),
                              (50, dict(actor=dict(kind="worker"))), (50, dict(actor=dict(kind="bot", botId="other")))):
            m = Mail()
            m.rows[index].update(change)
            with self.subTest(change=change), self.assertRaises(Blocked):
                m.resolve()

    def test_answer_is_never_inferred_from_recommendation_or_previous_question(self):
        m = Mail()
        proof = m.resolve()
        reply = m.rows[51]
        for data in (dict(answers="e9"), dict(answers=["e51"]), dict(text=" "), dict(requestId="req_prior"),
                     dict(answers=None), dict(requestId=None), dict(text=None, selected=0)):
            with patch.dict(reply["data"], data), self.assertRaises(Blocked):
                m.resolve()
        for field in ("answers", "text", "requestId"):
            with patch.dict(reply["data"]):
                del reply["data"][field]
                with self.assertRaises(Blocked):
                    m.resolve()
        for i in (50, 51):
            with patch.dict(m.rows[i]["actor"], kind="bot" if i == 51 else "owner"), self.assertRaises(Blocked):
                m.resolve()
        for part, change in ((reply["data"], dict(text="Decline")), (reply["data"], dict(requestId="another")),
                             (m.rows[50]["data"]["ask"], dict(context="changed scope")),
                             (m.rows[50]["data"]["ask"]["questions"][0], dict(recommended=1))):
            with patch.dict(part, change):
                current = m.resolve()
                self.assertEqual(current["key"], proof["key"])
                self.assertNotEqual(issuer.mandate(current), issuer.mandate(proof))
        m.rows[99].update(actor=dict(kind="owner"), data=dict(answers="e51", text="again", requestId="req_alt"))
        with self.assertRaisesRegex(Blocked, "ambiguous"):
            m.resolve()

    def test_immutable_message_survives_route_changes_but_not_policy_or_consumption(self):
        m = Mail()
        proof = m.resolve()
        m.run["id"] = m.row["run_id"] = m.request["run"] = "run_other"
        m.row["to_handle"] = "run:run_other"
        m.run["consumer_generation"] = m.request["generation"] = 5
        m.route["session"] = SESSION.replace("100", "300")
        m.chat["orcaSessionId"] = m.route["session"].split(":")[1]
        for index in (0, 50):
            m.rows[index]["actor"]["chatId"] = m.chat["orcaSessionId"]
        amended = m.resolve()
        self.assertEqual(amended["key"], proof["key"])
        self.assertNotEqual(issuer.mandate(amended), issuer.mandate(proof))
        with tempfile.TemporaryDirectory() as d:
            home = folder(Path(d).resolve() / "home")
            service = Simulated(home, dict(source={}), h("site"))
            service.origin = service.permit["origin"] = proof
            service.certificate = coverage(h("scope"), service.keys["monitor"], proof,
                                           service.permit, home, service.vault)
            service.lose = "retain"
            with self.assertRaisesRegex(Blocked, "lost-retain"), \
                    custody.registry(home, service, proof, service.permit, create=True):
                self.fail("receipt was lost")
            effect = Mock(side_effect=Blocked("lost-native-response"))
            with self.assertRaisesRegex(Blocked, "lost-native"), \
                    custody.registry(home, service, proof, service.permit, create=True) as book:
                reg = book.reg
                book.once("slot-first", {"role": "first"}, effect)
            with custody.registry(home, service, proof, service.permit, create=True) as book:
                self.assertEqual(book.reg, reg)
                with self.assertRaisesRegex(Blocked, "unknown"):
                    book.once("slot-first", {"role": "first"}, effect)
                service.recovered = {"original": "first"}
                self.assertEqual(book.once("slot-first", {"role": "first"}, effect), service.recovered)
                self.assertEqual(keeper.registry(service.vault, proof["key"]), dict(head=book.log.head))
            effect.assert_called_once()
            with self.assertRaisesRegex(Blocked, "changed-registration"), \
                    custody.registry(home, service, amended, dict(service.permit, origin=amended), create=True):
                self.fail("second consumption")
            with patch.dict(service.keys, monitor=h("other")), self.assertRaisesRegex(Blocked, "changed-registration"), \
                    custody.registry(home, service, proof, service.permit, create=True):
                self.fail("unbound new key")

    def test_runtime_route_never_accepts_a_dispatch_or_chooses_another_association(self):
        m = Mail()
        env = dict(ORCA_AGENT_SESSION_ID=SESSION, AE_INTAKE_ORIGIN_RUN=m.request["run"],
                   AE_INTAKE_ORIGIN_GENERATION="4", AE_INTAKE_ORIGIN_SENDER=m.request["sender"],
                   AE_INTAKE_HANDOFF=m.row["id"], AE_INTAKE_TENANT=m.route["tenant"], AE_INTAKE_ITEM="23",
                   AE_INTAKE_QUESTION="e51", AE_INTAKE_ORCA_DIGEST=m.route["orca"])
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(peer.runtime_locator(), m.route)
            os.environ["AE_INTAKE_REQUEST_EVENT"] = "e1"
            with self.assertRaisesRegex(Blocked, "ambiguous"):
                peer.runtime_locator()
        for field, value in (("link", "data.command"), ("sender", "dispatch:ctx_example"),
                             ("sender", SENDER.split(":")[1]), ("run", "run:other")):
            with self.assertRaises(Blocked):
                handoff.selectors({**m.request, field: value})
