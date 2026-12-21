"""Compare the pinned application commit with an independently observed release."""
import hashlib
import os
import subprocess
from enum import Enum
from pathlib import Path
from threading import Timer

from .common import (MAX_AGE, ROOT, Blocked, commit, digest, envelope, fields, fingerprint,
                     identifier, require, reserved)


def verify_blobs(command, root, env, owners):
    """Read each distinct endpoint blob once, without exposing its bytes or path."""
    if not owners:
        return
    with subprocess.Popen([*command, "cat-file", "--batch"], cwd=root, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        timeout = Timer(120, proc.kill)
        timeout.start()
        try:
            for oid, endpoint in owners.items():
                proc.stdin.write(oid.encode("ascii") + b"\n")
                proc.stdin.flush()
                header = proc.stdout.readline(128).split()
                require(header != [oid.encode(), b"missing"], "missing-blob", endpoint=endpoint)
                require(len(header) == 3 and header[:2] == [oid.encode(), b"blob"]
                        and header[2].isdigit(), "corrupt-blob", endpoint=endpoint)
                remaining = int(header[2])
                # Git's SHA-1 object format includes the type, size, and a NUL.
                check = hashlib.sha1(b"blob " + header[2] + b"\0", usedforsecurity=False)
                while remaining:
                    chunk = proc.stdout.read(min(remaining, 65536))
                    require(chunk, "corrupt-blob", endpoint=endpoint)
                    check.update(chunk)
                    remaining -= len(chunk)
                require(proc.stdout.read(1) == b"\n" and check.hexdigest() == oid,
                        "corrupt-blob", endpoint=endpoint)
            proc.stdin.close()
            require(proc.wait() == 0, "corrupt-blob", endpoint=endpoint)
        except OSError:
            raise Blocked("corrupt-blob") from None
        finally:
            timeout.cancel()
            if proc.poll() is None:
                proc.kill()


def checkout_identity(root, gitdir):
    return fingerprint([(str(p), p.stat().st_dev, p.stat().st_ino) for p in (root, gitdir)])


class GraphFailure(Enum):
    """Fixed refusals before there is a graph report. Never guess counts."""
    CHECKOUT = "explicit-application-checkout-required"
    ROOT = "invalid-repo-root"
    UNAVAILABLE = "unavailable-commit-graph"
    SHALLOW = "shallow-graph"
    REWRITTEN = "rewritten-graph"
    NON_COMMIT = "not-a-commit"

    def response(self):
        return dict(reason=self.value, left=None, right=None, covered=None, commit_graph="unverified")

    def require(self, condition):
        if not condition:
            raise Blocked(**self.response())


def graph(repo, live, candidate, base=None, expected_repo=None):
    GraphFailure.CHECKOUT.require(repo and str(repo).strip())
    root = Path(repo).resolve(strict=True)
    GraphFailure.CHECKOUT.require(root.is_dir() and not root.samefile(ROOT.parent.parent))
    # Whitelist the environment. Even a missing promisor commit must stay offline.
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "",
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0"}

    command = ["git", "--no-lazy-fetch", "--no-replace-objects",
               "-c", "core.commitGraph=false", "-c", "core.fsmonitor=false",
               "-c", "core.hooksPath=" + os.devnull]

    def git(*args, reason=None):
        result = subprocess.run([*command, *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=60)
        if reason is None:
            GraphFailure.UNAVAILABLE.require(result.returncode == 0)
        else:
            require(result.returncode == 0, reason)
        return result.stdout.decode().strip()

    GraphFailure.ROOT.require(Path(git("rev-parse", "--show-toplevel")).resolve() == root)
    gitdir = Path(git("rev-parse", "--absolute-git-dir")).resolve()
    identity = checkout_identity(root, gitdir)
    require(expected_repo is None or expected_repo == identity, "release-drift", field="repo")
    GraphFailure.SHALLOW.require(git("rev-parse", "--is-shallow-repository") == "false")
    common = root / git("rev-parse", "--git-common-dir")
    GraphFailure.REWRITTEN.require(not (common / "info/grafts").exists()
                                   and not git("for-each-ref", "--format=%(refname)", "refs/replace"))
    endpoints = (live, candidate) if base is None else (live, candidate, commit(base))
    for oid in set(endpoints):
        GraphFailure.NON_COMMIT.require(git("rev-parse", "--verify", oid + "^{commit}") == oid)
    # A symmetric difference alone can prune a missing *common* ancestor.
    git("rev-list", "--count", *endpoints, "--")

    def counts(source):
        return map(int, git("rev-list", "--left-right", "--count",
                            source + "..." + candidate, "--").split())

    left, right = counts(live)
    report = {"repo": identity, "left": left, "right": right,
              "commit_graph": "complete", "covered": left == 0,
              "live": live, "candidate": candidate, "snapshots": "unchecked"}
    if left:
        return report
    if base is not None:
        base_left, base_right = counts(base)
        report.update(base=base, base_left=base_left, base_right=base_right)
        require(base_left == 0, "candidate-does-not-extend-base", **report)
    owners = {}
    try:
        for endpoint, oid in (("live", live), ("candidate", candidate)):
            if endpoint == "candidate" and live == candidate:
                continue
            entries = git("ls-tree", "-r", "--format=%(objecttype) %(objectname)", oid, "--",
                          reason="missing-tree").splitlines()
            require(all(line.startswith("blob ") for line in entries), "unsupported-tree-entry")
            for line in entries:
                owners.setdefault(line[5:], endpoint)
        verify_blobs(command, root, env, owners)
    except Blocked as error:
        raise Blocked(error.reason, **report, endpoint=error.details.get("endpoint", endpoint)) from None
    report["snapshots"] = "complete"
    return report


def frozen_start(order, journal):
    """Check the original receipt against its capture time, not today's clock."""
    require(journal.events and journal.events[0]["action"] == "start", "start-required")
    event = journal.events[0]
    require(order.get("start") == fingerprint(event), "wrong-start-receipt")
    data = fields(event["data"], "run comparison evidence observed_at")
    report = fields(data["comparison"],
                    "repo left right commit_graph covered live base snapshots order tool "
                    "target managed_image inventory previous_release source_checked")
    intent = {"version": order["version"], "tool": order["tool"], "target": order["target"],
              "base": commit(report["base"])}
    require(report["source_checked"] is (report["previous_release"] is not None), "invalid-start")
    if report["source_checked"]:
        require("previous_release" in order and
                report["previous_release"] == fingerprint(order["previous_release"]),
                "start-scope-changed")
        intent["previous_release"] = order["previous_release"]
    require(report["order"] == fingerprint(intent) and report["tool"] == order["tool"]
            and report["target"] == fingerprint(order["target"]), "start-scope-changed")
    require(type(data["observed_at"]) is int and 0 <= event["at"] - data["observed_at"] <= MAX_AGE
            and report["covered"] is True and report["left"] == 0
            and report["commit_graph"] == report["snapshots"] == "complete", "invalid-start")
    digest(data["run"])
    require(digest(data["evidence"]) != digest(report["managed_image"]), "reused-evidence")
    return data


CONTINUITY_FIELDS = ("repo", "tool", "target", "base", "live", "managed_image", "inventory")


def check_continuity(start, comparison):
    require(comparison["source_checked"] is True, "previous-release-required")
    for key in CONTINUITY_FIELDS:
        require(comparison[key] == start["comparison"][key], "release-drift", field=key)
    require(comparison["base_left"] == 0, "candidate-does-not-extend-base")


def compare(order, repo, live, challenge="initial", since=0, *, starting=False, frozen=None):
    envelope(live, order, "managed replicas running" if starting else "managed replicas running build",
             challenge, since)
    managed = fields(live["managed"], "commit image")
    actual = commit(managed["commit"])
    require(live["evidence"] != digest(managed["image"]), "reused-evidence")
    if not starting:
        build = {"commit": order["candidate"], "image": order["image"]}
        if "distribution" in order:
            distribution = order["distribution"]
            mapping = distribution["mapping"]
            build["mapping"] = mapping
            other = mapping["images"][distribution["acceptance_platform"]]
            require(managed["image"] not in (mapping["index"], other), "wrong-target-image")
            require(mapping["evidence"] != managed["image"], "reused-evidence")
        require(live["build"] == build, "candidate-build-mismatch")
        require(managed["image"] != order["image"] or actual == order["candidate"],
                "ambiguous-image-source")
    running = live["running"]
    require(type(live["replicas"]) is int and type(running) is list and
            len(running) == live["replicas"] > 0, "incomplete-replicas")
    replicas = set()
    for replica in running:
        fields(replica, "id commit image")
        require(identifier(replica["id"]) not in replicas, "duplicate-replica")
        replicas.add(replica["id"])
        require(replica["commit"] == actual and replica["image"] == managed["image"],
                "runtime-mismatch")
    # Agreement between managed and running is insufficient on its own. The
    # independently verified previous release is scoped to the exact target.
    source = order.get("previous_release")
    if source is not None:
        require(source["commit"] == actual, "release-drift", field="live")
        require(source["image"] == managed["image"], "release-drift", field="managed_image")
    origin = frozen["comparison"] if frozen else {}
    report = graph(repo, actual, order["base" if starting else "candidate"],
                   origin.get("base"), origin.get("repo"))
    if starting:
        report["base"] = report.pop("candidate")
    else:
        report["image"] = order["image"]
        if "distribution" in order:
            report["mapping"] = fingerprint(order["distribution"]["mapping"])
    report.update(source_checked=source is not None,
                  previous_release=fingerprint(source) if source is not None else None,
                  order=fingerprint(order), tool=order["tool"], target=fingerprint(order["target"]),
                  managed_image=managed["image"], inventory=fingerprint(sorted(replicas)))
    require(live["evidence"] not in reserved(order, report.values()), "reused-evidence")
    if report["left"]:
        reason = "diverged" if report["right"] else "behind-live"
        raise Blocked(reason, **report)
    return report
