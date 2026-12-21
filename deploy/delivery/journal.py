"""One serialized, write-ahead local journal for all equivalent instances."""
import fcntl
import os
import secrets
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from .common import canonical, decode, fingerprint, require


def nonce():
    return "sha256:" + secrets.token_hex(32)


def private(fd, kind):
    info = os.fstat(fd)
    require(kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and (kind == stat.S_ISDIR or info.st_nlink == 1), "unsafe-state")
    return info


@contextmanager
def locked(path, create=False):
    root = Path(path)
    if create:
        root.mkdir(mode=0o700)
        parent = os.open(root.parent, os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = private(fd, stat.S_ISDIR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        expected = set() if create else {"events", "head"}
        require(set(os.listdir(fd)) == expected, "incomplete-state")
        location = fingerprint([str(root.resolve()), info.st_dev, info.st_ino])
        journal = Journal(fd, location)
        if not create:
            journal.load()
        yield journal
    finally:
        os.close(fd)


class Journal:
    def __init__(self, fd, location):
        self.fd = fd
        self.head = location
        self.events = []

    def file(self, name, mode):
        flags = {"rb": os.O_RDONLY, "xb": os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                 "ab": os.O_WRONLY | os.O_APPEND}
        fd = os.open(name, flags[mode] | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=self.fd)
        stream = os.fdopen(fd, mode)
        try:
            private(fd, stat.S_ISREG)
        except Exception:
            stream.close()
            raise
        return stream

    def load(self):
        with self.file("events", "rb") as stream:
            for line in stream:
                event = decode(line)
                require(type(event) is dict and set(event) == {"previous", "action", "at", "data"}
                        and event["previous"] == self.head and type(event["at"]) is int
                        and canonical(event) + b"\n" == line, "broken-event-chain")
                self.events.append(event)
                self.head = fingerprint(event)
        with self.file("head", "rb") as stream:
            require(self.events and stream.read() == self.head.encode(), "missing-or-changed-tail")

    def append(self, action, data, at=None, validate=None):
        event = {"previous": self.head, "at": int(time.time()) if at is None else at,
                 "action": action, "data": data}
        if validate is not None:
            validate(event)
        new_head = fingerprint(event)
        # Either both files agree or the next opener must stop. Never trim a
        # torn line, roll back a claim or interpret a missing head as a new plan.
        with self.file("events", "ab" if self.events else "xb") as stream:
            stream.write(canonical(event) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        with self.file("pending", "xb") as stream:
            stream.write(new_head.encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace("pending", "head", src_dir_fd=self.fd, dst_dir_fd=self.fd)
        os.fsync(self.fd)
        self.events.append(event)
        self.head = new_head
