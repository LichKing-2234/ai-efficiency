"""Order-private append-only facts. No flow, v1, native log or credential access."""
import os
import re
import select
import stat
import time
from contextlib import closing

from delivery.common import Blocked, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, wire

from .capacity import MIB

LIMIT = 16 * MIB


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def folder(path, *, create=False, exclusive=False):
    if create:
        try:
            path.mkdir(mode=0o700)
            sync(path.parent)
        except FileExistsError:
            require(not exclusive, "isolated-original-required")
    directory(path)
    require(stat.S_IMODE(path.lstat().st_mode) == 0o700 and path.resolve(strict=True) == path,
            "unsafe-isolated-store")
    return path


def read(path, limit=LIMIT):
    folder(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= limit,
                "unsealed-isolated-blob")
        raw = file.read(limit + 1)
        require(len(raw) == info.st_size and os.path.samestat(info, path.lstat())
                and info.st_mtime_ns == os.fstat(fd).st_mtime_ns, "changed-isolated-blob")
        return raw


def put(path, raw):
    folder(path.parent)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise Blocked("isolated-blob-exists") from None
    with os.fdopen(fd, "wb") as file:
        file.write(raw)
        file.flush()
        os.fsync(fd)
    sync(path.parent)
    require(read(path, len(raw)) == raw, "changed-isolated-blob")
    return sha256(raw)


def fetch(private, anchor, limit):
    path = folder(private / "isolated-oci") / digest(anchor)[7:]
    # The separate creation seal is written last. A torn object is never adopted.
    seal = frame(read(path.with_suffix(".json")))
    raw = read(path, limit)
    require(seal == dict(size=len(raw), archive=anchor) and sha256(raw) == anchor, "changed-isolated-blob")
    return raw


def publish_once(private, raw):
    anchor = sha256(raw)
    path = folder(private / "isolated-oci", create=True) / anchor[7:]
    require(not os.path.lexists(path.with_suffix(".json")), "isolated-blob-exists")
    put(path, raw)
    put(path.with_suffix(".json"), wire(dict(size=len(raw), archive=anchor)))
    fetch(private, anchor, len(raw))
    return anchor


def slot_key(order, effect):
    return fingerprint([order, effect])[7:]


class Facts:
    """Immutable per-request facts. A terminal is always computed, never loaded."""

    def __init__(self, root, key):
        self.root = root / "field"
        self.key = digest(key)
        self.path = self.root / self.key[7:]
        self.index = {}
        self.seal = None

    def volume(self, maximum, *, pending=False):
        """Count retained field receipts using metadata only. Never traverse a VM, OCI store or links."""
        used = 0
        for item in folder(self.root).iterdir():
            if re.fullmatch("[a-f0-9]{64}", item.name):
                parts = folder(item).iterdir()
            elif re.fullmatch("(?:inspection|once)-[a-f0-9]{64}", item.name):
                parts = (item,)
            else:
                continue
            for path in parts:
                info = path.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid(),
                        "wrong-field-fact")
                used += max(info.st_size, info.st_blocks * 512)
        require(used + (4 * MIB if pending else 0) <= maximum, "insufficient-evidence-space",
                capacity=dict(evidence=used, maximum=maximum))
        return used

    def begin(self, job, operation, at):
        folder(self.root, create=True)
        scope, ack = job.request["scope"], job.accepted
        # Reject a known duplicate before creating a second intent directory.
        # The exclusive reserve() below is still the concurrency fence.
        key = slot_key(scope["anchor"], operation)
        require(not os.path.lexists(self.root / ("once-" + key)), "isolated-original-required")
        folder(self.path, create=True, exclusive=True)
        self.intent = dict(request=self.key, approval=ack["approval"], actor=ack["actor"],
                           operation=ack["operation"], action=job.request["action"], order=scope["anchor"],
                           scope=fingerprint(scope), arguments=fingerprint(job.request["arguments"]),
                           location=directory(self.path), started_at=at, effect=operation)
        self.save("intent", self.intent)
        self.reserve(operation)

    def reserve(self, operation):
        # Independent of the request nonce, authorization or flow head.
        path = self.root / ("once-" + slot_key(self.intent["order"], operation))
        put(path, wire(dict(request=self.key, operation=self.intent["operation"])))

    def save(self, name, obj):
        require(self.seal is None and name not in self.index and "/" not in name
                and name not in (".", "..", "original"), "wrong-field-fact")
        raw = obj if type(obj) is bytes else wire(obj)
        require(0 < len(raw) <= LIMIT, "field-fact-too-large")
        self.index[name] = put(self.path / name, raw)
        return self.index[name]

    def finish(self, *, inspection=None):
        at = int(time.time())
        require(at >= self.intent["started_at"], "field-time-conflict")
        self.seal = dict(request=self.key, at=at, originals=self.index)
        raw = wire(self.seal)
        require(len(raw) <= 4 * MIB, "field-index-too-large")
        if inspection is not None:
            require(self.intent["action"] == "inspect-artifact" and "failure" not in self.index,
                    "wrong-inspection-link")
            # Publish the oracle-free terminal link before making the original
            # visible. A crash can never expose a completed inspection without it.
            link = dict(evidence=sha256(raw), anchor=self.terminal(inspection))
            put(self.root / ("inspection-" + self.key[7:]), wire(link))
        put(self.path / "original", raw)
        self.load()

    def raw(self, name):
        require(name in self.index and "/" not in name and name not in (".", ".."), "missing-field-fact")
        raw = read(self.path / name)
        require(sha256(raw) == digest(self.index[name]), "changed-field-fact")
        return raw

    def get(self, name):
        return frame(self.raw(name))

    def load(self):
        folder(self.root)
        folder(self.path)
        self.seal = fields(frame(read(self.path / "original", 4 * MIB)), "request at originals")
        self.index = self.seal["originals"]
        require(type(self.index) is dict and self.seal["request"] == self.key
                and "original" not in self.index and set(os.listdir(self.path)) == set(self.index) | {"original"},
                "incomplete-field-facts")
        for key in self.index:
            self.raw(key)
        self.intent = fields(self.get("intent"), "request approval actor operation action order scope arguments "
                             "location started_at effect")
        require(self.intent["location"] == directory(self.path) and self.intent["request"] == self.key
                and type(self.intent["started_at"]) is type(self.seal["at"]) is int
                and self.intent["started_at"] <= self.seal["at"] <= int(time.time()), "wrong-field-intent")
        require(self.owner(self.intent["order"], self.intent["effect"]) == self.key, "wrong-field-reservation")
        return self

    def owner(self, order, operation):
        path = self.root / ("once-" + slot_key(order, operation))
        data = fields(frame(read(path)), "request operation")
        if data["request"] == self.key:
            require(data["operation"] == self.intent["operation"], "wrong-field-reservation")
        return digest(data["request"])

    def prior(self, effect):
        key = self.owner(self.intent["order"], effect)
        require(key != self.key, "recursive-field-original")
        prior = Facts(self.root.parent, key).load()
        require(prior.intent["order"] == self.intent["order"] and prior.intent["effect"] == effect
                and prior.seal["at"] <= self.intent["started_at"] and "failure" not in prior.index,
                "wrong-field-dependency")
        return prior

    def result(self, data, outcome="done"):
        ack = {k: self.intent[k] for k in ("request", "approval", "operation", "actor")}
        return dict(ack, outcome=outcome, started_at=self.intent["started_at"], at=self.seal["at"],
                    evidence=sha256(wire(self.seal)), data=data)

    def terminal(self, data):
        # v2 keeps the operation in the field receipt, not the flow terminal.
        terminal = self.result(data)
        del terminal["operation"]
        return sha256(wire(terminal))

    def present(self):
        if not os.path.lexists(self.root):
            return False
        folder(self.root)
        if not os.path.lexists(self.path):
            return False
        folder(self.path)
        return os.path.lexists(self.path / "original")

    def wait(self, seconds):
        require(type(seconds) is int and 0 < seconds <= 300, "invalid-field-window")
        if self.present():
            return
        if not hasattr(select, "kqueue") or not self.path.exists():
            # A synchronous provider has no background task to poll or reissue.
            raise Blocked("unconfirmed-field-effect")
        fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with closing(select.kqueue()) as queue:
                event = select.kevent(fd, filter=select.KQ_FILTER_VNODE, flags=select.KQ_EV_ADD,
                                      fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE)
                queue.control([event], 0, 0)
                # A seal may have arrived between the first lookup and registration.
                if not self.present():
                    queue.control([], 1, seconds)
        finally:
            os.close(fd)
