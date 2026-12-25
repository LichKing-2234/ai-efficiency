"""One synthetic source stream behind the real write-once store, collector and reducers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_isolated as unit
import test_delivery_isolated_directory as sample
from test_delivery_isolated_observations import Stream, SITE, VERSION, raw, ui
from test_delivery_isolated_catalog import model
from delivery.acceptance import Progress
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from isolated import actions, business, directory, field, policy, preparation, store
from test_delivery_isolated_business import (InspectedStream, browse_packet, controlled_frames, controlled_packet,
                                             controlled_reply, definition, geometry, inspected_frames, loading_frame,
                                             member_frame, move_target, synthetic_entry)


def activation(issue):
    class EnterStream(Stream):
        def dom(self, target, kind="click", key=None, **options):
            super().dom(target, kind, key, **options)
            if key != "Enter" or getattr(self, "added", False):
                return
            if issue == "pager" and not getattr(self, "opening", False):
                self.opening = True
                return
            self.added = True
            press = self.rows[-1]
            if issue in ("both", "unnamed", "press"):
                press["target"] = None
            if issue == "repeat-key":
                super().dom(target, "keydown", "Enter")
            super().dom(target)
            click = self.rows[-1]
            click["detail"] = 0
            if issue in ("both", "unnamed", "click"):
                click["target"] = None
            if issue in ("both", "tag"):
                click["tag"] = "A"
            elif issue == "pager":
                for row in (press, click):
                    row.update(target=ui.PICKER+"pagination", next=True, node=3)
            elif issue == "missing-tag":
                press["tag"] = click["tag"] = None
            elif issue == "pointer":
                click["pointer"] = "mouse"
            elif issue == "count":
                click["detail"] = 1
            elif issue == "untrusted":
                click["trusted"] = False
            elif issue == "other":
                click["target"] = ui.PICKER+"search"
            elif issue == "node":
                click["node"] += 1
            elif issue == "missing":
                del press["node"]
            elif issue == "repeat-click":
                super().dom(target)
                self.rows[-1]["detail"] = 0
            elif issue == "role":
                click["role"] = "link"
            elif issue == "earlier":
                click["at_us"] = press["at_us"] - 1
    return EnterStream


class Reopen(unit.Offline):
    """No authority, Git, controller, process, socket or browser. The order and machine edges are doubles."""

    def setUp(self):
        super().setUp()
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.rows, source, ops = sample.sample()
        self.freeze = dict(directory=directory.bind(source, self.rows), operations=ops,
                           retention=[None, dict(red=None, candidate=None)] + [None] * (len(self.rows)-2),
                           inspector=fingerprint("inspector"))
        self.actor = fingerprint("actor")
        self.instance = dict(id=SITE+"-candidate", resources=dict(probe=dict(id="sample")))
        self.audit = dict(database=dict(writes=[], active=True, rows=model()["all"]),
                          ingress=[dict(event="open", site=SITE, slot="candidate", at_ns=1)])
        self.calls, self.originals = [], {}
        self.damage = False
        self.interpret = None
        self.amend_frame = None
        owner = self
        prior = store.Facts.prior

        def previous(facts, operation):
            if operation in (["provision"], ["build"]):
                return dict(preflight=dict(inventory={}), inputs=dict(builder="example"))
            return prior(facts, operation)

        class Local(actions.Station):
            def __init__(self, context, facts, slot):
                self.ctx, self.facts, self.id = context, facts, facts.key
                self.s = dict(local=context.site["local"], slot=slot, adapter=fingerprint("sample"),
                              executors=dict(candidate=context.args["executor"]))
                self.machine = SimpleNamespace(run_probe=owner.probe)

            def active(self, **kwargs):
                pass

            def runtime(self, instance, proof):
                return dict(instance=fingerprint(instance), **VERSION)

            def capacity(self):
                return {}

        for mocked in (patch.object(field, "Scope", lambda job: job.ctx), patch.object(field, "permit"),
                       patch.object(field, "assigned", return_value=self.instance), patch.object(field, "Station", Local),
                       patch.object(field, "created", return_value=dict(instance=self.instance)),
                       patch.object(field, "inspection", return_value={}), patch.object(field, "previous", return_value={}),
                       patch.object(field, "unaffected", return_value={}), patch.object(preparation, "resume"),
                       patch.object(store.Facts, "prior", previous)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def probe(self, holder, script, command, *args):
        if command == "read-audit":
            return self.audit
        key = args[0]
        if command == "original":
            value = self.originals[key]
            return dict(raw=value.decode(), sha=sha256(value))
        self.assertNotIn(key, self.originals)
        if command == "witness":
            point = args[1]
            stamp = 1 if point == "before" else 10**12+1
            value = canonical(dict(point=point, at_ns=stamp, started_ns=stamp, key=key, data=self.audit))
            self.originals[key] = value
            return sha256(value)
        params = decode(args[1].encode())
        self.assertEqual(script, actions.probe_source(command, params))
        self.calls.append(params["number"])
        stream = Stream(params["number"], key=key)
        self.assertEqual(stream.probe, command)
        if self.damage:
            stream.replace("principal", role="user")
        if self.interpret and params["number"] == 2:
            self.interpret(stream)
        if self.amend_frame:
            self.amend_frame(stream)
        if params["number"] == 210:
            if self.misroute:
                stream.replace("refresh", path="/admin/users")
            put, = [r for r in stream.rows if r.get("method") == "PUT"]
            self.audit["ingress"].extend([
                dict(event="attempt", method="PUT", target="approvers", at_ns=2),
                dict(event="dispatch", key=key, payload=sha256(put["body"].encode()), at_ns=3)])
            self.audit["database"].update(writes=[[1, 2, "INSERT"]], rows=stream.db["all"])
        self.originals[key] = raw(stream.rows)
        return stream.result

    def job(self, n):
        item = next(x for x in self.rows if x["parameters"]["number"] == n)
        scope = dict(anchor=fingerprint("anchor"))
        args = dict(case=item["case"], step=item["step"], instance=self.instance["id"],
                    mode="write" if n in (12, 210) else "read", token=fingerprint(["token", n]),
                    executor=policy.executor(fingerprint("sample"), "candidate", self.rows),
                    assignment=fingerprint(["assignment", n]))
        job = SimpleNamespace(root=self.root, accepted=dict(request=fingerprint(n), operation=fingerprint(["sample", n]),
             actor=self.actor, approval=fingerprint("example")), request=dict(scope=scope, arguments=args, action="measure"))
        job.ctx = SimpleNamespace(action="measure", job=job, args=args, scope=scope, plan=dict(freeze=self.freeze),
            baseline={}, site=dict(local=dict(name=SITE)), bindings=dict(candidate=self.rows),
            base=dict(limits=dict(evidence=8*1024**2)), policy=dict(expires_at=10**12),
            flow=dict(control=dict(field_actors=dict(measure=self.actor))))
        return job

    def test_entry_original_wait_verify_do_not_measure_again(self):
        for n in (1, 2):
            job = self.job(n)
            response = field.perform(job)
            self.assertEqual(response["data"].get("outcome"), "observed", response["data"])
            facts = store.Facts(self.root, job.accepted["request"]).load()
            self.assertEqual(facts.get("directory-step")["number"], n)
            self.assertEqual(facts.get("measurement-proof")["directory-step"], facts.index["directory-step"])
            field.wait(job, 1)
            self.assertEqual(field.original(job), response)
            self.assertEqual(field.verify(job), response)
            with self.assertRaises(Blocked):
                field.perform(job)
        self.assertIn("driver-exit", facts.get("measurement-proof"))
        self.originals[job.accepted["request"][7:]] += b" "
        with self.assertRaisesRegex(Blocked, "changed-isolated-measurement"):
            field.verify(job)
        self.assertEqual(self.calls, [1, 2])

    def save(self, misroute):
        self.misroute = misroute
        job = self.job(210)
        # Only the previous 215 step prerequisites are test-owned here.
        with patch.object(field, "directory_step", return_value=dict(number=210)):
            out = field.perform(job)
            facts = store.Facts(self.root, job.accepted["request"]).load()
            field.wait(job, 1)
            self.assertEqual(field.original(job), out)
            self.assertEqual(field.verify(job), out)
            with self.assertRaises(Blocked):
                field.perform(job)
        self.assertEqual(self.calls, [210])
        self.assertEqual(len(self.audit["ingress"]), 3)
        self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
        return out, facts

    def test_refresh_route_is_unique_and_bound_on_first_and_reopen(self):
        out, facts = self.save(True)
        self.assertEqual(out["outcome"], "unknown", out["data"])
        self.assertNotIn("measurement-proof", facts.index)
        self.assertEqual(out["data"]["reason"], "wrong-directory-refresh")

    def supplement(self, issue):
        def amend(stream):
            frame = stream.row("view")["state"]
            trigger = issue == "expanded"
            name = ui.TRIGGER if trigger else ui.PICKER+"option-"+stream.cat.dept(1)
            label = stream.cat.path(1)
            if trigger:
                frame["open"] = "true"
            else:
                frame["signals"]["options"] = [[name, issue != "hidden", label]]
            if issue != "missing":
                if not trigger:
                    frame["options"] = [label]
                visibility = "hidden" if issue in ("opposite", "hidden") else "visible"
                frame["boxes"] = [[name, False, 10, 10, 20, 20]]
                frame["surfaces"] = [[name, visibility, True, None]]
                frame["signals"]["details"] = [[name, "button" if trigger else "option",
                    None, None, "false" if trigger else None, 20, 20, 20, 20,
                    geometry(frame["boxes"][0], None if trigger else 0)]]
            stream.reanchor()
        self.amend_frame = amend
        job = self.job(211)
        with patch.object(field, "directory_step", return_value=dict(number=211)):
            out = field.perform(job)
            facts = store.Facts(self.root, job.accepted["request"]).load()
            field.wait(job, 1)
            self.assertEqual(field.original(job), out)
            self.assertEqual(field.verify(job), out)
            with self.assertRaises(Blocked):
                field.perform(job)
        self.assertEqual(self.calls, [211])
        self.assertEqual(self.audit["database"]["writes"], [])
        self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
        if issue in ("hidden", "visible"):
            self.assertEqual(out["data"].get("outcome"), "observed", out["data"])
            self.assertEqual(out["data"]["actual"], facts.get("business")["actual"])
            self.assertIn("measurement-proof", facts.index)
        else:
            self.assertEqual(out["outcome"], "unknown", out["data"])
            self.assertFalse({"measurement-proof", "business"} & facts.index.keys())

    def test_missing_visible_option_box_is_never_creditable(self):
        self.supplement("missing")

    def test_opposite_visibility_is_never_creditable(self):
        self.supplement("opposite")

    def test_conflicting_trigger_is_never_creditable(self):
        self.supplement("expanded")

    def test_actual_hidden_option_is_a_measured_product_state(self):
        self.supplement("hidden")

    def test_same_frame_visible_option_can_be_reopened(self):
        self.supplement("visible")

    def test_enter_activation_must_identify_one_real_target_on_first_and_reopen(self):
        for issue in ("matched", "pager", "both", "unnamed", "press", "click", "tag", "role", "other",
                      "missing", "missing-tag", "node", "repeat-key", "repeat-click", "earlier",
                      "count", "pointer", "untrusted"):
            with self.subTest(issue=issue), TemporaryDirectory() as scratch, \
                    patch(__name__+".Stream", activation(issue)), \
                    patch.object(field, "directory_step", return_value=dict(number=213)):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}
                job = self.job(213)
                reply = field.perform(job)
                facts = store.Facts(self.root, job.accepted["request"]).load()
                field.wait(job, 1)
                self.assertEqual(field.original(job), reply)
                self.assertEqual(field.verify(job), reply)
                with self.assertRaises(Blocked):
                    field.perform(job)
                self.assertEqual(self.calls, [213])
                self.assertEqual(self.audit["database"]["writes"], [])
                self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
                if issue in ("matched", "pager"):
                    self.assertEqual(reply["data"].get("outcome"), "observed", reply)
                    self.assertEqual(facts.get("business")["actual"], reply["data"]["actual"])
                    self.assertIn("measurement-proof", facts.index)
                else:
                    self.assertEqual(reply["outcome"], "unknown", reply)
                    self.assertFalse({"measurement-proof", "business"} & facts.index.keys())

    def test_loading_and_member_originals_reopen_without_new_measurement(self):
        for n, issue in ((13, "loading"), (14, "missing"), (23, "wrong-index"),
                         (25, "hidden"), (25, "contradiction"), (25, "usable")):
            with self.subTest(n=n, issue=issue), TemporaryDirectory() as scratch, \
                    patch.object(field, "directory_step", return_value=dict(number=n)):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}

                def amend(s):
                    if n == 25:
                        frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["name"] == "approver")
                        member_frame(s, frame, shown=issue == "usable", hit=issue == "usable")
                        if issue == "contradiction":
                            frame["signals"]["members"][0][1] = True
                    else:
                        frame = next(e["state"] for e in s.rows if e.get("point") == "issued")
                        loading_frame(frame)
                        if issue == "missing":
                            del frame["signals"]["loading"]
                        if issue == "wrong-index":
                            frame["signals"]["loading"] = [1]
                    s.reanchor()

                self.amend_frame = amend
                job = self.job(n)
                reply = field.perform(job)
                facts = store.Facts(self.root, job.accepted["request"]).load()
                field.wait(job, 1)
                self.assertEqual(field.original(job), reply)
                self.assertEqual(field.verify(job), reply)
                with self.assertRaises(Blocked):
                    field.perform(job)
                self.assertEqual(self.calls, [n])
                self.assertEqual(self.audit["database"]["writes"], [])
                self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
                if issue in ("missing", "wrong-index", "contradiction"):
                    self.assertEqual(reply["outcome"], "unknown", reply)
                    self.assertFalse({"measurement-proof", "business"} & facts.index.keys())
                else:
                    self.assertEqual(reply["data"].get("outcome"), "observed", reply)
                    checks = facts.get("business")["checks"]
                    if n == 25:
                        self.assertIs(checks["view/3:approver.choices"], issue == "usable")
                    else:
                        self.assertEqual(checks["change/release-1.loading"], "on-off")

    def test_precommitted_cross_frame_and_usable_sets_match_the_same_original_on_reopen(self):
        for n, issue in ((13, "plain"), (14, "stale"), (13, "missing"), (30, "plain"),
                         (39, "plain"), (30, "covered"), (39, "covered"), (39, "conflict"),
                         (30, "retained"), (39, "retained"), (39, "missing-hit"),
                         (13, "zero"), (14, "outside"), (13, "restore"), (13, "move"), (14, "partial"),
                         (13, "bounds"), (14, "lost-history"), (48, "inspected"), (183, "inspected"),
                         (48, "cross-release"), (48, "wrong-focus"), (48, "wheel-input")):
            with self.subTest(n=n, issue=issue), TemporaryDirectory() as scratch, \
                    patch.object(field, "directory_step", return_value=dict(number=n)), \
                    patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}
                job = self.job(n)
                step = self.rows[n-1]
                d = business.definition_for(job.ctx.plan, step["probe"], step["parameters"])
                spec = (browse_packet(d, "direct" if n == 13 and issue != "missing" else "window") if n in (13, 14)
                        else controlled_packet(d, compare_hits=issue not in ("retained", "missing-hit")))
                spec["record_only"]["inspector"] = self.freeze["inspector"]
                self.freeze["retention"][n-1] = spec["record_only"]
                expected = business.expectation(definition=d, predicates=spec)

                def amend(s):
                    frames = inspected_frames(s) if n in (48, 183) else controlled_frames(s)
                    if issue in ("zero", "outside", "move", "partial"):
                        move_target(frames["view:deliver"], issue)
                    elif issue == "restore":
                        move_target(frames["release-0"], "outside")
                    elif issue == "bounds":
                        frames["view:deliver"]["boxes"][0][4] = 0
                    elif issue == "lost-history":
                        del frames["view:deliver"]["signals"]["watch"]
                    elif issue == "cross-release":
                        s.row("panel")["origin"] -= 1
                    elif issue == "wrong-focus":
                        s.row("panel")["state"]["signals"]["panel"]["focus"] = "body"
                    elif issue == "wheel-input":
                        next(e for e in s.rows if e.get("input_type") == "wheel")["delta"] *= -1
                    elif issue == "stale":
                        loading_frame(frames["release-0"])
                    elif issue == "missing":
                        del frames["release-1"]["signals"]["loading"]
                    elif issue in ("covered", "retained"):
                        frames["release-1"]["surfaces"][0][2] = False
                    elif issue == "missing-hit":
                        frames["release-1"]["surfaces"][0][2] = None
                    elif issue == "conflict":
                        frames["release-1"]["surfaces"][0][0] = ui.APPROVER+"option-3"
                    s.reanchor()

                self.amend_frame = amend
                with patch(__name__+".Stream", InspectedStream if n in (48, 183) else Stream):
                    reply = field.perform(job)
                facts = store.Facts(self.root, job.accepted["request"]).load()
                field.wait(job, 1)
                self.assertEqual(reply, field.original(job))
                self.assertEqual(reply, field.verify(job))
                with self.assertRaises(Blocked):
                    field.perform(job)
                self.assertEqual(self.calls, [n])
                self.assertEqual(self.audit["database"]["writes"], [])
                self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
                if issue in ("missing", "conflict", "missing-hit", "bounds", "lost-history",
                             "cross-release", "wrong-focus", "wheel-input"):
                    self.assertEqual(reply["outcome"], "unknown")
                    self.assertFalse({"measurement-proof", "business"} & facts.index.keys())
                    continue
                self.assertEqual(reply["data"]["outcome"], "observed")
                inspection = business.judge(definition=d, predicates=spec, frozen=expected, key=facts.key[7:],
                                            raw=facts.raw("events"), result=facts.get("response"), site=SITE)
                self.assertEqual(inspection["actual"], reply["data"]["actual"])
                self.assertIs(inspection["matched"], issue in ("plain", "retained", "move", "partial", "inspected"))
                if issue in ("zero", "outside", "restore", "move", "partial"):
                    self.assertIs(inspection["checks"]["window/latest.visible"], issue not in ("zero", "outside"))
                    self.assertIs(inspection["checks"]["window/obsolete.unaffected"], issue in ("move", "partial"))
                self.assertEqual(inspection["checks"], facts.get("business")["checks"])
                if issue == "covered":
                    self.assertEqual(inspection["differences"], ["presentation/release-1.available"])
                if issue == "retained":
                    self.assertEqual(inspection["recorded"]["presentation/release-1.available"], "empty")
                    self.assertEqual(inspection["checks"]["presentation/release-1.choices"], "current")
                if issue == "stale":
                    self.assertEqual(inspection["differences"], ["window/obsolete.unaffected"])

    def test_removed_scope_never_reclassifies_a_measured_key_on_reopen(self):
        spec = synthetic_entry()
        scope = dict(binding=spec["binding"], inspector=self.freeze["inspector"],
                     basis=fingerprint("prior-synthetic-scope"), relations=["entry.expanded"])
        self.freeze["retention"][1]["candidate"] = spec["record_only"] = scope
        del spec["checks"]["entry.expanded"]
        expected = business.expectation(definition=definition(2), predicates=spec)
        reply, facts, full = self.entry(None)
        self.assertNotEqual(full, expected)
        self.assertEqual(reply["data"]["actual"], expected)
        self.assertEqual(facts.get("business")["recorded"], {"entry.expanded": False})
        self.freeze["retention"][1]["candidate"] = None
        job = self.job(2)
        for read in (field.original, field.verify):
            with self.assertRaises(Blocked):
                read(job)
        self.assertEqual(self.calls, [1, 2])

    def test_approved_refresh_keeps_one_dispatch_across_reopen(self):
        out, facts = self.save(False)
        self.assertEqual(out["data"].get("outcome"), "observed", out["data"])
        self.assertIn("measurement-proof", facts.index)
        original = dict(definition=definition(210), raw=facts.raw("events"), key=facts.key[7:],
                        result=facts.get("response"), site=SITE)
        self.assertIsNone(business.observations_for(**original)["writes"])
        observed = business.observations_for(**original, facts=facts)
        self.assertEqual(observed["writes"], self.audit["ingress"][1:])
        self.assertEqual(observed["writes"][1]["key"], original["key"])
        self.assertEqual(self.calls, [210])

    def entry(self, change):
        expected = business.expectation(definition=definition(2), predicates=synthetic_entry())
        self.interpret = change
        self.assertEqual(field.perform(self.job(1))["data"]["outcome"], "observed")
        job = self.job(2)
        reply = field.perform(job)
        field.wait(job, 1)
        self.assertEqual(field.original(job), reply)
        self.assertEqual(field.verify(job), reply)
        with self.assertRaises(Blocked):
            field.perform(job)
        self.assertEqual(self.calls, [1, 2])
        return reply, store.Facts(self.root, job.accepted["request"]).load(), expected

    def test_product_difference_is_observed_then_failed_by_progress(self):
        def change(stream):
            stream.row("view")["state"]["section"] = 0
            stream.reanchor()
        result, facts, expected = self.entry(change)
        data = result["data"]
        self.assertEqual(data["outcome"], "observed")
        self.assertNotEqual(data["actual"], expected)
        self.assertEqual(data["actual"], facts.get("business")["actual"])
        self.assertEqual(facts.get("measurement-proof")["business"], facts.index["business"])
        self.assertEqual(facts.get("business")["vector"], fingerprint(facts.get("response")["vector"]))
        # Use the actual pure finish reducer. No journal, controller or signing authority.
        progress = Progress.__new__(Progress)
        progress.pending = dict(facts.get("measurement")["claim"], expect=expected)
        progress.facts, progress.spent, progress.originals = set(), set(), set()
        progress.results, progress.withheld, progress.failures = {}, 0, 0
        progress.finish(data)
        self.assertEqual((progress.failures, progress.stop["outcome"]), (1, "failed"))
        with self.assertRaises(Blocked):
            progress.finish(data)

    def test_measured_entry_matches_precompiled_value_without_reading_an_oracle(self):
        reply, facts, expected = self.entry(None)
        self.assertEqual(reply["data"]["actual"], expected)
        self.assertEqual(facts.get("business")["events"], sha256(facts.raw("events")))

    def test_missing_signal_cannot_be_supplied_by_a_summary_on_reopen(self):
        def damage(stream):
            del stream.row("view")["state"]["signals"]["details"]
            stream.reanchor()
        reply, facts, _ = self.entry(damage)
        self.assertEqual(reply["outcome"], "unknown")
        self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
        self.assertFalse({"business", "measurement-proof"} & facts.index.keys())

    def test_first_failure_seals_raw_no_success_no_following_write(self):
        self.damage = True
        job = self.job(1)
        failed = field.perform(job)
        self.assertEqual(failed["outcome"], "unknown")
        self.assertEqual(failed["data"]["reason"], "wrong-directory-actor")
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
        self.assertFalse({"measurement-proof", "counts"} & facts.index.keys())
        field.wait(job, 1)
        self.assertEqual(field.original(job), failed)
        self.assertEqual(field.verify(job), failed)
        with self.assertRaises(Blocked):
            field.perform(job)
        for n in (2, 12, 210):
            missing = self.job(n)
            self.assertEqual(field.perform(missing)["outcome"], "unknown")
            self.assertNotIn("measurement-proof", store.Facts(self.root, missing.accepted["request"]).load().index)
        self.assertEqual(self.calls, [1])
