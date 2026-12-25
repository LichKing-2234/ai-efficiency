"""Foreground supervision of one original mandate, independent of order admission."""
import fcntl
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from . import goal_facts as facts, goal_native as native, orca
from .common import ROOT, Blocked, digest, fingerprint, require, sha256
from .flow import directory, frame, raw_file
from .journal import locked
from .private_order import put

EVENTS = ("entrusted", "before-return", "task-exit", "admitted", "blocked", "native", "resume", "timeout")
READ_ERRORS = (Blocked, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError)


def now_ms():
    return time.time_ns() // 1_000_000


def append(log, action, data):
    at = now_ms()
    require(not log.events or log.events[-1]["at"] <= at, "goal-clock-regressed")
    log.append(action, data, at=at)


def history(log, name):
    return [row["data"] for row in log.events if row["action"] == name]


def verify_proof(ctx, row):
    folder = ctx.root / "proofs"
    try:
        directory(folder)
        proof = raw_file(folder / row["proof"][7:])
    except OSError:
        raise Blocked("missing-goal-proof") from None
    require(proof and sha256(proof) == row["proof"], "missing-goal-proof")


def refresh(ctx, log, records, unavailable):
    """Use native originals even after the corresponding mail was read."""
    seen = history(log, "observation")
    last = {o["ref"]: o for o in seen}
    for ref, row in records.items():
        if row["kind"] == "decision" and ref not in last and row["until"] > now_ms():
            try:
                verify_proof(ctx, row)
            except Blocked:
                loss = dict(ref=ref, state="lost", at=now_ms(), reason="missing-goal-proof")
                append(log, "observation", loss)
                seen.append(loss)
    finished = {records[o["ref"]]["dispatchId"]: o for o in seen if o["state"] == "exited"}
    claims = {ref: row for ref, row in records.items() if row["kind"] in facts.WORK
              and last.get(ref, {}).get("state") != "exited"}
    for ref, row in list(claims.items()):
        if row["dispatchId"] in finished:
            # A delayed attestation may fill in history for an old task. Use
            # its original exit even if the terminal has since been reused.
            observation = dict(finished[row["dispatchId"]], ref=ref)
            append(log, "observation", observation)
            seen.append(observation)
            del claims[ref]
    if not claims:
        return seen
    try:
        rows = native.tasks(ctx)
    except READ_ERRORS:
        rows = None
    try:
        done = native.exits(ctx, claims.values())
    except READ_ERRORS:
        done = None
    identities = {records[o["ref"]]["dispatchId"]: o["identity"] for o in seen if "identity" in o}
    handles = {records[o["ref"]]["dispatchId"]: o["handle"] for o in seen if "handle" in o}
    current_tasks = {}
    for ref, row in claims.items():
        prev = last.get(ref)
        try:
            require(rows is not None, "goal-task-list-unavailable")
            require(not (unavailable and row["kind"] == "wait"), "goal-listener-unavailable")
            dispatch = row["dispatchId"]
            if dispatch not in current_tasks:
                current_tasks[dispatch] = native.inspect(ctx, rows, done, row, known_handle=handles.get(dispatch))
            current = dict(current_tasks[dispatch])
            if "identity" in current:
                require(current["started"] <= row["at"]
                        and identities.setdefault(dispatch, current["identity"]) == current["identity"],
                        "changed-goal-dispatch")
            if current["state"] == "active":
                verify_proof(ctx, row)
                current["at"] = row["at"]
            require(row["at"] <= current["at"] <= now_ms(), "invalid-goal-exit")
        except READ_ERRORS as error:
            reason = error.reason if isinstance(error, Blocked) else "native-read-unavailable"
            state = "lost" if reason in facts.LOSSES else "unknown"
            current = dict(state=state, at=now_ms(), reason=reason)
        # Losing contact ends this attestation. A later read may recover an
        # earlier exit, but an unchanged live appearance cannot renew a lease.
        if prev:
            if prev["state"] == "task-ended" and current["state"] != "exited":
                continue
            if facts.lost(prev) and current["state"] not in facts.ENDED:
                continue
            if current["state"] == "unknown" and prev["state"] == "unknown" and current["reason"] == prev["reason"]:
                continue
        observation = dict(current, ref=ref)
        if observation != prev:
            append(log, "observation", observation)
            seen.append(observation)
    return seen


def pending(state, attempts):
    """Deduplicate across delayed corrections to the start of the same gap."""
    gap = state["gap_since"]
    if gap is None:
        return []
    spent = {a["level"] for a in attempts if a["issued_at"] >= gap}
    return [(level, gap + offset) for level, offset in native.LEVELS if level not in spent]


def accounted(log):
    return {r["key"] for name in ("receipt", "foreground") for r in history(log, name)}


def due(state, attempts, at):
    for level, deadline in pending(state, attempts):
        if at >= deadline:
            return level, state["gap_since"]
    # Guidance is scoped to a newly evidenced blocker, even while another
    # executor is working. An owner reminder in the same check already covers it.
    advised = {ref for a in attempts if a["level"] != "origin" for ref in a["plan"]["blocked"]}
    new = state["plan"]["blocked"].keys() - advised
    if new and state["plan"]["available"]:
        return "blocked", sorted(new)
    return None


def summary(state):
    # Keep identities, evidence and dispatch keys out of the CLI response.
    keys = ("closed", "can_return", "gap_since", "covered", "indeterminate", "next_at", "issued", "foreground", "wake")
    result = {k: state[k] for k in keys if k in state}
    if state["closed"] is None:
        plan = state["plan"]
        result.update(available=plan["available"], recovery=plan["recovery"], unknown_notices=len(state["unresolved"]),
                      blocked=[{k: v[k] for k in ("stage", "condition", "reason")}
                               for v in plan["blocked"].values()])
    return result


class Goal:
    """Only the trusted custodian passes independently pinned originals, never a wake payload."""

    def __init__(self, root, anchor):
        self.root, self.anchor = Path(root), digest(anchor)
        require(self.root.is_absolute() and self.root.resolve(strict=True) == self.root
                and not self.root.is_relative_to(ROOT.parent.parent), "unsafe-goal-root")
        self.last = None
        self.config = frame(raw_file(self.root / "mandate.json"))
        facts.mandate(self.config)
        self.verify()

    def verify(self):
        c = self.config
        raw, original = raw_file(self.root / "mandate.json"), raw_file(self.root / "original")
        require(directory(self.root) == c["location"] and sha256(raw) == self.anchor and frame(raw) == c
                and original and sha256(original) == digest(c["goal"])
                and c["received_at"] <= now_ms(), "wrong-goal-mandate")

    @contextmanager
    def journal(self):
        # Serialize creation, observations, final recheck and at most one send.
        # Never hold either lock while waiting for a future wake.
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.verify()
            orca.binding(self)
            path = self.root / "continuity"
            create = not path.exists()
            marker = self.root / "enrolled"
            require(not create or not marker.exists(), "missing-goal-history")
            with locked(path, create=create) as log:
                if create:
                    append(log, "entrusted", self.anchor)
                first = log.events[0]
                require(first["action"] == "entrusted" and first["data"] == self.anchor
                        and log.events[-1]["at"] <= now_ms(), "wrong-goal-history")
                put(marker, fingerprint(first).encode())
                yield log
        except BlockingIOError:
            raise Blocked("goal-busy") from None
        finally:
            os.close(fd)

    def ingest(self, log, originals):
        records = {k: v for batch in history(log, "facts") for k, v in batch.items()}
        if any(r["kind"] in facts.CLOSED for r in records.values()):
            return records
        added = {}
        for anchor, raw in originals:
            require(sha256(raw) == digest(anchor), "wrong-goal-original")
            if anchor in records:
                continue
            row = frame(raw)
            facts.validate(self.config, row, now_ms())
            verify_proof(self, row)
            added[anchor] = row
        if added:
            ended = {records[o["ref"]]["dispatchId"]: o["at"] for o in history(log, "observation")
                     if o["state"] in facts.ENDED}
            for row in added.values():
                if row.get("dispatchId") in ended:
                    require(row["at"] < ended[row["dispatchId"]], "closed-goal-dispatch")
            records.update(added)
            facts.cross_check(self.config, records)
            append(log, "facts", added)
        return records

    def resolve(self, log, attempts, checked):
        receipts = accounted(log)
        requests = {r["key"]: r.get("request") for r in history(log, "unknown")}
        prior = {r["key"]: r for r in history(log, "request-status")}
        for a in attempts:
            key = a["key"]
            if key in checked or key in receipts:
                continue
            checked.add(key)
            if requests.get(key):
                # Even "absent" does not prove a send never happened. The
                # original request is advisory, never a license to retry.
                try:
                    status = dict(native.request_status(self, requests[key]), key=key)
                except READ_ERRORS:
                    status = None
                if status and status != prior.get(key):
                    append(log, "request-status", status)
            try:
                result = native.reconcile(self, a)
            except READ_ERRORS:
                continue
            append(log, "receipt", dict(result, key=key))

    def issue(self, log, state, action, checked):
        level, scope = action
        c = self.config
        recipient = c["origin" if level == "origin" else "owner"]
        key = fingerprint([c["goal"], level, scope])
        self.verify()
        orca.binding(self)
        attempt = dict(level=level, key=key, goal=c["goal"], to=recipient, issued_at=now_ms(), plan=state["plan"],
                       gap_since=state["gap_since"])
        append(log, "issue", attempt)
        checked.add(key)
        if recipient == c["coordinator"]:
            # The waiting foreground caller is the addressee. Return the prompt
            # directly, with no claim of a delivered message or a second Run.
            append(log, "foreground", dict(key=key))
            return level
        try:
            result = native.notify(self, attempt)
        except READ_ERRORS as error:
            request = error.details.get("request") if isinstance(error, Blocked) else None
            append(log, "unknown", dict(key=key, request=request))
            return level
        append(log, "receipt", dict(result, key=key))
        return level

    def tick(self, event, originals, checked, unavailable):
        with self.journal() as log:
            records = self.ingest(log, originals)
            terminal = [(k, v) for k, v in records.items() if v["kind"] in facts.CLOSED]
            if terminal:
                ref, row = min(terminal, key=lambda pair: (pair[1]["at"], pair[0]))
                verify_proof(self, row)
                return dict(closed=row["kind"], at=row["at"], original=ref, next_at=None, head=log.head), None
            attempts = history(log, "issue")
            self.resolve(log, attempts, checked)
            observations = refresh(self, log, records, unavailable)
            at = now_ms()
            state = facts.replay(self.config, records, observations, at)
            state["order"] = next((r["order"] for r in records.values() if r["kind"] == "admitted"), None)
            state["unresolved"] = sorted({a["key"] for a in attempts} - accounted(log))
            deadlines = [t for _, t in pending(state, attempts)]
            if state["expiry"] is not None:
                deadlines.append(state["expiry"])
            state["next_at"] = min(deadlines, default=None)
            append(log, "check", dict(event=event, state=state))
            action = due(state, attempts, at)
            sent = self.issue(log, state, action, checked) if action else None
            return dict(state, closed=None, head=log.head), sent

    def attach(self, ctx):
        """Join an already admitted controller. Never infer admission from a wake."""
        require(all(self.config[k] == ctx.config[k] for k in ("run", "generation", "coordinator"))
                and self.config["binaries"]["orca"] == ctx.config["binaries"]["orca"]
                and not any(self.root.is_relative_to(p) or p.is_relative_to(self.root)
                            for p in (ctx.root, ctx.repo)), "wrong-goal-controller")
        with self.journal() as log:
            records = self.ingest(log, ())
            for r in records.values():
                if r["kind"] == "admitted":
                    verify_proof(self, r)
            require({r["order"] for r in records.values() if r["kind"] == "admitted"} == {ctx.anchor}
                    and not any(r["kind"] in facts.CLOSED for r in records.values()), "wrong-goal-order")
        ctx.goal = self
        self.boundary("admitted")

    def wait_limit(self):
        """Only shorten an existing provider wait, never extend its authorization."""
        deadline = self.last.get("next_at")
        if deadline is not None and deadline <= now_ms():
            self.boundary("timeout")
            deadline = self.last.get("next_at")
        return 300 if deadline is None else min(300, max(1, (deadline - now_ms() + 999) // 1000))

    def boundary(self, event):
        # The observer has no write capability on either order channel. A
        # failure to observe must never turn an issued effect into a retry.
        try:
            self.last = self.check(event)
        except READ_ERRORS as error:
            self.last = dict(wake="supervision-unavailable", can_return=False,
                             reason=error.reason if isinstance(error, Blocked) else "goal-read-unavailable")

    def check(self, event, wait_ms=0, *, originals=()):
        """One supervised foreground call. Release locks across each bounded native wait."""
        require(event in EVENTS and type(wait_ms) is int and 0 <= wait_ms <= 1_800_000, "invalid-goal-event")
        stop = time.monotonic_ns() + wait_ms * 1_000_000
        issued, checked = [], set()
        wake = None
        while True:
            state, level = self.tick(event, originals, checked, wake == "listener-unavailable")
            originals = ()
            if level:
                issued.append(level)
                # A late invocation can cross both thresholds. Reopen, rebind
                # and re-read actual coverage before considering the next one.
                event = "resume"
                continue
            foreground = [l for l in issued
                          if self.config["origin" if l == "origin" else "owner"] == self.config["coordinator"]]
            result = dict(state, issued=issued, foreground=foreground, wake=wake,
                          can_return=state["closed"] is not None or state["covered"])
            if state["next_at"] is not None and state["next_at"] <= now_ms():
                event = "timeout"
                continue
            remaining = (stop - time.monotonic_ns() + 999_999) // 1_000_000
            if state["closed"] or remaining <= 0 or wake or state["next_at"] is None:
                return result
            if foreground:
                return result
            start = now_ms()
            delay = min(remaining, state["next_at"] - start)
            event = "timeout"
            if delay <= 0:
                continue
            try:
                if native.listen(self, delay):
                    # A stale unread batch would wake every peek. Return it to
                    # its owner after one authoritative refresh, never consume.
                    wake, event = "unread", "native"
                elif now_ms() < start + delay:
                    wake = "listener-unavailable"
                elif now_ms() < state["next_at"]:
                    wake = "budget-ended"
            except READ_ERRORS:
                wake, event = "listener-unavailable", "native"
