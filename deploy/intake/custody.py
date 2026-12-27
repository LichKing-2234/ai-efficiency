"""An intake ledger in the custodian's domain. It cannot perform or advance controller jobs."""
import fcntl
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from delivery.common import Blocked, MAX_AGE, canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file, wire
from delivery.journal import locked
from delivery.operations import EFFECTS, WORKERS
from delivery.private_order import folder, put, sync
from . import goal_link, product, retained as arrivals, sighting, site_link, sources


def order_root(home):
    """One protected home per order. The full key is retained in both registries."""
    root = home / "r"
    # Match isolated.profile.Profile before any reservation, even for non-ASCII roots.
    sock = root / "field/vm/c/_lima" / ("colima-p1-" + "0" * 16) / "ssh.sock"
    require(len(os.fsencode(sock)) < 103 and not any(c.isspace() or c in "{}" for c in str(root)),
            "private-profile-path-too-long")
    return root


def reservation(home, key):
    return wire(dict(key=digest(key), home=directory(home), root=str(order_root(home))))


def lookup(ports, key, kind, **params):
    return ports.ask("lookup", dict(key=key, kind=kind, **params))


def external_head(ports, key):
    receipt = fields(lookup(ports, key, "registry"), "head")
    return digest(receipt["head"]) if receipt["head"] is not None else None


def inspection_attempt(rows, key, subject):
    """Both ledgers must see exactly one possibly sent request, or the same unused slot."""
    scope, number, pending = fingerprint(subject), 0, False
    for name, value in rows.items():
        if name.startswith("intent-inspect-"):
            action = "inspect-" + str(number)
            require(name == "intent-" + action, "unknown-intake-effect")
            inputs = fields(value["inputs"], "scope next_at")
            require(value == dict(key=key, action=action, inputs=inputs)
                    and inputs["scope"] == scope, "wrong-inspection-subject")
            pending = True
        elif name.startswith("receipt-inspect-"):
            action = "inspect-" + str(number)
            require(pending and name == "receipt-" + action, "unknown-intake-effect")
            pending = False
            if value.get("unsent") is True:
                fields(value, "unsent")
                require("refused-" + action not in rows, "unknown-intake-effect")
                number += 1
            else:
                digest(fields(value, "original")["original"])
    return "inspect-" + str(number)


class Book:
    def __init__(self, path, ports, key, log, *, preparation=None):
        self.path, self.ports, self.key, self.log = path, ports, key, log
        self.rows = {}
        self.pending = set()
        self.preparation = preparation
        self.launch_until = None
        previous = None
        for event in log.events:
            name = event["action"]
            require(name not in self.rows and name.isascii(), "duplicate-intake-event")
            sighting.review(event, previous, key)
            self.rows[name] = event["data"]
            previous = event
        self.reg = self.get("open")["registration"] if self.rows else None

    def get(self, name):
        return self.rows[name]["value"]

    def check_deadline(self):
        if self.preparation is not None:
            return self.preparation.deadline()

    def confirm_goal(self, event=None):
        if self.preparation is not None:
            return self.preparation.confirm(event)

    def check(self):
        require(external_head(self.ports, self.key) == self.log.head, "unanchored-intake-history")
        for row in self.rows.values():
            seconds = {}
            for anchor in row["proofs"]:
                body = raw_file(self.path / "objects" / digest(anchor)[7:])
                require(sha256(body) == anchor, "missing-intake-original")
                if "seen" in row:
                    sighting._check_original(row["seen"], self.key, anchor, body, seconds)

    def retain(self, raw):
        anchor = sha256(raw)
        put(self.path / "objects" / anchor[7:], raw)
        self.pending.add(anchor)
        return anchor

    def save(self, name, value):
        if name in self.rows:
            require(canonical(value) == canonical(self.get(name)), "intake-conflict")
            return
        for raw in self.ports.proofs:
            self.retain(raw)
        self.ports.proofs.clear()
        record = dict(value=value, proofs=sorted(self.pending))
        seen = getattr(self.ports, "coordinator_seen", None)
        if seen is not None and sighting.follows_launch(name, next(reversed(self.rows), None)):
            record["seen"] = seen
        previous = self.log.head if self.rows else None
        # Claims, intents and the ready marker authorize later work. Never
        # discard a receipt or halt archival of a write that already happened.
        until = None
        if name == "launch" or name.startswith("resume-"):
            until = self.launch_until
        elif name == "intent-site":
            until = goal_link.earliest(self.check_deadline(), value["inputs"]["next_at"])
        elif name in ("accept", "prepared") or name.startswith("intent-"):
            until = self.check_deadline()
        if until is not None:
            self.log.append(name, record, validate=lambda _: goal_link.check_deadline(until))
        else:
            self.log.append(name, record)
        self.pending.clear()
        self.rows[name] = record
        receipt = self.ports.ask("retain", dict(key=self.key, previous=previous, head=self.log.head))
        require(receipt == dict(head=self.log.head), "unanchored-intake-history")

    def issued(self, name):
        return "intent-" + name in self.rows

    def inspect(self, subject):
        """At most one possibly transmitted survey. Only a local pre-send stop is retryable."""
        query = dict(key=self.key, subject=subject)
        name = inspection_attempt({k: self.get(k) for k in self.rows}, self.key, subject)
        before, after = "intent-" + name, "receipt-" + name
        if after in self.rows:
            anchor = digest(self.get(after)["original"])
            raw = raw_file(self.path / "objects" / anchor[7:])
            require(sha256(raw) == anchor, "missing-intake-original")
            return frame(raw)
        if before in self.rows:
            report = self.ports.ask("original-inspection", query)
        else:
            until = self.confirm_goal()
            intent = dict(key=self.key, action=name, inputs=dict(scope=fingerprint(subject), next_at=until))
            self.save(before, intent)
            self.check()
            try:
                window = {} if until is None else dict(next_at=until)
                report = self.ports.ask("inspect", query, **window)
            except sources.Unsent:
                # A refusal, disconnect or lost receipt cannot take this branch,
                # even with the same reason code.
                self.save(after, dict(unsent=True))
                raise
            except sources.Refused as exc:
                self.save("refused-" + name, dict(reason=exc.reason))
                raise
        # Keep even a late authenticated reply. It does not authorize
        # inventory, installation or a grant after the initiating window.
        self.save(after, dict(original=self.retain(wire(report))))
        self.check_deadline()
        return report

    def once(self, name, inputs, perform, *, read_original=None):
        require(re.fullmatch("run|register|slot-(implementation|first|second|validator|judge)|grant", name),
                "unknown-intake-effect")
        before, after = "intent-" + name, "receipt-" + name
        intent = dict(key=self.key, action=name, inputs=inputs)
        if self.issued(name):
            self.save(before, intent)
            if after in self.rows:
                return self.get(after)
            # No new create, signature or retry. Only a monitored original, then independent readback.
            result = lookup(self.ports, self.key, "original", operation=fingerprint(intent))
            fields(result, "operation outcome original")
            require(result["operation"] == fingerprint(intent)
                    and type(result["original"]) is dict, "unknown-intake-effect")
            if result["outcome"] == "read-original":
                require(name == "run" and read_original is not None, "unknown-intake-effect")
                value = read_original(result["original"])
            else:
                require(result["outcome"] == "done", "unknown-intake-effect")
                value = result["original"]
        else:
            self.check_deadline()
            self.save(before, intent)
            self.check()
            self.check_deadline()
            try:
                value = perform()
            except sources.Unsent as exc:
                # A reserved grant remains lookup-only, even on a local stop.
                self.save("unsent-" + name, dict(reason=exc.reason))
                raise
            except sources.Refused as exc:
                self.save("refused-" + name, dict(reason=exc.reason))
                raise
        self.save(after, value)
        self.check_deadline()
        return value

    def install(self, files):
        """Compare each byte before reusing an original. Never replace a torn or missing sealed input."""
        for name, raw in files.items():
            dest = self.root / name
            if ("inputs" in self.rows or "launch" in self.rows or
                    ("order" in self.rows and name in self.get("order")["inputs"]) or
                    ("investigation" in self.rows and name.startswith("isolation"))):
                require(raw_file(dest) == raw, "changed-intake-input")
            else:
                self.check_deadline()
                put(dest, raw)
            self.retain(raw)


def check_history(ports, key, permit):
    from . import continuity
    history = fields(lookup(ports, key, "history"),
                     "key holder evidence enrollment first head pending checkpoint seal state")
    require(history["key"] == key and history["holder"] == continuity.holder(permit)
            and digest(history["evidence"]) and history["head"] == external_head(ports, key)
            and "enrollment" not in history["pending"], "unanchored-intake-history")
    return history


@contextmanager
def registry(home, ports, origin, permit, *, create=False, read_only=False, preparation=None):
    key = origin["key"]
    if "goal" in permit and not read_only:
        require(isinstance(preparation, goal_link.Preparation) and preparation.ports is ports
                and preparation.permit is permit and key == permit["origin"]["key"], goal_link.WRONG)
    slot = digest(key)[7:]
    root = order_root(home)
    require(not os.path.lexists(home / ("order-" + slot)), "legacy-intake-registration")
    history = check_history(ports, key, permit)
    cabinets = home / "custody"
    if os.path.lexists(cabinets):
        directory(cabinets)
    elif not create:
        require(external_head(ports, key) is None, "lost-intake-registry")
        raise Blocked("not-registered")
    path = cabinets / slot
    base = home / ("checkout-" + slot)
    fresh = not os.path.lexists(path)
    require(fresh == (history["head"] is None), "lost-intake-registry")
    if not read_only and (not fresh or create):
        until = preparation.deadline() if preparation else None
        site = site_link.screen(ports, permit, next_at=until)
        if getattr(ports, "registration", None) is not None:
            require(ports.registration.get("site") == site, site_link.CHANGED)
    # Publish the original names and random choices atomically before any new native effect.
    # Nothing can exist in the two working directories until that record and the journal agree.
    if fresh:
        require(external_head(ports, key) is None and not any(os.path.lexists(p) for p in (base, root)),
                "lost-intake-registry")
        require(create, "not-registered")
        # Reserve the short name for the entire, untruncated key. A half-written
        # binding or a different claim must be reconciled, never repurposed.
        claim_root = reservation(home, key)
        if preparation is not None:
            preparation.confirm("entrusted")
        folder(cabinets)
        ports.current_site(permit, site)
        if preparation is not None:
            preparation.deadline()
        goal_link.check_deadline(permit["through"] * 1000)
        put(cabinets / "root", claim_root, exclusive=True)
        # From the exclusive reservation through the open receipt, finish
        # recording this one claim even if the next action is no longer live.
        with tempfile.TemporaryDirectory(dir=cabinets) as temp:
            prefix = folder(Path(temp) / "prefix")
            registration = getattr(ports, "registration", None) or dict(product.registration(), site=site)
            put(prefix / "claim", wire(dict(registration=registration, permit=fingerprint(permit),
                                            keys=ports.keys)), exclusive=True)
            try:
                prefix.rename(path)
            except OSError:
                raise Blocked("intake-busy") from None
        sync(cabinets)
    require(raw_file(cabinets / "root") == reservation(home, key), "changed-registration")
    directory(path)
    claim = fields(frame(raw_file(path / "claim")), "registration permit keys")
    require(claim["permit"] == fingerprint(permit) and claim["keys"] == ports.keys, "changed-registration")
    if not read_only:
        require(claim["registration"].get("site") == site, site_link.CHANGED)
    if getattr(ports, "registration", None) is not None:
        require(canonical(claim["registration"]) == canonical(ports.registration), "changed-registration")
    if fresh:
        require(not read_only and external_head(ports, key) is None, "missing-intake-history")
        for p in (path / "objects", base, root):
            p.mkdir(mode=0o700)
            sync(p.parent)
    else:
        require(os.path.lexists(path / "ledger"), "missing-intake-history")
    for p in (path / "objects", base, root):
        directory(p)
    anchor = dict(origin=origin, permit=permit, keys=ports.keys, custody=directory(path),
                  store=directory(base), order=directory(root))
    with locked(path / "ledger", create=fresh) as journal:
        book = Book(path, ports, key, journal, preparation=preparation)
        require(fresh or journal.head == history["head"], "unanchored-intake-history")
        book.base, book.root = base, root
        if fresh:
            book.reg = claim["registration"]
            book.save("open", dict(anchor=anchor, registration=book.reg))
        require(canonical(book.get("open")) == canonical(dict(anchor=anchor, registration=claim["registration"])),
                "changed-registration")
        book.check()
        yield book
        if not read_only:
            book.check()


def archive_jobs(book, events, retain):
    """Resolve only the original controller's fixed, already-retained redacted files."""
    # No driver or authority view here. Only read_snapshot can establish a linked arrival.
    return _archive_jobs(book, events, retain, arrivals.validator(events))


def _archive_jobs(book, events, retain, job):
    stored, proofs = {}, {}

    def read(path, anchor):
        directory(path.parent)
        raw = raw_file(path)
        require(sha256(raw) == digest(anchor), "changed-controller-original")
        stored[path.relative_to(book.root).as_posix()] = book.retain(raw) if retain else anchor
        return raw

    accepted = None
    jobs = book.root / "native/jobs"
    directory(jobs)
    for event in events:
        data = event["data"]
        if event["action"] == "accepted":
            accepted = data
        if event["action"] == "issued":
            # The controller creates this write fence before the first effect. It is not a
            # "retained" job result. Reconstruct its complete contents independently.
            key = digest(data["request"])
            require(accepted and key == fingerprint(accepted["request"])
                    and data["operation"] == accepted["accepted"]["operation"]
                    and data["value"] == EFFECTS[accepted["request"]["action"]], "changed-controller-original")
            path = jobs / key[7:]
            fence = dict(request=key, operation=data["operation"], approval=sha256(wire(accepted["approval"])),
                         effect=data["value"], location=directory(path))
            read(path / "issued.json", sha256(wire(fence)))
        if event["action"] != "retained":
            continue
        request = digest(data["request"])[7:]
        row = arrivals.row(event, accepted, job)
        name = row["name"]
        require(re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name), "invalid-original-name")
        path = jobs / request / name
        raw = read(path, row["anchor"])
        if job and data["request"] == job["request"] and name in arrivals.PROOFS:
            proofs[name] = raw
        if name == "field-receipt.json":
            from delivery.common import decode
            result = decode(raw)
            directory(book.root / "field")
            path = book.root / "field" / request
            read(path / "original", result["evidence"])
            baseline = result["data"].get("baseline")
            if baseline and result["outcome"] == "done":
                read(path / "previous-index.oci", baseline["index"])
                read(path / "previous-manifest.oci", baseline["image"])
            comparison = result["data"].get("comparison")
            if comparison and result["outcome"] == "done":
                for field in ("runtime", "probe", "saves"):
                    read(path / (field + ".json"), comparison[field])
    if job:
        arrivals.originals(job, proofs)
    return stored


def closed(snapshot):
    tips = snapshot["journals"]
    require("state/v1" in tips and snapshot["terminal"] and snapshot["seals"],
            "controller-closure-unconfirmed")
    driver, last, v1 = (snapshot["terminal"][key] for key in ("driver", "last", "v1"))
    expected = {k.split("/")[1]: value["head"] for k, value in tips.items() if k != "native/driver"}
    require(driver["action"] == "stop" and driver["data"]["reason"] is None
            and driver["data"]["tips"] == expected and v1 == "start"
            and last and last["action"] == "inspect-close" and last["outcome"] == "done"
            and snapshot["seals"][-1] == dict(request=last["request"], anchor=last["anchor"]),
            "controller-closure-unconfirmed")


def check_seals(executor, authority):
    """Match first native arrival, terminal receipt and actual authority seal in that order."""
    from delivery.operations import seal_record
    results, jobs, retained, seen = [], {}, {}, set()
    seals = [e for e in authority if e["action"] == "sealed"]
    for event in executor:
        data = event["data"]
        if event["action"] == "accepted":
            key = fingerprint(data["request"])
            require(key not in seen and not jobs, "changed-controller-original")
            seen.add(key)
            jobs[key] = data["request"]["action"]
        if event["action"] == "issued" and data["value"] in ("dispatch", "share"):
            require(0 < len(results) <= len(seals) and seals[len(results) - 1]["at"] < event["at"],
                    "missing-independent-seal")
        if event["action"] == "retained":
            identity = (data["request"], data["value"]["name"])
            require(identity not in retained, "changed-controller-original")
            retained[identity] = (event["at"], data["value"]["anchor"])
        if event["action"] != "terminal":
            continue
        key, terminal = data["request"], data["value"]
        require(terminal["request"] == key and key in jobs, "changed-controller-original")
        role = WORKERS.get(jobs[key])
        require(("worker" in terminal) == bool(role), "changed-controller-original")
        if role:
            src = terminal["data"]["source"]
            require(retained.get((key, role + ".done.json")) == (src["received_at"], src["receipt"])
                    and retained.get((key, role + ".report.json"), (None, None))[1] == src["report"]
                    and retained.get((key, "source.json"), (None, None))[1] == sha256(wire(src))
                    and src["received_at"] <= event["at"], "changed-controller-original")
        # CI may complete before collection begins. Neither first read nor run.updated_at
        # replaces the final job's clock for the independent seal.
        deadline = None
        if jobs[key] in ("pr-ci", "main-ci"):
            completed = terminal["data"]["completed_at"]
            require(type(completed) is int and 0 < completed <= terminal["at"] <= event["at"]
                    <= completed + MAX_AGE, "stale-flow-receipt")
            deadline = completed + MAX_AGE
        results.append((event["at"], terminal, deadline))
        del jobs[key]
    # A single last completion can be awaiting independent readback on interruption.
    require(len(results) - len(seals) in (0, 1) and (len(results) == len(seals) or not jobs),
            "missing-independent-seal")
    for (ended, terminal, deadline), event in zip(results, seals):
        require(ended <= event["at"] <= int(time.time())
                and (deadline is None or event["at"] <= deadline)
                and canonical(event["data"]) == canonical(seal_record(terminal, event["at"])),
                "missing-independent-seal")
    return [e["data"] for e in seals]


def read_snapshot(book, *, retain, chains=None, pending=None):
    """Read the original journals under the intake's held root lock, never an IPC-supplied head."""
    root = book.root
    original = {}
    for name in ("initializing.json", "opened", "ready.json"):
        path = root / name
        if os.path.lexists(path):
            raw = raw_file(path)
            original[name] = book.retain(raw) if retain else sha256(raw)
            if name == "ready.json":
                ready = raw
    require("initializing.json" in original, "unconfirmed-controller-launch")
    tips, seals, terminal = {}, [], {}
    if "ready.json" in original:
        for key in ("native/driver", "native/authority", "native/executor", "state/flow", "state/stops", "state/v1"):
            path = root / key
            directory(path.parent)
            if key == "state/v1" and not os.path.lexists(path):
                continue
            with locked(path) as log:
                tips[key] = dict(first=fingerprint(log.events[0]), head=log.head)
                if chains is not None:
                    chains[key] = [fingerprint(row) for row in log.events]
                if key == "native/authority":
                    authority = log.events
                if key == "native/driver":
                    driver = log.events
                    terminal["driver"] = driver[-1]
                if key == "state/v1":
                    terminal["v1"] = log.events[0]["action"]
                if key == "native/executor":
                    seals = check_seals(log.events, authority)
                    job = arrivals.validator(log.events, get=book.get, ready=ready,
                                             driver=driver, authority=authority)
                    original.update(_archive_jobs(book, log.events, retain, job))
                    if pending is not None:
                        accepted = {fingerprint(e["data"]["request"]) for e in log.events if e["action"] == "accepted"}
                        pending.extend(sorted(accepted - {s["request"] for s in seals}))
                    terminal["last"] = None
                    last = log.events[-1]
                    if last["action"] == "terminal":
                        accepted = next(e for e in reversed(log.events) if e["action"] == "accepted")
                        key_id = fingerprint(accepted["data"]["request"])
                        row = last["data"]["value"]
                        require(row["request"] == last["data"]["request"] == key_id,
                                "changed-controller-original")
                        terminal["last"] = dict(request=key_id, action=accepted["data"]["request"]["action"],
                                                outcome=row["outcome"], anchor=sha256(wire(row)))
                if retain:
                    # Long journals may exceed the single-input limit. Save the original canonical frames.
                    for event in log.events:
                        book.retain(wire(event))
                    book.retain(log.head.encode())
    return dict(order=book.get("inputs"), originals=original, journals=tips, seals=seals, terminal=terminal)


def checkpoint(book, *, retain):
    """No concurrent controller writer. Match host-retained originals; never bless a self-reported tip."""
    root = book.root
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        snapshot = read_snapshot(book, retain=retain)
        receipt = fields(lookup(book.ports, book.key, "checkpoint"), "snapshot")
        require(receipt["snapshot"] == fingerprint(snapshot), "unanchored-controller-history")
        if retain:
            book.save("checkpoint-" + fingerprint(snapshot)[7:], snapshot)
        return snapshot
    finally:
        os.close(fd)
