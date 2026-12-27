"""Three synthetic item pages and two official mailbox projections. No live Orca or user context."""
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_origin
from delivery import goal, native_process
from delivery.common import Blocked, canonical, decode, fingerprint as h
from delivery.flow import wire
from delivery.private_order import folder
from intake import custody, goal_link, handoff, issuer, keeper, oneshot, origin, peer, sources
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
        self.extended = []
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
                    limit = args[5]
                    assert limit in ("1000", "2000")
                    assert args[2:-3] == ["--terminal", "run:" + run, "--limit", limit, "--full"]
                    rows = self.narrow if limit == "1000" else self.extended
                    result = dict(messages=rows, count=len(rows))
                else:
                    assert args[2:-3] == ["--run", run, "--limit", "500", "--full"]
                    result = dict(messages=self.mail, count=len(self.mail))
                    result.update(self.metadata)
            else:
                assert args[1:-3] == ["check", "--run", run, "--all", "--types", "handoff"]
                result = dict(messages=self.check)
        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=result)))

    def expanded_mail(self, now, *, size=1120):
        """A complete independent terminal index, without the text of other messages."""
        targets = [row for row in self.mail if row is not self.other]
        self.mail = [dict(id="msg_run_%s" % n) for n in range(500)]
        self.extended = [dict(id="msg_box_%s" % n) for n in range(size)]
        self.extended[1000] = targets[0]
        self.extended[5] = dict(self.row, id="msg_context", type="question")
        for n, row in enumerate(targets[1:]):
            self.extended[900 - n] = row
        self.narrow = deepcopy(self.extended[:1000])
        r = self.run
        binding = h([r["id"], r["consumer_generation"], r["coordinator_handle"], r["legacy"], r["created_at"]])
        scope = h(["ae-origin-inbox-v1", self.route["orca"], self.route["session"], binding,
                   "run:" + r["id"], self.request["sender"], self.request["handoff"]])
        return dict(version=1, scope=scope, at=now - 10, through=now + 1000, limit=2000, filters=[],
                    removed=0, changes=0, count=size, ids=h([r["id"] for r in self.extended]),
                    original=h("synthetic independent retained inventory"))

    def limits(self):
        return [args[args.index("--limit") + 1] for args in self.calls if "inbox" in args]

    def resolve(self):
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=self.route["session"]), \
                patch.object(origin, "invoke", self.invoke):
            return origin.resolve(self.route, Path.cwd())


class ExtendedInbox(unittest.TestCase):
    NOW = 1704067200000

    def setUp(self):
        self.now = self.NOW
        self.trust = Path("synthetic-origin-view")
        self.mail = m = Mail()
        for i in range(4):
            mid = "msg_amendment_%d" % i
            payload = m.row["payload"].replace("your owner", "someone Orca cannot name")
            clock = "2023-11-14T22:13:%dZ" % (21 + i)
            m.request.setdefault("updates", []).append(mid)
            m.mail.append(dict(m.row, id=mid, payload=payload, created_at=clock, delivered_at=clock))
            m.check.append(dict(m.recent, id=mid, payload=decode(payload.encode())))
        self.expected = m.resolve()
        m.calls.clear()
        self.index = m.expanded_mail(self.now)
        self.reads = []
        self.change = lambda verb, result: None

        def held(root, name, reason):
            self.assertEqual((root, name), (self.trust, "handoff-window"))
            self.reads.append(self.now)
            return wire(self.index)

        def invoke(ctx, name, args):
            result = m.invoke(ctx, name, args)
            key = args[args.index("--limit") + 1] if "inbox" in args else args[1]
            self.change(key, result)
            return result

        for mock in (patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION),
                     patch.object(sources, "original", side_effect=held),
                     patch.object(origin, "invoke", side_effect=invoke),
                     patch.object(goal, "now_ms", side_effect=lambda: self.now)):
            mock.start()
            self.addCleanup(mock.stop)

    def resolve(self):
        self.mail.calls.clear()
        self.reads.clear()
        return origin.resolve(self.mail.route, Path.cwd(), trust=self.trust)

    def test_complete_one_read_no_new_entitlement_or_residual_mail(self):
        for size in (1001, 1999):
            m = self.mail
            m.extended = m.extended[:size]
            m.extended.extend(dict(id="msg_extra_%d" % n) for n in range(size - len(m.extended)))
            self.index.update(count=size, ids=h([r["id"] for r in m.extended]))
            # Only the first 1000 belong to the smaller terminal projection.
            for _ in range(2):
                self.assertEqual(self.resolve(), self.expected)
                self.assertEqual(m.limits(), ["500", "1000", "2000"])
                self.assertEqual(self.reads, [self.now, self.now])
                self.assertEqual([a[1] for a in m.calls].count("check"), 1)
                self.assertEqual([a[-1] for a in m.calls if "--after" in a], ["e50", "e100"])
        m.extended[10].update(body="x" * (4 * 1024 * 1024))
        self.assertEqual(self.resolve(), self.expected)  # stdout is not a single IPC frame
        self.assertNotIn(b"msg_", wire(self.expected))

    def test_only_saturation_can_open_a_wider_read(self):
        m = self.mail
        targets = [m.row, *m.extended[897:901]]
        with patch.object(m, "mail", m.mail[:494] + targets):
            self.assertEqual(self.resolve(), self.expected)
            self.assertEqual(m.limits(), ["500"])
        with patch.object(m, "narrow", m.narrow[:998] + [m.row]):
            self.assertEqual(self.resolve(), self.expected)
            self.assertEqual(m.limits(), ["500", "1000"])
            self.assertFalse(self.reads)
        for obj, rows, limits in (("mail", m.mail[:-1], ["500"]), ("narrow", m.narrow[:-1], ["500", "1000"])):
            with patch.object(m, obj, rows), self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(m.limits(), limits)
        m.mail[1] = deepcopy(m.narrow[900])
        for bad in (dict(body="drift"), dict(payload=m.mail[1]["payload"] + " "), dict(status="queued"),
                    dict(type="question"), dict(delivered_at=None), dict(run_id="run_wrong"), dict(extra=1)):
            with self.subTest(bad=bad), patch.dict(m.narrow[900], bad), self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(m.limits(), ["500", "1000"])
            self.assertFalse(self.reads)
        m.narrow[899] = m.narrow[900]
        with self.assertRaises(Blocked):
            self.resolve()
        self.assertEqual(m.limits(), ["500", "1000"])

    def test_all_targets_already_visible_do_not_prove_an_exhaustive_terminal(self):
        m = self.mail
        m.extended[700], m.extended[1000] = m.extended[1000], m.extended[700]
        m.narrow = deepcopy(m.extended[:1000])
        m.mail = m.mail[:495] + [m.row, *m.narrow[897:901]]
        self.index["ids"] = h([r["id"] for r in m.extended])
        with self.assertRaisesRegex(Blocked, handoff.TRUNCATED):
            origin.resolve(m.route, Path.cwd())
        self.assertEqual(m.limits(), ["500", "1000"])
        self.assertEqual(self.resolve(), self.expected)
        self.assertEqual(m.limits(), ["500", "1000", "2000"])
        # A plausible returned count and all targets are still insufficient
        # if the independent inventory contains more entries.
        with patch.object(m, "extended", m.extended[:-1]), self.assertRaisesRegex(Blocked, handoff.TRUNCATED):
            self.resolve()
        self.assertFalse(any("check" in args for args in m.calls))

    def test_no_splicing_or_resolving_a_conflict_by_rereading(self):
        m = self.mail
        m.mail[1] = deepcopy(m.row)  # absent at 1000, still compared at 2000
        self.assertEqual(self.resolve(), self.expected)
        for row in (m.extended[1000], m.extended[900]):
            for delta in (dict(payload=row["payload"] + " "), dict(body="different"),
                          dict(extra=None), dict(queued=True), dict(type="question")):
                with self.subTest(delta=delta), patch.dict(row, delta), self.assertRaises(Blocked):
                    self.resolve()
                self.assertEqual(m.limits(), ["500", "1000", "2000"])
                self.assertFalse(any("check" in a for a in m.calls))
        for rows in (m.extended[:1000], m.extended[:-1], m.extended + [dict(id="msg_late")],
                     m.extended + [m.row], m.extended + [m.extended[2]],
                     m.extended + [dict(id="msg_over_%d" % i) for i in range(2000 - len(m.extended))]):
            with patch.object(m, "extended", rows), self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(m.limits(), ["500", "1000", "2000"])
        for position in (0, 1000):
            with patch.dict(m.extended[position], id="msg_replaced"), \
                    patch.dict(self.index, ids=h([r["id"] for r in m.extended])), self.assertRaises(Blocked):
                self.resolve()
        for bad in (m.check[1:], m.check + m.check[:1], m.check[:-1], [dict(m.recent, type="question"), *m.check[1:]]):
            with patch.object(m, "check", bad), self.assertRaises(Blocked):
                self.resolve()
            self.assertNotIn("item", [a[1] for a in m.calls])
        with patch.dict(m.recent, subject="changed"), self.assertRaises(Blocked):
            self.resolve()

    def test_no_inventory_by_inference_or_unbound_index(self):
        m = self.mail
        with self.assertRaisesRegex(Blocked, handoff.TRUNCATED):
            origin.resolve(m.route, Path.cwd())
        self.assertEqual(m.limits(), ["500", "1000"])
        for bad in (dict(at=self.NOW + 1), dict(through=self.NOW), dict(through=self.NOW + 300000),
                    dict(limit=1000), dict(filters=["handoff"]), dict(removed=1), dict(changes=1),
                    dict(count=True), dict(count=1000), dict(count=2000), dict(version=True),
                    dict(scope=h("another CLI, generation or terminal")), dict(original=""), dict(override=True)):
            with self.subTest(bad=bad), patch.dict(self.index, bad), self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(m.limits(), ["500", "1000"])
        for bad in (dict(ids=h("stale")), dict(count=len(m.extended)+1)):
            with patch.dict(self.index, bad), self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(m.limits(), ["500", "1000", "2000"])
        m.page_change = lambda *_: self.index.update(original=h("changed custody"))
        with self.assertRaisesRegex(Blocked, handoff.TRUNCATED):
            self.resolve()
        self.assertEqual(len(self.reads), 2)

    def test_identity_time_order_and_selectors_do_not_expand(self):
        m = self.mail
        m.request["updates"].reverse()
        with self.assertRaises(Blocked):
            self.resolve()
        self.assertEqual(m.limits(), ["500", "1000"])
        m.request["updates"].reverse()
        with patch.dict(m.request, updates=["msg_context"]), self.assertRaises(Blocked):
            self.resolve()
        with patch.dict(m.request, limit=5000), self.assertRaises(Blocked):
            self.resolve()
        self.assertFalse(m.limits())
        amendments = ["msg_step_%d" % n for n in range(1000)]
        handoff.selectors(dict(m.request, updates=amendments[:-1]))
        with self.assertRaises(Blocked):
            handoff.selectors(dict(m.request, updates=amendments))
        m.page_change = lambda *_: m.run.update(consumer_generation=5)
        with self.assertRaisesRegex(Blocked, "wrong-origin-run"):
            self.resolve()
        m.run["consumer_generation"] = 4
        m.page_change = lambda *_: m.rows[-1].update(kind="withdrawn")
        with self.assertRaisesRegex(Blocked, "revoked"):
            self.resolve()

    def test_counts_flags_and_failures_are_checked_at_each_command(self):
        for step in ("500", "1000", "2000", "check"):
            extra = () if step == "check" else (dict(effective_limit=1500), dict(filtered=True),
                                                dict(full=False), dict(limit=None), dict(filters=["other"]))
            for delta in (*extra, dict(run_id="run_elsewhere"), dict(status="partial"), dict(has_more=None), dict(hasMore=0), dict(nextCursor="other"), dict(partial=True),
                          dict(count=True), dict(total=0), dict(truncated=True), dict(messages_truncated=True),
                          dict(complete=False), dict(pageInfo={"hasNextPage": True}), dict(continuationToken="more"),
                          dict(mutation=dict(bodyTruncated=True)), dict(error="unavailable")):
                def change(key, reply):
                    if key == step:
                        body = decode(reply.stdout)
                        body["result"].update(delta)
                        reply.stdout = wire(body)
                self.change = change
                with self.subTest(step=step, fields=list(delta)), self.assertRaises(Blocked):
                    self.resolve()
                last = self.mail.calls[-1]
                self.assertEqual(step, last[last.index("--limit") + 1] if "inbox" in last else last[1])

    def test_foreground_current_and_association_use_the_same_origin_and_no_cache(self):
        m = self.mail
        through = self.now // 1000 + 5
        holder = dict(role="monitor", through=through - 1)
        comm = SimpleNamespace(root=self.trust, policy=dict(through=through), members=dict(monitor=holder))
        ports = SimpleNamespace(root=self.trust, commission=comm, identity=lambda *_: dict(through=through))
        server = peer.Peer("origin", ports, None)
        current = {k: self.expected[k] for k in ("key", "cursor")}
        self.assertEqual(oneshot._owner(comm, m.route), self.expected)
        self.assertEqual(m.limits(), ["500", "1000", "2000"])
        with patch.object(peer, "route", return_value=m.route):
            for action, query in (("resolve", {}), ("current", current),
                                  ("current", dict(current, until=self.now + 500))):
                m.calls.clear()
                self.assertEqual(server.handle(action, query, holder), self.expected)
                self.assertEqual(m.limits(), ["500", "1000", "2000"])
            self.assertEqual(len(self.reads), 8)
            for action, query, end in (("resolve", {}, self.now + 4000),
                                       ("current", dict(current, until=self.now + 500), self.now + 500)):
                self.now = self.NOW
                m.calls.clear()
                self.change = lambda key, _: setattr(self, "now", end) if key == "1000" else None
                with self.assertRaises(Blocked):
                    server.handle(action, query, holder)
                self.assertEqual(m.limits(), ["500", "1000"])
            self.assertEqual(len(self.reads), 8)
        self.assertIsNone(goal_link.association_limit())

    def test_live_and_enrolled_routes_take_only_their_own_protected_view(self):
        m = self.mail
        through = self.now // 1000 + 10
        query = dict(key=self.expected["key"], event="entrusted", link=h("example goal"))
        caller = dict(role=sources.POLICY, through=through)
        for facts in (None, self.trust):
            with self.subTest(native=facts is None):
                root = self.trust if facts is None else Path("unrelated")
                server = peer.Peer("origin", SimpleNamespace(root=root, scope=h(m.route),
                                   identity=lambda *_: dict(through=through, subject=h("origin"))), facts)
                with patch.object(peer, "route", return_value=m.route), patch.object(goal_link, "Watch") as watch:
                    self.assertIs(server.handle("goal-check", query, caller), watch.return_value.answer.return_value)
                    self.assertEqual(watch.call_args.args[0], self.trust)
                    self.assertEqual(watch.call_args.kwargs["until"], through * 1000)
        self.assertEqual(m.limits(), ["500", "1000", "2000"] * 2)

    def test_timeout_cannot_use_partial_output_or_open_another_window(self):
        m = self.mail
        for step in ("500", "1000", "2000", "check"):
            m.calls.clear()
            def timeout(key, result):
                if key == step:
                    failure = subprocess.TimeoutExpired("fictional", 45, output=result.stdout)
                    with patch.object(native_process, "environment", return_value={}), \
                            patch.object(native_process, "program", return_value="fictional"), \
                            patch.object(subprocess, "run", side_effect=failure) as transport:
                        try:
                            native_process.invoke(SimpleNamespace(root=self.trust), "orca", m.calls[-1])
                        finally:
                            self.assertEqual(transport.call_args.kwargs["timeout"], 45)
                            transport.assert_called_once()
            self.change = timeout
            with self.subTest(step=step), self.assertRaisesRegex(Blocked, "native-read-unavailable"):
                self.resolve()
            self.assertEqual(m.calls[-1][1] if step == "check" else m.limits()[-1], step)
            self.assertIsNone(goal_link.command_limit())

    def test_inventory_can_expire_before_launch_or_during_last_read(self):
        m = self.mail
        for late in (1, 2):
            self.now = self.NOW
            m.calls.clear()
            def read(*_):
                if fact.call_count == late:
                    self.now = self.index["through"]
                return wire(self.index)
            with patch.object(sources, "original", side_effect=read) as fact, self.assertRaises(Blocked):
                self.resolve()
            self.assertEqual(fact.call_count, late)
            self.assertEqual(m.limits(), ["500", "1000"] if late == 1 else ["500", "1000", "2000"])
            self.assertIsNone(goal_link.command_limit())

    def test_original_and_enclosing_deadlines_bound_each_request_and_final_use(self):
        m = self.mail
        end = self.index["through"]
        for outer, inner in ((end - 10, end), (end + 10, end), (end, end)):
            for step in ("1000", "2000", "check", "item", "run-show", "show"):
                for delta in (-1, 0, 1):
                    self.now = self.NOW
                    def advance(key, reply):
                        if key == step and (key not in ("show", "run-show") or "2000" in m.limits()):
                            self.now = min(outer, inner) + delta
                    self.change = advance
                    with self.subTest(outer=outer, step=step, delta=delta), goal_link.commands(outer):
                        if delta < 0:
                            self.assertEqual(self.resolve(), self.expected)
                        else:
                            with self.assertRaises(Blocked):
                                self.resolve()
                            self.assertEqual(m.calls[-1][1] if step not in ("1000", "2000") else m.limits()[-1], step)
                            self.assertLessEqual(len(self.reads), 1)
        self.assertIsNone(goal_link.command_limit())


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
