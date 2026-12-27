"""Fixed, action-specific relations over the same promoted read, never another operation."""
from delivery.common import canonical, require
from delivery.flow import frame

from . import interaction, predicates, probe
from .evidence import event_row


def effects_for(*, definition):
    """The custodian must bind each applicable relation. No extra endpoint or free-form predicate."""
    n = definition["parameters"]["number"]
    keys = ["action", "read-only", "settled", "approvals", "sources", "notifications"]
    if n == 24:
        # The five direct probes include a denied legacy GET. Do not
        # mistake it for an administrator's unbounded department search.
        keys += ["permissions"]
    else:
        keys += ["bounded", "no-legacy"]
        if n != 1:
            keys += ["configuration"]
        if n == 11:
            keys += ["cold-lookup", "no-members"]
        elif n != 1:
            keys += ["on-demand"]
    return {"effect/"+k: [True] for k in keys}


def validate(definition, expected):
    domains = effects_for(definition=definition)
    require(type(expected) is dict and domains.keys() == expected.keys()
            and all(value is True for value in expected.values()), "incomplete-site-effects")


def bounded(query, status, reply):
    if query.get("page_size") != ["20"] or len(query.get("page", [])) != 1:
        return False
    page = query["page"][0]
    if not page.isascii() or not page.isdecimal() or not page.strip("0"):
        return False
    if status != 200 or type(reply) is not list or reply[0] != 200:
        return None
    return type(reply[2]) is int and reply[2] == 20 and len(reply[4]) <= 20


def on_demand(events, n):
    """Use action boundaries, not the order of flushed DOM events, as the request windows."""
    active = None
    for r in events:
        if r["event"] == "action":
            active = r
        elif r["event"] == "view":
            active = None
        elif r["event"] == "service" and r["channel"] == "browser" and r["path"] in (probe.OPTIONS, probe.CANDIDATES):
            if active is None:
                return False
            step, index = active["name"], active["index"]
            if r["path"] == probe.OPTIONS:
                valid = (step in ("open", "trigger") or step.startswith(("find-", "next-"))
                         or n == 28 and step == "key-Enter" and index in (1, 3))
            else:
                valid = (step == "offered" or step.startswith("choose-")
                         or n == 28 and step == "key-Enter" and index == 8)
            if not valid:
                return False
    return True


def traffic(events, n, values):
    """Independent API calls, page reads, source checks and user selections retain distinct origins."""
    direct = values["api"]
    browser = values.get("browser", [])
    if n == 24:
        return {"permissions": all(r[2] == 403 for r in direct if r[0] != "me")
                and not any(r[5] < 400 for r in browser)}
    options = [r for r in browser if r[2] == "options"]
    pages = [bounded(r[1], r[2], r[3]) for r in direct if r[0] == "options"]
    pages += [bounded(r[3], r[5], r[6]) for r in options]
    readings = {"bounded": predicates.observed_all(pages) if pages else False,
                "no-legacy": not any(r[0] == "legacy" for r in direct) and not any(r[2] == "legacy" for r in browser)}
    if n == 1:
        return readings
    source = next(r[3] for r in direct if r[0] == "configs")
    readings["configuration"] = predicates.observed_all([
        canonical(r[6]) == canonical(source) if r[5] == 200 and type(r[6]) is list else None
        for r in browser if r[2] == "configs"])
    if n == 11:
        resolved = next(r["seq"] for r in events if r["event"] == "state" and r["point"] == "cold-resolved")
        lookups = {r["seq"] for r in events if r["event"] == "service" and r["channel"] == "browser"
                   and r["path"] == probe.OPTIONS}
        received = {r["request"] for r in events if r["event"] == "body" and r["seq"] < resolved}
        readings["cold-lookup"] = (bool(lookups & received) and all(predicates.matches_query(r, echo="D999")
                                                                    and predicates.selected(r, 999) for r in options))
        readings["no-members"] = not any(r[2] == "candidates" for r in browser)
    else:
        readings["on-demand"] = on_demand(events, n)
    return readings


def compare(*, definition, expected, facts, prefix, raw, values):
    """Called only after field.reduce has checked the full journal and business.judge the original stream."""
    validate(definition, expected)
    events = [event_row(line) for line in raw.splitlines()]
    p = definition["parameters"]
    n = p["number"]
    start, end = [facts.get(prefix+key)["raw"].encode().splitlines(keepends=True) for key in ("before", "after")]
    before, after = [frame(lines[-1])["data"] for lines in (start, end)]
    left, right = before["database"], after["database"]
    exchanges = [frame(line) for line in end[:-1]]
    reads = [r for r in exchanges if r["event"] == "receive"]
    done = [r for r in exchanges if r["event"] == "complete" and r["reply"] is not None]
    if n == 1:
        options = [e["path"] for e in events if e["event"] == "service"
                   and e["channel"] == "api" and e["path"].startswith(probe.OPTIONS+"?")]
        executed = options == probe.matrix_calls(probe.Directory(before["ingress"][0]["site"]))
    else:
        executed = [e["name"] for e in events if e["event"] == "action"] == interaction.steps(p)
    # The trusted inputs for each action, five direct permission requests
    # and the exact API matrix were independently checked by check_capture.
    checks = {"action": executed,
              "read-only": len(before["ingress"]) == len(after["ingress"]) == 1 and
                           all(r["method"] == "GET" for r in reads),
              "settled": bool(reads) and len(reads) == len(done),
              "approvals": left["approval"] == right["approval"] and not right["approval"]["writes"]
                           and all(left["directory"][k] == right["directory"][k] for k in ("all", "rows", "stamp")),
              "sources": left["sources"] == right["sources"] and left["directory"] == right["directory"],
              "notifications": left["notifications"] == right["notifications"]}
    checks.update(traffic(events, n, values))
    observed = {"effect/"+k: v for k, v in checks.items()}
    require(observed.keys() == expected.keys(), "missing-site-effect")
    return dict(observed=observed, unproven=sorted(k for k, v in observed.items() if v is None),
                failed=sorted(k for k, v in observed.items() if v is not None and v is not expected[k]))
