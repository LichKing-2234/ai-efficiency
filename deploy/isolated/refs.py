"""Opaque branch identities. Only P0 reads GitHub or creates refs."""
import re

from delivery.assurance import checkout_gitdir
from delivery.common import ROOT, commit, fingerprint, require
from delivery.provenance import checkout_identity, graph
from delivery.workflow import revision


def planned(flow):
    """P0 builds locally before its first GitHub write. Bind the approved future refs."""
    c = flow["control"]
    default = c["default"]
    work, integration = c["branch"], c["integration"]
    public = flow.get("lane") == "public-rehearsal"
    pattern = (r"(ae-rehearsal/[a-z0-9][a-z0-9-]{15,39})/candidate" if public
               else r"(ae-private/[a-z0-9][a-z0-9-]{7,62})/candidate")
    prefix = re.fullmatch(pattern, work)
    if public:
        require(c["version"] == 2 and c["protection"] in ("public-exclusive", "server")
                and default["commit"] == flow["source"]["commit"] != flow["main"]
                and flow["main"] == flow["intent"]["base"], "wrong-public-start")
    require(flow["scm"] == "LichKing-2234/ai-efficiency" and c["repository_id"] == 1205014340
            and default["ref"] == "main" and (public or default["commit"] == flow["main"])
            and prefix and integration == prefix[1] + "/integration"
            and not default["ref"].casefold().startswith("ae-private/")
            and type(c["repository_id"]) is int and c["repository_id"] > 0
            and type(c["owner_id"]) is int and c["owner_id"] > 0, "wrong-isolated-branches")
    return dict(public=public, repository=fingerprint([flow["scm"], c["repository_id"], c["owner_id"]]),
                default=fingerprint(default["ref"]), default_head=commit(default["commit"]),
                work=fingerprint(work), integration=fingerprint(integration),
                base=commit(flow["intent"]["base"]), main=commit(flow["main"]), protection=c["protection"])


def checkout(repo, subject):
    repo = repo.resolve(strict=True)
    directory = checkout_gitdir(repo)
    require(not repo.samefile(ROOT.parent.parent)
            and not directory.samefile(checkout_gitdir(ROOT.parent.parent))
            and checkout_identity(repo, directory) == subject["repo"], "wrong-application-repo")
    refs = subject["refs"]
    if refs.get("public"):
        require(revision(repo, refs["base"])[1] == [subject["red"]]
                and revision(repo, subject["commit"])[1] == [refs["base"]], "wrong-public-parents")
    require(subject["slot"] in ("candidate", "promoted") and subject["commit"] not in (
            refs["main"], refs["base"], refs["default_head"], subject["red"])
            and revision(repo, subject["commit"])[0] == subject["tree"]
            and revision(repo, refs["main"])[0] != subject["tree"], "wrong-isolated-tree")
    report = graph(repo, refs["base"], subject["commit"], expected_repo=subject["repo"])
    require(report["covered"] and report["right"] > 0, "wrong-isolated-ancestry")
    return repo


def integrated(repo, s, scope, proof):
    """Recheck the exact squash locally. P0 re-reads the branch, PR and push run before issuing."""
    refs = s["refs"]
    landed = commit(scope["integrated"])
    require(s["slot"] == "promoted" and scope["candidate"] == s["commit"] == proof["artifact"]["commit"]
            and scope["image"] == proof["artifact"]["images"][s["platform"]]
            and scope["tree"] == proof["artifact"]["tree"] == s["tree"]
            and scope["index"] == proof["artifact"]["index"] and scope["build_id"] == proof["artifact"]["build"]
            and landed not in (s["commit"], refs["main"], refs["base"], refs["default_head"], s["red"]),
            "wrong-isolated-integration")
    root = checkout(repo, s)
    require(revision(root, landed) == (s["tree"], [refs["main"]]), "wrong-isolated-parents")
    return dict(repository=refs["repository"], integration=refs["integration"], head=s["commit"],
                commit=landed, tree=s["tree"], method="squash", pr_ci=scope["pr_ci"], main_ci=scope["main_ci"])
