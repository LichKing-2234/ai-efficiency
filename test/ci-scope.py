"""Select the fast path only for a complete, nonempty diff of ordinary docs."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True, timeout=30).stdout


def documentation(path):
    return path.endswith(b".md") and (
        b"/" not in path or path.startswith(b"docs/") or
        (path.startswith(b"deploy/") and path.count(b"/") == 1) or
        path in (b"ae-cli/README.md", b"deploy/observability/README.md")
    )


def docs_only():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    head = git("rev-parse", "HEAD").decode().strip()
    if head != os.environ["GITHUB_SHA"]:
        return False

    if os.environ["GITHUB_EVENT_NAME"] == "pull_request":
        # Compare the tested merge result to its actual base, not the last PR commit.
        pr = event["pull_request"]
        base = pr["base"]["sha"]
        parents = git("show", "-s", "--format=%P", "HEAD").decode().split()
        if pr["base"]["ref"] != "main" or parents != [base, pr["head"]["sha"]]:
            return False
    elif os.environ["GITHUB_EVENT_NAME"] == "push":
        if (event["ref"] != "refs/heads/main" or event["after"] != head or
                any(event[key] is not False for key in ("created", "deleted", "forced"))):
            return False
        base = event["before"]
        if not re.fullmatch("[0-9a-f]{40}", base) or base == "0" * 40:
            return False
        # Depth two normally suffices. A batched push may start further back.
        try:
            git("cat-file", "-e", base + "^{commit}")
        except subprocess.CalledProcessError:
            git("fetch", "--no-tags", "--depth=1", "--no-recurse-submodules", "origin", base)
    else:
        return False

    # NUL records preserve odd filenames. A rename contributes both delete and add.
    diff = git("diff", "--raw", "-z", "--no-renames", "--ignore-submodules=none", base, head, "--")
    if not diff.endswith(b"\0"):
        return False
    records = diff[:-1].split(b"\0")
    if len(records) % 2:
        return False
    # Both sides must be plain non-executable files (or absent on add/delete).
    for meta, path in zip(records[::2], records[1::2]):
        if not meta.startswith((b":100644 100644 ", b":100644 000000 ", b":000000 100644 ")):
            return False
        if not documentation(path):
            return False
    return True


if __name__ == "__main__":
    try:
        fast = docs_only()
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        print("Could not verify the complete change set.", file=sys.stderr)
        fast = False
    print("Documentation only. Skipping build and test suites." if fast else "Running full CI.", file=sys.stderr)
    print(f"docs_only={str(fast).lower()}")
