"""Compare public controller inputs from complete, independently read Git trees."""
import re

REPOSITORY = "LichKing-2234/ai-efficiency"
REPOSITORY_ID = 1205014340
RED = "76a0d060a25c8e0ea2570de3b27f08a4ca49e94f"
RED_TREE = "a192c037f813ae88d33923ce8c8d044b99742c6f"

WORKFLOWS = ".github/workflows"
SCOPES = (WORKFLOWS, "deploy/ae-delivery", "deploy/delivery", "deploy/isolated", "deploy/test")
CI = WORKFLOWS + "/ci.yml"
PLATFORM = WORKFLOWS + "/release.yml"
CLI = {
    WORKFLOWS + "/ae-cli-release.yml": ("100644", "5d0c6253d10d10b1d6a5eae26a3c703d0e888cdb"),
    WORKFLOWS + "/ae-cli-bridge-release.yml": ("100644", "5eda61da00c08f1a8c050631b93f3aaa80b465b7"),
}

# These are witnesses, never overlay paths. The old root test reads the old
# workflow itself. Its successor also invokes the new release source test.
ROOT_TEST = "test/release-workflow-contract-test.sh"
INSTALL_TEST = "ae-cli/test/install-ps1-test.ps1"
INSTALLER = "ae-cli/install.ps1"
RED_INPUTS = {
    ROOT_TEST: ("100644", "c3fa140b34661d34ee5bb02bb098c96f16d3166d"),
    INSTALLER: ("100644", "34229edd3ba100925f01e6094f254abed91f998f"),
    INSTALL_TEST: ("100644", "d1b832340850ed892a99f6d29c681e38b2c2fc02"),
}
TOOL_INPUTS = {
    ROOT_TEST: ("100644", "2330b725e2c5bca238ed1766b0a7f86e12c36909"),
    INSTALL_TEST: RED_INPUTS[INSTALL_TEST],
    INSTALLER: RED_INPUTS[INSTALLER],
    "deploy/platform-release-source.sh": ("100644", "6c141ee5c1b0f0ed560f305d9cf5d528a75149e6"),
    "test/platform-release-source-test.sh": ("100644", "e6460158f175282ab29f04ee22ddb6bc19674ca2"),
}
INPUTS = tuple(TOOL_INPUTS)


def _blob(entry):
    return (type(entry) is tuple and len(entry) == 2
            and type(entry[0]) is str and entry[0] in ("100644", "100755")
            and type(entry[1]) is str and re.fullmatch("[a-f0-9]{40}", entry[1]) is not None
            and entry[1] != "0" * 40)


def _path(path):
    return (type(path) is str and path.isprintable()
            and all(p not in ("", ".", "..", ".git") for p in path.casefold().split("/")))


def listing(raw):
    """Decode ls-tree -rz without dropping a non-blob or overwriting a repeated path."""
    rows = {}
    if type(raw) is not bytes or (raw and not raw.endswith(b"\0")):
        raise ValueError("incomplete tree")
    for row in raw.split(b"\0")[:-1]:
        meta, path = row.decode().split("\t", 1)
        mode, kind, oid = meta.split()
        if kind != "blob" or not _blob((mode, oid)) or not _path(path) or path in rows:
            raise ValueError("invalid tree entry")
        rows[path] = (mode, oid)
    return rows


def _scope(rows, root):
    return {p: v for p, v in rows.items() if p == root or p.startswith(root + "/")}


def _inputs(rows):
    return {p: rows[p] for p in INPUTS if p in rows}


def matches(approved, red, target, *, repository, repository_id, red_commit, red_tree):
    """Compare C, RED and the proposed or read-back target. Callers bind C and verify CI separately."""
    if (type(repository) is not str or repository != REPOSITORY
            or type(repository_id) is not int or repository_id != REPOSITORY_ID
            or type(red_commit) is not str or red_commit != RED
            or type(red_tree) is not str or red_tree != RED_TREE):
        return False
    for rows in (approved, red, target):
        if type(rows) is not dict or any(not _path(p) or not _blob(v) for p, v in rows.items()):
            return False
    for root in SCOPES[1:]:
        pinned = _scope(approved, root)
        if (not pinned and root != "deploy/isolated") or _scope(target, root) != pinned:
            return False

    tool, original, app = (_scope(rows, WORKFLOWS) for rows in (approved, red, target))
    if CI not in tool or app.get(CI) != tool[CI] or _inputs(target) != _inputs(red):
        return False
    if app != {**original, CI: tool[CI]}:
        return False
    if tool == app:
        return True

    # The sole unequal pair is directional. Compare the complete dictionaries,
    # including both CLI workflows, without suffix or trigger exemptions.
    return (tool[CI][0] == "100644"
            and tool == {**CLI, CI: tool[CI], PLATFORM: ("100644", "d41966b598e4248a8b9c8f6dab3227e9d54e6d4d")}
            and original == {**CLI, CI: ("100644", "3d6babd90b0f43570f7505007eb7ebe3c4ba7c66"),
                             PLATFORM: ("100644", "38b9911b990989cc223b7b98b85e09b40d06dd3f")}
            and _inputs(approved) == TOOL_INPUTS and _inputs(red) == RED_INPUTS)
