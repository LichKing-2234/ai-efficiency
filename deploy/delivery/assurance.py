"""Check the trusted tool, optionally binding separate application acceptance and reviews."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from .acceptance import Progress
from .common import (ROOT, canonical, commit, decode, digest, fields, fingerprint, identifier, label, read,
                     require, tool_files, tool_version, validate_order)
from .experiments import MUTATIONS, experiment
from .journal import locked
from .peers import check_reviews, sha256
from .provenance import checkout_identity

CRITERIA = ROOT / "assurance-v1.json"
FIXTURES = ROOT.parent / "test" / "delivery_support.py"


def git(repo, *args):
    env = {"PATH": os.environ["PATH"], "HOME": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": "",
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}

    return subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", "-c",
                           "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull, *args],
                          cwd=repo, env=env, check=True, capture_output=True, timeout=15,
                          stdin=subprocess.DEVNULL).stdout


def check_source(subject):
    """Check the exact local tool revision and only the blobs used for these trials."""
    repo = ROOT.parent.parent
    require(git(repo, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines()
            == [subject["commit"], subject["tree"]], "wrong-assurance-revision")
    entries = git(repo, "ls-tree", "-rz", subject["tree"], "--", "deploy/ae-delivery",
                  "deploy/delivery", "deploy/test/delivery_support.py")
    blobs = {}
    for row in entries.rstrip(b"\0").split(b"\0"):
        meta, path = row.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        require(kind == "blob", "unexpected-assurance-source")
        blobs[path.decode()] = (mode, oid)
    for path in [*tool_files(), FIXTURES]:
        data = path.read_bytes()
        oid = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
        mode = "100755" if path.stat().st_mode & 0o100 else "100644"
        require(not path.is_symlink() and blobs.pop(str(path.relative_to(repo)), None) == (mode, oid),
                "changed-assurance-source")
    require(not blobs, "missing-assurance-source")


def validate_criteria(spec):
    fields(spec, "version fixtures requirements probe views mutations")
    require(type(spec["version"]) is int and spec["version"] == 1, "criteria-version")
    requirements = fields(spec["requirements"], "probe-ratio ordered-views")
    probe = fields(spec["probe"], "requests maximum violation reason effects cases")
    views = fields(spec["views"], "steps reasons cases")
    require(probe["effects"] == [] and type(views["steps"]) is list and len(views["steps"]) >= 3
            and type(probe["cases"]) is dict and type(views["cases"]) is dict, "invalid-criteria")
    steps = [fields(s, "id expect")["expect"] for s in views["steps"]]
    require(len({identifier(s["id"]) for s in views["steps"]}) == len(steps), "duplicate-step")
    declared, inputs = set(), set()
    for key, group in (("probe-ratio", probe), ("ordered-views", views)):
        coverage = fields(requirements[key], "positive negative")
        names = set()
        for sign, cases in coverage.items():
            require(type(cases) is list and cases, "missing-polarity")
            for name in cases:
                require(identifier(name) not in declared and name in group["cases"],
                        "conflicting-coverage")
                names.add(name)
                declared.add(name)
                case = group["cases"][name]
                if group is probe:
                    fields(case, "limits ratios violations", "rules")
                    fields(case["limits"], "cpu memory")
                    fields(case["ratios"], "cpu memory")
                    violations = case["violations"]
                    require(type(violations) is list and len(set(violations)) == len(violations)
                            and set(violations) <= {"cpu", "memory"}, "invalid-violations")
                    invalid = bool(violations)
                    rules = case.get("rules", {"bounds": probe["maximum"]})
                    require(type(rules) is dict and rules, "missing-probe-rules")
                    for source, maximum in rules.items():
                        label(source)
                        fields(maximum, "cpu", "memory")
                    data = [case["limits"], [rules[k] for k in sorted(rules)]]
                else:
                    fields(case, "observed completed_steps stop effects")
                    data = case["observed"]
                    require(type(data) is list and len(data) == len(steps)
                            and canonical(data[-1]) == canonical(steps[-1]), "incomplete-trace")
                    invalid = canonical(data) != canonical(steps)
                    counts = case["completed_steps"]
                    require(type(counts) is list and 0 < len(counts) <= len(steps)
                            and case["stop"] == ("failed" if invalid else None), "conflicting-oracle")
                require(invalid == (sign == "negative") and canonical(data) not in inputs,
                        "conflicting-oracle")
                inputs.add(canonical(data))
        require(names == group["cases"].keys(), "unmapped-sample")

    mutations = spec["mutations"]
    require(type(mutations) is dict and mutations.keys() == MUTATIONS.keys(), "incomplete-mutations")
    for name, targets in mutations.items():
        change = MUTATIONS[name]
        cases = (probe if change.module == "resources" else views)["cases"]
        require(type(targets) is dict and targets and targets.keys() <= cases.keys(),
                "invalid-mutation-targets")
        for case, delta in targets.items():
            fields(delta, "stop effects completed_steps" if change.assertion == "stop"
                   else change.assertion)
            require(canonical(delta[change.assertion]) != canonical(cases[case][change.assertion]),
                    "mutation-unchanged")


def application_references(tool, spec, suite, progress):
    """Exclude known tool bytes and frozen vectors, independently of AC and case names."""
    reserved = {tool["tool"], tool["criteria"], spec["fixtures"], fingerprint(tool), fingerprint(spec)}
    reserved.update(sha256(path.read_bytes()) for path in tool_files())
    views = spec["views"]
    reserved.update(fingerprint(section) for section in (views, views["steps"], spec["probe"]))
    for case in views["cases"].values():
        reserved.update((fingerprint(case), fingerprint(case["observed"])))
        reserved.update(fingerprint(value) for value in case["observed"])
    reserved.update(fingerprint(step["expect"]) for step in views["steps"])

    order = progress.order
    refs = {suite["executor"], order["fixture"], order["suite"], order["environment"], order["image"]}
    refs.update(step["expect"] for _, step in progress.steps)
    refs.update(result["actual"] for result in progress.results.values())
    refs.add(progress.admission["evidence"])
    refs.update(progress.originals)  # Includes instance and finish evidence, even on a retry.
    require(refs.isdisjoint(reserved), "tool-input-in-application")
    return refs


def check_trial_reuse(refs, trials):
    # Real runs include fresh nonces. Compare the stable actual summaries too.
    for samples in (trials["controls"], *trials["killed"].values()):
        for sample in samples.values():
            actual = sample["actual"]
            known = {sample["tool"], sample["input"], sample["evidence"], fingerprint(actual)}
            if "observations" in actual:
                known.add(fingerprint(actual["observations"]))
            require(refs.isdisjoint(known), "tool-observation-in-application")


def application(args, tool, spec):
    """Bind an independently frozen suite to a completed, formal pre-merge v1 journal."""
    order = validate_order(read(args.order))
    raw = Path(args.application).read_bytes()
    require(order["suite"] == sha256(raw) and order["suite"] != tool["criteria"],
            "wrong-application-suite")
    suite = fields(decode(raw), "version start commit tree executor requirements cases")
    require(type(suite["version"]) is int and suite["version"] == 1
            and digest(suite["start"]) == order.get("start") and suite["commit"] == order["candidate"]
            and canonical(suite["cases"]) == canonical(order["cases"]), "wrong-application-order")
    digest(suite["executor"])
    requirements = suite["requirements"]
    require(type(requirements) is dict and requirements, "missing-application-criteria")
    mapped = set()
    for key, item in requirements.items():
        identifier(key)
        fields(item, "expect positive negative")
        identifier(item["expect"])
        for sign in ("positive", "negative"):
            cases = item[sign]
            require(type(cases) is list and cases, "missing-polarity")
            for case in cases:
                require(identifier(case) not in mapped, "conflicting-coverage")
                mapped.add(case)
    require(mapped == {c["id"] for c in order["cases"]}, "unmapped-sample")

    repo = Path(args.repo).resolve(strict=True)
    require(repo.is_dir() and not repo.samefile(ROOT.parent.parent), "wrong-application-repo")
    gitdir = Path(git(repo, "rev-parse", "--absolute-git-dir").decode().strip()).resolve()
    tree = git(repo, "rev-parse", "--verify", order["candidate"] + "^{tree}").decode().strip()
    require(commit(suite["tree"]) == tree, "wrong-application-tree")
    subject = {"version": 1, "scope": "application", "commit": order["candidate"], "tree": tree,
               "criteria": order["suite"], "tool": tool["tool"]}
    with locked(args.state) as journal:
        progress = Progress(order, journal)
        require(progress.baseline is not None and progress.admission is not None,
                "formal-acceptance-required")
        require(checkout_identity(repo, gitdir) == progress.start["comparison"]["repo"],
                "wrong-application-repo")
        require(not progress.conflict and not progress.challenge and not progress.attempt
                and journal.events[-1]["action"] in ("finish", "admission"),
                "pre-merge-acceptance-required")
        progress.require_complete()
        refs = application_references(tool, spec, suite, progress)
        # An admission can revoke a prior challenge. It opens a new review
        # window only for the next merge, never for a challenge already used.
        events = journal.events
        renewed = any(e["action"] == "merge" for e in events)
        if renewed:
            previous = max(e["at"] for e in events if e["action"] in ("merge", "verified", "rejected"))
            require(events[-1]["action"] == "admission"
                    and progress.admission["observed_at"] > previous, "fresh-admission-required")
        receipt = {"order": progress.binding, "head": journal.head}
        reviews = check_reviews(Path(args.reviews), digest(args.anchor), subject, digest(args.round),
                                checks=requirements, acceptance=receipt,
                                started=events[0]["at"], completed=events[-1]["at"], renewed=renewed)
    return subject, receipt, reviews, refs


def assure(args):
    business = (args.application, args.repo, args.order, args.state)
    if any(value is not None for value in business):
        require(all(business), "usage")
        require(not args.offline, "application-reviews-required")
    if args.offline:
        require(args.round is None and args.anchor is None, "usage")
    else:
        require(args.reviews and args.anchor and args.round, "usage")
    subject = {"version": 1, "scope": "tool", "commit": commit(args.commit),
               "tree": commit(args.tree), "criteria": digest(args.criteria), "tool": digest(args.tool)}
    raw = CRITERIA.read_bytes()
    require(sha256(raw) == subject["criteria"], "criteria-mismatch")
    require(subject["tool"] == tool_version(), "tool-mismatch")
    check_source(subject)
    spec = decode(raw)
    validate_criteria(spec)
    require(spec["fixtures"] == sha256(FIXTURES.read_bytes()), "fixtures-mismatch")
    reviews = {"status": "not-checked"}
    target, receipt = subject, None
    if args.application:
        target, receipt, reviews, refs = application(args, subject, spec)
    elif not args.offline:
        reviews = check_reviews(Path(args.reviews), digest(args.anchor), subject, digest(args.round))

    # The synthetic builders are independently pinned and imported only for assurance.
    sys.path.insert(0, str(FIXTURES.parent))
    import delivery_support
    require(Path(delivery_support.__file__).resolve() == FIXTURES, "wrong-fixtures")
    trials = experiment(subject, spec, delivery_support)
    check_source(subject)
    if receipt:
        check_trial_reuse(refs, trials)
        with locked(args.state) as journal:
            require(journal.head == receipt["head"] and fingerprint(read(args.order)) == receipt["order"]
                    and sha256(Path(args.application).read_bytes()) == target["criteria"],
                    "acceptance-changed")
    return {"subject": target, "tool_source": subject, "application_receipt": receipt,
            "quality": "offline-only" if args.offline else "evidence-consistent",
            "tool_requirements": spec["requirements"], "trials": trials, "reviews": reviews,
            "issuer_authenticated": False, "application_executed": False}
