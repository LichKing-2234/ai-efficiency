"""Receive the one supervised public association in the original driver, before any fork."""
import os
import struct
import time
from contextlib import contextmanager
from pathlib import Path

from . import site_window
from .common import Blocked, canonical, digest, fields, fingerprint, require, sha256, verify_intake
from .flow import directory, frame, raw_file, wire
from .journal import Journal
from .peers import session
from .private_order import natural, verify_grant
from .public_order import LANE

PENDING = "unconfirmed-site-association"
CHANGED = "changed-site-association"
UNAVAILABLE = "site-custody-unavailable"
PAUSED = "site-validation-unavailable"
HEADER = "version source commission inspector oracle anchor promoted"


def fact(name):
    # No caller-selected file, hook, environment override or interpreter. This
    # existing primitive only reads a non-writable independently held view.
    from intake.sources import fact as protected
    with site_window.part():
        root = Path("/var/run").resolve(strict=True) / "ae-delivery"
    with site_window.part():
        return protected(root, name, UNAVAILABLE)


def now_ms():
    return time.time_ns() // 1_000_000


def originals(ctx):
    """Use the actual order and signed grant already authenticated by PrivateOrder."""
    with bound_reading(ctx):
        ctx.guard()
    require(ctx.order["lane"] == LANE, CHANGED)
    originals = {}
    for name, value in (("flow.json", ctx.order), ("field.json", ctx.field),
                        ("requirement.json", ctx.requirement), ("grant.json", ctx.policy),
                        ("previous.json", None)):
        with bound_reading(ctx):
            raw = raw_file(ctx.root / name)
        originals[name] = sha256(raw)
        require(originals[name] == ctx.inputs[name] and (value is None or raw == wire(value)), CHANGED)
    require(originals["flow.json"] == ctx.anchor and originals["grant.json"] == ctx.grant
            and originals["field.json"] == ctx.config["field"]
            and originals["requirement.json"] == ctx.config["requirement"]
            and originals["previous.json"] == ctx.order["intent"]["previous_release"]["evidence"], CHANGED)
    with bound_reading(ctx):
        signature = raw_file(ctx.root / "grant.sig")
    require(sha256(signature) == ctx.inputs["grant.sig"], CHANGED)
    verify_grant(ctx.policy, ctx.order, ctx.anchor)
    return dict(order=ctx.anchor, grant=ctx.grant, signature=ctx.inputs["grant.sig"],
                issuer=ctx.policy["issuer"], repo=ctx.checkout, location=ctx.location)


def archive_for(ctx):
    """Read a host-protected projection of the pre-existing custody and issuance originals."""
    keys = originals(ctx)
    with bound_reading(ctx):
        archive = fact("order-" + ctx.anchor[7:])
    fields(archive, "held registered bound custody original mandate signed " + " ".join(keys))
    require(all(archive[k] == v for k, v in keys.items()), CHANGED)
    held = fields(archive["held"], "key scope custodian archive at original access projection")
    reg = fields(archive["registered"], "id release prefix local site at")
    saved = fields(archive["bound"], "head intent start until at record received")
    mandate = fields(archive["mandate"], "key scope custodian archive commission at through driver judge")
    pre = fields(held["projection"], HEADER)
    freeze = ctx.field["prepare"]["freeze"]
    require(all(digest(mandate[k]) == held[k] for k in ("key", "scope", "custodian", "archive"))
            and digest(mandate["commission"]) == pre["commission"]
            and digest(mandate["driver"]) != digest(mandate["judge"])
            and len({digest(archive["original"]), digest(held["original"]), digest(held["access"])}) == 3
            and digest(archive["custody"]) and natural(pre["version"]) == 1
            and canonical(pre["source"]) == canonical(ctx.order["source"])
            and digest(pre["oracle"]) == freeze["references"]["oracle.json"]
            and digest(pre["inspector"]) == freeze["inspector"] and digest(pre["anchor"])
            and pre["promoted"] == fingerprint(ctx.field["bindings"]["promoted"]), CHANGED)
    excluded = {ctx.policy["issuer"], ctx.isolation["inspector"], fingerprint(session(ctx.config["coordinator"])),
                *ctx.config["field_actors"].values(), *(ctx.actor(k) for k in ctx.policy["actions"])}
    require(pre["inspector"] != held["custodian"]
            and {pre["inspector"], held["custodian"]}.isdisjoint(excluded), "non-independent-actor")
    require(reg["site"] == fingerprint(held) and reg["id"] == ctx.order["id"]
            and reg["release"] == ctx.order["release"] and reg["local"] == ctx.config["local"]
            and all(ctx.config[k] == reg["prefix"] + "/" + suffix
                    for k, suffix in (("branch", "candidate"), ("integration", "integration"))), CHANGED)
    bound = dict(pre, order=ctx.anchor, field=ctx.inputs["field.json"], requirement=ctx.inputs["requirement.json"],
                 previous=ctx.inputs["previous.json"])
    binding = sha256(wire(bound))
    intent = dict(key=held["key"], action="site", inputs=dict(site=reg["site"], order=ctx.anchor,
                                                               next_at=natural(saved["until"])))
    record = dict(frame=bound, binding=binding, intent=fingerprint(intent),
                  head=digest(saved["head"]), at=natural(saved["at"]))
    # A seconds-only event orders overlapping intervals only via the protected
    # same-key consumption chain. Never round a known millisecond reversal away.
    require(saved["intent"] == record["intent"] and saved["record"] == sha256(wire(record))
            and natural(mandate["at"]) <= natural(held["at"]) <= saved["at"] < saved["until"]
            <= natural(mandate["through"]) and held["at"] // 1000 <= natural(reg["at"])
            <= natural(saved["start"]) <= saved["at"] // 1000
            <= natural(saved["received"]) <= ctx.policy["issued_at"], CHANGED)
    signed = dict(key=held["key"], registration=fingerprint(reg), head=saved["head"],
                  receipt=dict(binding=binding, record=saved["record"]), grant=ctx.grant,
                  signature=keys["signature"], issuer=keys["issuer"], at=ctx.policy["issued_at"])
    require(canonical(archive["signed"]) == canonical(signed), CHANGED)
    return archive, dict(bound, binding=binding)


def membership(ctx, member, archive, mode, previous, at):
    fields(member, "pid role pin domain access at through mode previous interruption run generation endpoint parent")
    natural(member["pid"])
    natural(member["parent"])
    require(member["role"] == "driver" and member["domain"] == archive["mandate"]["driver"]
            and member["pin"] == fingerprint(archive) and member["mode"] == mode
            and member["previous"] == previous and digest(member["access"]) and digest(member["endpoint"])
            and member["run"] == ctx.config["run"] and natural(member["generation"]) == ctx.config["generation"]
            and (digest(member["interruption"]) if mode == "resume" else member["interruption"] is None)
            and natural(member["at"]) <= at < natural(member["through"])
            and archive["mandate"]["at"] <= at < archive["mandate"]["through"], UNAVAILABLE)


def trusted(ctx, mode, previous):
    archive, value = archive_for(ctx)
    # Even at initial entry the mandate is known before fetching the member.
    until = archive["mandate"]["through"]
    site_window.shorten(ctx, until, UNAVAILABLE)
    with bound_reading(ctx, until=until):
        member = fact("member-" + str(os.getpid()))
        at = now_ms()
        site_window.check(ctx, at=at)
        membership(ctx, member, archive, mode, previous, at)
        require(member["pid"] == os.getpid() and member["parent"] == os.getppid(), UNAVAILABLE)
        # Keep a verified shorter membership for the rest of this call,
        # including the check on exit after verifying the original.
        site_window.shorten(ctx, member["through"], UNAVAILABLE)
    return archive, value, member


def window(ctx, archive, member, wake):
    limits = (natural(member["through"]), ctx.policy["expires_at"] * 1000, archive["mandate"]["through"])
    return min(limits if wake is None else (*limits, natural(wake)))


def live(ctx, intent):
    at = now_ms()
    ctx.active(at // 1000)
    require(intent["at"] <= at < intent["authority_until"], UNAVAILABLE)
    require(at < intent["until"], "stale-goal-checkpoint")
    return at


def packet(value):
    raw = wire(value)
    return struct.pack("!I", len(raw)) + raw


def compare_seen(ctx, intent, note, request, value):
    """A complete, independently held request can open the challenge. Never infer the missing suffix."""
    from intake.sighting import matches
    fields(request, "read order challenge until")
    require(request["read"] == "association" and request["order"] == ctx.anchor and digest(request["challenge"])
            and natural(request["until"]) == intent["until"] and note["request"] == fingerprint(request), CHANGED)
    sent = note["encoded"]
    require(sent["size"] == len(packet(request)) and sent["digest"] == sha256(packet(request)), CHANGED)
    reply = fingerprint([request, ctx.grant])
    if "reply_to" in note:
        require(note["reply_to"] == reply, CHANGED)
    got = note["received"]
    require(matches(got, packet(dict(request=reply, association=value))), CHANGED)
    return got["complete"] is True and "reply_to" in note


def read_clock(ctx):
    """A current member's permission to read is separate from the original execution grant."""
    member = getattr(ctx, "site_member", None)
    mandate = getattr(ctx, "site_mandate_until", None)
    require(member and mandate, UNAVAILABLE)
    at = now_ms()
    require(member["at"] <= at < min(member["through"], mandate), UNAVAILABLE)
    site_window.check(ctx, at=at)
    return at


@contextmanager
def reading(ctx, *, until=None):
    """Bracket a new driver read. Keep the original error if the read itself fails."""
    read_clock(ctx)
    member = ctx.site_member
    end = min(member["through"], ctx.site_mandate_until)
    if until is not None:
        end = min(end, until)
    with site_window.restrict(ctx, member["at"], end, UNAVAILABLE):
        yield
        read_clock(ctx)


def bound_reading(ctx, *, until=None):
    """Apply a known cutoff even before the driver member is installed.

    A supplied limit can only narrow an existing window. Initial admission
    and the independent reader still need their own entry authority.
    """
    if hasattr(ctx, "site_member") or hasattr(ctx, "site_mandate_until"):
        return reading(ctx, until=until)
    if until is not None:
        return site_window.restrict(ctx, now_ms(), until, UNAVAILABLE)
    return site_window.part()


def match(ctx, intent, observed, value, *, until=None, times=None):
    """Only a protected copy of this driver's request can open the challenge commitment."""
    note = fields(frame(observed["seen"].encode()),
                  "side order until stage request reply_to encoded handed_at received checked_stage checked_at")
    sent = fields(note["encoded"], "at size digest")
    got = fields(note["received"], "at size digest complete")
    require(note["side"] == "driver" and note["order"] == ctx.anchor and note["stage"] == "return"
            and note["checked_stage"] == "return" and natural(note["until"]) == intent["until"]
            and intent["at"] <= natural(sent["at"]) <= natural(note["handed_at"]) <= natural(got["at"])
            <= natural(note["checked_at"]) <= observed["at"] < intent["until"] and got["complete"] is True,
            PENDING)
    with bound_reading(ctx, until=until):
        if times is not None:
            times["received"] = got["at"]  # Already recorded in the local observation.
        request = fact("request-" + digest(note["request"])[7:])
        try:
            site_window.check(ctx)
            require(compare_seen(ctx, intent, note, request, value), PENDING)
        finally:
            # On a stop, preserve when this check ended without attesting
            # success. A lookup that never returned cannot supply this time.
            if times is not None:
                times["checked"] = now_ms()
        return got["at"]


def checked_intent(ctx, log, archive):
    event = log.events[1]
    intent = fields(event["data"], "order grant key ready pin member at until wake authority_until")
    require(event["action"] == "site-intent" and event["at"] == natural(intent["at"]) // 1000
            and intent["order"] == ctx.anchor and intent["grant"] == ctx.grant
            and intent["pin"] == fingerprint(archive) and intent["key"] == archive["held"]["key"], CHANGED)
    with bound_reading(ctx):
        ready = raw_file(ctx.root / "ready.json")
    require(intent["ready"] == sha256(ready)
            and natural(intent["authority_until"]) == window(ctx, archive, intent["member"], None)
            and natural(intent["until"]) == window(ctx, archive, intent["member"], intent["wake"])
            and archive["bound"]["at"] <= intent["at"] < intent["until"]
            and log.events[0]["at"] <= event["at"] <= now_ms() // 1000, CHANGED)
    membership(ctx, intent["member"], archive, "accept", event["previous"], intent["at"])
    ctx.active(event["at"])
    return intent


def check_observed(ctx, log, intent, expected, *, until=None, times=None):
    event = log.events[2]
    observed = fields(event["data"], "intent key member seen returned at reason")
    require(event["action"] == "site-observed" and event["at"] == natural(observed["at"]) // 1000
            and observed["intent"] == fingerprint(log.events[1]) and observed["key"] == intent["key"]
            and observed["member"] == fingerprint(intent["member"]) and observed["reason"] is None
            and observed["returned"] == fingerprint(expected) and type(observed["seen"]) is str, PENDING)
    return match(ctx, intent, observed, expected, until=until, times=times)


def intent_reading(ctx, intent):
    reason = UNAVAILABLE if intent["until"] == intent["authority_until"] else "stale-goal-checkpoint"
    return site_window.restrict(ctx, intent["at"], intent["until"], reason)


def original_member(ctx, log, intent):
    live(ctx, intent)
    with intent_reading(ctx, intent):
        archive, value, member = trusted(ctx, "accept", fingerprint(log.events[0]))
        require(canonical(member) == canonical(intent["member"]) and fingerprint(archive) == intent["pin"]
                and ctx.goal.last == dict(next_at=intent["wake"],
                                         request=fingerprint(dict(event="admitted", order=ctx.anchor))), CHANGED)
        with site_window.part():
            head = raw_file(ctx.home / "driver" / "head")
        require(head == log.head.encode(), CHANGED)
        with site_window.part():
            ready = raw_file(ctx.root / "ready.json")
        require(sha256(ready) == intent["ready"], CHANGED)
        return archive, value


def failure(error):
    return error.reason if isinstance(error, Blocked) else PENDING


def acquire(ctx, log, intent):
    from intake.goal_link import commands
    from intake.relay import association
    value, error = None, None
    try:
        # commands limits the relay. The site window also covers its nested
        # order guards, before the driver can install a received member.
        with commands(intent["until"]), intent_reading(ctx, intent):
            original_member(ctx, log, intent)
            live(ctx, intent)
            value = association(ctx)
            return value
    except BaseException as exc:
        error = exc
        raise
    finally:
        # Freeze the original local sighting even for a short frame, rejection
        # or deadline. A later process cannot sample this interpreter's state.
        try:
            raw = ctx.goal.association_seen
            at = now_ms()
            observed = dict(intent=log.head, key=intent["key"], member=fingerprint(intent["member"]),
                            seen=None if raw is None else raw.decode(), at=at,
                            returned=None if value is None else fingerprint(value),
                            reason=failure(error) if error and value is None else None)
            log.append("site-observed", observed, at // 1000)
            if error is not None and value is not None:
                # The relay returned, but the enclosing limit expired. Keep
                # its exact observation and record the failed use separately.
                log.append("site-stopped", dict(intent=observed["intent"], at=at, reason=failure(error)),
                           at // 1000)
        except BaseException as record_error:
            if error is None:
                raise
            raise error from record_error


def entry_reading(ctx, wake=None):
    """The grant and any admitted wake already limit obtaining the first member."""
    start = now_ms()
    ctx.active(start // 1000)
    expires = ctx.policy["expires_at"] * 1000
    if wake is not None and natural(wake) < expires:
        return site_window.restrict(ctx, start, wake, "stale-goal-checkpoint")
    return site_window.restrict(ctx, start, expires, "expired-private-grant")


def receive(ctx, log):
    require(len(log.events) == 1, PENDING)
    require(ctx.goal.last["request"] == fingerprint(dict(event="admitted", order=ctx.anchor)), CHANGED)
    wake = ctx.goal.last["next_at"]
    with entry_reading(ctx, wake):
        archive, expected, member = trusted(ctx, "accept", log.head)
    authority = window(ctx, archive, member, None)
    until = window(ctx, archive, member, wake)
    with site_window.restrict(ctx, member["at"], until,
                              UNAVAILABLE if until == authority else "stale-goal-checkpoint"):
        ready = raw_file(ctx.root / "ready.json")
    intent = dict(order=ctx.anchor, grant=ctx.grant, key=archive["held"]["key"],
                  ready=sha256(ready), pin=fingerprint(archive), member=member,
                  authority_until=authority, until=until, wake=wake, at=now_ms())
    require(log.events[0]["at"] <= intent["at"] // 1000 and archive["bound"]["at"] <= intent["at"], CHANGED)
    live(ctx, intent)
    log.append("site-intent", intent, intent["at"] // 1000)
    value = acquire(ctx, log, intent)
    times = {}
    try:
        live(ctx, intent)
        require(canonical(value) == canonical(expected), CHANGED)
        with intent_reading(ctx, intent):
            check_observed(ctx, log, intent, expected, times=times)
        live(ctx, intent)
        original_member(ctx, log, intent)
        times["trusted"] = now_ms()
        result = dict(association=value, **times, at=live(ctx, intent))
        require(log.events[2]["data"]["at"] <= result["checked"] <= result["trusted"] <= result["at"], CHANGED)
    except BaseException as exc:
        at = now_ms()
        log.append("site-stopped", dict(intent=fingerprint(log.events[1]), at=at, reason=failure(exc), **times),
                   at // 1000)
        raise
    def commit(event):
        # The log may be delayed after verification. Sample at the journal's
        # last pre-write gate and leave an explicit stop instead of backdating.
        try:
            original_member(ctx, log, intent)
            at = live(ctx, intent)
            require(result["at"] <= at, CHANGED)
            event["at"], result["at"] = at // 1000, at
        except Blocked as exc:
            at = now_ms()
            event.update(action="site-stopped", at=at // 1000,
                         data=dict(intent=fingerprint(log.events[1]), at=at, reason=exc.reason, **times))

    log.append("site-received", result, validate=commit)
    if log.events[-1]["action"] == "site-stopped":
        raise Blocked(log.events[-1]["data"]["reason"])
    ctx.site_receipt, ctx.site_member = log.head, member
    ctx.site_mandate_until = archive["mandate"]["through"]


def receipt(ctx, log, archive, expected, *, until=None):
    """The same original receipt binds the driver, its peers and the independent reader."""
    require(len(log.events) >= 4 and log.events[3]["action"] == "site-received"
            and not any(e["action"].startswith("site-") for e in log.events[4:]), PENDING)
    # The reader's current limit applies from ready.json through comparison.
    # The old intent's wake constrains the recorded receipt only.
    with bound_reading(ctx, until=until):
        intent = checked_intent(ctx, log, archive)
        received = check_observed(ctx, log, intent, expected)
        event = log.events[3]
        result = fields(event["data"], "association at received checked trusted")
        require(canonical(result["association"]) == canonical(expected) and event["at"] == natural(result["at"]) // 1000
                and natural(result["received"]) == received and log.events[2]["data"]["at"] <= natural(result["checked"])
                <= natural(result["trusted"]) <= result["at"] <= now_ms() and result["at"] < intent["until"], CHANGED)
        return fingerprint(event)


def restore(ctx, log, *, status):
    """An intent without the received bytes is never an invitation to ask again."""
    require(len(log.events) >= 4 and log.events[3]["action"] == "site-received", PENDING)
    with site_window.part() if status else entry_reading(ctx):
        verify_intake()
        archive, expected, member = trusted(ctx, "status" if status else "resume", log.head)
    until = min(member["through"], archive["mandate"]["through"])
    if not status:
        ctx.active(now_ms() // 1000)
        until = min(until, ctx.policy["expires_at"] * 1000)
    # The member is verified but not installed until its original receipt matches.
    with site_window.restrict(ctx, member["at"], until, UNAVAILABLE):
        anchor = receipt(ctx, log, archive, expected, until=until)
        last_writer(log)
    ctx.site_receipt, ctx.site_member = anchor, member
    ctx.site_mandate_until = archive["mandate"]["through"]


def recheck_read(ctx, log):
    """A long original lookup cannot carry a revoked read grant into a status response."""
    if not getattr(ctx, "site_required", False):
        return
    with reading(ctx):
        member = ctx.site_member
        archive, expected, current = trusted(ctx, member["mode"], log.head)
        until = min(member["through"], ctx.site_mandate_until, archive["mandate"]["through"])
        site_window.shorten(ctx, until, UNAVAILABLE)
        read_clock(ctx)
        require(current == member and receipt(ctx, log, archive, expected, until=until) == ctx.site_receipt, CHANGED)


def snapshot(ctx, name):
    """Read a stable prefix without reacquiring a lock held by a synchronous caller."""
    from .operations import header
    path = (ctx.root / "state" if name == "flow" else ctx.home) / name
    fd = None
    try:
        with bound_reading(ctx):
            fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
        with bound_reading(ctx):
            log = Journal(fd, directory(path))
        with bound_reading(ctx):
            log.load()
        with bound_reading(ctx):
            raw = raw_file(ctx.root / "ready.json")
        ready = frame(raw)
        with bound_reading(ctx):
            names = os.listdir(fd)
        require(set(names) == {"events", "head"} and log.events[0]["action"] == "open"
                and (name == "flow" or log.events[0]["data"] == header(ctx))
                and fingerprint(log.events[0]) == ready[name]
                and all(a["at"] <= b["at"] for a, b in zip(log.events, log.events[1:])), CHANGED)
        with bound_reading(ctx):
            head = raw_file(path / "head")
        require(head == log.head.encode(), CHANGED)
        return log
    finally:
        if fd is not None:
            os.close(fd)


def last_writer(log):
    """Keep the last precise driver clock even if a later entry only records a second."""
    initial = log.events[1]["data"]["member"]
    at = natural(log.events[3]["data"]["at"])
    pid, endpoint = initial["pid"], initial["endpoint"]
    for event in log.events[4:]:
        if event["action"] == "advance":
            writer = fields(event["data"]["writer"], "pid endpoint member at")
            require(digest(writer["member"]) and at <= natural(writer["at"])
                    and writer["at"] // 1000 == event["at"], CHANGED)
            at, pid, endpoint = writer["at"], writer["pid"], writer["endpoint"]
    return natural(pid), digest(endpoint), at


def attachment_clock(ctx, head):
    """Use only the short window checked for this member, receipt and exact driver head."""
    gate = getattr(ctx, "site_attachment", None)
    require(gate and gate[:3] == (fingerprint(ctx.site_member), ctx.site_receipt, head), PAUSED)
    at = now_ms()
    require(gate[3] <= at < gate[4], PAUSED)
    return at


def reattaching(ctx, head):
    """Reopening the driver journal must not outlive the already checked attachment."""
    attachment_clock(ctx, head)
    _, _, _, start, until = ctx.site_attachment
    wake = ctx.goal.last["next_at"]
    if wake is not None and natural(wake) < until:
        return site_window.restrict(ctx, start, wake, "stale-goal-checkpoint")
    return site_window.restrict(ctx, start, until, PAUSED)


def interrupted(ctx, tips, log):
    """The host must have witnessed termination of this writer at these exact protected heads."""
    member = ctx.site_member
    require(member["mode"] == "resume" and member["previous"] == log.head
            and ctx.site_receipt == fingerprint(log.events[3]) and log.head == fingerprint(log.events[-1]), CHANGED)
    pid, endpoint, last = last_writer(log)
    prefix = getattr(ctx, "site_prefix", None)
    require(prefix and prefix[0] == tips, CHANGED)
    attachment_clock(ctx, log.head)
    _, _, _, start, until = ctx.site_attachment
    with site_window.restrict(ctx, start, until, PAUSED):
        proof = fact("interruption-" + member["interruption"][7:])
    attachment_clock(ctx, log.head)
    fields(proof, "order grant receipt driver tips run generation endpoint writer at original")
    require(fingerprint(proof) == member["interruption"] and digest(proof["original"])
            and proof["order"] == ctx.anchor and proof["grant"] == ctx.grant
            and proof["receipt"] == ctx.site_receipt and proof["driver"] == log.head
            and proof["original"] not in (log.head, ctx.site_receipt, *tips.values())
            and proof["tips"] == tips and proof["run"] == member["run"]
            and natural(proof["generation"]) == member["generation"]
            and proof["endpoint"] == endpoint and natural(proof["writer"]) == pid
            and max(log.events[-1]["at"], prefix[1]) <= natural(proof["at"]) // 1000
            and max(last, prefix[2]) <= proof["at"] <= member["at"], CHANGED)
    attachment_clock(ctx, log.head)


def guard(ctx, role="driver", *, before_attach=False):
    """The association never authorizes a fork, an approval or an issued effect."""
    if not getattr(ctx, "site_required", False):
        return
    driver = ctx.site_member
    if role == "driver":
        ctx.site_attachment = None
    require(driver["mode"] in ("accept", "resume"), PAUSED)
    prior = min(driver["through"], ctx.site_mandate_until, ctx.policy["expires_at"] * 1000)
    reason = PAUSED
    if not before_attach:
        wake = fields(ctx.goal.last, "request next_at")["next_at"]
        if wake is not None and natural(wake) < prior:
            prior, reason = wake, "stale-goal-checkpoint"
    with site_window.restrict(ctx, driver["at"], prior, reason):
        archive, value = archive_for(ctx)
    site_window.shorten(ctx, archive["mandate"]["through"], UNAVAILABLE)
    until = min(prior, window(ctx, archive, driver, None))
    if until < prior:
        reason = PAUSED
    with site_window.restrict(ctx, driver["at"], until, reason):
        current = fact("member-" + str(driver["pid"]))
    require(canonical(current) == canonical(driver), UNAVAILABLE)
    membership(ctx, current, archive, driver["mode"], driver["previous"], now_ms())
    if role == "driver":
        require(os.getpid() == driver["pid"] and os.getppid() == driver["parent"], UNAVAILABLE)
    else:
        require(role in ("authority", "executor") and os.getppid() == driver["pid"], UNAVAILABLE)
    with site_window.restrict(ctx, driver["at"], until, reason):
        log = snapshot(ctx, "driver")
        require(receipt(ctx, log, archive, value, until=until) == ctx.site_receipt
                and any(fingerprint(e) == driver["previous"] for e in log.events), CHANGED)
        with site_window.part():
            access = fact("execution-" + str(os.getpid()))
    fields(access, "pid parent role order grant member receipt endpoint access at through")
    require(natural(access["pid"]) == os.getpid() and natural(access["parent"]) == os.getppid()
            and access["role"] == role and access["order"] == ctx.anchor and access["grant"] == ctx.grant
            and access["member"] == fingerprint(driver) and access["receipt"] == ctx.site_receipt
            and access["endpoint"] == driver["endpoint"] and digest(access["access"])
            and access["access"] != driver["access"], PAUSED)
    at = now_ms()
    ctx.active(at // 1000)
    if natural(access["through"]) < until:
        until, reason = access["through"], PAUSED
    require(max(driver["at"], log.events[3]["data"]["at"]) <= natural(access["at"]) <= at, PAUSED)
    require(at < until, reason)
    if not before_attach:
        last = fields(ctx.goal.last, "request next_at")
        require(digest(last["request"]) and (last["next_at"] is None or at < natural(last["next_at"])),
                "stale-goal-checkpoint")
        if last["next_at"] is not None and last["next_at"] < until:
            until, reason = last["next_at"], "stale-goal-checkpoint"
    # Verification can itself cross the last applicable bound. Never hand
    # a late decision to the next operation, even outside an enclosing read.
    site_window.shorten(ctx, until, reason)
    checked = now_ms()
    site_window.check(ctx, at=checked)
    require(at <= checked < until, reason)
    if role == "driver" and driver["mode"] == "resume":
        ctx.site_attachment = (fingerprint(driver), ctx.site_receipt, log.head, at, until)
    return at
