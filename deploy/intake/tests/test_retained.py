"""Anonymous values at the intake snapshot boundary. No directories, channels or live clocks."""
import struct
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[2])]
from delivery.common import Blocked, canonical, fingerprint as h, sha256
from delivery.flow import frame, wire
from intake import custody, retained
from intake.monitor import check_prefixes

AT = 1704067200
SEEN = AT * 1000 + 700
DONE = "validator.done.json"


def sample(*, linked=True, action="independent-site-check", terminal=False, failed=False, overlap=False,
           mixed=False, prior_dispatch=False, expires=AT+60, measured="done", named=False):
    """Only the projections joined by the archive. No private results or actual orders."""
    order, repo, source = h("order"), h("repo"), dict(tree=h("source"))
    policy = dict(order=order, source=source, issuer=h("issuer"), mode="public-rehearsal",
                  method="policy", decision="authorize", issued_at=AT-60,
                  expires_at=expires, actions=[action])
    grant = sha256(wire(policy))
    settings = dict(model="example", effort="example", instance=h("instance"), worktree="example") if named else {}
    run, actor, member = "run_example", h(["run_example", 1, settings]), h("member")
    layout = dict(binding=dict(id=run, consumer_generation=1), workers=dict(validator=settings))
    permit = dict(origin=dict(key=h("key")), pin=dict(source=source), binding=layout["binding"])
    header = dict(order=order, grant=grant, home=h("native"), location=h("root"), repo=repo)
    if linked:
        permit["goal"], header["site"] = h("goal"), True
    inputs = {"flow.json": order, "grant.json": grant, **{k + ".json": h(k)
              for k in ("field", "requirement", "previous")}}
    rows = {"inputs": inputs, "layout": layout, "receipt-grant": dict(grant=policy),
            "launch": dict(anchor=order, grant=grant, repo=repo),
            "open": dict(anchor=dict(permit=permit, order=h("root"), keys={"ae-rehearsal": h("issuer")}),
                         registration=dict(site=h("site")))}

    def add(log, name, at, data):
        log.append(dict(action=name, previous=h(log[-1]), at=at, data=data))
        return h(log[-1])

    logs = {k: [dict(action="open", data=deepcopy(header), at=AT-50, previous=h(k))]
            for k in ("driver", "authority", "executor")}
    driver, auth, jobs = logs.values()
    ready = dict(native=h("native"), **{k: h(v[0]) for k, v in logs.items()})
    if linked:
        association = dict(version=1, source=source, order=order, **{k: h(k) for k in
                           ("commission", "inspector", "oracle", "anchor", "promoted", "field", "requirement", "previous")})
        association["binding"] = sha256(wire(association))
        rows["receipt-site"] = dict(binding=association["binding"], record=h("record"))
        now = (AT-45)*1000
        intent = add(driver, "site-intent", AT-45, dict(order=order, grant=grant, key=h("key"), member=member,
                                                         at=now, until=now+50, ready=sha256(wire(ready))))
        reply = wire(dict(request=h("reply"), association=association))
        packet = struct.pack("!I", len(reply)) + reply
        note = dict(side="driver", order=order, stage="return", until=now+50, reply_to=h("reply"),
                    received=dict(complete=True, at=now+2, size=len(packet), digest=sha256(packet)))
        add(driver, "site-observed", AT-45, dict(key=h("key"), intent=intent, member=h(member), seen=wire(note).decode(),
                                                  returned=h(association), reason=None, at=now+3))
        add(driver, "site-received", AT-45, dict(association=association, at=now+6, received=now+2,
                                                  checked=now+4, trusted=now+5))

    if mixed:
        # An earlier independent-check uses the same filename under a different request.
        review = dict(action="independent-check")
        ident = dict(request=h(review), operation=h("earlier"))
        add(jobs, "accepted", AT-22, dict(request=review, accepted=dict(operation=ident["operation"])))
        worker = "00000000-0000-4000-8000-000000000001"
        src = dict(session=worker, taskId="task_before", dispatchId="ctx_before", reportPath="/example/first",
                   opened_at=AT-20, received_at=AT-18, receipt=h("first"), report=h("report"), mapping=h("map"))
        for name, digest in [(DONE, src["receipt"]), ("validator.report.json", src["report"]),
                             ("source.json", sha256(wire(src)))]:
            add(jobs, "retained", AT-18, dict(ident, value=dict(name=name, anchor=digest)))
        done = dict(request=h(review), worker=worker, data=dict(source=src), started_at=AT-20, at=AT-19)
        add(jobs, "terminal", AT-17, dict(ident, value=done))
        sealed = dict(src, sealed_at=AT-16)
        del sealed["received_at"]
        add(auth, "sealed", AT-16, dict(request=h(review), anchor=sha256(wire(done)), source=sealed))
    previous = dict(action="inspect-promotion")
    add(jobs, "accepted", AT-12, dict(request=previous))
    end = dict(request=h(previous), outcome=measured)
    add(jobs, "terminal", AT-11, dict(request=h(previous), value=end))
    measure = dict(request=h(previous), anchor=sha256(wire(end)))
    prior = add(auth, "sealed", AT-10, measure)
    scope = dict(lane="public-rehearsal", anchor=order, grant=grant, repo=repo, source=source, authority=h("issuer"))
    request = dict(action=action, scope=scope, arguments=dict(measurements=[measure["anchor"]]), manual=False, until=None)
    if named:
        request["arguments"]["acceptance"] = {"reference": h("accepted")}
    key, operation = h(request), h("operation")
    proof = dict(grant=grant, issuer=h("issuer"), method="policy", action=action, actor=actor, order=order,
                 request=key, at=AT-9, previous=prior)
    approval = dict(request=key, actor=actor, issuer=h("issuer"), method="policy", decision="authorize",
                    issued_at=AT-9, expires_at=min(expires, AT+45), evidence=sha256(wire(proof)))
    add(auth, "approved", AT-9, dict(request=key, proof=proof, approval=approval))
    ack = dict(request=key, approval=sha256(wire(approval)), actor=actor, at=AT-8, operation=operation)
    add(jobs, "accepted", AT-8, dict(accepted=ack, approval=deepcopy(approval), request=request))
    raw = {}

    def append(name, at, value):
        add(jobs, name, at, dict(request=key, operation=operation, value=value))

    def keep(name, body, at=AT, **values):
        raw[name] = body
        append("retained", at, dict(name=name, anchor=sha256(body), **values))
        return sha256(body)

    body = b"sample"
    if named:
        body += b"\n" + canonical(dict(command=["example"], order=order, request=key, operation=operation,
            approval=ack["approval"], measurements=[measure["anchor"]], acceptance=h(request["arguments"]["acceptance"])))
    spec = keep("spec", body, AT-8)
    append("issued", AT-7, "dispatch")
    assigned = dict(task="task_example", dispatch="ctx_example", sender="sender",
                    session="00000000-0000-4000-8000-000000000000",
                    dispatched_at="2023-12-31 23:59:55", created_at="2023-12-31T23:59:54Z")
    if named:
        runtime = dict(model=settings["model"], effort=settings["effort"], source="admitted")
        assigned.update(runtime=runtime, instance=settings["instance"], worktree=settings["worktree"])
    keep("dispatch.json", wire(assigned), AT-4)
    ids = dict(taskId=assigned["task"], dispatchId=assigned["dispatch"])
    task = keep("task.json", wire(dict(id=assigned["task"], dispatch=assigned["dispatch"], run=run,
                spec=spec, created_at=assigned["created_at"], completed_at="2024-01-01T00:00:00.650Z",
                status="completed")))
    completed = "2023-12-31T23:59:59.690Z" if prior_dispatch else "2024-01-01T00:00:00.690Z"
    linked_worker = dict(dispatch=dict(taskId=assigned["task"], id=assigned["dispatch"],
                         assigneeHandle=assigned["sender"], status="completed", dispatchedAt=assigned["dispatched_at"],
                         completedAt=completed))
    payload = dict(**ids, outcome="failed" if failed else "succeeded", reportPath="/example/report")
    if named:
        linked_worker["worker"] = dict(agentTerminalHandle=assigned["sender"], dispatchId=assigned["dispatch"],
                                       startOptions=dict(runtime=runtime))
        payload["workerSettings"] = dict(runtime=runtime)
    mapping = keep("validator.mapping.json", wire(linked_worker))
    message = {"type": "worker_done", "from": assigned["sender"], "payload": payload, "run_id": run,
               "to_handle": "run:" + run, "created_at": "2024-01-01T00:00:00.700Z"}
    # The original native JSON can differ byte-for-byte from a canonical wire frame.
    msg = keep(DONE, b" " + canonical(message), AT+1, **(dict(seen=SEEN) if linked and action == retained.ACTION else {}))
    if terminal:
        end = AT-1 if prior_dispatch else AT
        report = dict(**ids, request=key, session=assigned["session"], at=AT-2 if prior_dispatch else AT)
        result = dict(order=order, grant=grant, admission=h(driver[3]), request=key, operation=operation,
                      measurement=h(previous), terminal=measure["anchor"],
                      assignment=h(assigned), receipt=h("receipt"), reportPath=payload["reportPath"], report=report,
                      at=report["at"]*1000 + (650 if overlap else 600))
        if overlap:
            keep("site-consumption.json", wire(dict(order=order, grant=grant, request=key, assignment=h(assigned),
                 result=h(result), report=sha256(wire(report)), task=task, mapping=mapping, message=msg,
                 original=h("host"))), AT+1)
        keep("site-receipt.json", wire(result), AT+1)
        src = dict(**ids, session=assigned["session"], receipt=msg, mapping=mapping, opened_at=AT-5,
                   received_at=AT+1, report=keep("validator.report.json", wire(report), AT+1),
                   reportPath=payload["reportPath"])
        keep("source.json", wire(src), AT+1)
        append("terminal", AT+1, dict(request=key, approval=ack["approval"], actor=ack["actor"], worker=src["session"],
               started_at=AT-5, at=end, evidence=task, outcome="done", data=dict(source=deepcopy(src))))
    return dict(rows=rows, ready=ready, **logs), raw


def retained_event(data, name=DONE):
    return next(e for e in data["executor"] if e["action"] == "retained" and e["data"]["value"]["name"] == name)


def replace(data, raw, name, body):
    raw[name] = body
    retained_event(data, name)["data"]["value"]["anchor"] = sha256(body)


def first_completion(data, raw, source, clock):
    events = data["executor"]
    task = retained_event(data, "task.json")
    first = deepcopy(task)
    events.insert(events.index(task), first)
    first["data"]["value"]["name"] = "completion.json"
    replace(data, raw, "completion.json", wire(dict(source=source, clock=clock)))


def relink(data):
    events = data["executor"]
    for previous, event in zip(events, events[1:]):
        event["previous"] = h(previous)


def add_seal(data):
    terminal = data["executor"][-1]["data"]["value"]
    source = dict(terminal["data"]["source"], sealed_at=AT+2)
    del source["received_at"]
    seal = dict(request=terminal["request"], anchor=sha256(wire(terminal)), source=source)
    data["authority"].append(dict(action="sealed", at=AT+2, previous=h(data["authority"][-1]), data=seal))
    return source


def inspect(data, raw):
    events = data["executor"]
    with patch.object(custody, "time", SimpleNamespace(time=lambda: AT+10)):
        custody.check_seals(events, data["authority"])
    job = retained.validator(events, get=data["rows"].__getitem__, ready=wire(data["ready"]),
                             driver=data["driver"], authority=data["authority"])
    accepted = None
    for event in events:
        if event["action"] == "accepted":
            accepted = event["data"]
        elif event["action"] == "retained":
            retained.row(event, accepted, job)
    if job:
        retained.originals(job, raw)
        if "seen" in job:
            return job["seen"], job["at"]


class Retained(unittest.TestCase):
    def compare(self, data, raw, *, valid=True, linked=True):
        before = wire(data)
        for description, value in (("values", data), ("reopened", frame(before))):
            with self.subTest(form=description):
                if valid:
                    self.assertEqual(inspect(value, raw), (SEEN, AT+1) if linked else None)
                else:
                    with self.assertRaises(Blocked):
                        inspect(value, raw)
                self.assertEqual(wire(value), before)

    def prefixes(self, data, raw, conflict=None):
        """Check before the conflicting fact, at its first appearance, and after it."""
        relink(data)
        events = data["executor"]
        start = max(i for i, e in enumerate(events) if e["action"] == "accepted")
        visible = {}
        valid = True
        for index in range(start, len(events)):
            event = events[index]
            step = event["action"]
            if step == "retained":
                step = event["data"]["value"]["name"]
                if step in raw:
                    visible[step] = raw[step]
            if step == conflict:
                valid = False
            with self.subTest(through=step, conflict=conflict):
                self.compare(dict(data, executor=events[:index + 1]), visible,
                             valid=valid, linked=DONE in visible)
        self.assertEqual(valid, conflict is None)

    def test_completion_compares_only_its_own_source_as_soon_as_available(self):
        for source, ms, matching in (("task", 650, "task.json"), ("dispatch", 690, "validator.mapping.json")):
            for delta in (0, -1, 1):
                with self.subTest(source=source, delta=delta):
                    data, raw = sample(terminal=True)
                    clock = "2024-01-01T00:00:00.%03dZ" % (ms + delta)
                    first_completion(data, raw, source, clock)
                    self.prefixes(data, raw, matching if delta else None)
            for clock in ("2023-12-31T23:59:54.999Z", "2024-01-01T00:00:01Z"):
                data, raw = sample()
                first_completion(data, raw, source, clock)
                self.prefixes(data, raw, "completion.json")
        data, raw = sample()
        first_completion(data, raw, "other", "2024-01-01T00:00:00.650Z")
        self.prefixes(data, raw, "completion.json")

    def test_dispatch_and_native_completion_bounds_at_each_prefix(self):
        for name, key in (("task.json", "completed_at"), ("validator.mapping.json", "completedAt")):
            for stamp, ok in (("2023-12-31T23:59:54.999Z", False), ("2023-12-31T23:59:55Z", True),
                              ("2023-12-31T23:59:55.001Z", True), ("2024-01-01T00:00:01Z", False)):
                with self.subTest(name=name, stamp=stamp):
                    data, raw = sample()
                    doc = frame(raw[name])
                    row = doc if name == "task.json" else doc["dispatch"]
                    row[key] = stamp
                    replace(data, raw, name, wire(doc))
                    self.prefixes(data, raw, None if ok else name)

    def test_known_dispatch_task_and_mapping_conflicts_without_message(self):
        for name, changes in (
                ("dispatch.json", (("opened", AT-4), ("previous_seal", AT-11),
                                   ("created_at", "2023-12-31T23:59:56Z"),
                                   ("dispatched_at", "2023-12-31 23:59:57"))),
                ("task.json", (("id", "task_other"), ("dispatch", "ctx_other"), ("run", "run_other"),
                               ("status", "failed"), ("spec", h("other")), ("created_at", "2023-12-31T23:59:53Z"))),
                ("validator.mapping.json", (("taskId", "task_other"), ("id", "ctx_other"),
                                            ("status", "failed"), ("assigneeHandle", "other"),
                                            ("processIncarnation", "structured:other"),
                                            ("dispatchedAt", "2023-12-31 23:59:56")))):
            for field, other in changes:
                with self.subTest(file=name, field=field):
                    data, raw = sample()
                    doc = frame(raw[name])
                    row = doc["dispatch"] if name == "validator.mapping.json" else doc
                    row[field] = other
                    replace(data, raw, name, wire(doc))
                    self.prefixes(data, raw, name)

    def test_accepted_is_bound_before_the_dispatch_fence(self):
        for previous in ("done", "failed", "unknown"):
            data, raw = sample(terminal=True, mixed=True, measured=previous)
            self.prefixes(data, raw, None if previous == "done" else "accepted")
        for field in ("approval", "actor", "request"):
            data, raw = sample()
            accepted = next(e for e in reversed(data["executor"]) if e["action"] == "accepted")
            accepted["data"]["accepted"][field] = h("other")
            self.prefixes(data, raw, "accepted")
        data, raw = sample()
        data["driver"][2]["data"]["reason"] = "pending"
        self.prefixes(data, raw, "accepted")
        data, raw = sample(expires=AT-7)
        self.prefixes(data, raw, "issued")

    def test_partial_clock_bounds_and_same_second_creation(self):
        for stamp, agree in (("55Z", True), ("55.499Z", False), ("55.5Z", True), ("55.501Z", True)):
            for source, name, key in (("task", "task.json", "completed_at"),
                                       ("dispatch", "validator.mapping.json", "completedAt")):
                with self.subTest(source=source, stamp=stamp):
                    data, raw = sample()
                    # The original dispatch has only whole seconds. Creation is known more precisely.
                    for file in ("dispatch.json", "task.json"):
                        record = frame(raw[file])
                        record["created_at"] = "2023-12-31T23:59:55.500Z"
                        replace(data, raw, file, wire(record))
                    clock = "2023-12-31T23:59:" + stamp
                    first_completion(data, raw, source, clock)
                    doc = frame(raw[name])
                    row = doc if source == "task" else doc["dispatch"]
                    row[key] = clock
                    replace(data, raw, name, wire(doc))
                    self.prefixes(data, raw, None if agree else "completion.json")

    def test_recorded_bytes_missing_and_unrecorded_bytes_ignored(self):
        for name in ("spec", "dispatch.json", "completion.json", "task.json", "validator.mapping.json", DONE):
            with self.subTest(missing=name):
                data, raw = sample()
                first_completion(data, raw, "task", "2024-01-01T00:00:00.650Z")
                del raw[name]
                self.prefixes(data, raw, name)
        data, raw = sample()
        # Simulate an interrupted capture with later material outside the selected prefix.
        events = data["executor"]
        for name in ("dispatch.json", "task.json", "validator.mapping.json"):
            end = events.index(retained_event(data, name))
            unseen = dict(raw, **{DONE: b"unrecorded", "completion.json": b"unrecorded"})
            self.compare(dict(data, executor=events[:end+1]), unseen, linked=False)

    def test_partial_stops_see_only_the_known_side(self):
        for source in ("task", "dispatch"):
            for ms in (649, 650, 690):
                with self.subTest(source=source, ms=ms):
                    data, raw = sample()
                    first_completion(data, raw, source, "2024-01-01T00:00:00.%03dZ" % ms)
                    events = data["executor"]
                    end = events.index(retained_event(data, "task.json"))
                    stop = deepcopy(events[end])
                    stop["action"] = "blocked"
                    stop["data"]["value"] = "example-stop"
                    data["executor"] = events[:end+1] + [stop]
                    self.prefixes(data, raw, "task.json" if source == "task" and ms != 650 else None)

    def test_shared_worker_evidence_at_first_coexistence(self):
        for change in ("none", "worktree", "model", "worker", "message", "no-middle"):
            with self.subTest(change=change):
                data, raw = sample(named=True)
                assigned = frame(raw["dispatch.json"])
                if change == "worktree":
                    assigned["worktree"] = "another"
                if change == "model":
                    assigned["runtime"]["model"] = "another"
                if change == "no-middle":
                    del assigned["runtime"]
                replace(data, raw, "dispatch.json", wire(assigned))
                mapping = frame(raw["validator.mapping.json"])
                if change == "worker":
                    mapping["worker"]["dispatchId"] = "ctx_other"
                replace(data, raw, "validator.mapping.json", wire(mapping))
                if change in ("message", "no-middle"):
                    message = frame(raw[DONE].strip() + b"\n")
                    message["payload"]["workerSettings"]["runtime"]["model"] = "another"
                    replace(data, raw, DONE, wire(message))
                first = {"none": None, "worker": "validator.mapping.json", "message": DONE, "no-middle": DONE}
                self.prefixes(data, raw, first.get(change, "dispatch.json"))

    def test_spec_metadata_and_request_share_an_operation(self):
        for field in (None, "order", "approval", "request", "operation", "measurements", "acceptance"):
            with self.subTest(field=field):
                data, raw = sample(named=True)
                spec = raw["spec"]
                if field:
                    text, meta = spec.rsplit(b"\n", 1)
                    info = frame(meta + b"\n")
                    info[field] = [h("other")] if field == "measurements" else h("other")
                    spec = text + b"\n" + canonical(info)
                    replace(data, raw, "spec", spec)
                    # A task copying the altered specification does not corroborate it.
                    task = frame(raw["task.json"])
                    task["spec"] = sha256(spec)
                    replace(data, raw, "task.json", wire(task))
                self.prefixes(data, raw, "spec" if field else None)

    def test_spec_fields_remain_comparable_without_a_later_projection(self):
        data, raw = sample()
        accepted = next(e["data"] for e in reversed(data["executor"]) if e["action"] == "accepted")
        request, ack = accepted["request"], accepted["accepted"]
        for op in (ack["operation"], h("other")):
            info = dict(command=["example"], order=request["scope"]["anchor"], request=h(request),
                        approval=ack["approval"], operation=op, measurements=request["arguments"]["measurements"])
            spec = b"example\n" + canonical(info)
            replace(data, raw, "spec", spec)
            task = frame(raw["task.json"])
            replace(data, raw, "task.json", wire(dict(task, spec=sha256(spec))))
            self.prefixes(data, raw, None if op == ack["operation"] else "spec")

    def test_native_projections_do_not_fill_missing_fields(self):
        for field in ("task", "dispatch", "session", "sender"):
            with self.subTest(field=field):
                data, raw = sample()
                proof = frame(raw["dispatch.json"])
                proof[field] = ""
                replace(data, raw, "dispatch.json", wire(proof))
                self.prefixes(data, raw, "dispatch.json")
        data, raw = sample(failed=True)
        msg = frame(raw[DONE].strip() + b"\n")
        msg["payload"]["workerSettings"] = {"runtime": None}
        replace(data, raw, DONE, wire(msg))
        self.prefixes(data, raw)

    def test_first_native_clock_alone_uses_the_original_parser(self):
        # A single completion has no second copy. Keep the exact field for later comparison.
        data, raw = sample()
        first_completion(data, raw, "dispatch", "2024-01-01 00:00:00.690")
        self.prefixes(data, raw, "validator.mapping.json")

    def test_linked_only_and_exact_fields(self):
        for kwargs in (dict(linked=False), dict(action="independent-check"), dict(action="review-first")):
            data, raw = sample(**kwargs)
            self.compare(data, raw, linked=False)
            retained_event(data)["data"]["value"]["seen"] = SEEN
            self.compare(data, raw, valid=False)
        data, raw = sample()
        self.compare(data, raw)
        for name in ("task.json", "validator.mapping.json"):
            other = deepcopy(data)
            retained_event(other, name)["data"]["value"]["seen"] = SEEN
            self.compare(other, raw, valid=False)
        value = retained_event(data)["data"]["value"]
        value["extra"] = None
        self.compare(data, raw, valid=False)
        del value["extra"], value["seen"]
        self.compare(data, raw, valid=False)

    def test_two_validator_requests_in_one_snapshot(self):
        data, raw = sample(mixed=True)
        self.compare(data, raw)
        earlier = retained_event(data)["data"]["value"]
        earlier["seen"] = (AT-18)*1000
        self.compare(data, raw, valid=False)
        del earlier["seen"]
        self.compare(data, raw)
        later = data["executor"][-1]["data"]["value"]
        del later["seen"]
        self.compare(data, raw, valid=False)
        later["seen"] = SEEN
        later["anchor"] = earlier["anchor"]
        self.compare(data, raw, valid=False)

    def test_missing_link_mismatched_request_and_authority(self):
        for change in (
            lambda d: d["executor"][0]["data"].update(site=1),
            lambda d: d["driver"][0]["data"].pop("site"),
            lambda d: d["ready"].update(authority=h("other")),
            lambda d: d["driver"].pop(2),
            lambda d: d["driver"][2]["data"].update(reason="pending"),
            lambda d: d["driver"][2]["data"].update(seen=None),
            lambda d: d["driver"][2]["data"].update(seen=d["driver"][2]["data"]["seen"].replace(h("reply"), h("other"))),
            lambda d: d["rows"]["open"]["anchor"]["permit"].pop("goal"),
            lambda d: d["rows"]["open"]["anchor"]["keys"].update({"ae-rehearsal": h("other")}),
            lambda d: d["rows"]["receipt-site"].update(binding=h("other")),
            lambda d: d["rows"]["receipt-grant"]["grant"].update(issuer=h("other")),
            lambda d: d["rows"]["layout"]["workers"]["validator"].update(instance=h("other")),
            lambda d: d["authority"][-1]["data"]["proof"].update(action="independent-check"),
            lambda d: d["executor"][3]["data"]["accepted"].update(actor=h("other")),
            lambda d: d["executor"][3]["data"]["approval"].update(decision="deny"),
            lambda d: retained_event(d)["data"].update(operation=h("other")),
            lambda d: retained_event(d)["data"].update(request=h("other")),
            lambda d: d["executor"].append(deepcopy(retained_event(d))),
        ):
            data, raw = sample()
            change(data)
            self.compare(data, raw, valid=False)

    def test_arrival_is_first_native_read_not_file_or_seal_second(self):
        for seen in (False, None, str(SEEN), 0, (AT-8)*1000, SEEN-1, (AT+2)*1000):
            data, raw = sample()
            retained_event(data)["data"]["value"]["seen"] = seen
            self.compare(data, raw, valid=False)
        for suffix, ok in (("", True), (".7", True), (".700999", True), (".701", False)):
            data, raw = sample()
            task = frame(raw["task.json"])
            task["completed_at"] = "2024-01-01T00:00:00" + suffix + "Z"
            replace(data, raw, "task.json", wire(task))
            self.compare(data, raw, valid=ok)

        data, raw = sample()
        mapping = frame(raw["validator.mapping.json"])
        mapping["dispatch"]["completedAt"] = "2024-01-01T00:00:00.701Z"
        replace(data, raw, "validator.mapping.json", wire(mapping))
        self.compare(data, raw, valid=False)

    def test_prefix_before_done_or_after_rejection(self):
        data, raw = sample()
        self.assertIs(data["executor"][-1], retained_event(data))
        data["executor"].pop()
        del raw[DONE]
        self.compare(data, raw, linked=False)

        data, raw = sample(terminal=True)
        events = data["executor"]
        data["executor"] = events[:events.index(retained_event(data, "site-receipt.json"))+1]
        del raw["source.json"], raw["validator.report.json"]
        receipt = frame(raw["site-receipt.json"])
        receipt.update(reasons=["business-failure"], checks={})
        receipt["report"].update(verdict="reject", checks={})
        replace(data, raw, "site-receipt.json", wire(receipt))
        self.compare(data, raw)

    def test_reopening_does_not_promote_a_prefix(self):
        data, raw = sample(terminal=True)
        data["executor"] = data["executor"][:-1]
        self.compare(data, raw)
        source = frame(raw["source.json"])
        replace(data, raw, "source.json", wire(dict(source, received_at=SEEN//1000)))
        self.compare(data, raw, valid=False)
        data, raw = sample(terminal=True, overlap=True)
        data["executor"].remove(retained_event(data, "site-consumption.json"))
        del raw["site-consumption.json"]
        self.compare(data, raw, valid=False)

    def test_terminal_uses_dispatch_second_even_before_seal(self):
        # A matching seal alone cannot establish which clock a terminal came from.
        for end in (AT-1, AT, AT+1):
            with self.subTest(end=end):
                data, raw = sample(terminal=True)
                terminal = data["executor"][-1]["data"]["value"]
                terminal["at"] = end
                with self.subTest(sealed=False):
                    self.compare(data, raw, valid=end == AT)
                source = add_seal(data)
                with self.subTest(sealed=True):
                    self.compare(data, raw, valid=end == AT)
                if end == AT:
                    source["sealed_at"] -= 1
                    self.compare(data, raw, valid=False)

        # Report, dispatch, task/first observation and append span four distinct seconds.
        data, raw = sample(terminal=True, mixed=True, prior_dispatch=True)
        self.compare(data, raw)
        for other in (AT-2, AT, AT+1):
            with self.subTest(other=other):
                data["executor"][-1]["data"]["value"]["at"] = other
                self.compare(data, raw, valid=False)

    def test_start_is_the_same_dispatch_with_or_without_terminal_and_seal(self):
        for start, opened in ((0, 0), (-1, 0), (1, 0), (0, 1), (1, 1)):
            with self.subTest(start=start, opened=opened):
                data, raw = sample(terminal=True, mixed=True, prior_dispatch=True)
                events = data["executor"]
                last = events.pop()
                terminal = last["data"]["value"]
                terminal["started_at"] += start
                source = terminal["data"]["source"]
                source["opened_at"] += opened
                body = wire(source)
                raw["source.json"] = body
                events[-1]["data"]["value"]["anchor"] = sha256(body)
                self.compare(data, raw, valid=opened == 0)
                last["previous"] = h(events[-1])
                events.append(last)
                self.compare(data, raw, valid=start == opened == 0)
                add_seal(data)
                self.compare(data, raw, valid=start == opened == 0)

    def test_every_prefix_and_missing_predecessor(self):
        # Only the selected job is truncated. Earlier same-named records remain.
        data, raw = sample(terminal=True, mixed=True, overlap=True)
        events = data["executor"]
        begin = max(i for i, e in enumerate(events) if e["action"] == "accepted")
        for index in range(begin, len(events)):
            with self.subTest(through=index-begin):
                head = events[:index+1]
                names = {e["data"]["value"]["name"] for e in head[begin:] if e["action"] == "retained"}
                self.compare(dict(data, executor=head), {k: raw[k] for k in names}, linked=DONE in names)
        for index in range(begin+1, len(events)-1):
            with self.subTest(missing=index-begin):
                other, copies = deepcopy(data), dict(raw)
                missing = other["executor"].pop(index)
                if missing["action"] == "retained":
                    del copies[missing["data"]["value"]["name"]]
                relink(other)
                self.compare(other, copies, valid=False)

    def test_absent_done_differs_from_absent_followup(self):
        for followup in ("site-receipt.json", "site-consumption.json", "validator.report.json", "source.json"):
            with self.subTest(followup=followup):
                data, raw = sample(terminal=True, overlap=followup == "site-consumption.json")
                events = data["executor"]
                done = events.index(retained_event(data))
                after = retained_event(data, followup)
                data["executor"] = events[:done] + [after]
                relink(data)
                names = {e["data"]["value"]["name"] for e in data["executor"] if e["action"] == "retained"}
                self.compare(data, {k: raw[k] for k in names}, valid=False)

    def test_same_job_order_and_stops(self):
        # Even a matching measurement anchor must refer to a completed inspection.
        for outcome in ("failed", "unknown"):
            self.compare(*sample(measured=outcome), valid=False)
        for first, second in (("task.json", "validator.mapping.json"),
                              ("site-consumption.json", "site-receipt.json"),
                              ("site-receipt.json", "validator.report.json"),
                              ("validator.report.json", "source.json")):
            with self.subTest(first=first, second=second):
                data, raw = sample(terminal=True, overlap=True)
                events = data["executor"]
                a, b = (events.index(retained_event(data, n)) for n in (first, second))
                events[a], events[b] = events[b], events[a]
                relink(data)
                self.compare(data, raw, valid=False)
        for field in ("request", "operation"):
            data, raw = sample(terminal=True)
            retained_event(data, "site-receipt.json")["data"][field] = h("elsewhere")
            relink(data)
            self.compare(data, raw, valid=False)

        data, raw = sample(terminal=True, failed=True, overlap=True)
        events = data["executor"]
        data["executor"] = events[:events.index(retained_event(data, "site-consumption.json"))+1]
        self.compare(data, raw, valid=False)
        data, raw = sample(terminal=True)
        data["executor"][-1]["data"]["value"]["outcome"] = "unknown"
        self.compare(data, raw, valid=False)

    def test_rejection_cannot_lead_to_a_retained_success_report(self):
        for reasons in (["business-failure"], ["unproven"], ["business-failure", "unproven"]):
            data, raw = sample(terminal=True)
            events = data["executor"]
            receipt = frame(raw["site-receipt.json"])
            receipt.update(reasons=reasons, checks={})
            receipt["report"].update(verdict="reject", checks={})
            replace(data, raw, "site-receipt.json", wire(receipt))
            replace(data, raw, "validator.report.json", wire(receipt["report"]))
            del events[-2:], raw["source.json"]
            relink(data)
            self.compare(data, raw, valid=False)
            events.pop()
            del raw["validator.report.json"]
            self.compare(data, raw)

    def test_original_dispatch_and_completion_evidence(self):
        # Either native record can be the first completion. A later read must preserve its clock.
        for source, stamp in (("task", "2024-01-01T00:00:00.650Z"),
                              ("dispatch", "2024-01-01T00:00:00.690Z")):
            data, raw = sample(terminal=True)
            events = data["executor"]
            task = retained_event(data, "task.json")
            first = deepcopy(task)
            events.insert(events.index(task), first)
            first["data"]["value"]["name"] = "completion.json"
            for clock in (stamp, "2024-01-01T00:00:00.651Z"):
                replace(data, raw, "completion.json", wire(dict(source=source, clock=clock)))
                relink(data)
                self.compare(data, raw, valid=clock == stamp)

        for field, value in (("opened", AT-4), ("previous_seal", AT-9),
                             ("dispatched_at", "2023-12-31 23:59:53")):
            data, raw = sample()
            assigned = frame(raw["dispatch.json"])
            assigned[field] = value
            replace(data, raw, "dispatch.json", wire(assigned))
            if field == "dispatched_at":
                mapping = frame(raw["validator.mapping.json"])
                mapping["dispatch"]["dispatchedAt"] = value
                replace(data, raw, "validator.mapping.json", wire(mapping))
            relink(data)
            self.compare(data, raw, valid=False)

    def test_independent_native_clocks_and_ordered_journal(self):
        for stamp, valid in (("2023-12-31T23:59:54.999Z", False), ("2023-12-31T23:59:55Z", True),
                             ("2023-12-31T23:59:59.999Z", True), ("2024-01-01T00:00:00.700Z", True)):
            data, raw = sample()
            mapping = frame(raw["validator.mapping.json"])
            mapping["dispatch"]["completedAt"] = stamp
            replace(data, raw, "validator.mapping.json", wire(mapping))
            relink(data)
            self.compare(data, raw, valid=valid)
        for name in ("dispatch.json", "task.json", "validator.mapping.json", "site-receipt.json", "source.json"):
            data, raw = sample(terminal=True)
            event = retained_event(data, name)
            event["at"] = {"dispatch.json": AT-6, "task.json": AT-1}.get(name, event["at"]-1)
            relink(data)
            self.compare(data, raw, valid=False)

    def test_visible_copies_and_optional_event(self):
        for change in ("none", "worker", "event", "duplicate", "model", "report", "terminal", "request",
                       "copy", "receipt", "mapping", "seal"):
            with self.subTest(change=change):
                data, raw = sample(terminal=True)
                events = data["executor"]
                terminal = events[-1]["data"]["value"]
                source = terminal["data"]["source"]
                runtime = dict(source="admitted", model="example", effort="example")
                assigned = dict(frame(raw["dispatch.json"]), runtime=runtime, opened=AT-5, previous_seal=AT-10)
                replace(data, raw, "dispatch.json", wire(assigned))
                sender = assigned["sender"]
                message = frame(raw[DONE].strip() + b"\n")
                message["id"] = "msg_example"
                message["payload"]["workerSettings"] = dict(runtime=runtime)
                replace(data, raw, DONE, wire(message))
                mapping = frame(raw["validator.mapping.json"])
                mapping["dispatch"]["processIncarnation"] = "structured:" + assigned["session"]
                mapping["worker"] = dict(agentTerminalHandle=sender, dispatchId=assigned["dispatch"],
                                         startOptions=dict(runtime=runtime))
                mapping["terminalResource"] = dict(terminalHandle=sender,
                    endpointIncarnation=mapping["dispatch"]["processIncarnation"])
                if change == "mapping":
                    mapping["dispatch"]["processIncarnation"] = "structured:other"
                if change == "worker":
                    mapping["worker"]["dispatchId"] = "ctx_other"
                replace(data, raw, "validator.mapping.json", wire(mapping))
                receipt = frame(raw["site-receipt.json"])
                receipt["assignment"] = h(assigned)
                report = receipt["report"]
                report["measurements"] = h("other") if change == "request" else h([receipt["terminal"]])
                receipt["checks"] = {}
                report["checks"] = {}
                terminal["data"]["checks"] = {"other": {}} if change == "receipt" else {}
                terminal["data"].update(model="different" if change == "model" else runtime["model"],
                                        measurements=report["measurements"])
                if change == "copy":
                    terminal["data"]["measurements"] = h("other")
                if change == "report":
                    del report["measurements"]
                if change == "terminal":
                    del terminal["data"]["measurements"]
                replace(data, raw, "site-receipt.json", wire(receipt))
                replace(data, raw, "validator.report.json", wire(report))
                source.update(mapping=sha256(raw["validator.mapping.json"]), receipt=sha256(raw[DONE]),
                              report=sha256(raw["validator.report.json"]))
                replace(data, raw, "source.json", wire(source))
                hint = deepcopy(events[-1])
                hint["action"] = "event"
                hint["data"]["value"] = dict(source="orca", id="msg_other" if change == "event" else "msg_example",
                    observed=h(dict(dispatch=assigned["dispatch"], receipt=source["receipt"])))
                events.insert(-1, hint)
                if change == "duplicate":
                    events.insert(-1, deepcopy(hint))
                relink(data)
                if change == "seal":
                    data["authority"].append(dict(action="approved", at=AT+1, data=dict(request=h("other")),
                                                  previous=h(data["authority"][-1])))
                    add_seal(data)
                self.compare(data, raw, valid=change == "none")

    def test_report_receipt_and_retained_evidence_are_one_projection(self):
        # No predicate is evaluated. Only the copies of the same anonymous row are compared.
        for change in ("none", "row", "receipt", "missing", "extra", "anchor", "early", "late"):
            with self.subTest(change=change):
                data, raw = sample(terminal=True)
                events = data["executor"]
                terminal = events.pop()
                source = terminal["data"]["value"]["data"]["source"]
                receipt = frame(raw["site-receipt.json"])
                report = receipt["report"]
                row = dict(positive=h("p"), negative=h("n"), observed=h("example"), check=h("check"),
                           side_effects=h("effects"))
                if change in ("early", "late"):
                    msg = frame(raw[DONE].strip() + b"\n")
                    msg["id"] = "msg_example"
                    replace(data, raw, DONE, wire(msg))
                    source["receipt"] = sha256(raw[DONE])
                name = "ac-" + h("item")[7:] + ".json"
                body = wire(dict(ac="item", **row))
                summary = dict(positive=row["positive"], negative=row["negative"], evidence=sha256(body))
                if change == "row":
                    row["observed"] = h("other")
                if change == "receipt":
                    summary["negative"] = h("other")
                receipt.update(reasons=[], checks={"item": summary})
                report.update(verdict="accept", checks={"item": row})
                terminal["data"]["value"]["data"]["checks"] = deepcopy(receipt["checks"])
                replace(data, raw, "site-receipt.json", wire(receipt))
                replace(data, raw, "validator.report.json", wire(report))
                source["report"] = sha256(wire(report))
                replace(data, raw, "source.json", wire(source))
                relink(data)
                self.compare(data, raw, valid=change not in ("row", "receipt"))
                if change != "missing":
                    proof = deepcopy(events[-1])
                    events.append(proof)
                    proof["data"]["value"]["name"] = "ac-" + h("unknown")[7:] + ".json" if change == "extra" else name
                    replace(data, raw, proof["data"]["value"]["name"], b"other" if change == "anchor" else body)
                if change in ("early", "late"):
                    hint = deepcopy(events[-1])
                    hint["action"] = "event"
                    hint["data"]["value"] = dict(source="orca", id="msg_example",
                        observed=h(dict(dispatch=source["dispatchId"], receipt=source["receipt"])))
                    events.insert(len(events) - int(change == "early"), hint)
                events.append(terminal)
                relink(data)
                self.compare(data, raw, valid=change in ("none", "early"))

    def test_original_windows_only_gate_the_corresponding_steps(self):
        # Timing of the original journal entries only, never the time of reopening.
        for at in (AT+2, AT+3, AT+4):
            with self.subTest(at=at):
                data, raw = sample(terminal=True, expires=AT+3)
                events = data["executor"]
                events[-1]["at"] = at
                self.compare(data, raw, valid=at < AT+3)
                events[-1]["at"] = AT+1
                source = add_seal(data)
                source["sealed_at"] = data["authority"][-1]["at"] = at
                self.compare(data, raw, valid=at < AT+3)

        for delay in (299, 300, 301):
            with self.subTest(delay=delay):
                data, raw = sample(terminal=True, expires=AT+600)
                data["executor"][-1]["at"] = AT+delay
                self.compare(data, raw, valid=delay <= 300)

    def test_stop_and_optional_proof_order(self):
        data, raw = sample(terminal=True)
        events = data["executor"]
        stop = deepcopy(retained_event(data))
        stop.update(action="blocked", at=AT+1)
        stop["data"]["value"] = "example-stop"
        index = events.index(retained_event(data))+1
        events.insert(index, stop)
        relink(data)
        self.compare(data, raw, valid=False)
        data["executor"] = events[:index+1]
        self.compare(data, {k: v for k, v in raw.items() if k in ("spec", "dispatch.json",
                      "task.json", "validator.mapping.json", DONE)})

    def test_reported_failure_pending_and_terminal(self):
        self.compare(*sample(failed=True))
        data, raw = sample(terminal=True)
        self.compare(data, raw)
        self.compare(*sample(terminal=True, overlap=True))
        data, raw = sample(terminal=True, overlap=True)
        witness = frame(raw["site-consumption.json"])
        replace(data, raw, "site-consumption.json", wire(dict(witness, message=h("other"))))
        self.compare(data, raw, valid=False)
        data, raw = sample(terminal=True)
        data["executor"][-1]["data"]["value"]["data"]["source"]["received_at"] = SEEN // 1000
        self.compare(data, raw, valid=False)

    def test_exact_native_bytes_and_matching_instance(self):
        data, raw = sample()
        missing = dict(raw)
        del missing[DONE]
        self.compare(data, missing, valid=False)
        raw[DONE] = raw[DONE].strip()
        self.compare(data, raw, valid=False)
        for name, field in (("task.json", "dispatch"), ("dispatch.json", "sender"),
                            ("site-receipt.json", "measurement"), ("site-receipt.json", "terminal"),
                            ("site-receipt.json", "admission"), ("site-receipt.json", "request")):
            data, raw = sample(terminal=True)
            replace(data, raw, name, wire(dict(frame(raw[name]), **{field: h("other")})))
            self.compare(data, raw, valid=False)
        for old, new in ((b"ctx_example", b"ctx_other"), (b"worker_done", b"other"), (b"run_example", b"run_other")):
            data, raw = sample()
            replace(data, raw, DONE, raw[DONE].replace(old, new))
            self.compare(data, raw, valid=False)

    def test_same_bytes_cannot_move_seen_inside_the_original_interval(self):
        data, raw = sample()
        chain = [h(e) for e in data["executor"]]
        saved = dict(order=data["rows"]["inputs"], originals={DONE: sha256(raw[DONE])}, seals=[],
                     journals={"native/executor": dict(first=chain[0], head=chain[-1])})
        rows = {"checkpoint-" + h(saved)[7:]: saved}
        check_prefixes(rows, saved, {"native/executor": chain})
        retained_event(data)["data"]["value"]["seen"] += 1
        self.assertEqual(inspect(data, raw), (SEEN+1, AT+1))
        with self.assertRaises(Blocked):
            check_prefixes(rows, saved, {"native/executor": [h(e) for e in data["executor"]]})
