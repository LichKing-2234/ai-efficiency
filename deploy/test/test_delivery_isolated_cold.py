"""Offline same-version controls for the browser evidence and the real public field port."""
from unittest.mock import patch

import test_delivery_isolated as unit
import test_delivery_isolated_execution as execution
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.flow import wire
from delivery_support import sha
from isolated import evidence, probe, store


def cold_sample(catalog, key, *, alter=None, selections=(101,)):
    """Test-owned records, including the deployed page and both independent readbacks."""
    sample = unit.Receipts()
    sample.key = key
    events = sample.api()[:2]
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
    events.append(dict(event="navigate", path="/admin/users?department_id=" + catalog.target))
    events.append(dict(event="wait", point="navigate"))
    for path in ("/admin/users", "/assets/example.js"):
        rid = len(events) + 2
        events.extend([dict(event="service", method="GET", channel="browser", path=path, query=""),
                       dict(event="response", request=rid, status=200, channel="browser", path=path),
                       dict(event="asset", request=rid, path=path, size=3, sha=sha("asset"))])
    events.append(dict(event="resume", point="navigate"))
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
            return self.observe(lambda events, _: events.append(row))

        for key in ("Tab", "Enter", None):
            self.assertEqual(append(dict(event="dom", key=key, input_type="keydown"))["dom"], 1)
        for row in (dict(event="wait", key="e"*64), dict(event="resume", dataset="another"),
                    dict(event="wait", probe="api.name"), dict(event="dom", key="d"*64),
                    dict(event="identity", role="admin"), dict(event="intent"), dict(event="supplement"),
                    dict(event="delivery"), dict(event="other")):
            with self.subTest(row=row), self.assertRaisesRegex(Blocked, "wrong-isolated-frame"):
                append(row)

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
                events.append(page)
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
            events.append(dict(event="filtered", path="/api/v1/telemetry/web-vitals", method="POST"))
            events.append(dict(event="wait", point="unrelated", query="selected_id=" + self.catalog.other))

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
    split = False
    response_change = None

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
        if self.response_change:
            raw = change_response(raw, *self.response_change)
        self.originals[holder, key] = interleave(raw, split=True) if self.split else raw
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
        self.reject_first("wrong-isolated-frame", split=True)

    def test_wrong_page_reply_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", change=RESPONSE_CHANGES[0])

    def test_controlled_page_without_release_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", change=RESPONSE_CHANGES[1])

    def test_controlled_script_without_release_is_not_an_observation(self):
        self.reject_first("wrong-browser-response", change=RESPONSE_CHANGES[2])

    def test_red_provision_retains_the_uncredited_response_without_reissuing(self):
        before = self.step("preflight", self.early)
        job = self.jobs["provision"] = self.job(
            "provision", dict(self.early, preflight=self.anchor("preflight")), until=before["observed_at"]+300)
        self.response_change = RESPONSE_CHANGES[0]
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

    def reject_first(self, reason, *, split=False, change=None):
        job = self.claim()
        self.split, self.response_change = split, change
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
