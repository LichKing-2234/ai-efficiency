"""Synthetic protocol fixtures only. They carry no independent trust or review authority."""
import tempfile
import time
import unittest
from pathlib import Path

from delivery_support import sha
from delivery.common import Blocked, canonical
from delivery.peers import ROLES, check_reviews, sha256

TARGET = {"version": 1, "scope": "tool", "commit": "a" * 40, "tree": "b" * 40,
          "tool": sha("tool"), "criteria": sha("criteria")}


def example(subject=TARGET, *, review_offset=0):
    """Complete synthetic original shapes for the v1 documentation."""
    challenge = sha("synthetic round")
    index = {"version": 1, "round": challenge, "subject": subject.copy(), "sources": {},
             "shared_at": 1700000080}
    docs = {"index": index}
    for i, role in enumerate(ROLES, 1):
        actor = i + 10 if subject["scope"] == "application" else i
        if role != "implementation":
            actor += review_offset
        session = "orca_session_id:00000000-0000-4000-8000-%012d" % actor
        address = {"taskId": "task_sample%d" % actor, "dispatchId": "ctx_sample%d" % actor}
        origin = dict(address, reportPath="/private/sample/" + role + str(actor) + ".json")
        index["sources"][role] = dict(origin, session=session, opened_at=1700000000 + 10 * i,
                                      sealed_at=1700000019 if i == 1 else 1700000050 + i)
        runtime = {"source": "admitted", "model": "model-b" if i == 3 else "model-a",
                   "effort": "high" if i == 2 else "medium"}
        docs[role + ".done"] = {"from": session, "type": "worker_done",
                               "payload": dict(origin, outcome="succeeded",
                                               workerSettings={"runtime": runtime})}
        report = dict(address, session=session, subject=subject.copy(), at=1700000001 + 10 * i)
        if role != "implementation":
            checks = {"AC1": {"check": "CPU suppression", "observed": "memory violation remains"},
                      "AC2": {"check": "wrong middle state", "observed": "one completed step"},
                      "AC3": {"check": "duplicate session", "observed": "blocked"},
                      "AC4": {"check": "offline path", "observed": "no authorization"}}
            findings = []
            if role == "first":
                findings.append({"id": "F1", "ac": "AC2", "detail": "unexpected intermediate state",
                                 "evidence": {"check": "inspect step 2", "observed": "stopped"}})
            else:
                checks["AC1"] = {"check": "boundary equality", "observed": "accepted at 12m"}
            for ac, check in checks.items():
                check["result"] = "finding" if any(f["ac"] == ac for f in findings) else "clear"
            report.update(round=challenge, phase="independent", checks=checks, findings=findings)
        docs[role + ".report"] = report
    docs["decision"] = {
        "subject": subject.copy(), "round": challenge, "at": 1700000090, "verdict": "accept",
        "evidence": {"check": "reconcile reports", "observed": "no outstanding defects"},
        "resolutions": [{"role": "first", "finding": "F1", "decision": "dismissed",
                         "reason": "intentional negative", "rechecked_at": 1700000085,
                         "evidence": {"check": "replay transient", "observed": "step-stopped"}}]}
    return docs


def structured(docs, roles=ROLES):
    """Simulate worker-show projections. Handle UUIDs deliberately differ from sessions."""
    for i, role in enumerate(roles, 1):
        source = docs["index"]["validator"] if role == "validator" else docs["index"]["sources"][role]
        handle = "structworker_10000000-0000-4000-8000-%012d" % i
        incarnation = "structured:" + source["session"].removeprefix("orca_session_id:")
        message = docs[role + ".done"]
        message["from"] = handle
        runtime = message["payload"]["workerSettings"]["runtime"]
        docs[role + ".mapping"] = {
            "dispatch": {"id": source["dispatchId"], "taskId": source["taskId"],
                         "assigneeHandle": handle, "processIncarnation": incarnation,
                         "status": "completed",
                         "dispatchedAt": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(source["opened_at"])),
                         "completedAt": time.strftime("%Y-%m-%dT%H:%M:%S.123Z", time.gmtime(source["sealed_at"]))},
            "worker": {"agentTerminalHandle": handle, "dispatchId": source["dispatchId"],
                       "startOptions": {"runtime": runtime.copy()}},
            "terminalResource": {"terminalHandle": handle, "endpointIncarnation": incarnation}}
    return docs


def seal(root, docs):
    """Stand in for an external issuer ONLY in the synthetic tests."""
    def save(key):
        path = root / (key + ".json")
        path.write_bytes(canonical(docs[key]) + b"\n")
        path.chmod(0o600)
        return sha256(path.read_bytes())

    sources = docs["index"]["sources"].copy()
    if "validator" in docs["index"]:
        sources["validator"] = docs["index"]["validator"]
    for role, source in sources.items():
        source.update(receipt=save(role + ".done"), report=save(role + ".report"))
        if role + ".mapping" in docs:
            source["mapping"] = save(role + ".mapping")
    docs["decision"]["reports"] = {k: s["report"] for k, s in docs["index"]["sources"].items()}
    docs["index"]["decision"] = save("decision")
    return save("index")


class PeerReview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.round = sha("synthetic round")

    def verify(self, docs):
        return check_reviews(self.root, seal(self.root, docs), TARGET, self.round)

    def test_private_review_also_checks_implementation_and_validator(self):
        docs = example()
        session = "orca_session_id:00000000-0000-4000-8000-000000000004"
        origin = dict(taskId="task_validator", dispatchId="ctx_validator", reportPath="/private/validator.json")
        docs["index"]["validator"] = dict(origin, session=session, opened_at=1700000081, sealed_at=1700000087)
        docs["validator.done"] = dict(type="worker_done", payload=dict(origin, outcome="succeeded",
            workerSettings=dict(runtime=dict(source="admitted", model="model-c", effort="high"))))
        acceptance = dict(head=sha("head"), order=sha("order"))
        checks = {key: dict(positive=["allow"], negative=["deny"]) for key in docs["first.report"]["checks"]}
        observations = {key: dict(value, check="check " + key, observed="observed " + key,
                                  side_effects="stable " + key) for key, value in checks.items()}
        docs["validator.report"] = dict(session=session, taskId=origin["taskId"], dispatchId=origin["dispatchId"],
                                        subject=TARGET, at=1700000085, request=sha("request"), round=self.round,
                                        acceptance=acceptance, measurements=sha("measured"), verdict="accept",
                                        checks=observations)
        docs["decision"]["acceptance"] = acceptance
        def native():
            anchor = seal(self.root, structured(docs, (*ROLES, "validator")))
            return check_reviews(self.root, anchor, TARGET, self.round, private_order=True,
                                 checks=checks, acceptance=acceptance)
        runtime = docs["implementation.done"]["payload"]["workerSettings"]["runtime"]
        with self.assertRaisesRegex(Blocked, "same-review-model"):
            native()
        runtime["model"] = "model-impl"
        validator = docs["validator.done"]["payload"]["workerSettings"]["runtime"]
        for duplicate in ("model-a", "model-b", "model-impl"):
            validator["model"] = duplicate
            with self.subTest(model=duplicate), self.assertRaisesRegex(Blocked, "same-review-model"):
                native()
        validator["model"] = "model-c"
        self.assertEqual(len(set(native()["models"].values())), 4)
        validator["source"] = "configured"
        with self.assertRaisesRegex(Blocked, "unadmitted-runtime"):
            native()

    def test_native_and_mixed_senders_retain_the_original_messages(self):
        for roles in (ROLES, ("implementation", "second")):
            docs = structured(example(), roles)
            docs["first.done"]["payload"]["workerSettings"]["runtime"]["other"] = "ignored"
            docs["index"]["sources"]["second"]["session"] = docs["second.report"]["session"].split(":")[1]
            docs["second.mapping"]["dispatch"]["completedAt"] = "2023-11-14T22:14:13+00:00"
            handle = docs["implementation.done"]["from"]
            self.assertNotEqual(handle.split("_")[1], docs["implementation.report"]["session"].split(":")[1])
            anchor = seal(self.root, docs)
            saved = {p: p.read_bytes() for p in self.root.iterdir()}
            result = check_reviews(self.root, anchor, TARGET, self.round)
            self.assertEqual(result["status"], "originals-consistent")
            self.assertEqual(saved, {p: p.read_bytes() for p in self.root.iterdir()})

    def test_native_sender_needs_its_own_anchored_mapping_even_if_suffix_matches(self):
        docs = structured(example())
        anchor = seal(self.root, docs)
        path = self.root / "first.mapping.json"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(Blocked, "unanchored-original"):
            check_reviews(self.root, anchor, TARGET, self.round)
        path.unlink()
        with self.assertRaisesRegex(Blocked, "missing-worker-mapping"):
            check_reviews(self.root, anchor, TARGET, self.round)
        suffix = docs["first.report"]["session"].split(":")[1]
        for handle in (docs["first.done"]["from"], "structworker_" + suffix):
            unmapped = example()
            unmapped["first.done"]["from"] = handle
            with self.assertRaisesRegex(Blocked, "missing-worker-mapping"):
                self.verify(unmapped)
        docs["first.done"]["from"] = docs["first.report"]["session"]
        with self.assertRaisesRegex(Blocked, "wrong-review-sender"):
            self.verify(docs)

    def test_resealed_projection_must_agree_on_every_native_binding(self):
        for path, wrong in (
            ("dispatch.id", "ctx_other"), ("dispatch.taskId", "task_other"),
            ("dispatch.assigneeHandle", "other"), ("dispatch.status", "running"),
            ("dispatch.processIncarnation", "structured:10000000-0000-4000-8000-000000000002"),
            ("worker.agentTerminalHandle", "other"), ("worker.dispatchId", "ctx_other"),
            ("worker.startOptions.runtime.source", "configured"),
            ("worker.startOptions.runtime.model", "model-c"),
            ("worker.startOptions.runtime.effort", "medium"),
            ("terminalResource.terminalHandle", "other"),
            ("terminalResource.endpointIncarnation", "structured:10000000-0000-4000-8000-000000000002"),
            ("dispatch.extra", "not-allowed"), ("worker.startOptions.extra", "not-allowed"),
            ("worker.startOptions.runtime.extra", "not-allowed"), ("terminalResource.extra", True),
            ("extra", {}), ("dispatch.dispatchedAt", "2023-11-14 22:13:39"),
            ("dispatch.dispatchedAt", "2023-11-14 22:13:42"),
            ("dispatch.completedAt", "2023-11-14T22:13:40.999Z"),
            ("dispatch.completedAt", "2023-11-14T22:14:13Z"),
            ("dispatch.completedAt", "2023-11-14T22:14:12"),
            ("dispatch.completedAt", "2023-11-14T22:14:12+01:00"),
            ("dispatch.completedAt", "2023-02-31T22:14:12Z"),
        ):
            docs = structured(example())
            value = docs["first.mapping"]
            *keys, key = path.split(".")
            for k in keys:
                value = value[k]
            value[key] = wrong
            with self.subTest(path=path, wrong=wrong), self.assertRaises(Blocked):
                self.verify(docs)

    def test_native_dispatch_cannot_end_before_it_starts_within_the_same_second(self):
        docs = structured(example())
        dispatch = docs["first.mapping"]["dispatch"]
        dispatch.update(dispatchedAt="2023-11-14 22:13:41.123456789",
                        completedAt="2023-11-14T22:13:41.12345679Z")
        self.assertEqual(self.verify(docs)["status"], "originals-consistent")
        dispatch["completedAt"] = "2023-11-14T22:13:41.123456788Z"
        with self.assertRaisesRegex(Blocked, "worker-out-of-order"):
            self.verify(docs)

    def test_reuse_of_handle_or_session_and_false_native_prefixes_are_blocked(self):
        for kind, reason in (("handle", "non-independent-review"),
                             ("session", "non-independent-review"),
                             ("invalid-handle", "wrong-review-sender"),
                             ("crossed-mapping", "wrong-worker-dispatch")):
            docs = structured(example())
            if kind == "session":
                source = docs["index"]["sources"]["first"]
                source["session"] = docs["first.report"]["session"] = docs["second.report"]["session"]
                structured(docs)
            elif kind == "crossed-mapping":
                docs["first.mapping"] = docs["second.mapping"]
            else:
                handle = docs["second.done"]["from"] if kind == "handle" else "structworker_invalid"
                docs["first.done"]["from"] = handle
                mapping = docs["first.mapping"]
                mapping["dispatch"]["assigneeHandle"] = handle
                mapping["worker"]["agentTerminalHandle"] = handle
                mapping["terminalResource"]["terminalHandle"] = handle
            with self.subTest(kind=kind), self.assertRaisesRegex(Blocked, reason):
                self.verify(docs)

    def test_independently_sealed_originals_and_explicit_no_finding_case(self):
        self.assertEqual(self.verify(example())["resolved"], 1)
        docs = example()
        docs["first.done"]["from"] = docs["first.report"]["session"].split(":")[1]
        docs["first.report"]["findings"] = []
        docs["first.report"]["checks"]["AC2"]["result"] = "clear"
        docs["decision"]["resolutions"] = []
        self.assertEqual(self.verify(docs)["resolved"], 0)

    def test_changing_originals_and_rehashing_inside_bundle_cannot_replace_the_anchor(self):
        docs = example()
        anchor = seal(self.root, docs)
        for key in docs:
            path = self.root / (key + ".json")
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            with self.subTest(key=key), self.assertRaisesRegex(Blocked, "unanchored-original"):
                check_reviews(self.root, anchor, TARGET, self.round)
            path.write_bytes(raw)
        docs["first.done"]["payload"]["workerSettings"]["runtime"]["model"] = "model-c"
        self.assertNotEqual(anchor, seal(self.root, docs))
        with self.assertRaisesRegex(Blocked, "unanchored-original"):
            check_reviews(self.root, anchor, TARGET, self.round)

    def test_native_admission_and_report_cannot_be_replaced_by_configuration(self):
        for damage in (
            lambda m: m.update(type="status"),
            lambda m: m.update(**{"from": "orca_session_id:00000000-0000-4000-8000-000000000001"}),
            lambda m: m["payload"].update(outcome="failed"),
            lambda m: m["payload"].update(taskId="task_other"),
            lambda m: m["payload"].update(dispatchId="ctx_other"),
            lambda m: m["payload"].update(reportPath="/private/sample/other.json"),
            lambda m: m["payload"]["workerSettings"].update(runtime={"source": "configured",
                                                                    "model": "model-z", "effort": "high"}),
            lambda m: m["payload"]["workerSettings"]["runtime"].update(model="model-b"),
            lambda m: m["payload"]["workerSettings"]["runtime"].update(model="auto"),
        ):
            docs = example()
            damage(docs["first.done"])
            with self.subTest(line=damage.__code__.co_firstlineno), self.assertRaises(Blocked):
                self.verify(docs)

    def test_report_paths_are_canonical_absolute_names_without_reading_them(self):
        for alias in ("first2.json", "/", "//private/sample/first2.json", "/private/sample/./first2.json",
                      "/private//sample/first2.json", "/private/sample/other/../first2.json",
                      "/private/sample/report/"):
            docs = structured(example())
            docs["index"]["sources"]["second"]["reportPath"] = alias
            docs["second.done"]["payload"]["reportPath"] = alias
            with self.subTest(alias=alias), self.assertRaisesRegex(Blocked, "invalid-review-source"):
                self.verify(docs)

    def test_resealing_whitespace_does_not_create_independent_content(self):
        docs = example()
        first, second = docs["first.report"], docs["second.report"]
        first["findings"] = []
        first["checks"] = {ac: dict(item) for ac, item in second["checks"].items()}
        first["checks"]["AC4"]["observed"] += " "
        docs["decision"]["resolutions"] = []
        with self.assertRaisesRegex(Blocked, "non-independent-review"):
            self.verify(docs)

        docs = example()
        evidence = docs["first.report"]["findings"][0]["evidence"]
        docs["decision"]["resolutions"][0]["evidence"] = dict(
            evidence, observed=evidence["observed"] + " ", check="  inspect   step 2")
        with self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
            self.verify(docs)

        docs = example()
        first, second = docs["first.report"], docs["second.report"]
        second["checks"] = first["checks"].copy()
        finding = first["findings"][0]
        second["findings"] = [dict(finding, id="new-id", detail=" " + finding["detail"])]
        with self.assertRaisesRegex(Blocked, "non-independent-review"):
            self.verify(docs)

    def test_initial_checks_stand_on_their_own_regardless_of_findings(self):
        for kind in ("different-finding", "duplicate", "permuted", "reversed", "extra"):
            docs = structured(example())
            first, second = docs["first.report"], docs["second.report"]
            second["checks"] = {ac: item.copy() for ac, item in reversed(list(first["checks"].items()))}
            finding = first["findings"][0]
            if kind == "different-finding":
                # Even the presence of a finding does not distinguish identical checks.
                second["checks"]["AC2"]["result"] = "clear"
            else:
                second["findings"] = [dict(finding, id="A")]
                if kind == "duplicate":
                    second["findings"].append(dict(finding, id="B", detail="another title"))
                if kind == "extra":
                    second["findings"].append(dict(finding, id="B", evidence={
                        "check": "different concern", "observed": "only the auxiliary text changes"}))
                if kind == "permuted":
                    a, b = (second["checks"][ac] for ac in ("AC1", "AC4"))
                    second["checks"].update(AC4=a, AC1=b)
                if kind == "reversed":
                    for item in second["checks"].values():
                        item["check"], item["observed"] = item["observed"] + "  ", item["check"]
                decisions = docs["decision"]["resolutions"]
                for item in second["findings"]:
                    decisions.append(dict(decisions[0], role="second", finding=item["id"],
                                          evidence={"check": "independent replay", "observed": "new " + item["id"]}))
            with self.subTest(kind=kind), self.assertRaisesRegex(
                    Blocked, "non-independent-review|duplicate-finding-evidence"):
                self.verify(docs)

    def test_each_inspection_contributes_content_absent_from_the_other_entire_report(self):
        for unique in ((), ("first",), ("second",), ("first", "second")):
            docs = structured(example())
            first, second = docs["first.report"], docs["second.report"]
            second["checks"] = {ac: item.copy() for ac, item in first["checks"].items()}
            inspection = second["checks"]["AC2"]
            issue = first["findings"][0]
            proof = {key: inspection[key] for key in ("check", "observed")}
            inspection.update(issue["evidence"])
            second["findings"] = [dict(issue, id="other", evidence=proof)]
            resolutions = docs["decision"]["resolutions"]
            resolutions.append(dict(resolutions[0], role="second", finding="other",
                                    evidence={"check": "replay transient", "observed": "later claim blocked"}))
            # Keep the shared observation in both reports when just one adds text.
            for report in (first, second):
                report["checks"]["AC4"]["observed"] = report["checks"]["AC1"]["observed"]
            for role in unique:
                docs[role + ".report"]["checks"]["AC1"]["observed"] = role + " independent trace"
            with self.subTest(unique=unique):
                if len(unique) == 2:
                    self.assertEqual(self.verify(docs)["resolved"], 2)
                else:
                    with self.assertRaisesRegex(Blocked, "non-independent-review"):
                        self.verify(docs)
                    # Moving text to detail or reversing the proof cannot create a new inspection.
                    inspection["observed"] = " " + issue["detail"]
                    proof["check"], proof["observed"] = proof["observed"], proof["check"]
                    with self.assertRaisesRegex(Blocked, "non-independent-review"):
                        self.verify(docs)

    def test_operations_and_observations_remain_distinct_across_all_review_roles(self):
        for kind in ("body", "finding", "reverse", "no-finding", "second", "initial", "procedure", "fact"):
            docs = structured(example())
            first = docs["first.report"]
            body = first["checks"]["AC2"]
            issue = first["findings"][0]["evidence"]
            other = docs["second.report"]["checks"]["AC1"]
            decision = docs["decision"]
            top = decision["evidence"]
            if kind == "body":
                body["check"] = "inspect caf\u00e9"
                top["observed"] = " inspect   cafe\u0301 "
            elif kind == "finding":
                top["observed"] = issue["check"]
            elif kind == "reverse":
                top.update(check=issue["observed"], observed=issue["check"])
            elif kind == "no-finding":
                first["findings"].clear()
                body["result"] = "clear"
                decision["resolutions"].clear()
                top.update(check=body["observed"], observed=body["check"])
            elif kind == "second":
                top["observed"] = other["check"]
            elif kind == "initial":
                issue["observed"] = other["check"]
            elif kind == "procedure":
                top["check"] = other["observed"]
            else:
                # The same procedure and an already known fact may support the verdict.
                top.update(check=body["check"], observed=body["observed"])
                decision["resolutions"][0]["evidence"]["check"] = body["check"]
                self.assertEqual(self.verify(docs)["resolved"], 1)
                continue
            with self.subTest(kind=kind), self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                self.verify(docs)

    def test_whole_json_observations_share_an_identity_with_their_canonical_digest(self):
        docs = structured(example())
        decision = docs["decision"]
        decision["evidence"]["observed"] = sha256(canonical({"rows": 1, "item": "team  view"}))
        evidence = decision["resolutions"][0]["evidence"]
        for text in ('{"item":"team  view","rows":1}', '  { "rows": 1, "item":"team  vi\\u0065w" } '):
            evidence["observed"] = text
            with self.subTest(text=text), self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                self.verify(docs)
        # Spaces within a JSON string are part of the data. Only a complete
        # valid object is recognized, with no duplicate keys or trailing text.
        for text in ('{"item":"team view","rows":1}', '{"rows":0,"rows":1,"item":"team  view"}',
                     'reported {"item":"team  view","rows":1}'):
            evidence["observed"] = text
            with self.subTest(text=text):
                self.assertEqual(self.verify(docs)["resolved"], 1)

    def test_one_response_does_not_create_independent_checks_or_fresh_proof(self):
        raw = canonical({"version": 1, "ok": True, "tool": TARGET["tool"],
                         "deployment_authorized": False})
        body, line, wire = raw.decode(), sha256(raw), sha256(raw + b"\n")
        for left, right in ((body, wire), (wire, body), (line, wire), (wire, line)):
            with self.subTest(left=left, right=right):
                docs = structured(example())
                a, b = (docs[role + ".report"]["checks"]["AC1"] for role in ("first", "second"))
                a.update(observed=left)
                b.update(check=a["check"], observed=right)
                with self.assertRaisesRegex(Blocked, "non-independent-review"):
                    self.verify(docs)
                b["check"] = "repeat another boundary"
                self.assertEqual(self.verify(docs)["resolved"], 1)
                docs["decision"]["resolutions"][0]["evidence"]["observed"] = right
                docs["first.report"]["findings"][0]["evidence"]["observed"] = left
                a["observed"], b["observed"] = "expected counts", "other measurement"
                with self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                    self.verify(docs)
                docs["decision"]["resolutions"][0]["evidence"]["observed"] = "new observation"
                docs["first.report"]["findings"][0]["evidence"]["observed"] = "independent trace"
                a["check"], docs["decision"]["evidence"]["observed"] = left, right
                with self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                    self.verify(docs)

    def test_later_complete_records_resolve_earlier_hashes_in_either_order(self):
        raw = canonical({"selected": ["two  spaces", 1]})
        body, wire = sha256(raw), sha256(raw + b"\n")
        for left, right in ((body, wire), (wire, body)):
            docs = structured(example())
            a, b = (docs[role + ".report"]["checks"]["AC1"] for role in ("first", "second"))
            a["observed"] = left
            b.update(check=a["check"], observed=right)
            verdict = docs["decision"]["evidence"]
            verdict["observed"] = "reported " + raw.decode()
            self.assertEqual(self.verify(docs)["resolved"], 1)  # Opaque until the full record appears.
            verdict["observed"] = ' { "selected": ["two  spaces", 1] } '
            with self.subTest(left=left), self.assertRaisesRegex(Blocked, "non-independent-review"):
                self.verify(docs)
            b["check"] = "independent boundary"
            verdict["observed"] = "adjudicated"
            docs["decision"]["resolutions"][0]["evidence"]["observed"] = raw.decode()
            with self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                self.verify(docs)
            docs["decision"]["resolutions"][0]["evidence"]["observed"] = "distinct result"
            a.update(check=wire, observed=raw.decode())
            with self.assertRaisesRegex(Blocked, "missing-review-evidence"):
                self.verify(docs)

    def test_complete_text_digests_keep_their_identity_without_scanning_prose(self):
        token = sha("measured state")
        raw = token[7:]
        for alternate in (raw, "  " + token + " ", "SHA256:" + raw.upper(), "Sha-256 :  " + raw,
                          "sha256 = " + raw, "SHA-256 " + raw.upper(), "ＳＨＡ２５６：" + raw):
            docs = structured(example())
            decision = docs["decision"]
            decision["evidence"]["observed"] = token
            replay = decision["resolutions"][0]["evidence"]
            replay["observed"] = alternate
            with self.subTest(alternate=alternate), self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                self.verify(docs)
            replay["observed"] = "inspected output " + alternate
            self.assertEqual(self.verify(docs)["resolved"], 1)

    def test_single_recheck_cannot_recycle_the_adjudication(self):
        for kind in ("reversed", "procedure", "observation", "other-direction", "fresh"):
            docs = structured(example())
            root = docs["decision"]["evidence"]
            proof = docs["decision"]["resolutions"][0]["evidence"]
            root["check"] = "replay caf\u00e9"
            if kind == "reversed":
                proof.update(check=root["observed"], observed=root["check"])
            elif kind == "procedure":
                proof["observed"] = "  replay   cafe\u0301 "
            elif kind == "observation":
                proof["observed"] = root["observed"]
            elif kind == "other-direction":
                root["observed"] = proof["check"]
            else:
                proof["check"] = root["check"]
                self.assertEqual(self.verify(docs)["resolved"], 1)
                continue
            with self.subTest(kind=kind), self.assertRaisesRegex(Blocked, "reused-finding-evidence"):
                self.verify(docs)

    def test_duplicate_finding_proof_is_not_distinguished_by_id_or_word_order(self):
        docs = example()
        report = docs["first.report"]
        finding = report["findings"][0]
        finding["evidence"]["observed"] = "caf\u00e9"
        report["findings"].append(dict(finding, id="F2", evidence={
            "check": " cafe\u0301 ", "observed": "inspect   step 2"}))
        decisions = docs["decision"]["resolutions"]
        decisions.append(dict(decisions[0], finding="F2", evidence={
            "check": "independent replay", "observed": "new detail"}))
        with self.assertRaisesRegex(Blocked, "duplicate-finding-evidence"):
            self.verify(docs)

    def test_resolutions_need_new_observations_across_both_reports_and_all_issues(self):
        def reverse(proof):
            return {"check": proof["observed"], "observed": " " + proof["check"]}

        for kind in ("fresh", "swap", "reverse", "other-check", "same-observed",
                     "reused", "reversed-reuse", "reused-procedure"):
            docs = example()
            second = docs["second.report"]
            first_proof = docs["first.report"]["findings"][0]["evidence"]
            second_proof = {"check": "inspect ratios", "observed": "missing memory"}
            second["findings"] = [{"id": "F1", "ac": "AC1", "detail": "another risk", "evidence": second_proof}]
            second["checks"]["AC1"]["result"] = "finding"
            decisions = docs["decision"]["resolutions"]
            one = decisions[0]
            two = dict(one, role="second", evidence={"check": "inspect ratios", "observed": "memory reported"})
            decisions.append(two)
            if kind == "fresh":
                # Repeating a check with an independent new observation is legitimate.
                self.assertEqual(self.verify(docs)["resolved"], 2)
                continue
            if kind == "swap":
                one["evidence"], two["evidence"] = second_proof, first_proof
            elif kind == "reverse":
                one["evidence"] = reverse(first_proof)
            elif kind == "other-check":
                one["evidence"] = reverse(second["checks"]["AC1"])
            elif kind == "same-observed":
                two["evidence"]["observed"] = first_proof["observed"]
            elif kind == "reused-procedure":
                two["evidence"]["observed"] = one["evidence"]["check"]
            elif kind == "reused":
                two["evidence"] = one["evidence"].copy()
            else:
                two["evidence"] = reverse(one["evidence"])
            for _ in range(2):
                decisions.reverse()
                with self.subTest(kind=kind, role=decisions[0]["role"]), self.assertRaisesRegex(
                        Blocked, "reused-finding-evidence"):
                    self.verify(docs)

    def test_even_resealed_reuse_of_session_dispatch_task_or_content_is_blocked(self):
        for field in ("session", "taskId", "dispatchId", "reportPath"):
            docs = example()
            sources = docs["index"]["sources"]
            value = sources["implementation"][field]
            sources["first"][field] = value
            if field == "session":
                docs["first.done"]["from"] = value.removeprefix("orca_session_id:")
            else:
                docs["first.done"]["payload"][field] = value
            if field != "reportPath":
                docs["first.report"][field] = value
            with self.subTest(field=field), self.assertRaises(Blocked):
                self.verify(docs)
        docs = example()
        for field in ("checks", "findings"):
            docs["second.report"][field] = docs["first.report"][field]
        with self.assertRaisesRegex(Blocked, "non-independent-review"):
            self.verify(docs)

    def test_version_round_and_independence_are_checked_even_for_matching_hashes(self):
        for role in ("index", "implementation.report", "first.report", "second.report", "decision"):
            for key in TARGET:
                docs = example()
                docs[role]["subject"][key] = True if key == "version" else "other"
                with self.subTest(role=role, key=key), self.assertRaises(Blocked):
                    self.verify(docs)
        for damage in (
            lambda d: d["index"].update(round=sha("other")),
            lambda d: d["second.report"].update(round=sha("other")),
            lambda d: d["decision"].update(round=sha("other")),
            lambda d: d["index"].update(shared_at=1700000030),
            lambda d: d["index"]["sources"]["first"].update(opened_at=1700000010),
            lambda d: d["first.report"].update(at=1700000081),
            lambda d: d["second.report"].update(phase="shared"),
            lambda d: d["first.report"]["checks"].pop("AC2"),
            lambda d: d["first.report"]["checks"]["AC3"].update(observed=""),
            lambda d: d["first.report"]["checks"]["AC1"].update(result="unknown"),
            lambda d: d["first.report"]["checks"]["AC2"].update(result="clear"),
            lambda d: d["first.report"].update(findings=[]),
            lambda d: d["decision"]["resolutions"][0].update(
                evidence=d["first.report"]["findings"][0]["evidence"]),
            lambda d: d["decision"].update(at=1700000079),
            lambda d: d["decision"].update(verdict="fix"),
            lambda d: d["decision"].update(resolutions=[]),
            lambda d: d["decision"]["resolutions"].append(d["decision"]["resolutions"][0]),
            lambda d: d["decision"]["resolutions"][0].update(finding="another"),
            lambda d: d["decision"]["resolutions"][0].update(decision="fixed"),
            lambda d: d["decision"]["resolutions"][0].update(rechecked_at=1700000079),
            lambda d: d["decision"]["resolutions"][0].update(evidence={"ok": True}),
        ):
            docs = example()
            damage(docs)
            with self.subTest(line=damage.__code__.co_firstlineno), self.assertRaises(Blocked):
                self.verify(docs)
