"""Observe an existing, explicitly scoped foreground verification; never start it."""
import os
import re
import subprocess
import sys
import time

from .common import ROOT, Blocked, commit, digest, fields, fingerprint, require, sha256
from .flow import frame, wire
from .peers import session


def command(config):
    spec = fields(config["direct"], "stage next subject until")
    require(spec["stage"] in config["stages"] and spec["next"] == config["stages"][spec["stage"]]["next"]
            and type(spec["until"]) is int and spec["until"] > config["received_at"],
            "wrong-direct-stage")
    subject = fields(spec["subject"], "commit tree tool criteria")
    return [sys.executable, "-IBS", str(ROOT.parent / "ae-delivery"), "assure", "--offline",
            "--commit", commit(subject["commit"]), "--tree", commit(subject["tree"]),
            "--tool", digest(subject["tool"]), "--criteria", digest(subject["criteria"])]


def inspect(pid, expected):
    # Only the pre-authorized PID, never a process list or its environment.
    require(type(pid) is int and 1 < pid < 2**31, "wrong-direct-process")
    result = subprocess.run(["/bin/ps", "-ww", "-p", str(pid), "-o", "uid=,lstart=,stat=,command="],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"})
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr:
        return None
    require(not result.returncode and not result.stderr, "direct-read-unavailable")
    row = result.stdout.decode().strip()
    match = re.fullmatch(r"(\d+)\s+(\w+\s+\w+\s+\d+\s+\d+:\d+:\d+\s+\d+)\s+(\S+)\s+(.+)", row)
    require(match, "direct-read-unavailable")
    require(int(match[1]) == os.getuid() and match[3][0] in "RSDI" and match[4] == " ".join(expected),
            "direct-process-changed")
    return fingerprint([pid, match[1], match[2], match[4]])


def capture(config, child):
    """Owner-side trusted host hook after exec. Independently pin these bytes at the source."""
    expected = command(config)
    require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(config["owner"])
            and isinstance(child, subprocess.Popen) and list(child.args) == expected
            and child.poll() is None, "wrong-direct-owner")
    identity = inspect(child.pid, expected)
    at = time.time_ns() // 1_000_000
    require(identity and child.poll() is None and config["received_at"] <= at < config["direct"]["until"],
            "direct-process-changed")
    return wire(dict(source="owner-process-v1", goal=config["goal"], target=config["target"],
                     owner=config["owner"], operation=fingerprint(config["direct"]), pid=child.pid,
                     identity=identity, at=at))


def finish(config, child, started):
    """The existing parent records its own real wait result, without launching or waiting again."""
    require(session(os.environ.get("ORCA_AGENT_SESSION_ID")) == session(config["owner"])
            and isinstance(child, subprocess.Popen) and list(child.args) == command(config)
            and child.pid == frame(started)["pid"], "wrong-direct-owner")
    result = child.poll()
    at = time.time_ns() // 1_000_000
    require(type(result) is int and at >= frame(started)["at"], "missing-direct-exit")
    return wire(dict(source="owner-exit-v1", process=sha256(started), pid=child.pid, at=at, result=result))


def check_exit(start, row, raw):
    try:
        end = fields(frame(raw), "source process pid at result")
    except (ValueError, RecursionError):
        raise Blocked("wrong-direct-exit") from None
    require(end["source"] == "owner-exit-v1" and end["process"] == sha256(start)
            and type(end["pid"]) is type(end["at"]) is type(end["result"]) is int
            and end["at"] == row["at"] and end["pid"] == frame(start)["pid"]
            and row["reason"] == ("failed" if end["result"] else "exited"), "wrong-direct-exit")


def validate(config, row, raw):
    try:
        proof = fields(frame(raw), "source goal target owner operation pid identity at")
    except (ValueError, RecursionError):
        raise Blocked("wrong-direct-original") from None
    require(proof["source"] == "owner-process-v1" and proof["operation"] == fingerprint(config["direct"])
            and all(proof[k] == config[k] for k in ("goal", "target", "owner"))
            and type(proof["at"]) is int and proof["at"] == row["at"]
            and row["proof"] == sha256(raw) and type(proof["pid"]) is int
            and 1 < proof["pid"] < 2**31 and digest(proof["identity"]), "wrong-direct-original")
    return proof


def observe(config, row, raw):
    proof = validate(config, row, raw)
    require(inspect(proof["pid"], command(config)) == proof["identity"], "direct-process-changed")
    return dict(state="active", at=row["at"], source=row["proof"])
