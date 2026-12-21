"""Synthetic protocol fixtures only. They carry no independent trust or review authority."""
import tempfile
import unittest
from pathlib import Path

from delivery_support import sha
from delivery.common import Blocked, canonical
from delivery.peers import ROLES, check_reviews, sha256

TARGET = {"version": 1, "scope": "tool", "commit": "a" * 40, "tree": "b" * 40,
          "tool": sha("tool"), "criteria": sha("criteria")}


def example(subject=TARGET):
    """Complete synthetic original shapes for the v1 documentation."""
    challenge = sha("synthetic round")
    index = {"version": 1, "round": challenge, "subject": subject.copy(), "sources": {},
             "shared_at": 1700000080}
    docs = {"index": index}
    for i, role in enumerate(ROLES, 1):
        actor = i + 10 if subject["scope"] == "application" else i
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


def seal(root, docs):
    """Stand in for an external issuer ONLY in the synthetic tests."""
    def save(key):
        path = root / (key + ".json")
        path.write_bytes(canonical(docs[key]) + b"\n")
        path.chmod(0o600)
        return sha256(path.read_bytes())

    for role, source in docs["index"]["sources"].items():
        source.update(receipt=save(role + ".done"), report=save(role + ".report"))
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

    def test_independently_sealed_originals_and_explicit_no_finding_case(self):
        self.assertEqual(self.verify(example())["resolved"], 1)
        docs = example()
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
