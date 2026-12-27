"""Synthetic owner items with a decision after the first page. Never call a live Orca."""
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from delivery.common import Blocked, decode, fingerprint
from delivery.flow import wire
from delivery.private_order import folder, put
from intake import entry, issuer, origin, peer, sources


OWNER = dict(kind="owner", id="example")
SESSION = "orca_session_id:10000000-0000-4000-8000-000000000000"


def example():
    source = dict(version=1, source="orca-native", tenant="local-example", owner=OWNER["id"],
                  actor=fingerprint(OWNER), session=SESSION, item=23,
                  delegation=dict(id="example-message", actor="example", kind="owner-input",
                                  at=1700000000000, original=fingerprint("example source")),
                  question="e51", answer="e52", orca=fingerprint("test executable"))
    rows = [dict(id=f"e{n}", at=1700000000000 + n, kind="commented", actor=dict(kind="bot"),
                 data=dict(text="irrelevant milestone")) for n in range(1, 53)]
    rows[50]["data"] = dict(ask=dict(question="Use the isolated exercise?"))
    rows[51].update(actor=OWNER.copy(), data=dict(text="Only those refs", answers="e51"))
    return source, rows


def batch(rows):
    def read(after):
        selected = rows[50:] if after else rows[:50]
        return dict(item=dict(id=23, lastEventId=rows[-1]["id"]), events=selected,
                    nextCursor=None if after or len(rows) <= 50 else rows[49]["id"])
    return read


class Direct:
    """Fake pre-authorized caller and official command responses, without a live process."""
    def __init__(self):
        base, self.rows = example()
        self.route = {k: base[k] for k in ("session", "tenant", "item", "question", "orca")}
        self.route["request"] = dict(event="e1")
        self.rows[0].update(actor={"kind": "owner"}, kind="created", data={"text": "test request"})
        self.rows[-1].update(actor={"kind": "owner"}, data={"answers": "e51"})
        self.instances = [dict(sessionId=SESSION, isOpen=True, hostId="local")]
        self.messages, self.calls = [], []

    def invoke(self, ctx, name, args):
        assert name == "orca" and "--from" not in args and "--environment" in args
        assert args[args.index("--environment") + 1] == "local"
        assert ctx.config["binaries"]["orca"] == self.route["orca"]
        self.calls.append(args)
        if args[:2] == ["agent", "show"]:
            assert args[2] == SESSION
            data = dict(agents=self.instances)
        elif args[:2] == ["agent", "read"]:
            assert args[2] == SESSION and int(args[4]) == self.route["request"]["limit"]
            data = dict(entries=self.messages)
        else:
            assert args[:4] == ["bot", "item", "show", "23"]
            data = batch(self.rows)(args[-1] if "--after" in args else None)
        return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=data)))

    def resolve(self):
        with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION), patch.object(origin, "invoke", self.invoke):
            return origin.resolve(self.route, Path.cwd())


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.source, self.rows = example()
        self.proof = origin.inspect(self.source, batch(self.rows))

    def test_no_signed_export_on_the_direct_path_and_owner_kind_alone(self):
        native = Direct()
        proof = native.resolve()
        self.assertEqual(proof["count"], 52)
        self.assertEqual(proof["answer"], fingerprint(native.rows[51]))
        self.assertEqual(native.calls[2][-2:], ["--after", "e50"])
        self.assertNotIn(b"test request", wire(proof))
        self.assertNotIn("item", proof)
        self.assertNotIn(b'"e52"', wire(proof))
        self.assertNotIn(SESSION.encode(), wire(proof))
        self.assertNotIn("read", [args[1] for args in native.calls])
        native.rows.append(dict(id="e53", at=1700000000053, actor=dict(kind="bot"),
                                kind="commented", data=dict(text="progress")))
        self.assertEqual(native.resolve(), proof)
        native.rows[-1].update(actor=dict(kind="owner"), data=dict(text="Withdraw"))
        amended = native.resolve()
        self.assertEqual(amended["key"], proof["key"])
        self.assertNotEqual(issuer.mandate(amended), issuer.mandate(proof))
        native.rows[-1].update(kind="revoked")
        with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
            native.resolve()

    def test_native_owner_input_and_caller_cannot_be_replaced(self):
        for extra in (dict(hostId="other"), dict(isOpen=False), dict(taskId="task_example"),
                      dict(dispatchId="ctx_example"), dict(sessionId=SESSION.replace("100", "200"))):
            native = Direct()
            native.instances[0].update(extra)
            with self.assertRaises(Blocked):
                native.resolve()
            self.assertEqual(len(native.calls), 1)
        native.instances = native.instances * 2
        with self.assertRaisesRegex(Blocked, "ambiguous-origin-instance"):
            native.resolve()
        for change in (dict(actor=dict(kind="worker")), dict(forwarded=True), dict(dispatchId="ctx_example"),
                       dict(kind="status"), dict(actor=dict(kind="owner", id="different"))):
            native = Direct()
            native.rows[0].update(change)
            with self.assertRaises(Blocked):
                native.resolve()
        with self.assertRaises(Blocked):
            entry.parse(["accept", "--trust", "x", "--home", "x", "--source", "pasted"])

    def test_scoped_original_chat_no_guessing_from_user_text_or_truncation(self):
        native = Direct()
        native.route["request"] = dict(message="example", limit=2)
        message = dict(id="example", itemId=23, actor=dict(kind="owner"), at=1700000000000, text="request")
        native.messages = [message]
        proof = native.resolve()
        native.messages.append(dict(message, id="new", text="amended"))
        amended = native.resolve()
        self.assertNotEqual(issuer.mandate(proof), issuer.mandate(amended))
        native.messages.reverse()
        self.assertEqual(native.resolve(), amended)
        for messages in ([], [dict(message, itemId=42)], [dict(message, actor={"kind": "user"})], [message]*2):
            native.messages = messages
            with self.assertRaises(Blocked):
                native.resolve()
        native.route["request"]["limit"] = 101
        with self.assertRaises(Blocked):
            native.resolve()

    def test_private_diagnostic_is_direct_and_cannot_issue(self):
        native = Direct()
        with tempfile.TemporaryDirectory() as home:
            args = peer.parse(["verify-origin", "--facts", str(Path(home).resolve())])
            with patch.object(peer, "protected"), patch.object(peer, "fact", return_value=dict(
                    scope=fingerprint("scope"), route=native.route)), patch.object(origin, "invoke", native.invoke), \
                    patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION), patch.object(peer, "Sources",
                    side_effect=AssertionError("no IPC, consumption, or signer in diagnostic")):
                self.assertEqual(peer.run(args), dict(result="verified-native-context", admitted=False,
                                                      mandate=issuer.mandate(native.resolve())))

    def test_native_runtime_selectors_need_no_handwritten_export_and_cannot_change_the_item(self):
        native = Direct()
        env = dict(ORCA_AGENT_SESSION_ID=SESSION, AE_INTAKE_TENANT=native.route["tenant"],
                   AE_INTAKE_ITEM="23", AE_INTAKE_QUESTION="e51", AE_INTAKE_REQUEST_EVENT="e1",
                   AE_INTAKE_ORCA_DIGEST=native.route["orca"])
        with tempfile.TemporaryDirectory() as location, patch.dict(os.environ, env, clear=True), \
                patch.object(origin, "invoke", native.invoke):
            selection = peer.run(peer.parse(["locate-origin"]))
            self.assertEqual(selection["scope"], fingerprint(native.route))
            self.assertFalse(selection["admitted"] or native.calls)
            args = peer.parse(["verify-origin", "--native", "--trust", str(Path(location).resolve())])
            now = int(origin.time.time())
            records = {"roles": dict(scope=selection["scope"], subjects={"origin": fingerprint("source")}),
                       "launch-" + str(os.getpid()): dict(scope=selection["scope"], role="origin",
                       pid=os.getpid(), session=SESSION, subject=fingerprint("source"), launch=fingerprint("boot"),
                       dispatch=None, at=now-1, through=now+300)}
            with patch.object(sources, "protected"), patch.object(sources, "fact",
                    side_effect=lambda root, name, failure: records[name]), patch.object(sources, "pin_file",
                    side_effect=AssertionError("source-only probe must not require an issuer")):
                self.assertEqual(peer.run(args)["mandate"], issuer.mandate(native.resolve()))
                before = len(native.calls)
                os.environ["AE_INTAKE_ITEM"] = "24"
                with self.assertRaisesRegex(Blocked, "origin-context-required"):
                    peer.run(args)
                self.assertEqual(len(native.calls), before)
                os.environ["AE_INTAKE_REQUEST_MESSAGE"] = "m1"
                with self.assertRaisesRegex(Blocked, "ambiguous"):
                    peer.runtime_locator()

    def test_real_cli_arguments_in_owner_context_only(self):
        calls = []
        def invoke(ctx, name, args):
            calls.append((name, args))
            after = args[-1] if "--after" in args else None
            return SimpleNamespace(returncode=0, stdout=wire(dict(ok=True, result=batch(self.rows)(after))))
        with patch.object(origin, "invoke", invoke):
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID="20000000-0000-4000-8000-000000000000"):
                with self.assertRaisesRegex(Blocked, "origin-context-required"):
                    origin.acquire(self.source, Path.cwd())
                self.assertEqual(calls, [])
            with patch.dict(os.environ, ORCA_AGENT_SESSION_ID=SESSION):
                self.assertEqual(origin.acquire(self.source, Path.cwd()), self.proof)
        args = ["bot", "item", "show", "23", "--environment", "local", "--json"]
        self.assertEqual(calls, [("orca", args), ("orca", args + ["--after", "e50"])])
        self.assertEqual(self.proof["answer"], fingerprint(self.rows[51]))
        self.assertEqual(self.proof["cursor"], "e52")
        self.assertNotIn(b"Only those refs", wire(self.proof))

    def test_event_order_owner_and_target_matter_to_the_millisecond(self):
        for change in (dict(at=self.rows[50]["at"] - 1), dict(actor={"kind": "agent"}),
                       dict(actor={"kind": "owner", "id": "someone-else"}),
                       dict(data=dict(answers="e1", text="Yes")), dict(kind="status"),
                       dict(data=dict(answers=["e51", "e50"]))):
            rows = deepcopy(self.rows)
            rows[-1].update(change)
            with self.subTest(change=change), self.assertRaises(Blocked):
                origin.inspect(self.source, batch(rows))
        with self.assertRaises(Blocked):
            origin.delegation(dict(self.source, delegation=dict(self.source["delegation"], kind="forwarded")))

    def test_private_import_verifies_every_page_without_registration(self):
        with tempfile.TemporaryDirectory() as workspace:
            trust = folder(Path(workspace).resolve() / "trust")
            path = folder(trust.parent / "source")
            args = entry.parse(["import", "--source", str(path), "--trust", str(trust)])
            document = wire(dict(source=self.source, proof=self.proof))
            put(path / "native.json", document)
            put(path / "native.sig", b"non-admissible")
            client = object.__new__(sources.Sources)
            client.proofs = []
            client.verify = Mock()
            client.ask = Mock(side_effect=AssertionError("no external requests"))
            with patch.object(entry, "Sources", return_value=client), \
                    patch.object(origin, "native_rows", return_value=self.rows), \
                    patch.object(entry.custody, "registry", side_effect=AssertionError("no registration")):
                result = entry.run(args)
                self.assertFalse(result["admitted"])
                self.assertFalse(result["current_authority_checked"])
                client.verify.assert_called_once_with("origin", "native", document, b"non-admissible")
                self.rows.append(dict(id="e53", at=1700000000053, actor=OWNER, kind="commented",
                                      data=dict(text="later decision")))
                with self.assertRaisesRegex(Blocked, "changed-native-decision"):
                    entry.run(args)
                client.verify.side_effect = Blocked("unverified-intake-original")
                with self.assertRaisesRegex(Blocked, "unverified-intake-original"):
                    entry.run(args)
            self.assertEqual({p.name for p in path.iterdir()}, {"native.json", "native.sig"})

    def test_origin_export_derives_the_answer_and_does_not_export_text(self):
        binding = {k: v for k, v in self.source.items() if k not in ("answer", "actor")}
        with patch.object(origin, "native_rows", return_value=self.rows):
            raw = origin.export_native(binding, Path.cwd())
            self.assertEqual(decode(raw), dict(source=self.source, proof=self.proof))
            self.assertNotIn(b"Only those refs", raw)
            self.rows.append(dict(self.rows[-1], id="e53"))
            with self.assertRaisesRegex(Blocked, "ambiguous-native-decision"):
                origin.export_native(binding, Path.cwd())

    def test_reacquire_message_and_final_native_decision_before_advancing(self):
        message = dict(id="m1", kind="owner-input", actor=OWNER["id"], at=1700000000000,
                       session=SESSION, raw=b"original-owner-message")
        args = {k: self.source[k] for k in ("tenant", "owner", "item", "question", "orca")}
        with patch.object(origin, "native_rows", return_value=self.rows):
            exported = origin.capture(message, **args, cwd=Path.cwd())
            self.assertNotIn(message["raw"], exported)
            parsed = decode(exported)
            query = dict(key=parsed["proof"]["key"], cursor="e52")
            def current(msg=message, state="active"):
                return origin.current(parsed, query, message=msg, state=state, cwd=Path.cwd())
            self.assertEqual(current()["current"], parsed["proof"])
            with self.assertRaises(Blocked):
                current(dict(message, raw=b"amended"))
            with self.assertRaises(Blocked):
                current(state="revoked")
            with self.assertRaises(Blocked):
                origin.capture(dict(message, kind="dispatch"), **args, cwd=Path.cwd())
            self.rows.append(dict(id="e53", at=1700000000053, actor=OWNER, kind="commented",
                                  data=dict(text="Changed decision")))
            with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
                current()

    def test_pagination_may_not_truncate_repeat_or_jump_between_snapshots(self):
        for change in ({"nextCursor": "e49"}, {"nextCursor": None}, {"events": []},
                       {"item": dict(id=24, lastEventId="e52")}):
            with self.assertRaises(Blocked):
                origin.inspect(self.source, lambda after: dict(batch(self.rows)(after), **change))
        with self.assertRaises(Blocked):
            origin.inspect(self.source, lambda _: batch(self.rows)(None))
        with self.assertRaises(Blocked):
            origin.inspect(self.source, lambda after: dict(batch(self.rows)(after),
                           item=dict(id=23, lastEventId="e53" if after else "e52")))

    def test_nondecision_activity_and_subsequent_owner_decision(self):
        self.rows.append(dict(id="e53", at=1700000000053, actor=dict(kind="bot"), kind="commented",
                              data=dict(text="ordinary progress")))
        def current():
            return dict(original=self.proof, current=origin.inspect(self.source, batch(self.rows)), state="active")
        origin.fresh(self.source, self.proof, current())
        for row in (dict(actor=OWNER, data=dict(text="Withdraw consent")),
                    dict(data=dict(ask=dict(question="Changed scope?"))), dict(kind="closed")):
            self.rows[-1].update(row)
            with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
                origin.fresh(self.source, self.proof, current())
        with self.assertRaisesRegex(Blocked, "revoked-or-changed"):
            origin.fresh(self.source, self.proof, dict(current(), state="revoked"))
        self.assertEqual(origin.delegation(self.source), origin.delegation(dict(self.source, item=42, answer="e53")))


if __name__ == "__main__":
    unittest.main()
