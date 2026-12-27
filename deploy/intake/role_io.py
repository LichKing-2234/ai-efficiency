"""Foreground, per-role input and write-once report capabilities for P0's actual dispatch.

The pre-existing host boundary must expose only that role's socket and the exact report output,
including to native Orca descendants. No identity or path supplied by a worker selects a job.
"""
import os
import socket
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from delivery.common import Blocked, decode, digest, fields, fingerprint, require, sha256
from delivery.flow import LIMIT, directory, frame, raw_file, wire
from delivery.journal import Journal
from delivery.operations import WORKERS
from delivery.peers import check_dispatch, session
from delivery.private_order import natural, put
from . import policy
from .commission import MONITOR, program_of, executable
from .sources import peer_pid

DENIED = "role-capability-denied"


def journal(path):
    # The controller may retain its lock while waiting for this worker. A torn or moving
    # snapshot never confers permission. Journal.load also verifies location, chain and head.
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        rows = Journal(fd, directory(path))
        rows.load()
        return rows.events
    finally:
        os.close(fd)


def current(monitor, role, request):
    """Resolve the unique outstanding accepted request from the same anchored flow."""
    comm = monitor.ports.commission
    comm.local_role(MONITOR)
    require(role in policy.ROLES and comm.action in ("accept", "resume"), DENIED)
    comm.recheck()
    saved, permit = monitor.enrolled(comm.key)
    monitor.ports.current(permit["origin"])
    rows = saved["rows"]
    require("launch" in rows and "stopped" not in rows and "closed" not in rows, DENIED)
    root, order = monitor.order(comm.key, saved)
    original = rows["inputs"]
    grant = raw_file(root / "grant.json")
    require(sha256(grant) == original["grant.json"] and int(time.time()) < frame(grant)["expires_at"], DENIED)
    native = root / "native"
    directory(native)
    executor, authority = (journal(native / name) for name in ("executor", "authority"))
    opening = executor[0]["data"]
    require(opening == authority[0]["data"] and opening["order"] == original["flow.json"]
            and opening["grant"] == original["grant.json"], DENIED)
    start = max(n for n, event in enumerate(executor) if event["action"] == "accepted")
    retained, issued = {}, []
    active = executor[start]["data"]
    key = fingerprint(active["request"])
    require(key == digest(request["request"]) and WORKERS.get(active["request"]["action"]) == role
            and authority[-1]["action"] == "approved" and authority[-1]["data"]["request"] == key
            and authority[-1]["data"]["approval"] == active["approval"]
            and active["accepted"]["request"] == key, DENIED)
    for event in executor[start + 1:]:
        data = event["data"]
        require(data["request"] == key and event["action"] in ("issued", "retained", "event"), DENIED)
        if event["action"] == "issued":
            issued.append(data["value"])
        if event["action"] == "retained":
            name = data["value"]["name"]
            require(name not in retained, DENIED)
            retained[name] = data["value"]["anchor"]
    require(issued == ["dispatch"] and "completion.json" not in retained, DENIED)
    jobs = native / "jobs"
    directory(jobs)
    job = jobs / key[7:]
    directory(job)
    spec, dispatch = raw_file(job / "spec"), raw_file(job / "dispatch.json")
    require(sha256(spec) == retained["spec"] and sha256(dispatch) == retained["dispatch.json"], DENIED)
    info = decode(spec.rsplit(b"\n", 1)[-1])
    proof = decode(dispatch)
    target = job / (role + ".report.json")
    require(info["order"] == original["flow.json"] and info["request"] == key
            and info["operation"] == active["accepted"]["operation"] and info["reportPath"] == str(target), DENIED)
    identity(role, order["control"], request, proof)
    return spec, proof, target


def identity(role, control, request, proof):
    settings = control["workers"][role]
    runtime = proof["runtime"]
    require(session(request["session"]) == session(proof["session"]) != session(control["coordinator"])
            and proof["instance"] == settings["instance"] and proof["worktree"] == settings["worktree"]
            and request["checkout"] == proof["worktree"].split("::", 1)[1] and runtime["source"] == "admitted"
            and runtime["model"] == settings["model"] and runtime["effort"] == settings["effort"], DENIED)
    check_dispatch(dict(taskId=proof["task"], dispatchId=proof["dispatch"]))


def serve(monitor, role, link):
    from .oneshot import receive, send
    link.settimeout(10)
    comm = monitor.ports.commission
    pid = peer_pid(link)
    comm.authenticate(pid)
    request = fields(receive(link), "action request session checkout")
    require(request["action"] in ("input", "report"), DENIED)
    spec, proof, target = current(monitor, role, request)
    if request["action"] == "input":
        send(link, dict(spec=spec.decode("utf-8")))
        return
    # An intent is in the monitor vault before the client can write. Never let a repeat
    # request rewrite a report or replace a lost response with a second body.
    slot = monitor.vault / comm.key[7:]
    directory(slot)
    intent = slot / ("report-" + request["request"][7:])
    send(link, dict(target=str(target), original=os.path.lexists(intent)))
    data = fields(receive(link), "body")
    raw = data["body"].encode()
    report = decode(raw)
    require(peer_pid(link) == pid and 0 < len(raw) <= LIMIT and session(report["session"]) == session(proof["session"])
            and report["request"] == request["request"] and report["taskId"] == proof["task"]
            and report["dispatchId"] == proof["dispatch"]
            and proof["opened"] <= natural(report["at"]) <= int(time.time()), DENIED)
    require(current(monitor, role, request) == (spec, proof, target), DENIED)
    marker = wire(dict(role=role, dispatch=fingerprint(proof), anchor=sha256(raw)))
    if os.path.lexists(intent):
        require(raw_file(intent) == marker and raw_file(target) == raw, DENIED)
        send(link, dict(original=sha256(raw)))
        return
    require(not os.path.lexists(target), DENIED)
    put(intent, marker, exclusive=True)
    send(link, dict(reserved=sha256(raw)))
    require(receive(link) == dict(written=sha256(raw)) and raw_file(target) == raw, DENIED)
    send(link, dict(original=sha256(raw)))


@contextmanager
def listen(comm, role):
    from delivery.journal import nonce
    path = comm.paths["exchange"] / (role + "-" + nonce()[7:19] + ".sock")
    require(len(os.fsencode(path)) < 104 and not os.path.lexists(path), DENIED)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        owned = path.lstat()
        try:
            server.listen(1)
            yield server
        finally:
            if os.path.lexists(path) and os.path.samestat(path.lstat(), owned):
                path.unlink()


def channel(root, role):
    for path in root.glob(role + "-????????????.sock"):
        if not stat.S_ISSOCK(path.lstat().st_mode):
            continue
        link = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            link.settimeout(20)
            link.connect(str(path))
            require(program_of(peer_pid(link)) == executable()[0], DENIED)
            return link
        except (ConnectionRefusedError, FileNotFoundError):
            link.close()
        except BaseException:
            link.close()
            raise
    raise Blocked(DENIED)


def client(args):
    """Only ambient, role-scoped native input. Never take a path, user identity or command on stdin."""
    from .oneshot import receive, send
    role = os.environ["AE_INTAKE_ROLE"]
    root = Path(os.environ["AE_INTAKE_EXCHANGE"])
    require(role in policy.ROLES and root.is_absolute() and root.resolve(strict=True) == root
            and directory(root) == digest(os.environ["AE_INTAKE_EXCHANGE_ID"]) and not os.access(root, os.W_OK),
            DENIED)
    action = args.role.removeprefix("role-")
    key = digest(args.request)
    with channel(root, role) as link:
        send(link, dict(action=action, request=key, session=policy.own_session(), checkout=str(Path.cwd())))
        response = receive(link)
        if action == "input":
            return fields(response, "spec")
        raw = sys.stdin.buffer.read(LIMIT + 1)
        require(0 < len(raw) <= LIMIT, DENIED)
        send(link, dict(body=raw.decode("utf-8")))
        target = Path(response["target"])
        require(target.is_absolute() and target.parent.resolve(strict=True) == target.parent
                and target.parent.name == key[7:] and target.name == role + ".report.json", DENIED)
        anchor = sha256(raw)
        if not response["original"]:
            require(receive(link) == dict(reserved=anchor), DENIED)
            put(target, raw, exclusive=True)
            send(link, dict(written=anchor))
        require(receive(link) == dict(original=anchor), DENIED)
        return dict(result="own-report-retained", admitted=False)
