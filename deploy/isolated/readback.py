"""Read-only observations on a provisioned application. No scheduling or business verdicts."""
from delivery.common import canonical, decode, fingerprint, require, sha256

from . import business, formal
from .actions import Station, driver_exit
from .evidence import check_capture, event_row
from .matrix import READS, program
from .policy import BASELINE_ACTIONS, RED, baseline_read
from .resources import script


def read_key(request, purpose, phase, case, step):
    return fingerprint([request, purpose, phase, case, step])[7:]


def read_one(station, instance, database, case, step, probe, params, *, collect=False, verify=False,
             purpose="site-read", window=None):
    """Take or reopen exactly one frozen observation. A recheck has no executable probe path."""
    require(probe in READS and params.get("abort") is None and not (collect and verify),
            "unapproved-site-read")
    facts, ctx = station.facts, station.ctx
    phase = facts.intent["action"]
    holder = instance["resources"]["probe"]["id"]
    key = read_key(facts.key, purpose, phase, case, step)
    prefix = key + "-"
    effect = [purpose, phase, case, step]
    audited = purpose == "site-read" and "number" in params
    require(purpose in ("site-read", "comparison") and audited == (window is not None)
            and (not audited or phase == "inspect-promotion"), "missing-site-window")
    if collect:
        require(ctx.action == phase and station.id == facts.key, "unapproved-site-read")
        station.active()
        facts.reserve(effect)
    if audited:
        window.boundary(station, holder, key, "before", collect=collect)
    elif collect:
        before = station.machine.run_probe(holder, script("probe.py"), "read-fixture")
        facts.save(prefix + "before", before)
        require(before == database, "changed-site-data")
    if collect:
        station.collect(holder, probe, params, key, prefix)
        if not audited:
            facts.save(prefix + "after", station.machine.run_probe(holder, script("probe.py"), "read-fixture"))
    require(facts.owner(facts.intent["order"], effect) == facts.key, "wrong-site-read-owner")
    raw, result = facts.raw(prefix + "events"), facts.get(prefix + "response")
    if audited:
        window.boundary(station, holder, key, "after", collect=collect,
                        events=[event_row(line) for line in raw.splitlines()])
    driver_exit(facts, holder, probe, params, key, prefix)
    counts = check_capture(raw, key, probe, params, result, site=ctx.site["local"]["name"],
                           promoted=phase == "inspect-promotion")
    require("failure" not in result and counts == facts.get(prefix + "counts")
            and counts["unconfirmed"] == counts["put"] == 0
            and (audited or facts.get(prefix + "before") == facts.get(prefix + "after") == database),
            "unconfirmed-site-read")
    actual = (business.confirmed(ctx, facts, probe, params, key, prefix=prefix, collect=collect, purpose=purpose)
              if "number" in params else fingerprint(result["vector"]))
    proof = dict(request=facts.key, phase=phase, instance=fingerprint(instance), case=case, step=step,
                 probe=probe, parameters=params, actual=actual,
                 **{k: facts.index[prefix + k] for k in ("events", "response", "counts", "before", "after")})
    if "number" in params:
        proof["business"] = facts.index[prefix + "business"]
    if audited:
        proof.update(operation=facts.intent["operation"], order=facts.intent["order"], key=key)
    if probe == "browser.entry":
        proof["driver"] = facts.index[prefix + "driver-exit"]
    if collect:
        facts.save(prefix + "proof", proof)
    require(canonical(facts.get(prefix + "proof")) == canonical(proof), "changed-site-proof")
    if verify:
        require(station.capture(holder, key) == raw, "changed-site-events")
    return facts.index[prefix + "proof"]


def witness(station, holder, point, *, collect, verify):
    """Only original capture may write a probe-side sample. All lookups reopen that sample."""
    facts = station.facts
    effect = ["audit", *facts.intent["effect"], point]
    key = fingerprint([facts.key, effect])[7:]
    name = "witness-" + point
    if collect:
        station.active()
        facts.reserve(effect)
        expected = station.machine.run_probe(holder, script("probe.py"), "witness", key, point)
        raw = station.capture(holder, key)
        require(sha256(raw) == expected, "changed-comparison-witness")
        facts.save(name, raw)
    require(facts.owner(facts.intent["order"], effect) == facts.key, "wrong-comparison-witness")
    raw = facts.raw(name)
    document = decode(raw)
    require(document["key"] == key and document["point"] == point
            and type(document["started_ns"]) is type(document["at_ns"]) is int
            and 0 < document["started_ns"] <= document["at_ns"], "wrong-comparison-witness")
    if verify:
        require(raw == station.capture(holder, key), "changed-comparison-witness")
    return document


def audit_counts(data, site, slot):
    ledger, db = data["ingress"], data["database"]
    require(type(ledger) is list and ledger, "incomplete-business-audit")
    header = ledger[0]
    require(header["event"] == "open" and header["site"] == site and header["slot"] == slot
            and all(e["event"] in ("attempt", "dispatch") for e in ledger[1:])
            and all(type(e["at_ns"]) is int and e["at_ns"] > 0 for e in ledger)
            and db["active"] is True and type(db["rows"]) is list and type(db["writes"]) is list
            and all(type(row) is list and len(row) == 3 and type(row[0]) is type(row[1]) is int
                    and min(row[:2]) > 0 and row[2] in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")
                    for row in db["writes"]),
            "incomplete-business-audit")
    attempts = sum(e["event"] == "attempt" for e in ledger[1:])
    committed = len({write[1] for write in db["writes"]})
    require(attempts >= sum(e["event"] == "dispatch" for e in ledger[1:]), "unattributed-ingress")
    return dict(attempts=attempts, committed=committed, rows=fingerprint(db["rows"]))


def check_candidate_write(before, after, site, name, key, raw, result):
    """Account for actual requests and transactions. The independent oracle judges the observed rows."""
    initial = audit_counts(before, site, "candidate")
    final = audit_counts(after, site, "candidate")
    require((name in READS or name in ("browser.save", "browser.source"))
            and after["ingress"][:len(before["ingress"])] == before["ingress"]
            and final["attempts"] <= 1 and final["committed"] <= 1, "wrong-write-audit")
    if name != "browser.save":
        require(before == after, "unexpected-business-save")
    else:
        require(initial["attempts"] == initial["committed"] == 0, "duplicate-business-save")
        dispatched = [e for e in after["ingress"] if e["event"] == "dispatch"]
        requests = [row for row in map(event_row, raw.splitlines())
                    if row["event"] == "service" and row["method"] == "PUT"]
        require(final["committed"] <= len(dispatched) <= len(requests) <= 1, "unattributed-ingress")
        if dispatched:
            attempt = after["ingress"][1]
            require(attempt["event"] == "attempt" and attempt["method"] == "PUT" and attempt["target"] == "approvers"
                    and dispatched[0]["key"] == key and dispatched[0]["payload"] == sha256(requests[0]["body"].encode()),
                    "wrong-deployed-payload")
        if "failure" not in result:
            require(len(dispatched) == final["attempts"] == 1, "missing-deployed-write")
            if "all" in result["vector"].get("db_before", {}):
                require(final["committed"] == 1, "missing-deployed-commit")
    if "failure" not in result and (name.startswith("browser.") or name == "api.matrix"):
        vector = result["vector"]
        for side, sample in (("db_before", before), ("db_after", after)):
            data = vector[side]
            expected = data.get("all", [[data["source"], *row] for row in data["rows"]])
            require(sorted(sample["database"]["rows"]) == sorted(expected), "changed-write-readback")
    return dict(before=initial, after=final)


def write_audit(station, holder, name, *, collect=False, verify=False):
    facts = station.facts
    before = witness(station, holder, "before", collect=False, verify=verify)
    after = witness(station, holder, "after", collect=collect, verify=verify)
    raw, result = facts.raw("events"), facts.get("response")
    events = raw.splitlines()
    require(before["at_ns"] <= decode(events[0])["at_ns"] <= decode(events[-1])["at_ns"] <= after["started_ns"],
            "wrong-write-time")
    report = check_candidate_write(before["data"], after["data"], station.ctx.site["local"]["name"],
                                   name, facts.key[7:], raw, result)
    if collect:
        facts.save("write-audit", report)
    require(facts.get("write-audit") == report, "changed-write-audit")
    if verify:
        current = station.machine.run_probe(holder, script("probe.py"), "read-audit")
        require(current == after["data"], "changed-business-audit")


def baseline(ctx, facts, proof=None, *, collect=False, verify=False):
    """Three new captures of the exact same frozen read. P0 alone compares the actual and expected values."""
    subject = ctx.baseline
    if subject is None:
        require("probe.json" not in facts.index, "wrong-baseline-lane")
        return
    phase = facts.intent["action"]
    old = ctx.originals["previous"]
    start, green = phase == "provision", phase == "inspect-promotion"
    require(phase in BASELINE_ACTIONS and not (collect and verify)
            and (not (collect or verify) or phase == ctx.action and ctx.args["baseline"] == subject)
            and old["reproduce"][phase] == dict(actor=facts.intent["actor"], executor=subject["executor"])
            and old["configuration"] == subject["configuration"] and old["artifact"]["commit"] == RED["commit"]
            and facts.intent["order"] == ctx.scope["anchor"], "unapproved-baseline-reads")
    case, step = subject["case"], subject["step"]
    probe, params = program(ctx.bindings["candidate"])[case, step]
    require(baseline_read(probe, params, bool(getattr(ctx, "plan", None))), "unsupported-baseline-read")
    origin = facts if start else facts.prior(["provision"])
    creation = facts.prior(["promote"]) if green else origin
    deployed = proof if green else old
    instance = (creation if green or start else facts.prior(["restore"])).get("instance")
    initial = creation.get("instance")
    app = instance["resources"]["app"]
    require(instance["origin"] == creation.key and app["config"] == deployed["config"]
            and app["image"] == deployed["artifact"]["images"][subject["platform"]]
            and (start or green or app["started"] != initial["resources"]["app"]["started"])
            and dict(instance, resources=dict(instance["resources"], app=dict(
                app, started=initial["resources"]["app"]["started"]))) == initial, "wrong-comparison-app")
    identity = formal.identity(ctx, origin)
    require((start or all(ctx.scope[k] == v for k, v in identity.items()))
            and formal.seed(creation) == formal.seed(origin), "changed-comparison-data")
    database = formal.seed(origin)["database"]
    common = dict(request=facts.key, operation=facts.intent["operation"], instance=fingerprint(instance), **identity)
    station = Station(ctx, facts, "promoted" if green else "previous")
    holder = instance["resources"]["probe"]["id"]
    if collect:
        station.active(first=not start)
        facts.save("comparison-intent", dict(action=phase, **common, case=case, step=step))
    require(facts.get("comparison-intent") == dict(action=phase, **common, case=case, step=step),
            "wrong-comparison-intent")
    def observe(point):
        return witness(station, holder, point, collect=collect, verify=verify)

    first = observe("before")
    if green and getattr(ctx, "plan", None):
        # This comparison follows every promoted column on the same guest.
        # The final marker and the first audit use the very same ingress and
        # approval ledger. They are not two interchangeable executions.
        final = next(reversed(program(ctx.bindings["promoted"])))
        end_key = read_key(facts.key, "site-read", phase, *final)
        marker = decode(facts.get(end_key + "-after")["raw"].encode().splitlines()[-1])
        data = marker["data"]
        require(marker["key"] == end_key and marker["point"] == "after" and marker["at_ns"] <= first["started_ns"]
                and canonical(first["data"]) == canonical(dict(ingress=data["ingress"],
                                                               database=data["database"]["approval"])),
                "disjoint-site-comparison")
    if collect or verify:
        station.verify_executable(creation, deployed)
        runtime = station.runtime(instance, deployed)
        if collect:
            facts.save("comparison-runtime", runtime)
        require(runtime == facts.get("comparison-runtime"), "changed-comparison-app")
    runtime = facts.get("comparison-runtime")
    live = observe("runtime")
    require(live["data"] == {k: runtime[k] for k in ("network", "health")}
            and runtime["instance"] == common["instance"] and runtime["binary"] == deployed["binary"]
            and runtime["image"] == app["image"] and runtime["config"] == app["config"]
            and runtime["commit"] == deployed["artifact"]["commit"]
            and runtime["platform"] == subject["platform"], "wrong-comparison-runtime")
    read_one(station, instance, database, case, step, probe, params, purpose="comparison",
             collect=collect, verify=verify)
    last = observe("after")
    key = read_key(facts.key, "comparison", phase, case, step)
    raw = facts.raw(key + "-events").splitlines()
    began, ended = decode(raw[0])["at_ns"], decode(raw[-1])["at_ns"]
    require(type(began) is type(ended) is int and first["at_ns"] <= live["started_ns"]
            and live["at_ns"] <= began <= ended <= last["started_ns"], "wrong-comparison-time")
    actual = facts.get(key + "-proof")["actual"]
    slot = "promoted" if green else "red"
    before, after = [audit_counts(x["data"], ctx.site["local"]["name"], slot) for x in (first, last)]
    records = {
        "runtime.json": dict(**common, source="colima-inspect", at=live["at_ns"] // 10**9,
                             index=deployed["artifact"]["index"], image=runtime["image"],
                             commit=runtime["commit"], platform=runtime["platform"]),
        "probe.json": dict(**common, source="read-only-probe", at=ended // 10**9, executor=subject["executor"],
                           case=case, step=step, actual=actual),
        "saves.json": dict(**common, source="business-save-audit", at=last["at_ns"] // 10**9,
                           since=first["started_ns"] // 10**9, attempts=after["attempts"], committed=after["committed"],
                           before=before["rows"], after=after["rows"]),
    }
    if not green:
        records["runtime.json"]["configuration"] = old["configuration"]
    for name, entry in records.items():
        if collect:
            facts.save(name, entry)
        require(canonical(facts.get(name)) == canonical(entry), "wrong-comparison-source")
    require(first["data"] == last["data"] and after["committed"] == after["attempts"] == 0
            and before["rows"] == fingerprint(database.get("all", [[database["source"], *row] for row in database["rows"]])),
            "business-save-detected")
    if collect or verify:
        require(station.runtime(instance, deployed) == runtime, "changed-comparison-app")
    if verify:
        fresh = station.machine.run_probe(holder, script("probe.py"), "read-audit")
        require(fresh == last["data"], "changed-business-audit")
    return formal.comparison(facts)
