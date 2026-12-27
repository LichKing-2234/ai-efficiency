"""Process-local observations of the one first read. No transport, storage or authority."""
import hashlib
import struct
from contextlib import contextmanager
from contextvars import ContextVar

from delivery import goal
from delivery.common import digest, fields, fingerprint, require, sha256
from delivery.flow import LIMIT, frame, wire


_active = ContextVar("intake_first_read", default=None)
LOST = "lost-intake-registry"


@contextmanager
def observe(note):
    """Nested lookups must not overwrite the enclosing channel's clocks or byte counts."""
    token = _active.set(note)
    try:
        yield note
    except BaseException:
        if note is not None:
            note["stopped_at"] = goal.now_ms()
        raise
    finally:
        _active.reset(token)


def checked(until, at):
    """Use the actual gate sample. A later exception handler is a different observation."""
    note = _active.get()
    if note is not None and until <= note["until"]:
        note["until"] = until
        note["checked_at"] = at
        if "stage" in note:
            note["checked_stage"] = note["stage"]
        if at >= until:
            note.setdefault("expired_at", at)


def encoded(packet):
    note = _active.get()
    if note is not None:
        note["encoded"] = dict(at=goal.now_ms(), size=len(packet), digest=sha256(packet))


def handed():
    note = _active.get()
    if note is not None:
        note["handed_at"] = goal.now_ms()  # sendall returned locally, no proof of peer receipt.


class Prefix:
    """Only bytes returned by recv, including the length word. Never retain a replay buffer."""
    def __init__(self):
        self.note = _active.get()
        if self.note is not None:
            self.hash = hashlib.sha256()
            self.size = 0

    def add(self, chunk, *, complete):
        if self.note is not None:
            at = goal.now_ms()
            self.hash.update(chunk)
            self.size += len(chunk)
            self.note["received"] = dict(at=at, size=self.size, complete=complete,
                                         digest="sha256:" + self.hash.hexdigest())


def matches(received, packet):
    """Compare only the observed range to independently held bytes, never authorize use."""
    size = received.get("size") if type(received) is dict else None
    return (type(size) is int and 0 < size <= len(packet)
            and received.get("complete") is (size == len(packet))
            and sha256(packet[:size]) == received.get("digest"))


def _encoded(sent, packet):
    require(type(sent["size"]) is int and sent["size"] == len(packet)
            and sent["digest"] == sha256(packet), LOST)


def _opposite(sender, receiver):
    """Compare common facts only. A send returning and a peer reading can race."""
    if "encoded" not in sender or "received" not in receiver:
        return
    sent, seen = sender["encoded"], receiver["received"]
    require(sent["at"] <= seen["at"] and seen["size"] <= sent["size"]
            and seen["complete"] is (seen["size"] == sent["size"]), LOST)
    if seen["complete"]:
        require(seen["digest"] == sent["digest"], LOST)
    elif seen["size"] <= 4:
        # Only the length word can be derived from the encoding's size alone.
        header = struct.pack("!I", sent["size"] - 4)
        require(seen["digest"] == sha256(header[:seen["size"]]), LOST)


def check_original(note, key, anchor, raw, *, peer=None):
    """Check an existing proof against each end that saw it. No additional read."""
    _check_original(note, key, anchor, raw, {}, peer=peer)


def _check_original(note, key, anchor, raw, seconds, *, peer=None):
    """Share only the observed seconds across the existing proof loop for one event."""
    for read in note.get("reads", []):
        require(type(read) is dict and type(read.get("proofs", [])) is list, LOST)
        if anchor not in read.get("proofs", []):
            continue
        require(len(read["proofs"]) == 2 and sha256(raw) == anchor, LOST)
        request, reply = read["proofs"]
        if peer is not None:
            require(note["side"] == "coordinator" and peer["key"] == key
                    and peer["request"] == read["request"] and peer["until"] == read["until"], LOST)
        packet = struct.pack("!I", len(raw)) + raw
        value = frame(raw)
        if anchor == request:
            query = value.get("query")
            require(request != reply and fingerprint(value) == read["request"] and type(query) is dict
                    and query.get("key") == key and type(query.get("until")) is int
                    and query["until"] == read["until"], LOST)
            if note["side"] == "monitor":
                require(value.get("action") == "current", LOST)
            else:
                require(value.get("action") == "lookup" and query.get("kind") == "association", LOST)
            if "encoded" in read:
                _encoded(read["encoded"], packet)
            if peer is not None and "received" in peer:
                require(matches(peer["received"], packet), LOST)
        else:
            result = value.get("result")
            require(value.get("request") == read["request"] and type(result) is dict, LOST)
            refused = "refused" in result
            if refused:
                require(type(fields(result, "refused")["refused"]) is str and result["refused"], LOST)
            require(read.get("refused", False) is refused, LOST)
            if "received" in read:
                require(read["received"]["complete"] is True and matches(read["received"], packet), LOST)
            if peer is not None and "encoded" in peer:
                _encoded(peer["encoded"], packet)
                require(("refused_at" in peer) == refused, LOST)
            if note["side"] == "coordinator" and "reply_to" in note:
                # The coordinator can check its own encoding. This does not prove
                # that the driver received it or that its challenge was verified.
                fields(result, "grant association")
                if "encoded" in note:
                    body = wire(dict(request=digest(note["reply_to"]), association=result["association"]))
                    _encoded(note["encoded"], struct.pack("!I", len(body)) + body)
        if "at" in value:
            at = value["at"]
            require(type(at) is int and at > 0, LOST)
            seconds[anchor] = at
            # The archive visits proofs in digest order, not call order.
            _ordered(*(seconds.get(proof) for item in note["reads"] for proof in item.get("proofs", [])))
            _envelope_time(note, read, peer, anchor == request, at, seconds)


@contextmanager
def inquiry(request):
    parent = _active.get()
    if parent is None:
        yield None
        return
    expected = {"coordinator": "lookup", "monitor": "current"}
    query = request["query"]
    note = None
    if (request["action"] == expected.get(parent.get("side")) and "until" in query
            and (request["action"] == "current" or query.get("kind") == "association")):
        note = dict(request=fingerprint(request), until=query["until"])
        parent.setdefault("reads", []).append(note)
    with observe(note):
        yield note


def verified(note, request, raw, result):
    """Preserve the authenticated evidence before Peer clears the monitor's temporary proofs."""
    if note is not None:
        note["envelope_at"] = goal.now_ms()
        note["proofs"] = [sha256(request), sha256(raw)]
        if "refused" in result:
            note["refused"] = True
        original = frame(request)
        if original["action"] == "current":
            # Only this pair has no ordinary Book copy. Both frames are canonical and
            # stay inside the original monitor's private retain, never the RPC response.
            note["originals"] = [original, frame(raw)]


def follows_launch(action, previous):
    return previous == "launch" and (action == "stopped" or action.startswith("checkpoint-"))


def placement(event, previous, key, local):
    """Check the authorized slot before retention. Do not discard conflicting observations."""
    stored = event["data"]
    pair = ()
    allowed = follows_launch(event["action"], previous and previous["action"])
    fields(stored, "value proofs", "seen" if allowed else "")
    if "seen" in stored:
        remote = stored["seen"]
        require(type(remote) is dict and remote.get("side") == "coordinator"
                and remote.get("order") == previous["data"]["value"]["anchor"], LOST)
        if "request" in remote:
            digest(remote["request"])
        else:
            fields(remote, "side order until received stopped_at")
        reads = remote.get("reads", [])
        require("originals" not in remote and type(reads) is list
                and all(type(read) is dict and "originals" not in read for read in reads), LOST)
        if len(reads) == 1 and type(reads[0].get("proofs")) is list and len(reads[0]["proofs"]) == 2:
            pair = reads[0]["proofs"]
    if local is not None:
        require(allowed and type(local) is dict and local.get("side") == "monitor" and local.get("key") == key
                and local.get("head") == event.get("previous") == fingerprint(previous)
                and local.get("order") == previous["data"]["value"]["anchor"]
                and digest(local.get("request")), LOST)
    return pair


def _observed(note):
    require(type(note.get("until")) is int and note["until"] > 0, LOST)
    for name in ("decoded_at", "envelope_at", "refused_at", "handed_at", "checked_at", "expired_at", "stopped_at"):
        if name in note:
            require(type(note[name]) is int, LOST)
    if "expired_at" in note:
        require(note["expired_at"] >= note["until"], LOST)
    for name in ("received", "encoded"):
        if name not in note:
            continue
        received = name == "received"
        part = fields(note[name], "at size digest complete" if received else "at size digest")
        require(type(part["size"]) is int and (0 if received else 4) < part["size"] <= LIMIT + 4
                and type(part["at"]) is int and digest(part["digest"]), LOST)
        if received:
            require(type(part["complete"]) is bool and (not part["complete"] or part["size"] > 4), LOST)


def _ordered(*clocks):
    """Compare causally ordered readings of one precision, skipping unrecorded steps."""
    times = [at for at in clocks if at is not None]
    require(all(a <= b for a, b in zip(times, times[1:])), LOST)
    return times


def _expired(note):
    return "expired_at" in note or ("checked_at" in note and note["checked_at"] >= note["until"])


def _checks(note, *, rechecked=False):
    times = _ordered(note.get("expired_at"), note.get("checked_at"))
    # check_deadline records one sample twice on expiry, then raises. The
    # exception handler's stopped_at is a separate, potentially later sample.
    if not rechecked and len(times) == 2:
        require(times[0] == times[1], LOST)
    return times


def _outside(checks, steps, *, before, after, started_by=None, seconds=()):
    """A last check must fit one real call site, even on interruption."""
    if checks:
        if started_by is not None and started_by < checks[-1]:
            before = False
        if seconds:
            # The same choice of gate must fit both the exact milestones and
            # the envelope's interval, including when a middle clock is lost.
            before = before and checks[-1] < (min(seconds) + 1) * 1000
            after = after and max(seconds) * 1000 <= checks[0]
        require((before and all(checks[-1] <= at for at in steps))
                or (after and all(at <= checks[0] for at in steps)), LOST)


def _opening(note):
    return note.get("received", {}).get("at"), note.get("decoded_at")


def _closing(note):
    return (note.get("refused_at"), note.get("encoded", {}).get("at"),
            note.get("handed_at"), note.get("stopped_at"))


def _marks(read):
    return (*_opening(read), *_closing(read), read.get("envelope_at"),
            read.get("checked_at"), read.get("expired_at"))


def _between(seconds, before, after):
    """Keep the whole UTC second possible. Never round two millisecond marks."""
    if seconds:
        first_end = (min(seconds) + 1) * 1000
        last_start = max(seconds) * 1000
        require(all(t is None or t < first_end for t in before)
                and all(t is None or t >= last_start for t in after), LOST)


def _envelope_time(note, read, peer, request, at, seconds):
    """An original's UTC second bounds only the steps known to surround its sampling."""
    before, after = list(_opening(note)), list(_closing(note))
    # The caller suspends its outer observation during each serial inquiry.
    side = before
    for other in note["reads"]:
        if other is read:
            side = after
        else:
            side.extend(_marks(other))

    refused = "refused" in read
    if request:
        # Sources.ask samples before entering inquiry, even before preflight.
        after.extend(_marks(read))
    else:
        # Peer.respond samples after handling and before marking refusal or
        # encoding. A request send can return after the reply was prepared.
        before.append(read.get("encoded", {}).get("at"))
        after.extend((read.get("received", {}).get("at"), read.get("envelope_at"), read.get("stopped_at")))

    peer_bounds = None
    if peer is not None:
        # Monitor work lies between the two envelope samples. Its success
        # gate is after response encoding. Refusals have no send gate.
        work = after if request else before
        work.extend(_opening(peer))
        for current in peer.get("reads", []):
            work.extend(_marks(current))
        gate = work if refused else after
        gate.extend((peer.get("expired_at"), peer.get("checked_at")))
        after.extend(_closing(peer))
        peer_bounds = _monitor_bounds(peer, peer.get("reads", []), witnessed=not refused)
    _between([at], before, after)
    # Fit the final check to a real pre/post site, with this additional
    # observation. A successful direct read also had to pass its send gate.
    if request or not refused:
        require(at * 1000 < read["until"], LOST)
    _chronology(note, note["reads"], peer_bounds=peer_bounds, seconds=seconds)


def _read_span(read, peer_bounds=None, *, reply_second=None):
    # Bound.exchange finishes sending its request before reading its own
    # reply. Never compare sendall's return to the other endpoint's receipt.
    encoded = read.get("encoded", {}).get("at")
    handed = read.get("handed_at")
    received = read.get("received", {}).get("at")
    envelope = read.get("envelope_at")
    stopped = read.get("stopped_at")
    checks = _checks(read)
    reply = received is not None or "proofs" in read
    # Even a matching peer record with no clocks proves request recognition.
    sent = handed is not None or reply or peer_bounds is not None
    middle = _ordered(handed, received, envelope)
    times = _ordered(encoded, *middle, stopped)
    # A preflight check may survive an interruption before the send gate.
    times += _ordered(encoded if sent or _expired(read) else None, *checks, stopped)
    if sent:
        require(encoded is None or encoded < read["until"], LOST)
        started_by, prepared, nested = peer_bounds or (None, None, ())
        _ordered(encoded, started_by)
        _between(nested, (encoded,), (received, envelope, stopped) if reply else ())
        # Only a witnessed reply puts its preparation before our receipt
        # or stop. It may overlap the return of our own request send.
        if reply and prepared is not None:
            _ordered(prepared, received, envelope, stopped)
            times.extend((started_by, prepared))
            middle.append(prepared)
        # Bound.exchange has no gate between sending and verification.
        # A verified non-refusal can stop before or after Sources.ask checks it.
        normal = "proofs" in read and "refused" not in read
        _outside(checks, middle, before=not _expired(read) and (not normal or stopped is not None),
                 after=normal, started_by=started_by, seconds=_ordered(*nested, reply_second))
    return (min(times), max(times)) if times else ()


def _chronology(note, reads, *, peer_bounds=None, witnessed=False, seconds=None):
    """Validate one endpoint and return only causal bounds for the other."""
    opening = _opening(note)
    # Only an observed continuation needs its predecessor to have returned.
    # An incomplete or late last inquiry remains evidence, including its proofs.
    can_continue = all(at is None or at < note["until"] for at in opening)
    earlier, last = [], ()
    earlier_seconds, last_seconds = [], []
    for read in reads:
        require(can_continue, LOST)
        earlier.extend(last)
        earlier_seconds.extend(last_seconds)
        sent = reply = None
        if seconds and "proofs" in read:
            sent, reply = (seconds.get(p) for p in read["proofs"])
        nested = peer_bounds[2] if peer_bounds else ()
        last_seconds = _ordered(sent, *nested, reply)
        last = _read_span(read, peer_bounds, reply_second=reply)
        can_continue = ("proofs" in read and "refused" not in read and "stopped_at" not in read
                        and all(at < note["until"] for at in last))
    refused = note.get("refused_at")
    encoded = note.get("encoded", {}).get("at")
    handed = note.get("handed_at")
    stopped = note.get("stopped_at")
    normal = refused is None and (witnessed or encoded is not None or handed is not None or "reply_to" in note)
    # site_custody.private can recheck a caught error between the two
    # currents. Neither the path after the second nor the send gate retries.
    can_recheck = note["side"] == "monitor" and not normal and len(reads) == 1 and can_continue
    checks = _checks(note, rechecked=can_recheck)
    if refused is not None:
        require(note["side"] == "monitor", LOST)
    elif normal:
        require(can_continue, LOST)
        if handed is not None or witnessed:
            require(not _expired(note) and (encoded is None or encoded < note["until"]), LOST)
    work = _ordered(*opening, *earlier, *last, refused, encoded)
    if refused is None and (witnessed or handed is not None or _expired(note)):
        _ordered(*work, *checks, handed, stopped)
    else:
        _ordered(*work, handed, stopped)
        _ordered(*opening, *earlier, *checks, refused, stopped)
    if reads:
        # inquiry suspends its parent. Each new call gets a fresh parent
        # check, and an interrupted child cannot return to a success gate.
        started_by = peer_bounds[0] if peer_bounds else None
        _ordered(*opening, started_by)
        saw_reply = "received" in reads[-1] or "proofs" in reads[-1]
        _between(last_seconds, opening, _closing(note) if saw_reply else ())
        _between(earlier_seconds, (), checks)
        _outside(checks, last, before=not normal and not _expired(note), after=can_continue,
                 started_by=started_by, seconds=last_seconds)
    # Every attributed observation follows the request. Neither sendall
    # return nor exception handling bounds receipt of the reply.
    preparation = work + checks
    return min(preparation + _ordered(handed, stopped), default=None), max(preparation, default=None)


def _monitor_bounds(note, currents, *, witnessed):
    # A verified current is part of the work between the lookup request and
    # reply. Its raw seconds survive even if all of its local marks are absent.
    seconds = {anchor: value["at"] for read in currents
               for anchor, value in zip(read.get("proofs", []), read.get("originals", [])) if "at" in value}
    start, end = _chronology(note, currents, witnessed=witnessed, seconds=seconds)
    return start, end, tuple(seconds.values())


def _reads(note, key, proofs):
    _observed(note)
    if "request" in note and "received" in note:
        require(note["received"]["complete"], LOST)  # Fingerprinted only after decoding.
    reads = note.get("reads", [])
    require(type(reads) is list and len(reads) <= (2 if note["side"] == "monitor" else 1), LOST)
    requests = set()
    for read in reads:
        require(type(read) is dict and digest(read.get("request")) not in requests, LOST)
        requests.add(read["request"])
        _observed(read)
        require(read["until"] == note["until"], LOST)
        if "proofs" not in read:
            require(not {"originals", "envelope_at", "refused"}.intersection(read), LOST)
            continue
        pair = read["proofs"]
        require(type(pair) is list and len(pair) == 2 and digest(pair[0]) != digest(pair[1])
                and ("refused" not in read or read["refused"] is True), LOST)
        if "received" in read:
            require(read["received"]["complete"], LOST)
        if note["side"] == "coordinator":
            require(type(proofs) is list and all(p in proofs for p in pair), LOST)
        else:
            originals = read.get("originals")
            require(type(originals) is list and len(originals) == 2, LOST)
    if note["side"] == "monitor":
        seconds = {}
        for read in reads:
            for anchor, original in zip(read.get("proofs", []), read.get("originals", [])):
                _check_original(note, key, anchor, wire(original), seconds)
    return reads


def review(event, previous, key, local=None):
    """Check the retained observations, never infer a successful read from the chain."""
    placement(event, previous, key, local)
    stored = event["data"]
    remote = stored.get("seen")
    reads = _reads(remote, key, stored["proofs"]) if remote is not None else []
    peer_bounds = None
    if local is not None:
        currents = _reads(local, key, None)
        witnessed = False
        if reads:
            # Only the nested lookup corresponds to the monitor's request.
            lookup, = reads
            require(lookup["request"] == local["request"] and lookup["until"] == local["until"], LOST)
            witnessed = (("proofs" in lookup and "refused" not in lookup)
                         or ("received" in lookup and "encoded" in local and "refused_at" not in local))
        peer_bounds = _monitor_bounds(local, currents, witnessed=witnessed)
    if remote is not None:
        _chronology(remote, reads, peer_bounds=peer_bounds)
        if "reply_to" in remote:
            require(digest(remote["reply_to"]) and reads, LOST)
    if local is None or not reads:
        return  # Older or one-sided evidence proves only what was recorded.
    _opposite(lookup, local)
    _opposite(local, lookup)
    if "proofs" in lookup and ("encoded" in local or "refused_at" in local):
        require(("refused_at" in local) == ("refused" in lookup), LOST)
