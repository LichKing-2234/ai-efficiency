"""Pre-run synthetic assertions and reconstruction from one sealed synthetic stream."""
from copy import deepcopy
from types import SimpleNamespace
from urllib.parse import parse_qs

import test_delivery_isolated as unit
import test_delivery_isolated_directory as sample
from test_delivery_isolated_observations import Stream, VERSION, raw, settings, ui, a
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from isolated import business, directory, scenarios


def definition(n):
    key = "example-" + str(n)
    name, params = scenarios.recipe(n, fingerprint(key))
    return dict(stable_id=key, logical_key="unit-"+str(n), probe=name, parameters=params)


def read(stream):
    return business.recompute(definition=definition(stream.n), raw=raw(stream.rows),
                              key=stream.key, result=stream.result, site=stream.site)


def synthetic_entry():
    # A complete synthetic predicate packet, built without a stream or a runtime.
    return dict(schema=business.SCHEMA, binding=fingerprint(definition(2)), record_only=None, checks={
        "principal": "admin", "database": True, "location": True, "entry.attached": True,
        "entry.before": "none", "entry.clicked": "picker", "entry.after": "paged",
        "entry.expanded": False, "entry.no-members": True, "entry.single": True,
    })


def synthetic_packet(d):
    schema = business.predicates_for(definition=d)
    return dict(schema=schema["schema"], binding=schema["binding"], record_only=None,
                checks={k: v[0] for k, v in schema["checks"].items()})


def retain(packet, *relations):
    scope = dict(inspector=fingerprint("synthetic-inspector"), basis=fingerprint("synthetic-basis"),
                 binding=packet["binding"], relations=sorted(relations))
    return dict(packet, record_only=scope, checks={k: v for k, v in packet["checks"].items() if k not in relations})


def member_frame(s, frame, *, shown=True, hit=True, disabled=False, marker=""):
    name = ui.APPROVER+"option-"+str(s.db["people"][0])
    label = marker+"Person "+s.cat.key+"a · "+s.cat.account("a")+"@example.com · Representative"
    for target in (ui.APPROVER+"select", name):
        button = target != name
        frame["boxes"].append([target, False if button else disabled, 8, 12, 90, 18])
        frame["surfaces"].append([target, "visible" if button or shown else "hidden", button or hit, None])
        frame["signals"]["details"].append([target, "combobox" if button else "option",
                                              None, None, None, 90, 90, 18, 18])
    frame["signals"].update(approver=[True, True], members=[[name, shown, label, 1]])
    frame["choices"] = [label]
    frame["fullChoices"] = [label]
    return frame


def loading_frame(frame, visible=True):
    frame["signals"].update(list=[0, 0, 80, 80, 100, 160, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"],
                            messages=[[None, visible, "Loading..."]], message_nodes=[["P", True]], loading=[0])


class Business(unit.Offline):
    def test_projection_owns_each_scope_even_when_callers_share_lists(self):
        rows, bundle, _ = sample.sample()
        inputs = dict(originals={k: v.encode() for k, v in bundle["originals"].items()},
                      references_by_name=bundle["references"])
        ds = directory.read_actions(**inputs)["definitions"]
        projected = directory.bind(bundle, rows)
        packets = [synthetic_packet(d) for d in ds]
        packets[1] = retain(synthetic_entry(), "entry.expanded")
        red = dict(packets[1], checks={**packets[1]["checks"], "entry.clicked": "legacy"})
        for i in (2, 3):
            packets[i] = retain(packets[i], "view/0:open.open")
        packets[3]["record_only"]["relations"] = packets[2]["record_only"]["relations"]
        before = canonical([packets, red])
        frozen = business.compile_predicates(**inputs, candidate=packets, red=red)
        again = business.compile_predicates(**inputs, candidate=packets, red=red)
        self.assertEqual(canonical([packets, red]), before)
        snapshot = canonical(frozen)

        def reopen():
            oracle = dict(inspector=fingerprint("synthetic-inspector"), selection=frozen["selection"],
                          cases=[dict(steps=frozen["steps"])], red=dict(defect=frozen["defect"]))
            return business.freeze_selection(oracle, projected)

        scopes = reopen()
        packets[1]["record_only"]["basis"] = fingerprint("replacement")
        red["record_only"]["relations"].append("entry.single")
        packets[2]["record_only"]["relations"].clear()
        self.assertEqual(snapshot, canonical(frozen))
        self.assertEqual(scopes, reopen())
        scopes[1]["candidate"]["relations"].clear()
        self.assertEqual(scopes[1]["red"]["relations"], ["entry.expanded"])
        self.assertEqual(snapshot, canonical(frozen))
        self.assertNotEqual(scopes[1], reopen()[1])
        original_inputs = canonical([packets, red])
        copies = frozen["selection"]["steps"]
        copies[1]["record_only"]["relations"].clear()
        self.assertEqual(frozen["selection"]["red"]["record_only"]["relations"], ["entry.expanded"])
        copies[1]["checks"].clear()
        self.assertIn("entry.clicked", frozen["selection"]["red"]["checks"])
        copies[2]["record_only"]["relations"].clear()
        self.assertEqual(copies[3]["record_only"]["relations"], ["view/0:open.open"])
        self.assertEqual(original_inputs, canonical([packets, red]))
        self.assertEqual(snapshot, canonical(again))
        with self.assertRaisesRegex(Blocked, "wrong-business-commitment"):
            reopen()

    def test_recomputed_scope_does_not_alias_signed_inputs_or_another_inspection(self):
        d, s = definition(2), Stream(2)
        spec = retain(synthetic_entry(), "entry.expanded")
        frozen = business.expectation(definition=d, predicates=spec)
        args = dict(definition=d, predicates=spec, frozen=frozen, raw=raw(s.rows), key=s.key,
                    result=s.result, site=s.site)
        a1, a2 = business.judge(**args), business.judge(**args)
        self.assertEqual(a1, a2)
        a1["record_only"]["relations"].clear()
        self.assertEqual(a2, business.judge(**args))
        spec["record_only"]["basis"] = fingerprint("late")
        self.assertEqual(a2["record_only"]["basis"], fingerprint("synthetic-basis"))
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            business.judge(**args)

    def test_static_program_requires_all_bound_predicates_and_a_distinct_red(self):
        originals, refs = sample.encode(sample.documents())
        inputs = dict(originals=originals, references_by_name=refs)
        plan = directory.read_actions(**inputs)
        # Structural round trip only. These synthetic packets are never used as acceptance answers.
        specs = [synthetic_packet(d) for d in plan["definitions"]]
        red = deepcopy(specs[1])
        red["checks"]["entry.clicked"] = "legacy"
        compiled = business.compile_predicates(**inputs, candidate=specs, red=red)
        self.assertEqual(compiled["program"], plan["program"])
        self.assertEqual([s["stable_id"] for s in compiled["steps"]], [d["stable_id"] for d in plan["definitions"]])
        self.assertEqual(len(set(row["expect"] for row in compiled["steps"])), 216)
        for moved in (specs[:-1], [specs[-1], *specs[1:]], [specs[1], specs[0], *specs[2:]]):
            with self.assertRaises(Blocked):
                business.compile_predicates(**inputs, candidate=moved, red=red)
        with self.assertRaises(Blocked):
            business.compile_predicates(**inputs, candidate=specs, red=specs[1])
        green = retain(specs[1], "entry.expanded")
        pair = [specs[0], green, *specs[2:]]
        different = business.compile_predicates(**inputs, candidate=pair, red=red)
        self.assertIsNone(different["selection"]["red"]["record_only"])
        with self.assertRaisesRegex(Blocked, "indistinguishable-business-baseline"):
            business.compile_predicates(**inputs, candidate=pair, red=specs[1])
        old = retain(red, "entry.expanded")
        checked = business.compile_predicates(**inputs, candidate=pair, red=old)
        self.assertEqual(checked["selection"]["steps"][1]["record_only"], green["record_only"])
        self.assertNotEqual(checked["steps"][1]["expect"], checked["defect"])
        old["record_only"]["basis"] = fingerprint("other-before-run")
        checked = business.compile_predicates(**inputs, candidate=pair, red=old)
        self.assertEqual(checked["selection"]["red"]["record_only"], old["record_only"])
        identical = dict(old, checks=green["checks"])
        with self.assertRaisesRegex(Blocked, "indistinguishable-business-baseline"):
            business.compile_predicates(**inputs, candidate=pair, red=identical)
        old["record_only"]["inspector"] = fingerprint("other-inspector")
        with self.assertRaisesRegex(Blocked, "mixed-business-inspector"):
            business.compile_predicates(**inputs, candidate=pair, red=old)
        old = retain(red, "entry.expanded")
        pair[2] = retain(pair[2], "view/0:open.open")
        pair[2]["record_only"]["inspector"] = fingerprint("second-person")
        with self.assertRaisesRegex(Blocked, "mixed-business-inspector"):
            business.compile_predicates(**inputs, candidate=pair, red=old)
        for name in ("generation/2.upstream", "state/release-1.marker", "state/pending-0.approver"):
            changed = deepcopy(specs[29])
            changed["checks"]["unrelated"] = changed["checks"].pop(name)
            with self.assertRaises(Blocked):
                business.expectation(definition=plan["definitions"][29], predicates=changed)

    def test_precommitted_predicates_ignore_noise_but_reject_substitution(self):
        d, spec = definition(2), synthetic_entry()
        frozen = business.expectation(definition=d, predicates=spec)
        s = Stream(2)

        def judge(p=spec):
            return business.judge(definition=d, predicates=p, frozen=frozen, raw=raw(s.rows),
                                  key=s.key, result=s.result, site=s.site)

        original = judge()
        self.assertTrue(original["matched"])
        first = s.row("view")["state"]
        first.update(focused_tag="DIV", label="translated placeholder")
        s.row("dom")["target"] = ui.TRIGGER+"-label"
        s.reanchor()
        second = judge()
        self.assertEqual(original["actual"], second["actual"])
        self.assertNotEqual(original["vector"], second["vector"])
        self.assertNotEqual(original["projection"], second["projection"])
        first["section"] = 0
        s.reanchor()
        mismatch = judge()
        self.assertFalse(mismatch["matched"])
        self.assertEqual(mismatch["differences"], ["entry.attached"])
        self.assertEqual(mismatch, judge())
        changed = deepcopy(spec)
        changed["checks"]["entry.after"] = "none"
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            judge(changed)
        del first["signals"]["details"]
        s.reanchor()
        with self.assertRaises(Blocked):
            judge()

    def test_signed_scope_is_exact_nonempty_and_never_a_default_or_wildcard(self):
        d = definition(2)
        packet = retain(synthetic_entry(), "entry.expanded")
        scope = packet["record_only"]
        business.expectation(definition=d, predicates=packet)
        for change in (dict(relations=[]), dict(relations=["*"]), dict(relations=["entry.clicked"]),
                       dict(relations=["entry.expanded"]*2), dict(binding=fingerprint("other")),
                       dict(relations=["entry.single", "entry.expanded"]), dict(basis=""),
                       dict(basis=sha256(b"")), dict(basis=fingerprint({})), dict(inspector=""),
                       dict(reason="unknown"), dict(basis=scope["binding"])):
            with self.subTest(change=change), self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=dict(packet, record_only=dict(scope, **change)))
        for bad in (dict(packet, record_only=None), dict(packet, checks={}),
                    dict(packet, checks=synthetic_entry()["checks"]),
                    dict(packet, checks=dict(packet["checks"], principal=None))):
            with self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=bad)
        for n in (27, 28, 213, 214, 215, 216):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            for group in catalog["coverage"]:
                self.assertTrue(group)
                with self.subTest(n=n), self.assertRaises(Blocked):
                    business.expectation(definition=d, predicates=retain(synthetic_packet(d), *group))

    def test_approved_record_only_reads_every_reply_and_still_rejects_missing_evidence(self):
        class Repeated(Stream):
            def perform(self, step):
                super().perform(step)
                if step == "trigger":
                    self.exchange(a.lookup())

        d = definition(2)
        spec = retain(synthetic_entry(), "entry.single", "entry.expanded")
        frozen = business.expectation(definition=d, predicates=spec)

        def judge(s, packet=spec):
            return business.judge(definition=d, predicates=packet, frozen=frozen, raw=raw(s.rows),
                                  key=s.key, result=s.result, site=s.site)

        single, double = Stream(2), Repeated(2)
        first, second = judge(single), judge(double)
        self.assertTrue(first["matched"] and second["matched"])
        self.assertNotEqual(first["events"], second["events"])
        self.assertTrue(first["recorded"]["entry.single"])
        self.assertFalse(second["recorded"]["entry.single"])
        self.assertNotEqual(read(single)["actual"], read(double)["actual"])
        with self.assertRaisesRegex(Blocked, "changed-business-predicates"):
            judge(double, synthetic_entry())
        extra = [r for r in double.rows if r.get("path") == a.OPTIONS and r["event"] == "service"][-1]
        extra["query"] = a.lookup(page=2).split("?")[1]
        double.trace[-1]["query"] = parse_qs(extra["query"])
        double.reanchor()
        self.assertEqual(judge(double)["differences"], ["entry.after"])
        del double.row("view")["state"]["open"]
        double.reanchor()
        with self.assertRaises(Blocked):
            judge(double)

    def test_scopes_cannot_replace_generations_observed_states_or_save_reads(self):
        for n, name in ((30, "generation/2.arrival"), (30, "state/issued.target"),
                        (30, "state/release-0.marker"), (11, "cold.resolved"), (24, "deny/options"),
                        (210, "save.put"), (210, "save.direct"), (210, "save.stored"), (210, "save.refresh")):
            d = definition(n)
            packet = synthetic_packet(d)
            self.assertIn(name, packet["checks"])
            with self.subTest(n=n, name=name), self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=retain(packet, name))
        d = definition(30)
        spec = retain(synthetic_packet(d), "state/pending-0.approver", "state/settled.error")
        business.expectation(definition=d, predicates=spec)
        stream = Stream(30)
        args = dict(definition=d, key=stream.key, result=stream.result, site=stream.site,
                    record_only=spec["record_only"])
        proof = business.recompute(**args, raw=raw(stream.rows))
        self.assertEqual(set(proof["recorded"]), set(spec["record_only"]["relations"]))
        frame = next(r for r in stream.rows if r.get("point") == "pending-0")
        del frame["state"]["signals"]["details"]
        stream.reanchor()
        with self.assertRaises(Blocked):
            business.recompute(**args, raw=raw(stream.rows))

    def test_browse_and_retry_intermediates_have_their_own_precommitted_coverage(self):
        for n in (*scenarios.BROWSE, 23):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            packet = synthetic_packet(d)
            with self.subTest(n=n):
                issued = [k for k in catalog["checks"] if k.startswith("state/issued.")]
                self.assertTrue(issued)
                first = "state/release-"+str(d["parameters"]["order"][0])
                self.assertTrue(any(k.startswith(first+".") for k in catalog["coverage"][0]))
                selected = retain(packet, *issued, first+".next-disabled")
                business.expectation(definition=d, predicates=selected)
                for group in catalog["coverage"]:
                    with self.assertRaisesRegex(Blocked, "invalid-record-only"):
                        business.expectation(definition=d, predicates=retain(packet, *group))
                for mandatory in ("generation/1.arrival", "generation/1.upstream"):
                    with self.assertRaises(Blocked):
                        business.expectation(definition=d, predicates=retain(packet, mandatory))
        for n in (30, 209):
            d = definition(n)
            catalog = business.predicates_for(definition=d)
            for point in d["parameters"]["states"]:
                names = [k for k in catalog["checks"] if k.startswith("state/"+point+".")]
                self.assertTrue(names and not set(names).intersection(catalog["recordable"]))

    def test_recorded_retry_frame_is_recomputed_and_never_replaces_delivery(self):
        d, s = definition(23), Stream(23)
        name = "state/issued.next-disabled"
        change = "change/release-0.same-disabled"
        scope = retain(synthetic_packet(d), name, change)["record_only"]

        def measure(retention=scope):
            s.reanchor()
            return business.recompute(definition=d, record_only=retention, raw=raw(s.rows), key=s.key,
                                      result=s.result, site=s.site)

        before = measure()
        issued = next(r["state"] for r in s.rows if r.get("point") == "issued")
        issued["disabled"] = False
        present = measure()
        self.assertNotEqual(before["actual"], present["actual"])
        self.assertTrue(present["checks"]["state/issued.next-present"])
        next(r["state"] for r in s.rows if r.get("point") == "release-0")["disabled"] = False
        before = measure()
        single = retain(synthetic_packet(d), name)["record_only"]
        prior = measure(single)
        issued["disabled"] = True
        changed = measure()
        self.assertNotEqual(prior["actual"], measure(single)["actual"])
        self.assertEqual(before["actual"], changed["actual"])
        self.assertNotEqual(before["recorded"][name], changed["recorded"][name])
        self.assertNotEqual(before["recorded"][change], changed["recorded"][change])
        self.assertNotEqual(before["events"], changed["events"])
        self.assertTrue(changed["checks"]["generation/1.controlled-error"])
        self.assertTrue(changed["checks"]["view/5:retry.unheld"])
        s.row("delivery")["failed"] = True
        with self.assertRaises(Blocked):
            measure()

    def test_changes_follow_issued_and_arrival_order_with_a_separate_window(self):
        for n in (13, 14, 17, 18, 23):
            with self.subTest(n=n):
                s = Stream(n)
                frames = {e["point"]: e["state"] for e in s.rows if e["event"] == "state"}
                first = str(s.p["order"][0])
                loading_frame(frames["pending-0"])
                loading_frame(frames["issued"])
                loading_frame(frames["release-"+first], False)
                frames["release-"+first]["query"] = s.cat.name
                s.reanchor()
                checks = read(s)["checks"]
                self.assertEqual(checks["change/issue-0.loading"], "off-on")
                self.assertEqual(checks["change/release-"+first+".loading"], "on-off")
                self.assertTrue(checks["window/loading"])
                self.assertTrue(checks["window/held-0.loading"])
                self.assertFalse(checks["state/settled.loading"])
                if n != 23:
                    last = str(s.p["order"][1])
                    key = "change/release-"+last+".same-query"
                    frames["release-"+last]["query"] = s.cat.name
                    s.reanchor()
                    self.assertTrue(read(s)["checks"][key])
                    frames["release-"+last]["query"] = s.cat.label(101)
                    s.reanchor()
                    self.assertFalse(read(s)["checks"][key])
                else:
                    self.assertTrue(checks["view/5:retry.unheld"])
                    self.assertEqual(checks["change/retry.loading"], "off-off")
                del frames["issued"]["signals"]["loading"]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_received_generations_and_dom_loading_have_distinct_sources(self):
        for n in (13, 14, 23, 30, 39, 209):
            with self.subTest(n=n):
                s = Stream(n)
                order = s.p["order"]
                issued = list(range(1, len(order)+1))
                if n in (13, 14):
                    loading_frame(next(e["state"] for e in s.rows if e.get("point") == "pending-0"))
                    s.reanchor()
                proof = read(s)
                values = proof["values"]
                self.assertEqual(values["state/issued"]["held"], issued)
                self.assertFalse(values["state/issued"]["loading"])
                if n in (13, 14):
                    self.assertTrue(proof["checks"]["window/held-0.loading"])
                    self.assertFalse(proof["checks"]["window/held-0.throughout-loading"])
                    self.assertFalse(proof["checks"]["window/held-1.loading"])
                raw_fields = business.observations_for(definition=definition(n), raw=raw(s.rows), key=s.key,
                                                       result=s.result, site=s.site)
                owners = {r["request"]: r["index"]+1 for r in s.rows if r["event"] == "upstream"}
                self.assertEqual(len(raw_fields["timeline"]), len(raw_fields["frames"]))
                for item, event in zip(raw_fields["timeline"], raw_fields["frames"]):
                    self.assertEqual(item["frame"], event["seq"])
                    for request, generation in item["held"]:
                        self.assertEqual(owners[request], generation)
                for index in order:
                    issued.remove(index+1)
                    self.assertEqual(values["state/release-"+str(index)]["held"], issued)
                self.assertEqual(values["state/settled"]["held"], [])

    def test_loading_needs_the_actual_list_message_and_not_an_unrelated_alert(self):
        s = Stream(13)
        frame = next(e["state"] for e in s.rows if e.get("point") == "issued")
        frame["signals"]["alerts"] = [[None, True, "Loading..."]]
        loading_frame(s.row("view")["state"])
        s.reanchor()
        checks = read(s)["checks"]
        self.assertFalse(checks["window/loading"])
        self.assertTrue(checks["all-frames/loading"])
        self.assertFalse(checks["state/issued.next-present"])
        loading_frame(frame)
        for bad in ([], [False], [-1], [1], [0, 0]):
            frame["signals"]["loading"] = bad
            s.reanchor()
            with self.subTest(bad=bad), self.assertRaisesRegex(Blocked, "wrong-directory-loading"):
                read(s)

    def test_stale_change_does_not_equate_different_unknown_labels(self):
        s = Stream(13)
        frames = {e["point"]: e["state"] for e in s.rows if e["event"] == "state"}
        frames["release-1"].update(query="unknown-before", pager="Page 2")
        frames["release-0"].update(query="unknown-after", pager="Group 2")
        s.reanchor()
        proof = read(s)
        self.assertEqual(proof["values"]["state/release-1"]["query"], proof["values"]["state/release-0"]["query"])
        self.assertFalse(proof["checks"]["change/release-0.same-query"])
        self.assertFalse(proof["checks"]["change/release-0.same-pager"])
        frames["release-0"].update(query="unknown-before", pager="Page 2")
        s.reanchor()
        checks = read(s)["checks"]
        self.assertTrue(checks["change/release-0.same-query"])
        self.assertTrue(checks["change/release-0.same-pager"])

    def test_member_dom_visibility_and_usability_are_not_interchangeable(self):
        for issue in ("usable", "hidden", "disabled", "covered", "offscreen", "detached", "different-id"):
            with self.subTest(issue=issue):
                s = Stream(25)
                frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["name"] == "approver")
                member_frame(s, frame, shown=issue not in ("hidden", "detached"), hit=issue == "usable",
                             disabled=issue == "disabled")
                if issue == "offscreen":
                    frame["boxes"][1][2] = frame["width"]
                elif issue == "detached":
                    frame["signals"]["members"][0][3] = None
                    frame["choices"].clear()
                    for lines in (frame["boxes"], frame["surfaces"], frame["signals"]["details"]):
                        lines.pop()
                elif issue == "different-id":
                    for line in (frame["boxes"][1], frame["surfaces"][1], frame["signals"]["details"][1],
                                 frame["signals"]["members"][0]):
                        line[0] = ui.APPROVER+"option-2"
                s.reanchor()
                proof = read(s)
                values = proof["values"]["view/3:approver"]
                self.assertEqual(len(values["members"]), 1)
                self.assertEqual(len(values["candidates"]), 1)
                self.assertIs(proof["checks"]["view/3:approver.choices"], issue in ("usable", "disabled", "covered"))
                self.assertIs(proof["checks"]["view/3:approver.available"], issue == "usable")

    def test_hidden_approver_generation_does_not_establish_visible_delivery(self):
        s = Stream(30)
        frame = next(e["state"] for e in s.rows if e.get("point") == "release-1")
        member_frame(s, frame, shown=False, hit=False, marker=s.cat.marker(30, 2)+" ")
        name = ui.APPROVER+"option-3"
        label = s.cat.marker(30, 2)+" Person "+s.cat.key+"b · "+s.cat.account("b")+"@example.com · Representative"
        for line in (frame["boxes"][1], frame["surfaces"][1], frame["signals"]["details"][1],
                     frame["signals"]["members"][0]):
            line[0] = name
        frame["choices"][0] = frame["fullChoices"][0] = frame["signals"]["members"][0][2] = label
        s.reanchor()
        before = read(s)["checks"]
        self.assertTrue(before["state/release-1.choices"])
        self.assertEqual(before["presentation/release-1.choices"], "empty")
        self.assertEqual(before["presentation/release-1.available"], "empty")
        frame["surfaces"][1][1:3] = ["visible", True]
        frame["signals"]["members"][0][1] = True
        s.reanchor()
        after = read(s)["checks"]
        self.assertEqual(after["presentation/release-1.choices"], "current")
        self.assertEqual(after["presentation/release-1.available"], "current")
        self.assertFalse(after["change/release-1.same-visible"])

    def test_member_index_text_and_visibility_must_reconcile_with_the_same_frame(self):
        for issue in ("absent", "label", "not-boxed", "name", "hidden", "wrong-index", "boolean", "duplicate"):
            with self.subTest(issue=issue):
                s = Stream(25)
                frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["name"] == "approver")
                member_frame(s, frame)
                member = frame["signals"]["members"][0]
                if issue == "absent":
                    del frame["signals"]["members"]
                elif issue == "duplicate":
                    frame["signals"]["members"].append(member)
                    frame["fullChoices"].append(member[2])
                elif issue == "label":
                    frame["fullChoices"][0] = "unrelated"
                elif issue == "name":
                    member[0] = ui.APPROVER+"option-2"
                elif issue == "hidden":
                    member[1] = False
                else:
                    member[3] = {"not-boxed": None, "boolean": True, "wrong-index": 0}[issue]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_scoped_get_count_never_exempts_ownership_source_or_semantics(self):
        d = definition(25)
        packet = retain(synthetic_packet(d), "option-count", "candidate-count")
        business.expectation(definition=d, predicates=packet)

        def measure(change):
            class Extra(Stream):
                def perform(self, step):
                    super().perform(step)
                    if step == "open" and change == "repeat":
                        self.exchange(a.lookup())
                    if step == "open" and change == "different":
                        self.exchange(a.lookup(page=2))
                    if step == "choose-999" and change == "mixed":
                        self.exchange(a.candidates(self.db["sources"][1], self.cat.target))
                    if step == "first" and change == "stray":
                        self.exchange(a.lookup())
            sample = Extra(25)
            return business.recompute(definition=d, record_only=packet["record_only"], raw=raw(sample.rows),
                                      key=sample.key, result=sample.result, site=sample.site)

        first, repeated = measure("single"), measure("repeat")
        self.assertEqual(first["actual"], repeated["actual"])
        self.assertTrue(first["recorded"]["option-count"])
        self.assertFalse(repeated["recorded"]["option-count"])
        for change in ("different", "stray"):
            self.assertFalse(measure(change)["checks"]["read-actions"])
        with self.assertRaisesRegex(Blocked, "wrong-directory-source"):
            measure("mixed")

    def test_nonessential_focus_tag_does_not_decide_a_cold_lookup(self):
        s = Stream(11)
        before = read(s)
        s.row("view")["state"]["focused_tag"] = "DIV"
        s.reanchor()
        after = read(s)
        self.assertEqual(before["actual"], after["actual"])
        self.assertNotEqual(before["vector"], after["vector"])

    def test_unrelated_page_error_and_focus_transitions_are_retained_only(self):
        class Extra(Stream):
            def perform(self, step):
                super().perform(step)
                if step == "wait-700":
                    self.emit("error", failure="page-error")
                    self.dom(None, "focusin")

        expected = business.expectation(definition=definition(2), predicates=synthetic_entry())
        sample = Extra(2)
        seen = read(sample)
        self.assertEqual(seen["actual"], expected)
        self.assertEqual(seen["values"]["page_errors"], 1)
        self.assertEqual(sample.rows[-1]["first_error"], sample.row("error")["seq"])
        self.assertNotEqual(seen["events"], read(Stream(2))["events"])

    def test_member_generation_and_visible_path_are_relations_not_coincidences(self):
        s = Stream(30)
        names = business.Symbols(s.cat, s.db, s.p)
        marker = s.cat.marker(30, 1)
        items = [dict(user_id=i, email=s.cat.account(tag)+"@example.com", representative=i == 1,
                      directory_member_external_id="member-"+s.cat.key+tag,
                      display_name=marker+" Person "+s.cat.key+tag)
                 for i, tag in enumerate(("a", "peer"), 1)]
        def reply():
            return names.reply(a.CANDIDATES, canonical(dict(code=200, data=dict(items=items))).decode())

        self.assertTrue(business.rules.membership(reply(), 3, generation="G1"))
        self.assertFalse(business.rules.membership(reply(), 3, generation="G2"))
        self.assertFalse(business.rules.membership(reply(), 3, "B", "G1"))
        items[0]["user_id"] = 2
        self.assertFalse(business.rules.membership(reply(), 3, generation="G1"))
        frame = dict(options=[[ui.PICKER+"option-D3", True, ["P3", "D3"]],
                              [ui.PICKER+"option-D4", True, ["P4", "D4"]]])
        self.assertTrue(business.rules.offered(frame, [3, 4]))
        frame["options"][0][-1][0] = "P4"
        self.assertFalse(business.rules.offered(frame, [3, 4]))
        frame["options"][0] = [ui.PICKER+"option-D3", False, ["P3", "D3"]]
        self.assertFalse(business.rules.offered(frame, [3, 4]))

    def test_keyboard_needs_native_tab_focus_and_no_pointer_or_substitute_click(self):
        for n, change in ((213, "focus"), (215, "keydown"), (214, "pointer"), (216, "typing"),
                          (28, "click"), (213, "untrusted")):
            with self.subTest(n=n, change=change):
                s = Stream(n)
                events = [r for r in s.rows if r["event"] == "dom"]
                if change == "focus":
                    events[1]["target"] = ui.PICKER+"search"
                elif change == "keydown":
                    events[0]["key"] = "Enter"
                elif change == "untrusted":
                    events[1]["trusted"] = False
                elif change == "typing":
                    next(r for r in events if r["input_type"] == "keydown"
                         and r["target"] == ui.PICKER+"search")["input_type"] = "focusin"
                else:
                    events[1].update(input_type="pointerdown" if change == "pointer" else "click",
                                     pointer="mouse", detail=1 if change == "click" else None)
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_symbolic_values_preserve_full_paths_members_and_business_messages(self):
        s = Stream(22)
        names = business.Symbols(s.cat, s.db, s.p)
        self.assertEqual([names.value(s.cat.path(k)) for k in (3, 4, 101, 999)],
                         ["P3", "P4", "P101", "P999"])
        self.assertEqual(names.displayed(s.cat.path(4)+s.cat.dept(4)), ["P4", "D4"])
        self.assertEqual(names.displayed("Person "+s.cat.key+"a · "+s.cat.account("a")+"@example.com · Representative"),
                         ["person:rep", "email:rep", "representative"])
        self.assertEqual(names.displayed("Loading..."), ["loading"])
        self.assertEqual(names.displayed("No active matched members for this department"), ["no-candidates"])
        self.assertEqual(names.displayed("Failed to load departments."), ["load-error"])
        self.assertEqual(names.displayed("Isolated controlled failure"), ["controlled-error"])

    def test_reopen_entry_uses_the_runtime_from_the_right_read_only_phase(self):
        s = Stream(2)
        red = retain(synthetic_entry(), "entry.expanded")
        green = retain(synthetic_entry(), "entry.single")
        pair = dict(red=red["record_only"], candidate=green["record_only"])
        ctx = SimpleNamespace(site=dict(local=dict(name=s.site)),
                              plan=dict(freeze=dict(retention=[None, pair] + [None] * 214,
                                                    inspector=fingerprint("synthetic-inspector"),
                                                    directory=dict(mapping=[{}, dict(stable_id="example-2")],
                                                                   logical=["unit-1", "unit-2"]))))
        for phase, purpose, expected in (("provision", "comparison", red),
                                         ("inspect-restore", "comparison", red),
                                         ("inspect-promotion", "comparison", green),
                                         ("inspect-promotion", "site-read", green)):
            with self.subTest(purpose=purpose, phase=phase):
                runtime = dict(VERSION)
                data = {"read-response": s.result}
                if purpose == "comparison":
                    data["comparison-runtime"] = runtime
                def prior(effect):
                    self.assertEqual((purpose, effect), ("site-read", ["promote"]))
                    return {"site": dict(state=dict(runtime=runtime))}
                facts = SimpleNamespace(save=data.__setitem__, get=data.__getitem__, prior=prior, intent=dict(action=phase),
                                        raw=lambda key: {"read-events": raw(s.rows)}[key])
                args = (ctx, facts, s.probe, s.p, s.key)
                kwargs = dict(prefix="read-", purpose=purpose)
                original = business.confirmed(*args, collect=True, **kwargs)
                self.assertEqual(original, business.expectation(definition=definition(2), predicates=expected))
                self.assertEqual(business.confirmed(*args, **kwargs), original)
                if phase in ("provision", "inspect-restore"):
                    with self.assertRaisesRegex(Blocked, "wrong-comparison-phase"):
                        business.confirmed(*args, prefix="read-", purpose="site-read")
                if purpose == "comparison":
                    facts.intent["action"] = "inspect-promotion" if expected is red else "provision"
                    with self.assertRaisesRegex(Blocked, "changed-business-observation"):
                        business.confirmed(*args, **kwargs)
                    facts.intent["action"] = "measure"
                    with self.assertRaisesRegex(Blocked, "wrong-comparison-phase"):
                        business.confirmed(*args, **kwargs)
                    facts.intent["action"] = phase
                runtime["commit"] = "7"*40
                with self.assertRaisesRegex(Blocked, "wrong-directory-runtime"):
                    business.confirmed(*args, **kwargs)
                runtime.update(VERSION)
                data["read-business"]["actual"] = fingerprint("forged")
                with self.assertRaisesRegex(Blocked, "changed-business-observation"):
                    business.confirmed(*args, **kwargs)

    def test_all_auxiliary_signals_keep_raw_geometry_titles_and_focus_separate(self):
        for n in scenarios.AUXILIARY:
            with self.subTest(n=n):
                s = Stream(n)
                view = s.row("view")["state"]
                view.update(boxes=[[ui.TRIGGER, False, 5, 10, 120, 28]],
                            surfaces=[[ui.TRIGGER, "visible", True, None]],
                            focused=ui.TRIGGER, focused_tag="BUTTON", open="true")
                details = [ui.TRIGGER, "combobox", None, s.cat.path(3), "true", 120, 205, 28, 28]
                view["signals"].update(details=[details], list=[0, 23, 340, 340, 128, 530, "listbox"],
                                       list_owner=[ui.PICKER+"menu", "DIV"])
                s.reanchor()
                original = business.observations_for(definition=definition(n), raw=raw(s.rows), key=s.key,
                                                      result=s.result, site=s.site)
                self.assertTrue(any(e["trusted"] and "related" in e for e in original["dom"]))
                self.assertEqual(original["frames"][0]["state"], view)
                self.assertEqual(s.check()["supplement"], s.p["supplement"])
                self.assertEqual(s.check()["put"], 0)
                first = read(s)
                details[6] += 3
                view["signals"]["list"][1] += 2
                view["signals"]["page_ms"] += 20
                s.reanchor()
                self.assertEqual(read(s)["actual"], first["actual"])
                self.assertNotEqual(read(s)["vector"], first["vector"])
                details[3] = s.cat.path(4)
                s.reanchor()
                self.assertNotEqual(read(s)["actual"], first["actual"])
                details[2] = s.cat.path(3)
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)
                details[2] = None
                s.reanchor()
                del s.row("dom")["related"]
                with self.assertRaises(Blocked):
                    read(s)

    def test_receipt_reconstruction_requires_the_body_and_never_imports_a_pass(self):
        s = Stream(2)
        raw_values = dict(definition=definition(2), key=s.key, result=s.result, site=s.site)
        report = business.observations_for(raw=raw(s.rows), **raw_values)
        for reply in report["replies"]:
            req = report["requests"][reply["request_index"]]["request"]
            self.assertEqual(req["seq"], reply["response"]["request"])
            self.assertEqual(req["seq"], reply["body"]["request"])
        del s.row("body")["body"]
        with self.assertRaises(Blocked):
            business.observations_for(raw=raw(s.rows), **raw_values)
        s = Stream(2)
        s.result["vector"]["passed"] = True
        s.rows[-1]["result"] = fingerprint(s.result)
        with self.assertRaises(Blocked):
            read(s)

    def test_four_save_reads_can_record_stale_results_but_not_change_scope(self):
        for kind in ("direct", "refresh", "stored", "other-member", "other-source"):
            with self.subTest(kind=kind):
                s = Stream(210)
                first = read(s)
                self.assertEqual(first["values"]["replace_all"], first["values"]["stored"])
                if kind in ("direct", "refresh"):
                    if kind == "direct":
                        rid = [r["seq"] for r in s.rows if r.get("path") == a.CONFIGS
                               and r.get("channel") == "api"][1]
                        reply = s.rows[rid]
                    else:
                        rid = [r for r in s.rows if r["event"] == "attached"][-1]["request"]
                        reply = next(r for r in s.rows if r["event"] == "body" and r["request"] == rid)
                    reply.update(a.body_fact(a.CONFIGS, canonical(settings(s.data()))))
                else:
                    for db in [r for r in s.rows if r["event"] == "database-response"][1:]:
                        d = decode(db["raw"].encode())
                        if kind == "stored":
                            d["rows"][-1][1] = d["all"][-2][2] = s.cat.target
                        elif kind == "other-member":
                            d["rows"][-1][2] = d["all"][-2][3] = 2
                        else:
                            d["all"][-1][-1] = False
                        db["raw"] = a.encode(d).decode()
                s.reanchor()
                if kind.startswith("other-"):
                    with self.assertRaises(Blocked):
                        read(s)
                else:
                    self.assertNotEqual(first["actual"], read(s)["actual"])
                    self.assertEqual(s.check()["put"], 1)

    def test_independent_entry_has_no_dependency_on_originals(self):
        d, spec = definition(2), synthetic_entry()
        expected = business.expectation(definition=d, predicates=spec)
        s = Stream(2)
        facts = read(s)
        self.assertEqual(facts["checks"], spec["checks"])
        self.assertEqual(facts["projection"], fingerprint(facts["values"]))
        self.assertEqual(facts["actual"], expected)
        self.assertEqual(facts["vector"], fingerprint(s.result["vector"]))
        self.assertEqual(facts["events"], sha256(raw(s.rows)))
        self.assertNotEqual(facts["actual"], facts["vector"])
        wrong = dict(d, stable_id="another")
        with self.assertRaises(Blocked):
            business.expectation(definition=wrong, predicates=spec)
        for bad in ({"passed": True}, dict(spec, actual=expected), dict(spec, schema="arbitrary"),
                    dict(spec, checks={}), dict(spec, checks={"ignore": "*"}), facts["values"],
                    dict(spec, checks=dict(spec["checks"], database=1)),
                    dict(spec, checks=dict(spec["checks"], database=False)),
                    dict(spec, checks=dict(spec["checks"], location="True")),
                    dict(spec, checks=dict(spec["checks"], **{"entry.before": "exec()"}))):
            with self.assertRaises(Blocked):
                business.expectation(definition=d, predicates=bad)

    def test_pixels_are_evidence_but_visibility_occlusion_and_disabled_matter(self):
        s = Stream(27)
        view = next(e for e in s.rows if e.get("name") == "geometry" and e["event"] == "view")
        def observation(x, *, width=100, disabled=False, visibility="visible", hit=True):
            view["state"]["signals"]["details"] = [[ui.TRIGGER, None, None, None, None, width, width, 20, 20]]
            view["state"].update(boxes=[[ui.TRIGGER, disabled, x, 72, width, 20]],
                                 surfaces=[[ui.TRIGGER, visibility, hit, None]])
            s.reanchor()
            return read(s)
        first, moved = observation(30), observation(32)
        self.assertNotEqual(first["vector"], moved["vector"])
        self.assertNotEqual(first["events"], moved["events"])
        self.assertEqual(first["actual"], moved["actual"])
        for changed in (observation(300), observation(32, width=0), observation(32, disabled=True),
                        observation(32, visibility="hidden"), observation(32, hit=False)):
            self.assertNotEqual(first["actual"], changed["actual"])
        view["state"]["surfaces"].clear()
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)

    def test_axis_containment_can_be_bound_independently_of_a_second_axis(self):
        d = definition(27)
        prefix = "view/1:geometry/"+ui.TRIGGER
        x, y = prefix+".inside-x", prefix+".inside-y"
        spec = retain(synthetic_packet(d), y)
        business.expectation(definition=d, predicates=spec)
        s = Stream(27)
        state = next(row["state"] for row in s.rows if row["event"] == "view" and row["name"] == "geometry")
        box = [ui.TRIGGER, False, 5, 8, 100, 22]
        state.update(boxes=[box], surfaces=[[ui.TRIGGER, "visible", True, None]])
        state["signals"]["details"] = [[ui.TRIGGER, None, None, None, None, 100, 100, 22, 22]]

        def measure(left, top):
            box[2:4] = [left, top]
            s.reanchor()
            return business.recompute(definition=d, record_only=spec["record_only"],
                                      raw=raw(s.rows), key=s.key, result=s.result, site=s.site)

        within = measure(state["width"]-100, state["height"]-22)
        below = measure(5, state["height"]-21)
        left = measure(-1, 8)
        self.assertEqual(within["actual"], below["actual"])
        self.assertNotEqual(within["events"], below["events"])
        self.assertTrue(within["recorded"][y])
        self.assertFalse(below["recorded"][y])
        self.assertTrue(below["checks"][x])
        self.assertFalse(left["checks"][x])
        self.assertNotEqual(within["actual"], left["actual"])

    def test_first_department_border_uses_the_same_frame_and_never_a_later_box(self):
        for n, point in ((27, "geometry"), (211, "tap"), (212, "tap-next"), (215, "key-Enter")):
            with self.subTest(n=n):
                s = Stream(n)
                event = next(e for e in s.rows if e["event"] == "view" and e["name"] == point)
                frame = event["state"]
                prefix = f'view/{event["index"]}:{point}/first-option.'
                names = [ui.PICKER+"all", *(ui.PICKER+"option-"+s.cat.dept(i) for i in (21, 22))]
                frame["boxes"] = [[k, False, 0, 40, 100, 16] for k in names]
                frame["surfaces"] = [[k, "visible", True, None] for k in names]
                frame["signals"]["details"] = [[k, "option", None, None, None, 100, 100, 16, 16] for k in names]
                frame["options"] = [s.cat.path(i) for i in (21, 22)]
                frame["signals"]["options"] = [[k, True, text]
                                                  for k, text in zip(names, ["all", *frame["options"]])]
                s.reanchor()
                normal = read(s)
                for attr in ("inside-x", "inside-y", "visible", "enabled", "hit"):
                    self.assertIs(normal["checks"][prefix+attr], True)
                frame["signals"]["options"].insert(1, [names[1], False, frame["options"][0]])
                s.reanchor()
                self.assertFalse(read(s)["checks"][prefix+"visible"])
                del frame["signals"]["options"][1]
                frame["boxes"][1][1:4] = [True, -1, 40]
                s.reanchor()
                moved = read(s)
                self.assertIs(moved["checks"][prefix+"inside-x"], False)
                self.assertIs(moved["checks"][prefix+"inside-y"], True)
                self.assertIs(moved["checks"][prefix+"enabled"], False)
                self.assertNotEqual(normal["actual"], moved["actual"])
                for items in (frame["boxes"], frame["surfaces"], frame["signals"]["details"]):
                    del items[1]
                s.reanchor()
                with self.assertRaises(Blocked):
                    read(s)

    def test_listbox_focus_is_distinct_from_list_presence_and_active_option(self):
        d = definition(213)
        key = "view/1:key-Enter.focus"
        spec = synthetic_packet(d)
        spec["checks"][key] = "listbox"
        business.expectation(definition=d, predicates=spec)
        s = Stream(213)
        frame = next(e["state"] for e in s.rows if e["event"] == "view" and e["index"] == 1)
        frame.update(focused=ui.PICKER+"menu", focused_tag="DIV")
        signals = frame["signals"]
        signals.update(list=[0, 0, 80, 80, 100, 160, "listbox"], list_owner=[ui.PICKER+"menu", "DIV"],
                       active=ui.PICKER+"option-"+s.cat.dept(3))
        s.reanchor()
        self.assertEqual(read(s)["checks"][key], "outside")
        signals["list_focus"] = True
        s.reanchor()
        self.assertEqual(read(s)["checks"][key], "listbox")
        for change in (dict(list=None), dict(list_focus=1), dict(list_owner=[ui.TRIGGER, "BUTTON"])):
            old = dict(signals)
            signals.update(change)
            s.reanchor()
            with self.assertRaises(Blocked):
                read(s)
            signals.update(old)
        frame["focused_next"] = True
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)
        frame["focused_next"] = False
        del signals["list_focus"]
        s.reanchor()
        with self.assertRaises(Blocked):
            read(s)

    def test_cold_lookup_and_echo_are_product_facts(self):
        class Idle(Stream):
            def exchange(self, path, *args, **kwargs):
                if not path.startswith(a.OPTIONS):
                    return super().exchange(path, *args, **kwargs)

        s = Stream(11)
        idle = Idle(11)
        self.assertEqual(idle.result["vector"]["lookups"], [])
        self.assertNotEqual(read(s)["actual"], read(idle)["actual"])
        point = next(e for e in s.rows if e.get("point") == "cold-resolved")
        point["state"]["label"] = s.cat.path(999)
        s.reanchor()
        first = read(s)
        for label in (s.cat.label(999), s.cat.target, s.cat.path(3), None):
            point["state"]["label"] = label
            s.reanchor()
            self.assertNotEqual(read(s)["actual"], first["actual"])
        point["state"]["label"] = s.cat.path(999)
        option = next(e for e in s.rows if e.get("path") == a.OPTIONS)
        option["query"] = a.lookup(selected=s.cat.dept(101)).split("?")[1]
        s.trace[-1]["query"] = parse_qs(option["query"])
        s.reanchor()
        self.assertNotEqual(read(s)["actual"], first["actual"])
        s.result["vector"]["lookups"][0]["selected_id"] = [s.cat.target]
        s.rows[-1]["result"] = fingerprint(s.result)
        with self.assertRaises(Blocked):
            read(s)

    def test_observed_old_put_data_differs_from_success_and_cannot_replace_other_reads(self):
        s = Stream(210)
        first = read(s)
        rid = s.row("put-response")["request"]
        for event in s.rows:
            if event.get("request") == rid and "body" in event:
                event.update(a.body_fact(a.CONFIGS, canonical(settings(s.data()))))
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s.row("put-response").update(a.body_fact(a.CONFIGS, canonical(settings(s.db))))
        with self.assertRaises(Blocked):
            read(s)

    def test_business_key_is_not_an_unordered_or_partial_count(self):
        for n in (1, 3, 4, 12, 13, 16, 23, 24, 30, 37, 85, 209, 210, *scenarios.AUXILIARY):
            with self.subTest(n=n):
                d, s = definition(n), Stream(n)
                result = read(s)
                self.assertEqual(result["values"].keys(), business.fields_for(definition=d).keys())
                self.assertEqual(result["actual"], read(Stream(n, site="ae-private-another-site"))["actual"])
                if n in scenarios.SERIES:
                    p = d["parameters"]
                    for position, i in enumerate(p["order"]):
                        item = result["values"]["generation/"+str(i+1)]
                        self.assertEqual(item[:2], [position+1, p["variants"][i]])
                    with self.assertRaises(Blocked):
                        business.fields_for(definition=dict(d, stable_id="unrelated"))
                    moved = synthetic_packet(d)
                    moved["checks"]["elsewhere"] = moved["checks"].pop("state/issued.target")
                    with self.assertRaises(Blocked):
                        business.expectation(definition=d, predicates=moved)

    def test_releases_display_only_observed_markers_and_diagnostic_members(self):
        s = Stream(next(n for n in scenarios.SERIES if scenarios.recipe(n, fingerprint("key"))[1]["variants"]
                        == ["ok", "diagnostic", "error"]))
        first = read(s)
        frame = next(r for r in s.rows if r.get("point") == "release-1")["state"]
        frame["diagnostics"] = s.cat.marker(s.n, 2)
        name = "quota-reset-unmatched-representatives"
        frame["boxes"] = [[name, False, 10, 10, 60, 12]]
        frame["surfaces"] = [[name, "visible", True, None]]
        frame["signals"]["details"] = [[name, None, None, None, None, 60, 60, 12, 12]]
        frame["signals"]["diagnostic"] = [name, True, frame["diagnostics"]]
        s.reanchor()
        measured = read(s)
        self.assertNotEqual(first["actual"], measured["actual"])
        self.assertEqual(measured["values"]["state/release-1"]["diagnostic"], ["G2"])
        self.assertEqual(measured["values"]["generation/2"][3][2][0][0], "member:missing")
        self.assertEqual(measured["values"]["generation/3"][3], 503)
        self.assertEqual(measured["values"]["generation/3"][2][0], 200)
        frame["diagnostics"] = frame["signals"]["diagnostic"][2] = s.cat.marker(s.n, 1)
        s.reanchor()
        self.assertNotEqual(measured["actual"], read(s)["actual"])
        s.row("delivery")["failed"] = True
        with self.assertRaises(Blocked):
            read(s)

    def test_same_count_wrong_role_config_and_timing_not_repairable(self):
        for n, kind in ((24, "principal"), (3, "clock"), (12, "source"), (2, "version")):
            s = Stream(n)
            if kind == "principal":
                s.replace("principal", role="admin")
            elif kind == "clock":
                s.replace("action", page_ms=s.tick+1)
            elif kind == "source":
                switched = next(e for e in s.rows if e["event"] == "database-response" and e["operation"] == "switch")
                switched["raw"] = a.encode(dict(decode(switched["raw"].encode()), source=10)).decode()
            else:
                req = next(e for e in s.rows if e.get("path") == a.VERSION)
                s.rows[req["seq"]].update(a.body_fact(a.VERSION, canonical(dict(code=200, data={}))))
            s.reanchor()
            with self.subTest(kind=kind), self.assertRaises(Blocked):
                read(s)

    def test_observable_permission_status_and_page_values_are_not_measurement_errors(self):
        s = Stream(24)
        first = read(s)
        req = next(e for e in s.rows if e.get("path", "").startswith(a.OPTIONS))
        reply, error = s.rows[req["seq"]:req["seq"]+2]
        reply.update(status=401, **a.body_fact(a.OPTIONS, canonical(dict(code=401))))
        error.update(status=401)
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s = Stream(5)
        first = read(s)
        req = next(e for e in s.rows if e.get("path") == a.OPTIONS)
        req["query"] = a.lookup(page=50).split("?")[1]
        s.trace[1]["query"] = parse_qs(req["query"])
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])
        s = Stream(28)
        first = read(s)
        req = next(e for e in s.rows if e.get("path") == a.CANDIDATES)
        req["query"] = a.candidates(10, s.cat.dept(101)).split("?")[1]
        s.trace[-1]["query"] = parse_qs(req["query"])
        s.reanchor()
        self.assertNotEqual(first["actual"], read(s)["actual"])

    def test_matrix_http_failure_is_measured_only_with_its_original_error(self):
        class Failing(Stream):
            def direct(self, path):
                if path != a.lookup(page=6):
                    return super().direct(path)
                rid = self.emit("service", method="GET", channel="api", path=path)
                body = dict(code=503)
                self.emit("response", request=rid, status=503, **a.body_fact(path, a.encode(body)))
                self.emit("error", request=rid, status=503)
                return body

        s = Failing(1)
        s.result["vector"]["direct"][1][1] = 503
        s.rows[-1]["result"] = fingerprint(s.result)
        self.assertEqual(read(s)["values"]["api"][3][2:], [503, 503])
        s.replace("error", status=504)
        with self.assertRaises(Blocked):
            read(s)

    def test_refresh_final_document_read_and_destination_must_agree(self):
        for issue in ("path", "document", "location", "address", "attached", "request", "missing", "duplicate"):
            s = Stream(210)
            refresh = s.row("refresh")
            frame = [r for r in s.rows if r["event"] == "attached"][-1]
            if issue == "path":
                refresh["path"] = "/unrelated"
            elif issue == "document":
                docs = [r for r in s.rows if "document" in r]
                docs[-1]["document"] = "section=other"
            elif issue == "location":
                s.replace("location", path="/admin/users")
            elif issue == "address":
                next(r for r in s.rows if r.get("point") == "after-refresh")["state"]["address"] = "/admin/users"
            elif issue == "attached":
                frame["path"] = "/admin/users"
            elif issue == "request":
                frame["request"] = s.row("attached")["request"]
            else:
                pos = s.rows.index(refresh)
                s.rows[pos:pos+1] = [] if issue == "missing" else [refresh, deepcopy(refresh)]
                for index, event in enumerate(s.rows, 1):
                    event["seq"] = index
                    if event.get("request", 0) > pos:
                        event["request"] += -1 if issue == "missing" else 1
            s.reanchor()
            with self.subTest(issue=issue), self.assertRaises(Blocked):
                read(s)
