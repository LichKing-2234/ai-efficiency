"""One synthetic source stream behind the real write-once store, collector and reducers."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_isolated as unit
import test_delivery_isolated_directory as sample
from test_delivery_isolated_observations import MouseStream, RecheckingStream, Stream, SITE, VERSION, raw, ui
from test_delivery_isolated_catalog import model
from delivery.acceptance import Progress
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.journal import locked
from delivery.local_acceptance import LocalProgress
from isolated import actions, business, directory, evidence, field, policy, preparation, settlement, store
from test_delivery_isolated_business import (InspectedStream, browse_packet, controlled_frames, controlled_packet,
                                             controlled_reply, counted_focus, counted_notices, counted_peer, definition,
                                             empty_popup, failure_frames, geometry,
                                             inspected_frames, loading_frame, member, member_alerts, member_frame,
                                             member_source, menu_focus, move_target, notice, outer_source, popup_focus,
                                             shared_read, sibling_focus,
                                             synthetic_entry, synthetic_packet, wheel_notice)


def activation(issue):
    class EnterStream(Stream):
        def dom(self, target, kind="click", key=None, **options):
            press = super().dom(target, kind, key, **options)
            if key != "Enter" or getattr(self, "added", False):
                return
            if issue == "pager" and not getattr(self, "opening", False):
                self.opening = True
                return
            self.added = True
            if issue in ("both", "unnamed", "press"):
                press["target"] = None
            if issue == "repeat-key":
                super().dom(target, "keydown", "Enter")
            click = super().dom(target)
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
                super().dom(target)["detail"] = 0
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
        for n, issue in ((13, "loading"), (13, "unproved-source"), (14, "missing"), (23, "wrong-index"),
                         (25, "hidden"), (25, "contradiction"), (25, "usable")):
            with self.subTest(n=n, issue=issue), TemporaryDirectory() as scratch, \
                    patch.object(field, "directory_step", return_value=dict(number=n)):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}

                def amend(s):
                    if issue == "loading":
                        # The transition alone is not evidence of a complete window.
                        controlled_frames(s)["view:open"]["open"] = "true"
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
                if issue == "loading":
                    with patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
                        reply = field.perform(job)
                else:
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
                elif issue == "unproved-source":
                    self.assertEqual(reply["data"]["outcome"], "unknown")
                    self.assertIsNone(reply["data"]["actual"])
                    self.assertIn("measurement-incomplete", facts.index)
                    self.assertNotIn("measurement-proof", facts.index)
                    proof = facts.get("business")
                    self.assertIn("window/obsolete.unaffected", proof["unproven"])
                    self.assertIn("generation/1.upstream", proof["incompatible"])
                    self.assertEqual(proof["checks"]["change/release-1.loading"], "on-off")
                else:
                    self.assertEqual(reply["data"].get("outcome"), "observed", reply)
                    checks = facts.get("business")["checks"]
                    if n == 25:
                        self.assertIs(checks["view/3:approver.choices"], issue == "usable")
                    else:
                        self.assertEqual(checks["change/release-1.loading"], "on-off")
                        self.assertEqual(facts.get("business")["unproven"], [])
                        self.assertEqual(facts.get("business")["incompatible"], [])

    def test_precommitted_cross_frame_and_usable_sets_match_the_same_original_on_reopen(self):
        for n, issue in ((13, "plain"), (14, "late-loading"), (13, "missing"), (30, "plain"),
                         (39, "plain"), (30, "covered"), (39, "covered"), (39, "conflict"),
                         (30, "retained"), (39, "retained"), (39, "missing-hit"),
                         (13, "zero"), (14, "outside"), (13, "restore"), (13, "move"), (14, "partial"),
                         (13, "bounds"), (14, "lost-history"), (48, "inspected"), (183, "inspected"),
                         (48, "cross-release"), (48, "wrong-focus"), (48, "wheel-input"),
                         (48, "alias"), (183, "alias"), (48, "earlier-action")):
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
                    frames = (inspected_frames(s) if n in (48, 183) else
                              controlled_frames(s, waiting=issue != "late-loading"))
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
                    elif issue in ("alias", "earlier-action"):
                        escape = next(e for e in s.rows if e.get("key") == "Escape")
                        down = next(e for e in s.rows if e.get("input_type") == "pointerdown")
                        self.assertEqual((down["tag"], escape["tag"]), ("DIV", "INPUT"))
                        escape["node"] = (down if issue == "alias" else s.row("dom"))["node"]
                    elif issue == "late-loading":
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
                             "cross-release", "wrong-focus", "wheel-input", "alias", "earlier-action"):
                    self.assertEqual(reply["outcome"], "unknown")
                    self.assertFalse({"measurement-proof", "business"} & facts.index.keys())
                    if issue in ("alias", "earlier-action"):
                        with self.assertRaisesRegex(Blocked, "wrong-document-input-node"):
                            business.judge(definition=d, predicates=spec, frozen=expected, key=facts.key[7:],
                                           raw=facts.raw("events"), result=facts.get("response"), site=SITE)
                    continue
                inspection = business.judge(definition=d, predicates=spec, frozen=expected, key=facts.key[7:],
                                            raw=facts.raw("events"), result=facts.get("response"), site=SITE)
                if issue == "late-loading":
                    self.assertEqual(reply["data"]["outcome"], "unknown")
                    self.assertIsNone(reply["data"]["actual"])
                    self.assertEqual(inspection["differences"], ["window/obsolete.unaffected"])
                    self.assertEqual(inspection["recorded"]["window/obsolete.waiting"], "late")
                    self.assertEqual(inspection["checks"], facts.get("business")["checks"])
                    self.assertEqual(inspection["verdict"], "unknown")
                    continue
                self.assertEqual(reply["data"]["outcome"], "observed")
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

    def settle_read(self, facts, expected, reply, outcome):
        """Replay the existing pure P0 finish reducer with no live journal or permission."""
        data = reply["data"]
        claim = facts.get("measurement")["claim"]
        self.assertEqual(claim["mode"], "read")
        for replay in (False, True):
            progress = Progress.__new__(Progress)
            progress.pending = dict(claim, expect=expected)
            progress.facts, progress.originals, progress.spent = set(), set(), set()
            progress.results, progress.completed, progress.approved, progress.written = {}, {}, {}, set()
            progress.failures = progress.withheld = progress.position = 0
            progress.instance = claim["instance"]
            progress.steps = [(claim["case"], dict(id=claim["step"], mode="read", expect=expected))]
            progress.stop = progress.conflict = progress.admitting = None
            progress.plan = {}
            if replay:
                progress.apply(dict(action="finish", at=1, data=decode(canonical(data))))
            else:
                progress.finish(data)
            self.assertEqual(progress.results, {claim["token"]: data})
            self.assertEqual(progress.position, int(outcome == "passed"))
            self.assertEqual(progress.failures, int(outcome == "failed"))
            self.assertEqual(progress.stop and progress.stop["outcome"], None if outcome == "passed" else outcome)
            with self.assertRaises(Blocked):
                progress.submit(data)
            if outcome != "passed":
                with self.assertRaisesRegex(Blocked, "unsettled-step"):
                    progress.claim(dict(token=fingerprint("new"), case=claim["case"], step=claim["step"],
                                        instance={}, write=False))
            if outcome == "unknown":
                progress.artifact = dict(image=fingerprint("image"))
                progress.binding = fingerprint("order")
                progress.order = {key: fingerprint(key) for key in ("suite", "environment", "fixture")}
                instance = dict(id=claim["instance"], order=progress.binding, **progress.artifact,
                                **progress.order, evidence=fingerprint("instance"))
                progress.instances = {instance["id"]: instance}
                progress.awaiting_claim = False
                with self.assertRaisesRegex(Blocked, "non-replayable"):
                    progress.resume(dict(instance=instance, proof=None))

    def local_claim(self, job, expected):
        """One disposable v1 case. No issuer, real order, signed receipt, engine or workflow."""
        task = job.ctx.args
        case = dict(id=task["case"], steps=[dict(id=task["step"], mode="read", expect=expected)])
        target = dict(platform="linux/arm64")
        previous = dict(image=fingerprint("old-image"), evidence=fingerprint("old-origin"))
        intent = dict(version=1, tool=fingerprint("tool"), target=target, base="a"*40, previous_release=previous)
        comparison = dict(repo="test", left=0, right=0, base=intent["base"], live="b"*40,
                          commit_graph="complete", snapshots="complete", covered=True, order=fingerprint(intent),
                          tool=intent["tool"], target=fingerprint(target), managed_image=previous["image"],
                          inventory=fingerprint("inventory"), previous_release=fingerprint(previous), source_checked=True)
        site = dict(local=dict(name=SITE), field=fingerprint("fixture-field"), capacity={})
        state = store.folder(self.root / "state", create=True)
        with locked(state / "v1", create=True) as log:
            log.append("start", dict(run=fingerprint("origin"), comparison=comparison, observed_at=1,
                                     evidence=fingerprint("start")), at=1)
            refs = dict(image=fingerprint("image"), environment=fingerprint("env"), fixture=fingerprint("fixture"))
            order = dict(version=1, tool=intent["tool"], target=target, previous_release=previous, start=log.head,
                         suite=fingerprint([case]), cases=[case], colima=site, **refs)
            p = LocalProgress(order, log, planning=True)
            inputs = dict(live=fingerprint("live"), export=fingerprint("export"))
            log.append("consume", dict(order=p.binding, challenge=order["start"], facts=[], sources=[], **inputs),
                       at=2, validate=p.apply)
            baseline = dict(comparison=dict(comparison, base_left=0), observed_at=2, **inputs,
                            resources=dict(snapshot=fingerprint("snapshot")))
            log.append("plan", dict(order=p.binding, baseline=baseline, run=fingerprint("plan")), at=3,
                       validate=p.apply)
            log.append("colima-ready", dict(source="colima-inspect", plan=fingerprint(p.plan), order=p.binding,
                       local=site["local"], platform=target["platform"], running=True, isolated=True,
                       observed_at=4, evidence=fingerprint("local"), **refs), at=4, validate=p.apply)
            instance = dict(id=task["instance"], order=p.binding, suite=order["suite"],
                            evidence=fingerprint("instance"), **refs)
            claim = p.take(instance, None, None)
            self.assertEqual(claim["expect"], expected)
            task["token"] = claim["token"]
            job.ctx.scope.update(lane=policy.PUBLIC, suite=order["suite"], order=p.binding,
                                 round=fingerprint("round"), source=dict(tool=intent["tool"]))
            job.request["v1"] = claim["head"]
            job.accepted["request"] = fingerprint(job.request)
            job.repo = self.root / "example"
            return order, instance

    def independent_read(self, job, frozen, data, spec, alternate, expected, status, gap, failures):
        order, instance = frozen
        ledger = self.root / "state" / "v1"
        with locked(ledger) as log:
            p = LocalProgress(order, log)
            p.submit(data)
            finish = log.head
        with TemporaryDirectory() as home, patch.object(settlement, "_frozen", return_value=frozen):
            options = dict(job=job, inspector=self.freeze["inspector"], custody=Path(home).resolve(),
                           predicates=spec, finish=finish)
            for alteration in (dict(predicates=alternate), dict(inspector=self.actor),
                               dict(finish=job.request["v1"]), dict(custody=self.root)):
                with self.assertRaises(Blocked):
                    settlement.seal(**dict(options, **alteration))
            self.assertEqual(list(Path(home).iterdir()), [])
            with self.assertRaisesRegex(Blocked, "missing-independent-settlement"):
                settlement.reopen(anchor=fingerprint("missing"), **options)
            self.assertEqual(list(Path(home).iterdir()), [])
            first = settlement.seal(**options)
            record = first["record"]
            self.assertEqual((record["status"], record["frozen"], record["v1"]), (status, expected, data))
            self.assertEqual(record["confirmed_differences"], failures)
            self.assertEqual(record["unproven"], gap)
            self.assertEqual(record["must_stop"], status != "passed")
            self.assertEqual(record["replay"], False)
            self.assertEqual(record["write"], "not-applicable")
            self.assertEqual(record["verdict"], "failed" if failures else "unknown" if gap else
                             "unobserved" if status == "unknown" else "passed")
            self.assertEqual(bool(record["unobserved"]), not gap and status == "unknown")
            self.assertEqual(record["request"], job.accepted["request"])
            counts = record["denominators"]
            self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states", "steps")], [210, 180, 702, 216])
            if gap and failures:
                self.assertEqual(record["reasons"], ["business-failure", "unproven"])
            with self.assertRaisesRegex(Blocked, "isolated-blob-exists"):
                settlement.seal(**options)
            self.assertEqual(settlement.reopen(anchor=first["anchor"], **options), first)
            with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
                settlement.reopen(anchor=first["anchor"], **dict(options, predicates=alternate))
            with self.assertRaisesRegex(Blocked, "changed-independent-settlement"):
                settlement.reopen(anchor=fingerprint("other"), **options)
            sealed, = Path(home).iterdir()
            self.assertEqual(sha256(sealed.read_bytes()), first["anchor"])
            altered = canonical(dict(record, must_stop=not record["must_stop"])) + b"\n"
            sealed.write_bytes(altered)
            with self.assertRaisesRegex(Blocked, "changed-independent-settlement"):
                settlement.reopen(anchor=sha256(altered), **options)
            with locked(ledger) as log:
                reopened = LocalProgress(order, log)
                if status == "unknown":
                    with self.assertRaisesRegex(Blocked, "non-replayable"):
                        reopened.change("resume", dict(instance=instance, proof=None))
                self.assertEqual(log.head, finish)
                self.assertEqual([e["action"] for e in log.events].count("finish"), 1)
            self.assertEqual(data, field.original(job)["data"])
            self.assertEqual(len(self.calls), 1)

    def test_same_read_conflicts_never_become_an_observation_or_a_settlement(self):
        focus = {
            "chooser-wrapper": dict(chooser=True, wrapper=True),
            "chooser-leaf": dict(chooser=True),
            "chooser-child": dict(chooser=True, child=True),
            "chooser-twin": dict(chooser=True, twin="before"),
            "first-wrapper": dict(menu="first", wrapper=True),
            "first-leaf": dict(menu="first"),
            "first-self": dict(menu="first", active=True),
            "first-twin": dict(menu="first", twin="after"),
            "first-external": dict(menu="first", twin="outside"),
            "later-tag": dict(menu="later", tag="SPAN"),
            "later-self": dict(menu="later", tag="INPUT", popup_tag="INPUT"),
            "later-chooser": dict(menu="later", chooser=True, popup_tag="INPUT"),
        }
        warnings = {
            "warning-child": ("a", 0, "a", False),
            "warning-leaf": ("a", 0, "a", True),
            "warning-external": ("aa", 0, "a", True),
            "warning-double": ("aa", 0, "aa", True),
            "warning-around": ("aaa", 1, "aa", True),
        }
        notices = {
            "notice-menu": ("menu", {}),
            "notice-covered": ("menu", dict(wheel=None)),
            "notice-inner": ("menu", dict(inner=True)),
            "notice-leaf": ("menu", dict(leaf=True)),
            "notice-away": ("menu", dict(top=210)),
            "notice-member": ("diagnostic", dict(words=("B",))),
            "notice-contains": ("diagnostic", dict(words=("B",), text="B")),
            "notice-fragment": ("alert", dict(words=("B",), wheel=(50, 132))),
        }
        shared = {"centres": "hit", "fragments": "hit", "safe-option": "hit", "cross": "text", "gap": "text",
                  "menu": "text", "title": "title", "joint": "text", "inner-expanded": "hit",
                  "focus-outer": "focus", "farther": "focus", "too-late": "focus",
                  "paging-parent": "hit", "paging-hint": "hit",
                  "menu-missing": "focus", "menu-late": "focus", "menu-backward": "hit",
                  "list-owner": "list", "list-tag": "list", "list-width": "list", "popup-direct": "list",
                  "diagnostic-late": "list", "diagnostic-swap": "list", "shared-missing": "list",
                  "split-missing": "list", "wheel-offset": "hit", "wheel-absent": "hit",
                  "owner-missing": "list", "port-direct": "list", "port-shared": "list",
                  "leaf-deleted": "hit", "leaf-skip": "list", "source-offset": "hit",
                  "source-height": "list", "source-cached": "hit", "member-tail": "parent",
                  "notice-member": "hit", "notice-fragment": "hit", "warning-leaf": "tree", "warning-double": "tree",
                  "chooser-leaf": "focus", "first-leaf": "focus", "first-external": "focus",
                  "later-tag": "focus", "later-chooser": "focus", "count-inside": "focus",
                  "peer-first": "focus", "branch-outside": "focus", "count-reversed": "node",
                  "count-short": "count"}
        compatible = ("nested", "later", "suffix", "repeat", "boxless", "outside-gap",
                      "listed", "own-title", "joint-later", "unbound-menu", "combobox", "outer-expanded",
                      "other-element", "focus-self", "nearer", "apart", "intervening",
                      "paging-apart", "literal-next", "menu-option", "menu-listed", "menu-unboxed", "menu-nearer",
                      "list-named", "list-region", "list-earlier", "list-indirect", "list-only", "list-wide",
                      "popup-inner", "popup-earlier", "diagnostic-first", "diagnostic-other", "shared-live",
                      "split-live", "wheel-covered", "scroll-inner", "owner-spare", "port-gap", "port-border",
                      "leaf-hit", "leaf-covered", "leaf-fractional", "leaf-child",
                      "source-box", "source-gap", "source-leaf", "member-box",
                      "notice-covered", "notice-inner", "notice-away", "notice-contains",
                      "warning-child", "warning-external", "warning-around", "chooser-wrapper", "chooser-child",
                      "chooser-twin", "first-wrapper", "first-self", "first-twin", "later-self", "count-spare",
                      "peer-copy", "menu-focus", "branch-entry", "branch-copy", "count-partial", "count-peer")
        relations = {"owned-next": "tree", "owned-alert": "tree", "self": "order", "hidden-next": "tree",
                     "peer-ancestor": "parent", "peer-hit": "hit", **shared}
        plain = ("unowned", "empty-value", "null-value", "single", "double", "twins", "same-name",
                 "external", "unboxed-pair", "notice-menu", "notice-leaf", *compatible, *relations)
        for n, issue in ((48, "valid"), (48, "centre"), (48, "body"), (48, "pager"),
                         (48, "member"), (48, "missing-member"), (183, "missing-option"),
                         (183, "unattributed"), *((48, key) for key in plain),
                         (183, "scroll"), (183, "fractional")):
            cls = Stream if issue in plain else InspectedStream
            with self.subTest(n=n, issue=issue), TemporaryDirectory() as scratch, \
                    patch.object(field, "directory_step", return_value=dict(number=n)), \
                    patch("test_delivery_isolated_observations.fixture_reply", controlled_reply), \
                    patch(__name__+".Stream", cls):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}
                job = self.job(n)
                step = self.rows[n-1]
                d = business.definition_for(job.ctx.plan, step["probe"], step["parameters"])
                spec = controlled_packet(d)
                spec["record_only"]["inspector"] = self.freeze["inspector"]
                self.freeze["retention"][n-1] = spec["record_only"]
                expected = business.expectation(definition=d, predicates=spec)
                frozen = self.local_claim(job, expected)

                def amend(s):
                    if issue in plain:
                        frames = controlled_frames(s)
                        anchor, settled = frames["release-2"], frames["settled"]
                        panel = anchor["signals"]["panel"]
                        self.assertEqual((panel["filter"], panel["owned"], panel["expanded"]), ("", True, "true"))
                        self.assertTrue(panel["id"])
                        if issue in focus:
                            popup_focus(frames["issued"], **focus[issue])
                        elif issue in ("peer-copy", "peer-first"):
                            sibling_focus(frames["issued"])
                            if issue == "peer-first":
                                frames["issued"]["signals"]["panel"]["copies"][0][1] = False
                        elif issue in ("menu-focus", "branch-entry", "branch-copy", "branch-outside"):
                            menu_focus(frames["issued"], {"menu-focus": None, "branch-copy": ui.WRAPPER}.get(issue, ui.ENTRY))
                            if issue == "branch-outside":
                                frames["issued"]["signals"]["panel"]["focus"] = "other"
                        elif issue in ("count-inside", "count-spare"):
                            counted_focus(frames["issued"], ui.ENTRY)
                            if issue == "count-spare":
                                frames["issued"]["entry"] = 2
                        elif issue in ("count-reversed", "count-partial"):
                            counted_notices(frames["issued"], ui.ENTRY, partial=issue == "count-partial")
                            if issue == "count-reversed":
                                frames["issued"]["signals"]["alerts"].reverse()
                        elif issue in ("count-short", "count-peer"):
                            counted_peer(frames["issued"], ui.SECTION, alert=True)
                            if issue == "count-short":
                                frames["issued"]["section"] -= 1
                        elif issue in warnings:
                            order, owner, alerts, leaf = warnings[issue]
                            member_alerts(frames["issued"], order, owner, alerts, leaf=leaf)
                        elif issue in notices:
                            query, options = notices[issue]
                            wheel_notice(frames["issued"], query, **options)
                        elif issue.startswith("source-"):
                            p = outer_source(frames["issued"], leaf=issue == "source-leaf",
                                             gap=issue == "source-gap", cached=issue == "source-cached")
                            if issue in ("source-offset", "source-cached"):
                                p["wheel"][1] += 1
                            elif issue == "source-height":
                                p["port"][4] -= 1
                        elif issue in ("member-box", "member-tail"):
                            path = member_source(frames["issued"])
                            if issue == "member-tail":
                                path.append(["clip", "10", "90", 160, 110, "hidden", "hidden", None])
                        elif issue.startswith("leaf-"):
                            p = empty_popup(frames["issued"], listed=issue not in ("leaf-deleted", "leaf-hit"),
                                            height=101 if issue == "leaf-fractional" else 100,
                                            hit=issue not in ("leaf-covered", "leaf-child"),
                                            wheel=issue == "leaf-hit", child=issue == "leaf-child")
                            if issue == "leaf-skip":
                                p["fallback"] = None
                        elif issue in shared or issue in compatible:
                            shared_read(s, anchor, issue)
                        elif issue in relations or issue in ("external", "unboxed-pair"):
                            signals = anchor["signals"]
                            row = signals["members"][0]
                            if issue == "owned-next":
                                signals.update(following=row[:3], hints=[row[3]])
                            elif issue == "owned-alert":
                                signals["details"][row[3]][1] = "alert"
                                signals.update(alerts=[row[:3]], candidate_alert=0, hints=[row[3]])
                                anchor["errors"] = [row[2]]
                            elif issue == "self":
                                signals.update(following=[anchor["boxes"][0][0], True, anchor["selected"]], hints=[0])
                            elif issue in ("external", "peer-ancestor", "peer-hit"):
                                signals.update(following=[None, True, row[2]])
                                notice(anchor)
                                if issue == "peer-ancestor":
                                    signals["details"][-1][9][1] = [["clip", "0", "0", 320, 500,
                                                                     "hidden", "hidden", None]]
                                elif issue == "peer-hit":
                                    anchor["boxes"][-1][2:] = anchor["boxes"][row[3]][2:]
                                    signals["details"][-1][9] = geometry(anchor["boxes"][-1])
                            else:
                                member(s, anchor, 1, 3, hidden=True)
                                if issue == "unboxed-pair":
                                    member(s, anchor, 1, 3, hidden=True)
                                    panel["rows"][-1] = False
                                signals.update(following=signals["members"][-1][:3], hints=[None])
                        elif issue == "unowned":
                            member(s, anchor, 1, 1, hidden=True)
                            anchor.update(focused=anchor["signals"]["members"][-1][0], focused_tag="LI")
                            panel.update(focus="other")
                            panel["rows"][-1] = False
                        elif issue == "null-value":
                            panel["filter"] = None
                        elif issue != "empty-value":
                            for _ in range(2 if issue == "twins" else 1):
                                member(s, settled, 1, 1 if issue == "same-name" else 3, hidden=True)
                            signals = settled["signals"]
                            signals["panel"]["selected"] = [signals["members"][-1][0]] * (
                                2 if issue in ("double", "twins") else 1)
                        s.reanchor()
                        return
                    frames = inspected_frames(s)
                    anchor = frames["release-2"]
                    settled = frames["settled"]
                    panels = [r["state"] for r in s.rows if r["event"] == "panel"]
                    close = panels[-1]
                    if issue in ("member", "missing-member"):
                        name = settled["signals"]["members"][0][0]
                        settled.update(focused=name if issue == "member" else ui.APPROVER+"option-3", focused_tag="LI")
                        settled["signals"]["panel"]["focus"] = "inside"
                    elif issue == "missing-option":
                        settled["signals"]["active"] = ui.PICKER+"option-"+s.cat.dept(3)
                    elif issue == "unattributed":
                        settled.update(focused=None, focused_tag="DIV")
                        settled["signals"]["panel"]["focus"] = "other"
                    elif issue in ("centre", "fractional"):
                        close["surfaces"][0][2] = False
                        if issue == "fractional":
                            close["signals"]["details"][0][9][3][0] = "10.125"
                    elif issue == "body":
                        anchor["focused"] = ui.TRIGGER
                    elif issue in ("pager", "scroll"):
                        panels[-2 if issue == "scroll" else -1]["focused_next"] = True
                    s.reanchor()

                self.amend_frame = amend
                reply = field.perform(job)
                facts = store.Facts(self.root, job.accepted["request"]).load()
                field.wait(job, 1)
                self.assertEqual(field.original(job), reply)
                self.assertEqual(field.verify(job), reply)
                with self.assertRaisesRegex(Blocked, "isolated-original-required"):
                    field.perform(job)
                self.assertEqual(self.calls, [n])
                self.assertEqual(self.audit["database"]["writes"], [])
                self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
                if issue in ("valid", "fractional", "member", "unattributed", "unowned",
                             "empty-value", "single", "twins", "same-name", "external", "unboxed-pair",
                             *compatible):
                    alternate = deepcopy(spec)
                    alternate["checks"]["state/release-2.error"] = True
                    if issue in ("unowned", "unboxed-pair", "outside-gap", "unbound-menu"):
                        self.assertEqual(reply["data"]["outcome"], "unknown")
                        self.assertIsNone(reply["data"]["actual"])
                        self.assertNotIn("measurement-proof", facts.index)
                        self.assertIn("measurement-incomplete", facts.index)
                        gap = ["presentation/release-2.available", "presentation/release-2.choices",
                               "state/release-2.choices", "state/release-2.marker"]
                        self.independent_read(job, frozen, reply["data"], spec, alternate, expected, "unknown", gap, [])
                    else:
                        self.assertEqual(reply["data"]["outcome"], "observed")
                        self.independent_read(job, frozen, reply["data"], spec, alternate, expected, "passed", [], [])
                    continue

                reason = "conflicting-directory-" + relations.get(issue, "panel" if issue in plain else
                                                                  "hit" if issue == "centre" else "focus")
                if issue in ("notice-menu", "notice-leaf"):
                    reason = "missing-directory-list"
                if issue == "count-short":
                    reason = "wrong-directory-control-count"
                self.assertEqual((reply["outcome"], reply["data"]["reason"]), ("unknown", reason))
                self.assertFalse({"counts", "measurement-proof", "business"} & facts.index.keys())
                with self.assertRaisesRegex(Blocked, reason):
                    evidence.check_capture(facts.raw("events"), facts.key[7:], step["probe"],
                                           step["parameters"], facts.get("response"), site=SITE)
                with self.assertRaisesRegex(Blocked, reason):
                    business.recompute(definition=d, record_only=spec["record_only"], raw=facts.raw("events"),
                                       key=facts.key[7:], result=facts.get("response"), site=SITE)
                with self.assertRaisesRegex(Blocked, reason):
                    business.judge(definition=d, predicates=spec, frozen=expected, key=facts.key[7:],
                                   raw=facts.raw("events"), result=facts.get("response"), site=SITE)
                with TemporaryDirectory() as home:
                    args = dict(job=job, inspector=self.freeze["inspector"], custody=Path(home).resolve(),
                                predicates=spec, finish=job.request["v1"])
                    for operation, extra in ((settlement.seal, {}), (settlement.reopen, dict(anchor=expected))):
                        with self.assertRaisesRegex(Blocked, "unresolved-measurement-operation"):
                            operation(**args, **extra)
                    self.assertEqual(list(Path(home).iterdir()), [])
                with locked(self.root / "state" / "v1") as log:
                    self.assertEqual(log.head, job.request["v1"])
                    self.assertFalse(any(e["action"] == "finish" for e in log.events))
                self.assertEqual(self.calls, [n])

    def test_settlement_does_not_infer_a_failed_capture_from_a_missing_write(self):
        job = self.job(210)
        job.ctx.scope.update(lane=policy.PUBLIC)
        job.repo = job.root / "example"
        with TemporaryDirectory() as home, self.assertRaisesRegex(Blocked, "unresolved-write-operation"):
            settlement.seal(job=job, custody=Path(home).resolve(), inspector=self.freeze["inspector"],
                            predicates={}, finish=fingerprint("not-present"))
        self.assertEqual(self.calls, [])

    def test_wait_error_and_app_source_under_the_same_frozen_scope_on_reopen(self):
        for n, issue in ((14, "absent"), (14, "retained"), (14, "lost"), (14, "late"),
                         (32, "plain"), (32, "read"), (38, "premature"), (47, "restored"),
                         (47, "uncertain"), (209, "old"), (32, "unbound"), (32, "corrupt"),
                         (38, "origin"), (38, "both"), (38, "difference"), (38, "mixed"), (32, "extra")):
            cls = RecheckingStream if issue in ("read", "old", "unbound", "corrupt") else Stream
            with self.subTest(n=n, issue=issue), TemporaryDirectory() as scratch, \
                    patch.object(field, "directory_step", return_value=dict(number=n)), \
                    patch("test_delivery_isolated_observations.fixture_reply", controlled_reply), \
                    patch(__name__+".Stream", cls):
                self.root = Path(scratch).resolve()
                self.calls, self.originals = [], {}
                job = self.job(n)
                step = self.rows[n-1]
                d = business.definition_for(job.ctx.plan, step["probe"], step["parameters"])
                spec = controlled_packet(d)
                if issue in ("origin", "both", "mixed"):
                    relation = "error/release-1.origin"
                    spec["record_only"]["relations"].remove(relation)
                    spec["checks"][relation] = "current"
                spec["record_only"]["inspector"] = self.freeze["inspector"]
                self.freeze["retention"][n-1] = spec["record_only"]
                if issue in ("difference", "mixed"):
                    spec["checks"]["state/release-1.error"] = False
                expected = business.expectation(definition=d, predicates=spec)
                paired = issue in ("origin", "both", "difference", "mixed", "plain", "extra")
                if paired:
                    alternative = deepcopy(spec)
                    alternative["checks"]["state/release-1.error"] = not spec["checks"]["state/release-1.error"]
                    frozen = self.local_claim(job, expected)
                if issue == "origin":
                    # An independent reader can distinguish a known, in-domain
                    # difference from missing origin. The field cannot read either packet.
                    other = business.expectation(definition=d, predicates=alternative)

                def amend(s):
                    if issue == "extra":
                        # The blocked route can run during the snapshot.
                        # On return, the synchronous check sees the block
                        # before it can signal a send or enter wait done.
                        issued = next(e for e in s.rows if e.get("point") == "issued")
                        s.rows = s.rows[:issued["seq"]-1]
                        s.time = s.rows[-1]["us"]
                        first = s.emit("error", reason="extra-candidate")
                        s.emit("error", failure="network", request=first)
                        s.emit("state", point="issued", state=issued["state"])
                        s.interrupt(blocked=["extra-candidate"])
                        return
                    if n == 14:
                        f = controlled_frames(s, waiting=False)
                        if issue in ("lost", "retained"):
                            loading_frame(f["issued"])
                        if issue in ("retained", "late"):
                            loading_frame(f["release-0"])
                    else:
                        points = {"premature": [0, 1], "uncertain": [0], "old": [2, 1, 0]}.get(issue, [1])
                        frames = failure_frames(s, *("release-"+str(i) for i in points), "settled", "view:deliver")
                        if issue == "both":
                            frames["issued"]["label"] = s.cat.path(3)
                        if issue == "old":
                            s.replace("source-read", index=0, parent=s.holds[0][0])
                        if issue == "unbound":
                            s.replace("source-read", document=2)
                        if issue == "corrupt":
                            s.replace("source-upstream", size=1)
                    s.reanchor()

                self.amend_frame = amend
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
                inputs = dict(definition=d, key=facts.key[7:], raw=facts.raw("events"),
                              result=facts.get("response"), site=SITE)
                if issue in ("old", "unbound", "corrupt"):
                    self.assertEqual(reply["outcome"], "unknown")
                    self.assertFalse({"measurement-proof", "business"} & facts.index.keys())
                    with self.assertRaises(Blocked):
                        business.judge(predicates=spec, frozen=expected, **inputs)
                    continue
                unknown = issue in ("absent", "late", "uncertain", "origin", "both", "mixed", "extra")
                matched = issue in ("plain", "read", "retained")
                self.assertEqual(reply["data"]["outcome"], "unknown" if unknown else "observed")
                self.assertEqual(reply["data"]["actual"] is None, unknown)
                self.assertEqual("measurement-proof" in facts.index, not unknown)
                self.assertEqual("measurement-incomplete" in facts.index, unknown)
                status = "unknown" if unknown else "passed" if matched else "failed"
                self.settle_read(facts, expected, reply, status)
                if paired:
                    gap = [relation] if issue in ("origin", "mixed", "both") else []
                    failures = (["state/issued.target"] if issue == "both" else
                                ["state/release-1.error"] if issue in ("difference", "mixed") else [])
                    self.independent_read(job, frozen, reply["data"], spec, alternative, expected, status, gap, failures)
                if issue == "extra":
                    self.assertNotIn("business", facts.index)
                    counts = facts.get("counts")
                    self.assertEqual(counts["extra_candidate_attempts"], 1)
                    self.assertEqual(counts["browser_candidates"], 2)
                    self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states")], [0, 0, 0])
                    with self.assertRaisesRegex(Blocked, "unobserved-business-step"):
                        business.judge(predicates=spec, frozen=expected, **inputs)
                    continue
                result = business.judge(predicates=spec, frozen=expected, **inputs)
                self.assertEqual(result["actual"], facts.get("business")["actual"])
                if not unknown:
                    self.assertEqual(result["actual"], reply["data"]["actual"])
                self.assertEqual(result["recorded"], facts.get("business")["recorded"])
                self.assertIs(result["matched"], matched)
                self.assertEqual(result["verdict"], "passed" if matched else "unknown"
                                 if issue in ("absent", "late", "origin") else "failed")
                if issue in ("origin", "both"):
                    self.assertEqual(result["unproven"], [relation])
                    self.assertEqual(result["incompatible"], ["state/issued.target"] if issue == "both" else [])
                    self.assertEqual(result["confirmed_differences"], result["incompatible"])
                if issue == "origin":
                    independent = business.judge(predicates=alternative, frozen=other, **inputs)
                    self.assertEqual(independent["actual"], result["actual"])
                    self.assertEqual(independent["verdict"], "failed")
                    self.assertEqual(independent["confirmed_differences"], ["state/release-1.error"])
                    self.assertEqual(independent["unproven"], [relation])
                    self.settle_read(facts, other, reply, "unknown")
                if n == 14:
                    key = "window/obsolete.unaffected"
                    self.assertEqual(result["recorded"]["window/obsolete.waiting"],
                                     {"absent": "unproven", "lost": "withdrawn"}.get(issue, issue))
                else:
                    key = "window/candidate-error.consistent"
                    counts = facts.get("counts")
                    self.assertEqual(counts["source_rechecks"], int(issue == "read"))
                    self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states")], [1, 1, 3])
                    self.assertEqual(len(business.observations_for(**inputs)["source_rechecks"]), 2*int(issue == "read"))
                self.assertEqual(key in result["unproven"], issue in ("absent", "late", "uncertain"))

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

    def test_incomplete_pointer_is_sealed_only_with_its_original_box(self):
        def cut(stream):
            point = stream.row("pointer")
            point.update(x=2.0, y=2.0)
            stream.rows = stream.rows[:point["seq"]]
            stream.time = point["us"]
            stream.interrupt("TimeoutError")

        self.amend_frame = cut
        job = self.job(4)
        d = definition(4)
        spec = synthetic_packet(d)
        alternate = deepcopy(spec)
        alternate["checks"]["view/0:open.empty-hint"] = not spec["checks"]["view/0:open.empty-hint"]
        expected = business.expectation(definition=d, predicates=spec)
        frozen = self.local_claim(job, expected)
        with patch.object(field, "directory_step", return_value=dict(number=4)):
            reply = field.perform(job)
            facts = store.Facts(self.root, job.accepted["request"]).load()
            field.wait(job, 1)
            self.assertEqual(field.original(job), reply)
            self.assertEqual(field.verify(job), reply)
            self.assertIsNone(reply["data"]["actual"])
            self.assertIn("measurement-incomplete", facts.index)
            self.assertEqual(facts.get("counts")["checkpoints"], 0)
            self.assertIn(b'"x":2.0', facts.raw("events"))
            self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
            self.independent_read(job, frozen, reply["data"], spec, alternate, expected, "unknown", [], [])
            self.assertEqual(self.calls, [4])

    def test_blocked_route_cannot_run_between_issued_and_the_synchronous_check(self):
        def cut(stream):
            issued = next(r for r in stream.rows if r.get("point") == "issued")
            stream.rows = stream.rows[:issued["seq"]]
            stream.time = issued["us"]
            first = stream.emit("error", reason="extra-candidate")
            stream.emit("error", failure="network", request=first)
            stream.interrupt(blocked=["extra-candidate"])

        self.amend_frame = cut
        job = self.job(32)
        with patch.object(field, "directory_step", return_value=dict(number=32)), \
                patch("test_delivery_isolated_observations.fixture_reply", controlled_reply):
            reply = field.perform(job)
            facts = store.Facts(self.root, job.accepted["request"]).load()
            field.wait(job, 1)
            self.assertEqual(field.original(job), reply)
            self.assertEqual(field.verify(job), reply)
            self.assertEqual(reply["data"]["reason"], "interrupted-browser-step")
            self.assertFalse({"measurement-proof", "measurement-incomplete", "counts"} & facts.index.keys())
            self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
            self.assertEqual(self.calls, [32])

    def test_conflicting_prefix_cannot_be_used_as_an_incomplete_measurement(self):
        def cut(stream):
            point = next(r for r in stream.rows if r.get("point") == "cold-entry")
            stream.rows = stream.rows[:point["seq"]]
            stream.time = point["us"]
            stream.emit("error", failure="page-error")
            stream.interrupt("TimeoutError")

        self.amend_frame = cut
        job = self.job(11)
        with patch.object(field, "directory_step", return_value=dict(number=11)):
            reply = field.perform(job)
            facts = store.Facts(self.root, job.accepted["request"]).load()
            field.wait(job, 1)
            self.assertEqual(field.original(job), reply)
            self.assertEqual(field.verify(job), reply)
            self.assertEqual(reply["data"]["reason"], "interrupted-browser-step")
            self.assertFalse({"measurement-proof", "measurement-incomplete", "counts"} & facts.index.keys())
            self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
            self.assertEqual(self.calls, [11])

    def test_filtered_input_cannot_be_sealed_as_a_measurement(self):
        def cut(stream):
            click = stream.replace("dom", pointer="")
            stream.rows = stream.rows[:click["seq"]]
            stream.time = click["us"]
            stream.interrupt("TimeoutError")

        self.amend_frame = cut
        job = self.job(4)
        with patch.object(field, "directory_step", return_value=dict(number=4)):
            reply = field.perform(job)
            field.wait(job, 1)
            self.assertEqual(field.original(job), reply)
            self.assertEqual(field.verify(job), reply)
            self.assertEqual(reply["outcome"], "unknown")
            self.assertEqual(reply["data"]["reason"], "wrong-directory-input")
            facts = store.Facts(self.root, job.accepted["request"]).load()
            self.assertFalse({"measurement-proof", "measurement-incomplete", "counts"} & facts.index.keys())
            self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
            self.assertEqual(self.calls, [4])

    def test_save_audit_rereads_original_pointer_coordinates(self):
        with patch(__name__+".Stream", MouseStream):
            out, facts = self.save(False)
        self.assertEqual(out["data"]["outcome"], "observed")
        self.assertIn(b'"x":2.75', facts.raw("events"))
        self.assertIn("measurement-proof", facts.index)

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
