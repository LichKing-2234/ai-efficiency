"""The existing monitor's private side of the site link. No judging, signing or field effects."""
import os
import re
import sys
import time

from delivery.common import (ROOT, Blocked, canonical, digest, fields, fingerprint, isolated_files, require,
                             sha256, tool_version)
from delivery.flow import directory, frame, raw_file, wire
from delivery.private_order import natural, put
from . import goal_link, keeper, product, sources
from .site_link import CHANGED, MISSING, PENDING, UNAVAILABLE, held, projection


def implementation(source):
    """Do not import a similarly named module from a worktree, optional plugin or caller."""
    path = ROOT.parent / "isolated" / "site_check.py"
    require(sys.path[0] == str(ROOT.parent) and path in isolated_files(ROOT, tests=True)
            and tool_version() == source["tool"], UNAVAILABLE)
    from isolated import site_check
    require(site_check.__file__ == str(path) and callable(site_check.precheck)
            and callable(site_check.bind), UNAVAILABLE)
    return site_check


def private(ports, permit, vault, *, files=None, registration=None, next_at=None):
    """Use the actual vault and pinned originals. Return only our independently derived projection."""
    record = held(ports, permit, registration)
    pre = record["projection"]
    require(directory(vault) == record["archive"], CHANGED)
    recipe = sources.fact(ports.root, "field", MISSING)
    require(fingerprint(recipe) == permit["recipe"] and recipe["references"]["oracle.json"] == pre["oracle"]
            and canonical(recipe["source"]) == canonical(pre["source"]), CHANGED)
    oracle = sources.original(ports.root, "field-" + pre["oracle"][7:], MISSING)
    require(sha256(oracle) == pre["oracle"], CHANGED)
    parsed = frame(oracle)
    require(pre["inspector"] == parsed["inspector"] and canonical(pre["source"]) == canonical(parsed["source"])
            and pre["promoted"] == fingerprint(parsed["bindings"]["promoted"]), CHANGED)
    expected = projection(pre, files) if files is not None else pre
    if files is not None:
        refs = frame(files["field.json"])["prepare"]["freeze"]["references"]
        require(refs == {**recipe["references"], "plan.json": digest(refs["plan.json"])}, CHANGED)
    goal_link.check_deadline(next_at)
    try:
        adapter = implementation(pre["source"])
    except (ImportError, AttributeError, OSError):
        raise Blocked(UNAVAILABLE) from None
    try:
        # Only the independently confined archive may contain this pre-existing object.
        held_path = vault / ("site-packet-" + pre["anchor"][7:])
        packet = raw_file(held_path)
        require(sha256(packet) == pre["anchor"], CHANGED)
        internal = fields(frame(packet), "version source commission inspector oracle nonce checks")
        require(all(canonical(internal[k]) == canonical(pre[k])
                    for k in ("version", "source", "commission", "inspector", "oracle"))
                and re.fullmatch("[0-9a-f]{64}", internal["nonce"]), CHANGED)
    except (Blocked, OSError, TypeError):
        goal_link.check_read()
        raise Blocked(CHANGED) from None
    args = dict(packet=packet, **{k: pre[k] for k in ("commission", "inspector", "anchor")})
    try:
        # Both P1 entries check source with several Git reads. This also applies
        # when reopening an enrollment outside the initial inventory context.
        with goal_link.commands(next_at):
            if files is None:
                answer = adapter.precheck(source=pre["source"], oracle=oracle, **args)
            else:
                answer = adapter.bind(files=dict(files), **args)
        require(canonical(answer) == canonical(expected) and raw_file(held_path) == packet, CHANGED)
    except Exception:
        # A provider error may contain a private predicate. Never propagate its reason or reply.
        goal_link.check_read()
        goal_link.check_deadline(next_at)
        raise Blocked(CHANGED) from None
    require(canonical(held(ports, permit, registration)) == canonical(record), CHANGED)
    goal_link.check_deadline(next_at)
    return fingerprint(record), expected


def enroll(comm, *, next_at=None):
    """The foreground challenge must already cover the independent first anchor."""
    comm.local_role("monitor")
    permit = dict(comm.policy, origin=comm.proof, pin=comm.pin)
    require(permit["owner_decision"] == held(comm, permit)["projection"]["commission"], CHANGED)
    until = goal_link.earliest(next_at, natural(permit["through"]) * 1000)
    stamp, _ = private(comm, permit, comm.paths["monitor"], next_at=until)
    return stamp


def precheck(monitor, permit, *, next_at=None):
    ports = monitor.ports
    ports.authorize_local("monitor", home=monitor.home, archive=monitor.vault)
    ports.current(permit["origin"])
    if not os.path.lexists(monitor.vault / permit["origin"]["key"][7:]) and not getattr(ports, "commission", None):
        # The foreground holder already did this before enrolling a key.
        with goal_link.commands(next_at):
            require(product.recipe(ports.root, permit["pin"]["source"]).digest == permit["recipe"], product.DRIFT)
    stamp, _ = private(ports, permit, monitor.vault, next_at=next_at)
    goal_link.check_deadline(next_at)
    monitor.site_stamp = stamp
    return dict(site=stamp)


def _binding_time(held_at, start, at, until):
    # The pinned registration, intent head and receipt establish order
    # within a tick. A seconds-only journal cannot excuse a known reversal.
    require(max(natural(held_at), start) <= natural(at) < until, CHANGED)


def evidence(ports, vault, saved, *, issuing=None, next_at=None):
    """Issue once at the retained intent. Every other path only reopens that exact original."""
    ports.authorize_local("monitor", archive=vault)
    rows = saved["rows"]
    opening = rows["open"]
    permit, reg = opening["anchor"]["permit"], opening["registration"]
    key = digest(permit["origin"]["key"])
    require(directory(vault) == ports.storage["monitor"] and opening["anchor"]["keys"] == ports.keys, CHANGED)
    slot = vault / key[7:]
    directory(slot)
    directory(slot / "originals")
    path = slot / "site-binding"
    names = list(rows)
    require("order" in rows and "field-freeze" in rows and "intent-site" in rows and "unsent-site" not in rows
            and rows["order"]["inputs"].keys() == product.FILES, PENDING)
    pos = names.index("intent-site")
    following = names[pos + 1:]
    if "refused-site" in rows:
        require(following and following.pop(0) == "refused-site", PENDING)
    require(names.index("field-freeze") < names.index("order") < pos
            and (not following or following[0] == "receipt-site"), PENDING)
    require(all(names.index(k) > pos for k in rows
                if k in ("prepared", "investigation", "intent-grant", "inputs", "launch")
                or k.startswith("intent-inspect-")), PENDING)
    intent = rows["intent-site"]
    inputs = intent["inputs"]
    until = natural(inputs["next_at"])
    require(intent == dict(key=key, action="site", inputs=dict(site=reg["site"], next_at=until,
                           order=rows["order"]["inputs"]["flow.json"])) and until <= permit["through"] * 1000,
            CHANGED)
    if issuing is not None:
        require(issuing.ports is ports and issuing.vault == vault and next_at is not None, PENDING)
        require(names[-1] == "intent-site" and not os.path.lexists(path), PENDING)
        goal_link.check_deadline(next_at)
    else:
        # A lookup of an unknown effect never starts a fresh bind or creates a record.
        try:
            original = raw_file(path)
        except FileNotFoundError:
            raise Blocked(PENDING) from None
    files = {}
    for name in product.FILES:
        anchor = digest(rows["order"]["inputs"][name])
        raw = raw_file(slot / "originals" / anchor[7:])
        require(sha256(raw) == anchor, CHANGED)
        files[name] = raw
    refs = rows["field-freeze"]["references"]
    require(rows["field-freeze"]["recipe"] == permit["recipe"]
            and frame(files["field.json"])["prepare"]["freeze"]["references"] == refs
            and all(sha256(raw_file(slot / "originals" / digest(v)[7:])) == v for v in refs.values()), CHANGED)
    _, bound = private(ports, permit, vault, files=files, registration=reg, next_at=next_at)
    binding = sha256(wire(bound))
    head = digest(saved["site_intent"]["head"])
    start = natural(saved["site_intent"]["at"]) * 1000
    require(reg["at"] * 1000 <= start < until, CHANGED)
    expected = dict(frame=bound, binding=binding, intent=fingerprint(intent), head=head)
    if issuing is not None:
        goal_link.check_deadline(next_at)
        ports.current(permit["origin"])
        issuing.check_window(permit)
        require(keeper.staged_log(issuing.home / "custody" / key[7:]).head ==
                keeper.registry(vault, key)["head"] == head, PENDING)
    held_at = held(ports, permit, reg)["at"]
    if issuing is not None:
        at = time.time_ns() // 1_000_000
        _binding_time(held_at, start, at, until)
        original = wire(dict(expected, at=at))
        goal_link.check_deadline(goal_link.earliest(until, next_at))
        put(path, original, exclusive=True)
    try:
        raw = raw_file(path)
    except FileNotFoundError:
        raise Blocked(PENDING) from None
    at = natural(frame(raw)["at"])
    _binding_time(held_at, start, at, until)
    require(raw == original == wire(dict(expected, at=at)) and at <= time.time_ns() // 1_000_000, CHANGED)
    receipt = dict(binding=binding, record=sha256(raw))
    if "receipt-site" in rows:
        require(at // 1000 <= natural(saved["site_intent"]["received"])
                and canonical(rows["receipt-site"]) == canonical(receipt), CHANGED)
    else:
        require(not following, PENDING)
    return receipt
