"""Offline same-version controls for the browser evidence and the real public field port."""
from unittest.mock import patch

import test_delivery_isolated as unit
import test_delivery_isolated_execution as execution
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.flow import wire
from delivery_support import sha
from isolated import evidence, probe, store


def navigate(events, path):
    events.append(dict(event="navigate", path=path))
    events.append(dict(event="wait", point="navigate"))
    for route in (path.split("?")[0], "/assets/example.js"):
        rid = len(events) + 2
        events.extend([dict(event="service", method="GET", channel="browser", path=route, query=""),
                       dict(event="response", request=rid, status=200, channel="browser", path=route),
                       dict(event="asset", request=rid, path=route, size=3, sha=sha("asset"))])
    events.append(dict(event="resume", point="navigate"))


def deny_sample(catalog, key):
    sample = unit.Receipts()
    sample.key = key
    events = sample.api(browser=True)[:4]
    db = [dict(event="database-request", operation="read"),
          dict(event="database-response", operation="read", raw="{}")]
    permission = dict(path="/settings", approval=0)
    events.extend(db)
    navigate(events, "/settings?section=organization-login")
    events.extend([dict(event="state", point="permission", state=permission),
                   dict(event="wait", point="complete"), dict(event="resume", point="complete"), *db])
    sample.result = dict(trace=[], vector=dict(permission, blocked=[], responses=[], put=None, before=None,
                                              after=None, db_before={}, db_after={}))
    return sample.packet("browser.deny", events, dataset=catalog.key), sample.result


def cold_sample(catalog, key, *, alter=None, selections=(101,)):
    """Test-owned records, including the deployed page and both independent readbacks."""
    sample = unit.Receipts()
    sample.key = key
    events = sample.api(browser=True)[:4]
    source = dict(source=1, rows=[catalog.row(1, 1)])
    database = dict(source, name="Synthetic Directory")

    def readback():
        rid = len(events) + 2
        fields = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        items = [dict(zip(fields, row)) for row in source["rows"]]
        raw = canonical(dict(data=dict(current_directory_source_id=1, items=items)))
        events.extend([dict(event="service", method="GET", channel="api", path=probe.CONFIGS),
                       dict(event="response", request=rid, status=200, **probe.body_fact(probe.CONFIGS, raw)),
                       dict(event="database-request", operation="read"),
                       dict(event="database-response", operation="read", raw=canonical(database).decode())])

    readback()
    navigate(events, "/admin/users?department_id=" + catalog.target)
    trace, pending, responses = [], [], []
    for number in selections:
        department = catalog.dept(number)
        query = dict(selected_id=[department], page=["1"])
        trace.append(dict(path=probe.OPTIONS, query=query, method="GET", elapsed_ms=None))
        pending.append((len(events) + 2, department))
        events.append(dict(event="service", method="GET", channel="browser", path=probe.OPTIONS,
                           query=probe.urlencode(query, doseq=True)))
    entry = dict(label=catalog.target, width=1280)
    resolved = dict(label=catalog.path(101), width=1280)
    events.extend([dict(event="state", point="cold-entry", state=entry), dict(event="wait", point="cold-readback")])
    for rid, department in reversed(pending):
        raw = canonical(dict(data=dict(items=[dict(external_id=department)], page=1, page_size=20, total=1)))
        events.extend([dict(event="response", request=rid, status=200, channel="browser", path=probe.OPTIONS),
                       dict(event="body", request=rid, **probe.body_fact(probe.OPTIONS, raw))])
        responses.append(probe.browser_reply(probe.OPTIONS, "GET", 200, raw))
    events.extend([dict(event="resume", point="cold-readback"),
                   dict(event="state", point="cold-resolved", state=resolved),
                   dict(event="wait", point="complete"), dict(event="resume", point="complete")])
    readback()
    vector = dict(cold=resolved.copy(), lookups=[e["query"] for e in trace], blocked=[], put=None,
                  before=source, after=source, db_before=database, db_after=database, responses=responses)
    sample.result = dict(vector=vector, trace=trace)
    if alter:
        alter(events, sample.result)
    return sample.packet("browser.cold", events, dataset=catalog.key), sample.result


def drain(events, *callbacks):
    """results() runs after complete and before the last GET and database pair."""
    events[-3]["request"] += len(callbacks)
    events[-4:-4] = callbacks


def change_health(raw, change):
    rows = list(map(decode, raw.splitlines()))
    request, reply = rows[1:3]
    if change in ("missing", "late"):
        del rows[1:3]
        if change == "late":
            rows[-1:-1] = [request, reply]
    elif change == "duplicate":
        rows[3:3] = [dict(request, seq=-1), dict(reply, seq=-2, request=-1)]
    elif change in ("size", "sha"):
        del reply[change]
    elif change == "unanswered":
        del rows[2]
    elif change == "crossed":
        reply["request"] = 1
    elif change == "endpoint":
        request["path"] = probe.ME
    elif change == "channel":
        request["channel"] = "api"
    else:
        reply.update(change)
    return execution.resequence(rows)


def snapshots(events):
    return [e for e in events if e["event"] == "state"]


def lookup(events):
    return next(e for e in events if e["event"] == "service" and e["path"] == probe.OPTIONS)


RESPONSE_CHANGES = (("/admin/users", "path", probe.OPTIONS), ("/admin/users", "channel", "controlled"),
                    ("/assets/example.js", "channel", "controlled"))


def change_response(raw, path, field, value):
    records = list(map(decode, raw.splitlines()))
    request, = [e for e in records if e["event"] == "service" and e["path"] == path]
    reply, = [e for e in records if e["event"] == "response" and e["request"] == request["seq"]]
    reply[field] = value
    return b"".join(map(wire, records))


def interleave(raw, *, split, same_key=False):
    """Preserve both outer markers, result, timing and all service/response links."""
    rows = list(map(decode, raw.splitlines()))
    offset = next(i for i, e in enumerate(rows) if e["event"] == "wait" and e["point"] == "complete")
    start = dict(rows[0])
    if not same_key:
        start["key"] = "0"*64 if start["key"] != "0"*64 else "1"*64
    extra = [dict(rows[-1]), start] if split else [start]
    for row in extra:
        row["us"] = rows[offset]["us"]
        if "at_ns" in row:
            row["at_ns"] = rows[0]["at_ns"]
    if split:
        for row in rows[offset:]:
            if row.get("request", 0) > offset:
                row["request"] += len(extra)
        rows[offset:offset] = extra
    else:
        rows[offset] = start
    return b"".join(wire(dict(row, seq=i)) for i, row in enumerate(rows, 1))


class ColdEvents(unit.Offline):
    def setUp(self):
        super().setUp()
        self.site = self.s["local"]["name"]
        self.catalog = probe.Catalog(self.site)

    def observe(self, alter=None, *, selections=(101,)):
        raw, result = cold_sample(self.catalog, "d"*64, alter=alter, selections=selections)
        return evidence.check_capture(raw, "d"*64, "browser.cold", {}, result, site=self.site)

    def test_health_is_one_inline_precondition_and_never_an_application_request(self):
        key = "d"*64
        raw, result = cold_sample(self.catalog, key)

        def check(data):
            return evidence.check_capture(data, key, "browser.cold", {}, result, site=self.site)

        counts = check(raw)
        self.assertEqual((counts["relay"], counts["direct"], counts["ae_confirmed"], counts["confirmed"]),
                         (1, 3, 6, 7))
        for change in ("missing", "late", "duplicate", "size", "sha", "unanswered", "crossed", "endpoint",
                       "channel", dict(sha=sha("different")), dict(size=1), dict(size=True), dict(status=204),
                       dict(body="{}"), dict(path="/health"), dict(channel="relay")):
            with self.subTest(change=change), self.assertRaises(Blocked):
                check(change_health(raw, change))

    def test_failure_prefixes_before_and_during_health_or_browser_never_earn_credit(self):
        sample = unit.Receipts()
        sample.key, sample.result = "d"*64, dict(vector={}, trace=[], failure="TimeoutError")
        raw, _ = cold_sample(self.catalog, sample.key)
        rows = list(map(decode, raw.splitlines()))[1:-1]
        pos = next(i for i, e in enumerate(rows) if e["event"] == "service" and e["path"] == probe.OPTIONS)
        terminal = dict(event="error", failure="TimeoutError")

        def check(prefix):
            data = sample.packet("browser.cold", [*prefix, terminal], dataset=self.catalog.key)
            return evidence.check_capture(data, sample.key, "browser.cold", {}, sample.result, site=self.site)

        for length in (0, 1, 2):
            counts = check(rows[:length])
            self.assertEqual((counts["checkpoints"], counts["relay"], counts["unconfirmed"], counts["first_error"]),
                             (0, int(length > 0), int(length == 1), length+2))
        failure = dict(event="error", request=rows[pos]["seq"], failure="network")
        prefix = [*rows[:pos+1], failure]
        counts = check(prefix)
        self.assertEqual((counts["checkpoints"], counts["unconfirmed"], counts["first_error"]), (0, 1, pos+3))
        local = [*rows[:pos], dict(event="error", reason="blocked-non-local"), failure]
        self.assertEqual((check(local)["first_error"], check(local)["checkpoints"]), (pos+2, 0))
        for partial in (rows[:-3], rows[:-1]):  # final GET or database read interrupted
            self.assertEqual(check(partial)["checkpoints"], 0)
        for bad in (local + [failure], [*rows, dict(event="error", failure="page-error")],
                    prefix + [failure], prefix + [next(e for e in rows if e.get("request") == failure["request"])],
                    [*rows[:pos+1], dict(failure, request=999)], rows[2:]):
            with self.assertRaises(Blocked):
                check(bad)

    def test_async_callbacks_drain_before_final_source_or_permission_database(self):
        key = "d"*64
        for name, sample, tail in (("browser.cold", cold_sample, 4), ("browser.deny", deny_sample, 2)):
            raw, result = sample(self.catalog, key)

            def check(data):
                return evidence.check_capture(data, key, name, {}, result, site=self.site)

            counts = check(raw)
            self.assertEqual(counts["checkpoints"], 1)
            for e in map(decode, raw.splitlines()):
                if e["event"] not in ("asset", "body"):
                    continue
                args = raw, e["event"], e.get("path")
                self.assertEqual(check(execution.move_callback(*args, before_end=tail)), counts)
                for late in range(tail):
                    with self.subTest(probe=name, event=e["event"], offset=late), self.assertRaises(Blocked):
                        check(execution.move_callback(*args, before_end=late))

    def test_page_errors_and_filtered_aborts_have_distinct_origins(self):
        filtered = dict(event="filtered", method="POST", path="/api/v1/telemetry/web-vitals")
        page = dict(event="error", failure="page-error")

        def observe(*extra):
            def add(events, result):
                rid = len(events) - 4 + 2
                drain(events, *(dict(e, request=rid) if e.get("request") == "filter" else e for e in extra))
            return self.observe(add)

        network = dict(event="error", request="filter", failure="network")
        counts = observe(filtered, page, network)
        self.assertEqual((counts["error"], counts["filtered"], counts["confirmed"], counts["checkpoints"]),
                         (2, 1, 7, 1))
        for case in ((network,), (filtered, network, network), (filtered, dict(network, request=None)),
                     (dict(filtered, method="GET"),), (dict(filtered, path=probe.OPTIONS),),
                     (dict(page, request=2),), (dict(network, request=2),), (dict(network, request=999),),
                     (dict(network, request=True),), (dict(event="error", reason="blocked-write"),)):
            with self.subTest(case=case), self.assertRaises(Blocked):
                observe(*case)

    def test_single_request_boundary(self):
        key = "d"*64
        raw, result = cold_sample(self.catalog, key)

        def check(data):
            return evidence.check_capture(data, key, "browser.cold", {}, result, site=self.site)

        self.assertEqual(check(raw)["checkpoints"], 1)
        for split in (False, True):
            for same_key in (False, True):
                with self.subTest(split=split, same_key=same_key), self.assertRaisesRegex(
                        Blocked, "wrong-isolated-frame"):
                    check(interleave(raw, split=split, same_key=same_key))

    def test_browser_events_cannot_change_identity_or_claim_another_probe_phase(self):
        def append(row):
            return self.observe(lambda events, _: drain(events, row))

        for key in ("Tab", "Enter", None):
            press = dict(event="dom", key=key, input_type="keydown", target="admin-department-picker-search",
                         next=False, pointer=None, trusted=True, at_us=5)
            self.assertEqual(append(press)["dom"], 1)
        for row in (dict(event="wait", key="e"*64), dict(event="resume", dataset="another"),
                    dict(event="wait", probe="api.name"), dict(event="dom", key="d"*64),
                    dict(event="identity", role="admin"), dict(event="intent"), dict(event="supplement"),
                    dict(event="delivery"), dict(event="other")):
            with self.subTest(row=row), self.assertRaisesRegex(Blocked, "wrong-isolated-frame"):
                append(row)

    def read_input(self, row, cleanup):
        if not cleanup:
            return self.observe(lambda events, _: drain(events, row))
        sample = unit.Receipts()
        sample.key = "d"*64
        raw, result = cold_sample(self.catalog, sample.key)
        prefix = list(map(decode, raw.splitlines()))[1:-5]
        sample.result = dict(failure="TimeoutError", trace=result["trace"], vector=dict(blocked=[], put=None))
        stop = dict(event="error", failure=sample.result["failure"])
        data = sample.packet("browser.cold", [*prefix, stop, row, stop], dataset=self.catalog.key)
        return evidence.check_capture(data, sample.key, "browser.cold", {}, sample.result, site=self.site)

    def test_ordinary_listener_filters_before_writing_an_entry(self):
        base = dict(event="dom", target=None, key=None, next=True, pointer=None, at_us=0, trusted=False)
        for cleanup in (False, True):
            for kind in ("keydown", "input", "click", "focusin", "focusout", "touchstart"):
                row = dict(base, input_type=kind)
                for change in (dict(key="Tab"), dict(target="quota-reset-approver-field", pointer="pen")):
                    with self.subTest(cleanup=cleanup, kind=kind, change=change):
                        self.assertEqual(self.read_input(dict(row, **change), cleanup)["dom"], 1)
                for change in ({}, dict(target="admin-department-picker-search", pointer="")):
                    with self.subTest(cleanup=cleanup, kind=kind, change=change), self.assertRaisesRegex(
                            Blocked, "wrong-directory-input"):
                        self.read_input(dict(row, **change), cleanup)

            wheel = dict(base, key="Tab", input_type="wheel", x=1, y=1, delta=2, mode=0)
            with self.assertRaisesRegex(Blocked, "wrong-directory-input"):
                self.read_input(wheel, cleanup)

    def test_listener_fields_apply_to_results_and_interrupted_cleanup(self):
        press = dict(event="dom", target=None, input_type="pointerdown", key=None, at_us=42, next=False,
                     pointer="mouse", trusted=True, x=1.25, y=2.0)
        for cleanup in (False, True):
            def check(row):
                return self.read_input(row, cleanup)

            counts = check(press)
            self.assertEqual((counts["dom"], counts["checkpoints"]), (1, int(not cleanup)))
            for field in sorted(press.keys() - {"event"}):
                # Losing the event kind first makes the decimal slots unidentifiable.
                reason = "invalid-json-number" if field == "input_type" else "wrong-directory-input"
                with self.subTest(cleanup=cleanup, field=field), self.assertRaisesRegex(Blocked, reason):
                    check({k: v for k, v in press.items() if k != field})
            for change in (dict(node=1), dict(x=True), dict(at_us=False), dict(delta=100)):
                with self.subTest(cleanup=cleanup, change=change), self.assertRaisesRegex(Blocked, "wrong-directory-input"):
                    check(dict(press, **change))

    def test_document_script_and_business_replies_require_their_own_route_and_channel(self):
        key = "d"*64
        raw, result = cold_sample(self.catalog, key)

        def check(data):
            return evidence.check_capture(data, key, "browser.cold", {}, result, site=self.site)

        self.assertEqual(check(raw)["checkpoints"], 1)
        for path in ("/admin/users", "/assets/example.js", probe.OPTIONS):
            for field, value in (("path", "/other"), ("channel", "controlled"), ("channel", "api")):
                with self.subTest(path=path, field=field, value=value), self.assertRaisesRegex(
                        Blocked, "wrong-browser-response"):
                    check(change_response(raw, path, field, value))
            for field in ("path", "channel"):
                records = list(map(decode, raw.splitlines()))
                reply, = [e for e in records if e["event"] == "response" and e.get("path") == path]
                del reply[field]
                with self.subTest(path=path, missing=field), self.assertRaisesRegex(Blocked, "wrong-browser-response"):
                    check(b"".join(map(wire, records)))

    def test_assets_and_bodies_are_unique_and_follow_their_own_response(self):
        def alter(events, result):
            page, script = [e for e in events if e["event"] == "asset"]
            body, = [e for e in events if e["event"] == "body"]
            if fault == "late":
                # Asset bytes may finish after an unrelated response.
                events[events.index(page)] = dict(event="wait", point="unrelated")
                drain(events, page)
            elif fault == "missing":
                events[events.index(page)] = dict(event="wait", point="unrelated")
            elif fault in ("early", "early-body"):
                row = page if fault == "early" else body
                i = events.index(row)
                events[i-1], events[i] = events[i], events[i-1]
            elif fault == "extra-script":
                rid = len(events) + 2
                events.extend([dict(event="service", channel="browser", method="GET", path="/assets/other.js"),
                               dict(event="response", request=rid, channel="browser", path="/assets/other.js", status=200)])
            elif fault == "direct-reply":
                events[-3].update(channel="browser", path=probe.CONFIGS)
            elif fault == "direct-asset":
                events.append(dict(script, request=2))
            elif fault == "business-asset":
                events.append(dict(script, request=body["request"], path=probe.OPTIONS))
            elif fault == "foreign-asset":
                events.append(dict(script, request=9999))
            elif fault == "crossed":
                page["request"], script["request"] = script["request"], page["request"]
            elif fault == "duplicate":
                events.append(script.copy())
            elif fault == "channel":
                script["channel"] = "controlled"
            else:
                events.append(dict(body, request=page["request"]))

        fault = "late"
        self.assertEqual(self.observe(alter)["checkpoints"], 1)
        for fault in ("missing", "early", "early-body", "extra-script", "direct-reply", "direct-asset",
                      "business-asset", "foreign-asset", "crossed", "duplicate", "channel", "asset-body"):
            with self.subTest(fault=fault), self.assertRaises(Blocked):
                self.observe(alter)

    def test_failed_attempt_preserves_a_partial_asset_but_rejects_a_contradictory_reply(self):
        raw, _ = cold_sample(self.catalog, "d"*64)
        records = list(map(decode, raw.splitlines()))
        partial = records[1:next(i for i, row in enumerate(records) if row["event"] == "asset")]
        sample = unit.Receipts()
        sample.key, sample.result = "d"*64, dict(vector={}, trace=[], failure="timeout")

        def read():
            data = sample.packet("browser.cold", [*partial, dict(event="error", failure="timeout")],
                                 dataset=self.catalog.key)
            return evidence.check_capture(data, sample.key, "browser.cold", {}, sample.result, site=self.site)

        self.assertEqual(read()["checkpoints"], 0)
        partial[-1]["channel"] = "controlled"
        with self.assertRaisesRegex(Blocked, "wrong-browser-response"):
            read()

    def test_raw_projection_preserves_defects_and_ignores_unrelated_events(self):
        counts = self.observe()
        self.assertEqual((counts["checkpoints"], counts["state"], counts["option_queries"], counts["put"]),
                         (1, 2, 1, 0))

        def alternate(events, result):
            # The URL requested 0101. An actual 0102 echo remains measurable, never a verdict.
            snapshots(events)[1]["state"]["label"] = result["vector"]["cold"]["label"] = self.catalog.path(102)
            lookup(events)["query"] = "page=%31&selected_id=" + self.catalog.target
            drain(events, dict(event="filtered", path="/api/v1/telemetry/web-vitals", method="POST"),
                  dict(event="wait", point="unrelated", query="selected_id=" + self.catalog.other))

        counts = self.observe(alternate)
        self.assertEqual((counts["checkpoints"], counts["filtered"], counts["option_queries"]), (1, 1, 1))

    def test_cold_snapshots_are_distinct_ordered_and_bound_to_the_final_vector(self):
        def change(events, result):
            first, last = snapshots(events)
            if fault == "waits":
                first["event"] = last["event"] = "wait"
            elif fault == "reverse":
                first["point"], last["point"] = last["point"], first["point"]
            elif fault == "too-early":
                pause = next(e for e in events if e.get("point") == "cold-readback")
                left, right = events.index(pause), events.index(last)
                events[left], events[right] = last, pause
            elif fault == "duplicate":
                events.append(last.copy())
            elif fault == "absent":
                first["event"] = "resume"
            elif fault == "missing-field":
                del result["vector"]["cold"]
            elif fault == "missing-label":
                del last["state"]["label"], result["vector"]["cold"]["label"]
            else:
                last["state"]["label"] = self.catalog.other if fault == "id" else self.catalog.path(102)

        for fault in ("id", "path", "waits", "duplicate", "absent", "reverse", "too-early",
                      "missing-field", "missing-label"):
            with self.subTest(fault=fault), self.assertRaises(Blocked):
                self.observe(change)

    def test_lookup_order_is_request_order_even_when_replies_arrive_reversed(self):
        self.assertEqual(self.observe(selections=(101, 102))["option_queries"], 2)
        with self.assertRaisesRegex(Blocked, "changed-cold-lookups"):
            self.observe(lambda _, result: result["vector"]["lookups"].reverse(), selections=(101, 102))
        # A missing request is observable. A reported lookup without any service event is not.
        self.assertEqual(self.observe(selections=())["option_queries"], 0)
        with self.assertRaisesRegex(Blocked, "changed-cold-lookups"):
            self.observe(lambda _, result: result["vector"]["lookups"].append(dict(page=["1"])), selections=())

    def test_option_queries_are_derived_from_service_events_including_blank_and_repeated_values(self):
        def change(events, result):
            row = lookup(events)
            if fault == "unrecorded":
                del result["vector"]["lookups"]
            elif fault == "extra":
                result["vector"]["lookups"] *= 2
            elif fault == "changed":
                row["query"] = row["query"].replace(self.catalog.target, self.catalog.other)
            else:
                row["query"] += "&selected_id=" + ("" if fault == "blank" else self.catalog.other)

        for fault in ("changed", "blank", "repeated", "unrecorded", "extra"):
            with self.subTest(fault=fault), self.assertRaisesRegex(Blocked, "changed-cold-lookups"):
                self.observe(change)


class ColdPort(execution.PublicJobs):
    """Use test-owned originals only. All seals, field entry points and reductions use the pinned code."""
    conflict = False
    mutate = None

    def pins(self):
        super().pins()
        for phase in ("candidate", "red"):
            self.config["bindings"][phase][0]["probe"] = "browser.cold"

    def query(self, holder, script, command, *args):
        if command != "browser.cold":
            return super().query(holder, script, command, *args)
        key = args[0]
        self.assertNotIn((holder, key), self.originals)
        raw, result = cold_sample(self.catalog, key)
        events = list(map(decode, raw.splitlines()))
        events[0]["at_ns"], events[-1]["at_ns"] = 500*10**9 + 5, 500*10**9 + 8
        if self.conflict:
            snapshots(events)[1]["state"]["label"] = self.catalog.path(102)
        raw = b"".join(map(wire, events))
        self.originals[holder, key] = self.mutate(raw) if self.mutate else raw
        return result

    def claim(self):
        self.verified()
        item = dict(case="name", step="query", mode="read")
        assignment = self.step("assign", item)["instance"]
        args = dict(item, instance=assignment["id"], token=sha("test-only-claim"),
                    executor=self.executor, assignment=self.anchor("assign"))
        self.jobs["measure"] = self.job("measure", args)
        return self.jobs["measure"]

    def test_first_conflict_remains_unknown_without_a_second_observation(self):
        job = self.claim()
        self.conflict = True
        self.probes.reset_mock()
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason="changed-cold-state"))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertTrue({"response", "events", "failure"} <= facts.index.keys())
        self.assertFalse({"counts", "measurement-proof"} & facts.index.keys())
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.assertEqual(self.api.original(job)["outcome"], "unknown")
        self.assertEqual(sum(c.args[2] == "browser.cold" for c in self.probes.call_args_list), 1)

    def test_interleaved_raw_stream_never_earns_a_measurement_proof(self):
        self.reject_first("wrong-isolated-frame", lambda raw: interleave(raw, split=True))

    def test_wrong_page_reply_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", lambda raw: change_response(raw, *RESPONSE_CHANGES[0]))

    def test_controlled_page_without_release_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", lambda raw: change_response(raw, *RESPONSE_CHANGES[1]))

    def test_controlled_script_without_release_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", lambda raw: change_response(raw, *RESPONSE_CHANGES[2]))

    def test_no_health_check_never_earns_a_measurement_proof(self):
        self.reject_first("missing-relay-check", lambda raw: change_health(raw, "missing"))

    def test_late_body_never_earns_a_measurement_proof(self):
        self.reject_first("wrong-browser-close", lambda raw: execution.move_callback(raw, "body"))

    def test_red_provision_retains_the_uncredited_response_without_reissuing(self):
        before = self.step("preflight", self.early)
        job = self.jobs["provision"] = self.job(
            "provision", dict(self.early, preflight=self.anchor("preflight")), until=before["observed_at"]+300)
        self.mutate = lambda raw: change_response(raw, *RESPONSE_CHANGES[0])
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason="wrong-browser-response"))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        key = fingerprint([facts.key, "comparison", "provision", "name", "query"])[7:]
        holder = facts.get("instance")["resources"]["probe"]["id"]
        self.assertEqual(facts.raw(key + "-events"), self.originals[holder, key])
        self.assertFalse({key + "-counts", key + "-proof", "probe.json"} & facts.index.keys())
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(job)
        self.assertEqual(sum(c.args[2] == "browser.cold" for c in self.probes.call_args_list), 1)

    def reject_first(self, reason, mutate):
        job = self.claim()
        self.mutate = mutate
        self.probes.reset_mock()
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason=reason))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("events"), next(v for (_, k), v in self.originals.items() if k == facts.key[7:]))
        self.assertEqual(facts.get("failure"), result["data"])
        self.assertFalse({"counts", "measurement-proof"} & facts.index.keys())
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.assertEqual(self.api.original(job)["outcome"], "unknown")
        self.assertEqual(sum(c.args[2] == "browser.cold" for c in self.probes.call_args_list), 1)

    def test_reopening_rechecks_cold_queries_even_when_local_indexes_agree(self):
        job = self.claim()
        self.assertEqual(self.run_job(job)["data"]["outcome"], "observed")
        self.probes.reset_mock()
        for current in (job, self.jobs["provision"]):
            facts = store.Facts(self.root, current.accepted["request"]).load()
            prefix = "" if current is job else fingerprint(
                [facts.key, "comparison", "provision", "name", "query"])[7:] + "-"
            self.assertEqual(facts.get(prefix + "counts")["checkpoints"], 1)
            original = facts.raw(prefix + "events")
            holder_key, = [k for k, value in self.originals.items() if value == original]
            changes = [(change_response(original, *change), "wrong-browser-response")
                       for change in RESPONSE_CHANGES]
            changes.extend([(change_health(original, "missing"), "missing-relay-check"),
                            (change_health(original, "late"), "wrong-probe-request"),
                            (change_health(original, dict(sha=sha("wrong"))), "wrong-relay-response"),
                            (execution.move_callback(original, "body"), "wrong-browser-close"),
                            (execution.move_callback(original, path="/assets/example.js"), "wrong-browser-close")])
            # The local seal is unchanged. Only the independent holder now supplies a different response.
            expected = "changed-isolated-measurement" if current is job else "changed-site-events"
            for raw, _ in changes:
                with patch.dict(self.originals, {holder_key: raw}), self.assertRaisesRegex(Blocked, expected):
                    self.api.verify(current)
            # Mutate the local synthetic stream and refresh byte links to exercise semantic verification.
            records = list(map(decode, original.splitlines()))
            row = lookup(records)
            row["query"] = row["query"].replace(self.catalog.target, self.catalog.other)
            proof_name = prefix + "proof" if prefix else "measurement-proof"
            proof = facts.get(proof_name)
            for raw, reason in [(b"".join(map(wire, records)), "changed-cold-lookups"),
                                (interleave(original, split=True), "wrong-isolated-frame"), *changes]:
                proof["events"] = facts.index[prefix + "events"] = sha256(raw)
                facts.index[proof_name] = sha256(wire(proof))
                (facts.path / (prefix + "events")).write_bytes(raw)
                (facts.path / proof_name).write_bytes(wire(proof))
                (facts.path / "original").write_bytes(wire(facts.seal))
                self.assertIsNone(self.api.wait(current, 1))
                for reopen in (self.api.original, self.api.verify):
                    with self.subTest(prefix=prefix, fn=reopen.__name__, reason=reason), self.assertRaisesRegex(
                            Blocked, reason):
                        reopen(current)
        self.assertFalse(any(c.args[2] == "browser.cold" for c in self.probes.call_args_list))
