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


class Business(unit.Offline):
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
        with self.assertRaisesRegex(Blocked, "indistinguishable-business-baseline"):
            business.compile_predicates(**inputs, candidate=pair, red=red)
        old = retain(red, "entry.expanded")
        checked = business.compile_predicates(**inputs, candidate=pair, red=old)
        self.assertEqual(checked["selection"]["steps"][1]["record_only"], green["record_only"])
        self.assertNotEqual(checked["steps"][1]["expect"], checked["defect"])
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
        ctx = SimpleNamespace(site=dict(local=dict(name=s.site)),
                              plan=dict(freeze=dict(retention=[None] * 216,
                                                    directory=dict(mapping=[{}, dict(stable_id="example-2")],
                                                                   logical=["unit-1", "unit-2"]))))
        for purpose in ("site-read", "comparison"):
            with self.subTest(purpose=purpose):
                runtime = dict(VERSION)
                data = {"read-response": s.result}
                if purpose == "comparison":
                    data["comparison-runtime"] = runtime
                def prior(effect):
                    self.assertEqual((purpose, effect), ("site-read", ["promote"]))
                    return {"site": dict(state=dict(runtime=runtime))}
                facts = SimpleNamespace(save=data.__setitem__, get=data.__getitem__, prior=prior,
                                        raw=lambda key: {"read-events": raw(s.rows)}[key])
                args = (ctx, facts, s.probe, s.p, s.key)
                kwargs = dict(prefix="read-", purpose=purpose)
                original = business.confirmed(*args, collect=True, **kwargs)
                self.assertEqual(original, business.expectation(definition=definition(2), predicates=synthetic_entry()))
                self.assertEqual(business.confirmed(*args, **kwargs), original)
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
