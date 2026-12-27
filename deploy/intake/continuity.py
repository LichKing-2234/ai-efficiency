"""Read only this delegation's two registries under the independent custodian's coverage.

A protected, exclusive history window is an external fact. Directory absence, a generated
challenge or an execution-arm receipt can never open it. The monitor's append-only history
supplies advances since that window opened. No repair or append is performed here.
"""
import fcntl
import os
import time
from types import SimpleNamespace

from delivery.common import canonical, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, frame, raw_file
from delivery.journal import locked
from delivery.private_order import natural
from . import custody, keeper
from .sources import BOUNDARY, POLICY, fact

UNKNOWN = "unverified-custody-history"
LOST = "lost-intake-registry"


def holder(policy):
    return fingerprint([policy["coordinator"], policy["binding"]])


def window(root, scope, principal, home, vault, *, permit=None):
    """A trusted source must cover earlier homes, enrollment, signing and controller writes."""
    row = fields(fact(root, "custody", UNKNOWN),
                 "key scope mandate holder principal home archive at through coverage exclusive append_only prior")
    require(digest(row["key"]) and row["scope"] == digest(scope) and row["principal"] == digest(principal)
            and row["home"] == directory(home) and row["archive"] == directory(vault)
            and natural(row["at"]) <= int(time.time()) < natural(row["through"])
            and digest(row["holder"]) and digest(row["mandate"])
            and len({digest(row[k]) for k in ("coverage", "exclusive", "append_only")}) == 3, UNKNOWN)
    prior = fields(row["prior"], "state", "intent head")
    require(prior["state"] in ("unused", "enrolling", "registered")
            and ("intent" in prior) == (prior["state"] == "enrolling")
            and ("head" in prior) == (prior["state"] == "registered"), UNKNOWN)
    if permit is not None:
        require(row["key"] == permit["origin"]["key"] and holder(permit) == row["holder"]
                and row["mandate"] == fingerprint([permit["origin"], BOUNDARY])
                and row["through"] >= permit["through"], UNKNOWN)
    return row


def inspect(home, vault, certificate, *, exchange=None):
    """No creation, key access, role switch, job lookup or controller invocation."""
    from .monitor import check_prefixes
    key, prior = certificate["key"], certificate["prior"]
    slot = digest(key)[7:]
    require(directory(home) == certificate["home"] and directory(vault) == certificate["archive"], UNKNOWN)
    base = home / ("checkout-" + slot)
    root = custody.order_root(home)
    cabinets = home / "custody"
    path = cabinets / slot
    enrolled = vault / ("enroll-" + slot)
    archive = vault / slot
    require(not os.path.lexists(home / ("order-" + slot)), "legacy-intake-registration")
    receipt = dict(key=key, holder=certificate["holder"], evidence=fingerprint(certificate),
                   enrollment=None, first=None, head=None, pending=[], checkpoint=None, seal=None,
                   state="unused")
    if os.path.lexists(enrolled):
        require(exchange is not None, UNKNOWN)
        directory(enrolled)
        intent = raw_file(enrolled / "intent")
        request = frame(intent)
        challenge = request["challenge"]
        require(challenge["key"] == key and challenge["scope"] == certificate["scope"]
                and challenge["mandate"] == certificate["mandate"]
                and challenge["order"] == fingerprint(request["registration"])
                and challenge["custodian"] == certificate["principal"]
                and challenge["through"] <= certificate["through"], UNKNOWN)
        if prior["state"] == "enrolling":
            require(sha256(intent) == digest(prior["intent"]), UNKNOWN)
        elif prior["state"] == "unused":
            require(certificate["at"] <= natural(challenge["at"]), UNKNOWN)
        receipt["enrollment"] = sha256(intent)
        receipt["state"] = "enrolling"
        if os.path.lexists(enrolled / "receipt"):
            public = raw_file(enrolled / POLICY)
            require(public == raw_file(exchange / POLICY)
                    == frame(raw_file(enrolled / "receipt"))["public"].encode("ascii"), LOST)
        else:
            require(not os.path.lexists(exchange / POLICY), LOST)
            receipt["pending"].append("enrollment")
    else:
        require(prior["state"] != "enrolling" and
                (exchange is None or not os.path.lexists(exchange / POLICY)), LOST)
    if os.path.lexists(cabinets):
        directory(cabinets)
    if not os.path.lexists(archive):
        require(prior["state"] != "registered" and not any(os.path.lexists(p) for p in
                (cabinets / "root", path, root, base)), LOST)
        return receipt
    require(not receipt["pending"] and (exchange is None or receipt["enrollment"]), LOST)
    require(os.path.lexists(path) and raw_file(cabinets / "root") == custody.reservation(home, key), LOST)
    directory(path)
    directory(path / "objects")
    with locked(path / "ledger") as journal:
        saved = keeper.registry(vault, key, contents=True)
        rows = saved["rows"]
        anchor = rows["open"]["anchor"]
        permit = anchor["permit"]
        require(canonical(permit["origin"]) == canonical(anchor["origin"]) and permit["origin"]["key"] == key
                and holder(permit) == certificate["holder"]
                and fingerprint([permit["origin"], BOUNDARY]) == certificate["mandate"]
                and directory(root) == anchor["order"] and directory(base) == anchor["store"]
                and directory(path) == anchor["custody"] and directory(home) == permit["location"]
                and raw_file(archive / "claim") == raw_file(path / "claim"), LOST)
        if exchange is not None:
            require(rows["open"]["registration"] == request["registration"]
                    and anchor["keys"][POLICY] == sha256(public), LOST)
        if prior["state"] == "registered":
            heads = [fingerprint(e) for e in journal.events]
            require(digest(prior["head"]) in heads, LOST)
            after = journal.events[heads.index(prior["head"]) + 1:]
            require(all(e["at"] >= certificate["at"] for e in after), LOST)
        else:
            require(certificate["at"] <= journal.events[0]["at"], UNKNOWN)
        require(journal.head == saved["head"] and len(journal.events) == len(rows),
                "unanchored-intake-history")
        receipt["head"] = journal.head
        receipt["first"] = fingerprint(journal.events[0])
        receipt["state"] = next((s for s in ("closed", "stopped", "launch", "inputs", "intent-grant",
                                              "prepared", "open") if s in rows), None)
        for event in journal.events:
            name, data = event["action"], event["data"]
            require(canonical(rows[name]) == canonical(data["value"]), LOST)
            for item in data["proofs"]:
                require(sha256(raw_file(path / "objects" / digest(item)[7:])) == item, "missing-intake-original")
            if name.startswith("intent-") and "receipt-" + name[7:] not in rows:
                receipt["pending"].append(name[7:])
        for name, aid in rows.get("inputs", rows.get("prepared", {})).items():
            require(name and "/" not in name and sha256(raw_file(root / name)) == digest(aid), "changed-intake-input")
        if "launch" in rows:
            chains = {}
            fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                snapshot = custody.read_snapshot(SimpleNamespace(root=root, get=rows.__getitem__),
                                                 retain=False, chains=chains, pending=receipt["pending"])
            finally:
                os.close(fd)
            check_prefixes(rows, snapshot, chains)
            if "closed" in rows:
                custody.closed(snapshot)
            receipt["checkpoint"] = fingerprint(snapshot)
            if snapshot["seals"]:
                receipt["seal"] = fingerprint(snapshot["seals"][-1])
            if "checkpoint-" + receipt["checkpoint"][7:] not in rows:
                receipt["pending"].append("checkpoint")
        else:
            require(not any(os.path.lexists(root / n) for n in ("initializing.json", "opened", "ready.json",
                    "native", "state", "field")), "unconfirmed-controller-launch")
    return receipt


def foreground(comm):
    """Read the preexisting independent history before even reserving a one-order key."""
    comm.local_role("monitor")
    home, vault = comm.paths["home"], comm.paths["monitor"]
    cert = window(comm.root, comm.scope, comm.subjects["monitor"], home, vault)
    require(cert["key"] == comm.key and cert["holder"] == holder(comm.policy)
            and cert["mandate"] == comm.policy["owner_decision"]
            and cert["through"] >= comm.policy["through"], UNKNOWN)
    result = inspect(home, vault, cert, exchange=comm.paths["exchange"])
    comm.recheck()
    return result


def reconcile(trust):
    """A separately entitled monitor can query an earlier chain without opening any live peer."""
    from pathlib import Path
    from . import seed
    from .sources import Sources, outside
    outside(seed.CONTROL, trust)
    roles = fields(fact(trust, "roles", UNKNOWN), "scope subjects paths storage", "python")
    # This diagnostic uses the existing host's read-only launch binding. It never
    # loads the policy, borrower credentials, signer, origin's mailbox or another key.
    ports = Sources(trust, probe_monitor=True)
    principal = ports.subjects["monitor"]
    require(ports.scope == roles["scope"] and principal == roles["subjects"]["monitor"], UNKNOWN)
    actor = ports.identity(os.getpid(), "monitor")
    require(actor["session"] is None, UNKNOWN)
    selected = {k: Path(roles["paths"][k]) for k in ("home", "monitor", "exchange") if k in roles["paths"]}
    outside(seed.CONTROL, trust, *selected.values())
    require(all(directory(path) == roles["storage"][name] for name, path in selected.items()), LOST)
    home, archive = selected["home"], selected["monitor"]
    cert = window(trust, ports.scope, principal, home, archive)
    summary = inspect(home, archive, cert, exchange=selected.get("exchange"))
    require(ports.identity(os.getpid(), "monitor") == actor and fact(trust, "roles", UNKNOWN) == roles
            and window(trust, ports.scope, principal, home, archive) == cert, UNKNOWN)
    return dict(result="read-only-custody", admitted=False, **summary)
