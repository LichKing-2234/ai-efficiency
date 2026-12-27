"""Synthetic owner handoff -> transient enrollment -> real P0 init. Never run a native provider."""
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 2)]
import test_cli
import test_handoff
import test_once
from delivery.common import Blocked, fingerprint as h, sha256
from delivery import private_field
from delivery.flow import frame, raw_file, wire
from delivery.private_order import folder
from intake import commission, issuer, keeper, monitor, oneshot, origin, seed, transient
from intake.sources import POLICY


class SyntheticChain:
    def chain(self, *, goal=None):
        # Providers and process identity/transport are doubles. The grant is invalid.
        # Receipt handling, P1 compilation, reconstruction and the P0 bootstrap use actual code.
        test = test_cli.CommandTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        case, hst = test.case, test.hst
        mail = test_handoff.Mail()
        if goal is not None:
            mail.route["orca"] = hst.approved["binaries"]["orca"]
        case.activate(patch.object(origin, "invoke", side_effect=mail.invoke))
        hst.native = mail
        hst.proof = mail.resolve()
        hst.key = hst.proof["key"]
        hst.order = case.home / "r"
        hst.scope = h(mail.route)
        hst.approved.update(owner_decision=issuer.mandate(hst.proof), scope=hst.scope)
        if goal is not None:
            hst.approved.update(goal=goal)
        hst.peers["inspector"].observer.scope = hst.scope
        hst.data = hst.observed()
        del hst.approved["signer"]
        device = test_once.DummyDevice(case.home.parent, case.activate)
        paths = dict(hst.archives, home=case.home, exchange=folder(case.home.parent / "exchange"))
        members = {name: client.client for name, client in hst.clients.items()}
        authority = h(["synthetic preapproval", hst.approved])
        for role, port in hst.clients.items():
            port.scope = port.client["scope"] = hst.scope
            # The five authenticated endpoints are simulated separately in the same interpreter.
            comm = object.__new__(commission.Commission)
            comm.root, comm.paths, comm.visible = case.original, paths, set(paths)
            comm.pin = case.pin
            comm.proof, comm.storage = hst.proof, port.storage
            comm.role, comm.key, comm.subjects, comm.scope = role, hst.key, port.subjects, hst.scope
            comm.policy, comm.binding, comm.members = hst.approved, hst.approved["binding"], members
            comm.authority, comm.evidence = authority, h("simulated access only")
            comm.local_role = lambda who, actual=role: self.assertEqual(who, actual)
            comm.recheck = Mock(return_value=None)
            comm.authenticate = Mock(return_value=None)
            port.commission = comm
            port.signers = paths["exchange"] / POLICY
            port.public_anchor = lambda name: (paths["exchange"] / name, raw_file(paths["exchange"] / name))
            port.keys[POLICY] = sha256(test_once.FAKE)
        mon, signer = (hst.clients[r].commission for r in ("monitor", POLICY))
        case.custodian.hold(mon, hst.proof)

        def placements(_self, permit, workers):
            self.assertEqual(permit["origin"], hst.proof)
            return hst.fact(case.original, "native", "")["workers"]

        case.activate(patch.object(monitor.Monitor, "read_workspaces", placements))
        def reserve(request, *, original):
            return transient.enrollment(signer, request, original=original)

        @contextmanager
        def connect(args):
            self.assertTrue(args.once)
            self.assertEqual(args.home, case.home)
            for port in hst.clients.values():
                port.commission.action = args.action
            ready = transient.provision(mon, args.action, reserve)
            for port in hst.clients.values():
                port.registration = ready["request"]["registration"]
            yield hst.clients["coordinator"]

        def cage(comm, role, argv):
            self.assertIs(comm, hst.clients["coordinator"].commission)
            self.assertEqual(role, "coordinator")
            return argv  # do not apply any profile, even to a test process

        case.activate(patch.object(oneshot, "connect", side_effect=connect))
        case.activate(patch.object(oneshot, "fact", side_effect=lambda r, k, _: {
            "roles": dict(paths=dict(home=str(case.home))), "policy": hst.approved}[k]))
        case.activate(patch.object(oneshot, "coordinator", return_value=h("synthetic coordinator")))
        case.activate(patch.object(oneshot, "cage", side_effect=cage))
        first, second = Mock(wraps=private_field.read_intake), Mock(wraps=private_field.verify_intake)
        case.activate(patch.object(private_field, "read_intake", first))
        case.activate(patch.object(private_field, "verify_intake", second))
        return test, mail, device, paths, first, second


@unittest.skipUnless(seed.contract(), "requires the public controller with passive notification evidence")
class OnceChain(SyntheticChain, unittest.TestCase):
    def test_inventory_read_cannot_outlive_the_first_enrollment_window(self):
        test, _, _, paths, _, _ = self.chain()
        monitor = test.hst.clients["monitor"].commission
        monitor.action = "prepare"
        invoke = Mock(side_effect=AssertionError("unexpected enrollment"))
        with patch.object(transient.goal_link.goal, "now_ms", return_value=41) as clock:
            def finish_read(source):
                self.assertEqual(source, monitor.pin["source"])
                clock.return_value = 42

            def launch(*args):
                sys.audit("subprocess.Popen", "synthetic git", [], None, None)
                self.fail("started another inventory command after expiry")

            with patch.object(private_field, "check_source", side_effect=finish_read) as read, \
                    patch.object(private_field, "git", side_effect=launch), \
                    self.assertRaisesRegex(Blocked, "stale-goal-checkpoint"):
                transient.provision(monitor, "prepare", invoke, next_at=42)
            read.assert_called_once()
        invoke.assert_not_called()
        self.assertFalse((paths["monitor"] / ("enroll-" + monitor.key[7:])).exists())

    def test_nine_originals_must_pass_before_enrollment(self):
        test, _, device, paths, first, second = self.chain()
        case, hst = test.case, test.hst
        args = [str(seed.ENTRY), "foreground", "--mode", "prepare", "--trust", str(case.trust)]
        settings, refs = case.recipe["settings"], case.recipe["references"]
        self.assertEqual(len(refs), 9)
        self.assertNotIn("plan.json", refs)
        self.assertNotIn("requirement.json", refs)

        def refused(reason):
            code, raw = test_cli.invoke(args)
            self.assertEqual((code, frame(raw)["reason"]), (1, reason))
            for side in ("monitor", POLICY):
                self.assertFalse((paths[side] / ("enroll-" + hst.key[7:])).exists())
            self.assertFalse(hst.order.exists())
            self.assertFalse(device.calls or hst.argv)
            first.assert_not_called()
            second.assert_not_called()

        ops = settings["operations"]
        for edit in (dict(program=h("other-program")), dict(controls=ops["controls"][::-1]),
                     dict(restore=True), dict(save=0), dict(switch=2)):
            with self.subTest(edit=edit), patch.dict(ops, edit):
                refused("wrong-directory-permissions")
        with patch.dict(settings["bounds"]["ceilings"]["candidate"], bytes=1):
            refused("unbacked-candidate-limit")
        with patch.dict(settings["bounds"]["manifests"], previous="{}"):
            refused("wrong-volume-origin")
        with patch.dict(settings):
            del settings["operations"]
            refused("invalid-fields")

        for edit, reason in (("old", "invalid-fields"), ("swap", "wrong-directory-items"),
                             ("program", "unbound-business-selection"), ("red", "unsupported-baseline-read"),
                             ("equal", "indistinguishable-business-baseline"),
                             ("actor", "unbound-record-only"), ("malformed", "invalid-field-intake")):
            oracle = frame(case.blobs["field-" + refs["oracle.json"][7:]])
            if edit == "old":
                del oracle["directory"], oracle["selection"]
            elif edit == "swap":
                rows = oracle["directory"]["mapping"]
                rows[0], rows[1] = rows[1], rows[0]
            elif edit == "program":
                oracle["selection"]["program"] = h("foreign")
            elif edit == "red":
                row = oracle["bindings"]["candidate"][28]
                oracle["red"].update(case=row["case"], step=row["step"])
            elif edit == "equal":
                oracle["selection"]["red"] = oracle["selection"]["steps"][1]
                oracle["red"]["defect"] = oracle["cases"][1]["steps"][0]["expect"]
            elif edit == "actor":
                oracle["inspector"] = settings["field_actors"]["measure"]
            else:
                oracle["directory"]["originals"] = None
            body = wire(oracle)
            with self.subTest(edit=edit), patch.dict(refs, {"oracle.json": sha256(body)}), \
                    patch.dict(case.blobs, {"field-" + sha256(body)[7:]: body}):
                refused(reason)

    def test_transient_holder_from_actual_handoff_parser_to_public_controller(self):
        test, mail, device, paths, first, second = self.chain()
        case, hst = test.case, test.hst
        args = [str(seed.ENTRY), "foreground", "--mode", "accept", "--trust", str(case.trust)]
        # A bad projection cannot spend this original. Restore the held input
        # and enter through the exact same foreground invocation.
        with patch.dict(case.recipe["settings"]["operations"], save=2):
            code, raw = test_cli.invoke(args)
            self.assertEqual((code, frame(raw)["reason"]), (1, "wrong-directory-permissions"))
            self.assertFalse(device.calls or hst.argv or hst.order.exists())
        for _ in range(2):
            code, raw = test_cli.invoke(args)
            self.assertEqual((code, frame(raw)["reason"]), (1, "controller-stopped"))
            self.assertNotIn(mail.row["id"].encode(), raw)
        self.assertEqual(len(hst.argv), 1)
        first.assert_called_once()
        second.assert_called_once()
        self.assertEqual(first.call_args, second.call_args)
        self.assertFalse(first.call_args.args)
        kw = first.call_args.kwargs
        self.assertEqual(set(kw), {"root", "repo", "source", "references", "originals"})
        self.assertEqual(len(kw["references"]), 10)
        self.assertEqual(kw["references"], {k: sha256(v) for k, v in kw["originals"].items()})
        self.assertEqual(set(kw["references"]) - set(case.recipe["references"]), {"plan.json"})
        plan, oracle = (frame(kw["originals"][k + ".json"]) for k in ("plan", "oracle"))
        for key in ("bounds", "operations"):
            self.assertEqual(plan[key], case.recipe["settings"][key])
        self.assertEqual(plan["order"]["authority"], hst.clients["coordinator"].keys[POLICY])
        self.assertTrue({"field", "requirement", "red"}.isdisjoint(plan["control"]))
        field = frame(raw_file(hst.order / "field.json"))
        freeze = field["prepare"]["freeze"]
        self.assertEqual(freeze["references"], kw["references"])
        self.assertEqual(freeze["bounds"], h(plan["bounds"]))
        self.assertEqual(freeze["operations"], plan["operations"])
        self.assertEqual(freeze["directory"]["program"], oracle["selection"]["program"])
        self.assertEqual(freeze["directory"]["mapping"], oracle["directory"]["mapping"])
        self.assertEqual(len(freeze["retention"]), 216)
        self.assertEqual(freeze["retention"][1], dict(candidate=oracle["selection"]["steps"][1]["record_only"],
                                                      red=oracle["selection"]["red"]["record_only"]))
        self.assertNotIn("selection", freeze)
        self.assertEqual(field["bindings"]["red"], [oracle["bindings"]["candidate"][1]])
        self.assertEqual(field["bindings"]["red"][0]["parameters"]["number"], 2)
        self.assertEqual(frame(raw_file(hst.order / "requirement.json"))["oracle"]["cases"], oracle["cases"])
        self.assertEqual(kw["root"], hst.order)
        self.assertEqual(kw["source"], case.pin["source"])
        self.assertNotEqual(kw["repo"], case.test_repo.root)
        self.assertEqual(seed.git(kw["repo"], "rev-parse", "--symbolic-full-name", "HEAD"), b"HEAD\n")
        self.assertFalse((kw["repo"] / "deploy/intake").exists())
        self.assertEqual(hst.exits[0]["reason"], "synthetic-stop-before-first-step")
        self.assertEqual([ns for ns, _ in device.calls], [None, transient.POSSESSION, transient.GRANT])
        self.assertEqual(frame(device.calls[-1][1])["method"], "policy")
        self.assertEqual(device.calls[-1][1], raw_file(hst.order / "grant.json"))
        self.assertFalse((device.location / hst.key[7:] / "identity").exists())
        self.assertEqual(raw_file(hst.order / "grant.sig"), b"test-only-no-signature")
        rows = keeper.registry(paths["monitor"], hst.key, contents=True)["rows"]
        self.assertIn("stopped", rows)
        self.assertTrue(any(k.startswith("checkpoint-") for k in rows))
        self.assertTrue((hst.order / "ready.json").is_file())
        self.assertFalse((hst.order / "state/v1").exists())
        self.assertFalse(any((hst.order / "native/jobs").iterdir()))
        self.assertEqual(rows["open"]["registration"], hst.clients["coordinator"].registration)
        self.assertEqual(rows["field-freeze"]["references"], kw["references"])
        self.assertEqual(rows["compilation"]["recovery"], frame(raw_file(hst.order / "previous.json"))["configuration"])
        for anchor in [*kw["references"].values(), rows["compilation"]["recovery"]]:
            self.assertEqual(sha256(raw_file(paths["monitor"] / hst.key[7:] / "originals" / anchor[7:])), anchor)
