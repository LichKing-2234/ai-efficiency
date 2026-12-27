"""P0 journal and role I/O examples in a private synthetic directory. No native worker or socket."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
from delivery.common import Blocked, canonical, fingerprint as h, sha256
from delivery.flow import raw_file, wire
from delivery.journal import locked
from delivery.private_order import folder, put
from intake import oneshot, role_io
from samples import CALLER, workers


class RoleIOTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = folder(base / "order")
        self.vault = folder(base / "archive")
        self.path = folder(self.root / "native")
        self.role = "first"
        self.actor = CALLER.replace("300", "600")
        self.order = dict(control=dict(coordinator=CALLER, workers=workers()))
        who = self.order["control"]["workers"][self.role]
        who["worktree"] = "example::" + str(folder(base / "review"))
        self.action = dict(action="review-first")
        self.key = h(self.action)
        self.job = folder(folder(self.path / "jobs") / self.key[7:])
        self.target = self.job / "first.report.json"
        self.query = dict(session=self.actor, checkout=who["worktree"].split("::", 1)[1],
                          request=self.key, action="input")
        grant = wire(dict(expires_at=int(time.time()) + 100))
        put(self.root / "grant.json", grant)
        proof = self.proof = dict(session=self.actor, task="task_demo", dispatch="ctx_demo",
                                  instance=who["instance"], worktree=who["worktree"], opened=int(time.time()) - 1,
                                  runtime=dict(source="admitted", model=who["model"], effort=who["effort"]))
        name, self.operation = h("order"), h("operation")
        data = dict(order=name, request=self.key, operation=self.operation, reportPath=str(self.target))
        self.spec = b"Only this review.\n" + canonical(data)
        opening = dict(order=name, grant=sha256(grant))
        approval = dict(request=self.key, actor=h(self.role))
        with locked(self.path / "authority", create=True) as log:
            log.append("open", opening)
            log.append("approved", dict(request=self.key, approval=approval))
        with locked(self.path / "executor", create=True) as log:
            log.append("open", opening)
            log.append("accepted", dict(request=self.action, approval=approval,
                                        accepted=dict(request=self.key, operation=self.operation)))
            for key, raw in (("spec", self.spec), ("dispatch.json", wire(proof))):
                put(self.job / key, raw)
                log.append("retained", dict(request=self.key, value=dict(name=key, anchor=sha256(raw))))
                if key == "spec":
                    log.append("issued", dict(request=self.key, value="dispatch"))
        self.comm = Mock(key=h("synthetic only"), action="accept")
        self.slot = folder(self.vault / self.comm.key[7:])
        self.rows = dict(launch={}, inputs={"flow.json": name, "grant.json": sha256(grant)})
        self.mon = SimpleNamespace(ports=SimpleNamespace(commission=self.comm, current=Mock()),
            vault=self.vault, order=Mock(return_value=(self.root, self.order)),
            enrolled=Mock(return_value=(dict(rows=self.rows), dict(origin={"key": self.comm.key}))))
        self.report = dict(request=self.key, session=self.actor, taskId=proof["task"], dispatchId=proof["dispatch"],
                           at=int(time.time()), verification="offline only")

    def read(self, role=None, **change):
        return role_io.current(self.mon, role or self.role, dict(self.query, **change))

    def serve(self, items):
        sent = []
        with patch.object(role_io, "peer_pid", return_value=77), \
                patch.object(oneshot, "receive", side_effect=items), \
                patch.object(oneshot, "send", side_effect=lambda link, data: sent.append(data)):
            role_io.serve(self.mon, self.role, Mock())
        return sent

    def test_only_the_current_worktree_session_and_admitted_role(self):
        self.assertEqual(self.read(), (self.spec, self.proof, self.target))
        self.assertEqual(self.serve([self.query]), [dict(spec=self.spec.decode())])
        for change in (dict(role="second"), dict(session=CALLER), dict(request=h("previous")),
                       dict(checkout="/elsewhere"), dict(role="authority")):
            with self.assertRaises(Blocked):
                self.read(**change)
        self.comm.action = "status"
        with self.assertRaises(Blocked):
            self.read()
        self.comm.action = "accept"
        with patch.dict(self.rows, stopped={}), self.assertRaises(Blocked):
            self.read()
        with self.assertRaises(Blocked):
            self.serve([dict(self.query, command="extra")])

    def test_mismatched_model_and_missing_original_are_refusals(self):
        with patch.dict(self.proof["runtime"], source="configured"), self.assertRaises(Blocked):
            role_io.identity(self.role, self.order["control"], self.query, self.proof)
        with patch.dict(self.order["control"]["workers"][self.role], instance=h("another")), \
                self.assertRaises(Blocked):
            self.read()
        (self.job / "spec").write_bytes(b"tampered")
        with self.assertRaises(Blocked):
            self.read()

    def test_completed_or_foreign_assignment_cannot_access_prior_worker_input(self):
        with locked(self.path / "executor") as log:
            log.append("terminal", dict(request=self.key))
        with self.assertRaises(Blocked):
            self.read()

    def test_write_fence_and_exact_original_only_after_an_unknown_reply(self):
        query = dict(self.query, action="report")
        raw = wire(self.report)
        intent = self.slot / ("report-" + self.key[7:])
        for change in (dict(session=CALLER), dict(request=h("other")), dict(dispatchId="ctx_other"),
                       dict(taskId="task_other"), dict(at=int(time.time())+120)):
            with self.assertRaises(Blocked):
                self.serve([query, dict(body=wire(dict(self.report, **change)).decode())])
            self.assertFalse(intent.exists())
        self.assertFalse(self.target.exists())

        def writer():
            yield query
            yield dict(body=raw.decode())
            self.assertTrue(intent.exists())
            put(self.target, raw, exclusive=True)  # synthetic worker's one permitted write
            raise Blocked("lost-ack")
        with self.assertRaisesRegex(Blocked, "lost-ack"):
            self.serve(writer())
        original = self.serve([query, dict(body=raw.decode())])
        self.assertTrue(original[0]["original"])
        self.assertEqual(original[-1], dict(original=sha256(raw)))
        self.assertFalse(any("reserved" in row for row in original))
        with self.assertRaises(Blocked):
            self.serve([query, dict(body=wire(dict(self.report, verification="replace")).decode())])
        self.assertEqual(raw_file(self.target), raw)
