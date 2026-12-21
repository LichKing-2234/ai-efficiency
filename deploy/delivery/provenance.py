"""Compare the pinned application commit with an independently observed release."""
import os
import subprocess
from pathlib import Path

from .common import ROOT, Blocked, commit, digest, envelope, fields, fingerprint, identifier, require


def graph(repo, live, candidate):
    require(repo and str(repo).strip(), "explicit-application-checkout-required")
    root = Path(repo).resolve(strict=True)
    require(root.is_dir() and not root.samefile(ROOT.parent.parent),
            "explicit-application-checkout-required")
    # Whitelist the environment. Even a missing promisor commit must stay offline.
    env = {"PATH": os.environ["PATH"], "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "",
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0"}

    def git(*args, data=b"", reason="unavailable-commit-graph"):
        result = subprocess.run(
            ["git", "--no-lazy-fetch", "-c", "core.commitGraph=false", "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=" + os.devnull, *args],
            cwd=root, env=env, input=data, capture_output=True, timeout=60)
        require(result.returncode == 0, reason)
        return result.stdout.decode().strip()

    require(Path(git("rev-parse", "--show-toplevel")).resolve() == root, "invalid-repo-root")
    require(git("rev-parse", "--is-shallow-repository") == "false", "shallow-graph")
    common = root / git("rev-parse", "--git-common-dir")
    require(not (common / "info/grafts").exists()
            and not git("for-each-ref", "--format=%(refname)", "refs/replace"), "rewritten-graph")
    for oid in (live, candidate):
        require(git("rev-parse", "--verify", oid + "^{commit}") == oid, "not-a-commit")
    # A symmetric difference alone can prune a missing *common* ancestor.
    git("rev-list", "--count", live, candidate, "--")
    left, right = map(int, git("rev-list", "--left-right", "--count",
                               live + "..." + candidate, "--").split())
    report = {"repo": fingerprint(str(root)), "left": left, "right": right,
              "commit_graph": "complete", "covered": left == 0,
              "live": live, "candidate": candidate, "snapshots": "unchecked"}
    if left:
        return report
    # Commit ancestry does not prove that either endpoint can be materialized.
    # Only inspect those two snapshots. No history-wide tree walk or blob reads.
    for endpoint, oid in (("live", live), ("candidate", candidate)):
        try:
            entries = git("ls-tree", "-r", "--format=%(objecttype) %(objectname)", oid, "--",
                          reason="missing-tree").splitlines()
            require(all(line.startswith("blob ") for line in entries), "unsupported-tree-entry")
            blobs = sorted({line[5:] for line in entries})
            if blobs:
                types = git("cat-file", "--batch-check=%(objecttype)",
                            data=("\n".join(blobs) + "\n").encode(), reason="missing-blob")
                require(types.splitlines() == ["blob"] * len(blobs), "missing-blob")
        except Blocked as error:
            raise Blocked(error.reason, **report, endpoint=endpoint) from None
    report["snapshots"] = "complete"
    return report


def compare(order, repo, live, challenge="initial", since=0):
    envelope(live, order, "managed replicas running build", challenge, since)
    managed = fields(live["managed"], "commit image")
    actual = commit(managed["commit"])
    digest(managed["image"])
    fields(live["build"], "commit image")
    require(live["build"] == {"commit": order["candidate"], "image": order["image"]},
            "candidate-build-mismatch")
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
    try:
        report = graph(repo, actual, order["candidate"])
    except Blocked as error:
        if not error.details:
            error.details.update(left=None, right=None, covered=None, commit_graph="unverified")
        raise
    report.update(order=fingerprint(order), tool=order["tool"], image=order["image"],
                  managed_image=managed["image"], inventory=fingerprint(sorted(replicas)))
    if report["left"]:
        reason = "diverged" if report["right"] else "behind-live"
        raise Blocked(reason, **report)
    return report
