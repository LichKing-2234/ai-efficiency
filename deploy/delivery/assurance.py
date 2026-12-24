"""Check the trusted tool, optionally binding separate application acceptance and reviews."""
import hashlib
import os
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from .acceptance import Progress
from .common import (ROOT, canonical, commit, decode, digest, fields, fingerprint, identifier, label, read,
                     record_digests, require, sha256, tool_files, tool_version, validate_cases, validate_order)
from .experiments import MUTATIONS, ResponseIndex, experiment
from .journal import locked
from .peers import ReviewEvidence, check_reviews, review_text
from .provenance import checkout_identity
from .trials import violation_details

CRITERIA = ROOT / "assurance-v1.json"
FIXTURES = ROOT.parent / "test" / "delivery_support.py"
CI_TESTS = "test_delivery*.py"


def git(repo, *args):
    env = {"PATH": os.environ["PATH"], "HOME": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": "",
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}

    return subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", "-c",
                           "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull, *args],
                          cwd=repo, env=env, check=True, capture_output=True, timeout=15,
                          stdin=subprocess.DEVNULL).stdout


def checkout_gitdir(repo):
    # Linked worktrees share a common object store but own their HEAD and index.
    raw = git(repo, "rev-parse", "--absolute-git-dir")
    return Path(os.fsdecode(raw.removesuffix(b"\n"))).resolve(strict=True)


def assurance_files(root=ROOT):
    # Include the complete CI test family without importing or executing it.
    tests = root.parent / "test"
    return [*tool_files(root, tests=True), tests / FIXTURES.name, *sorted(tests.glob(CI_TESTS))]


def check_source(subject):
    """Check the exact local revision, runtime, fixtures and delivery test inventory."""
    repo = ROOT.parent.parent
    require(git(repo, "rev-parse", "HEAD", "HEAD^{tree}").decode().splitlines()
            == [subject["commit"], subject["tree"]], "wrong-assurance-revision")
    entries = git(repo, "ls-tree", "-rz", subject["tree"], "--",
                  "deploy/ae-delivery", "deploy/delivery", "deploy/isolated")
    entries += git(repo, "ls-tree", "-z", subject["tree"], "--", "deploy/test/")
    blobs = {}
    for row in entries.rstrip(b"\0").split(b"\0"):
        meta, name = row.split(b"\t", 1)
        path = repo / name.decode()
        if path.parent == FIXTURES.parent and path != FIXTURES and not path.match(CI_TESTS):
            continue
        mode, kind, oid = meta.decode().split()
        require(kind == "blob", "unexpected-assurance-source")
        blobs[path] = (mode, oid)
    for path in assurance_files():
        require(path in blobs and not path.is_symlink() and path.is_file(), "changed-assurance-source")
        data = path.read_bytes()
        oid = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()
        mode = "100755" if path.stat().st_mode & 0o100 else "100644"
        require(blobs.pop(path) == (mode, oid), "changed-assurance-source")
    require(not blobs, "missing-assurance-source")


def validate_probe(probe, case):
    fields(case, "limits ratios violations", "rules")
    fields(case["limits"], "cpu memory")
    fields(case["ratios"], "cpu memory")
    rules = case.get("rules", {"bounds": probe["maximum"]})
    require(type(rules) is dict and rules, "missing-probe-rules")
    for source, maximum in rules.items():
        label(source)
        require(fields(maximum, "", "cpu memory"), "missing-probe-rules")
        require(all(type(v) is str and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", v)
                    and Fraction(v) >= 1 for v in maximum.values()), "invalid-probe-ratio")
    # Validate the frozen table before executing any candidate code. This
    # small oracle only accepts the synthetic integer m/Mi inputs.
    ordered = [rules[k] for k in sorted(rules)]
    expected = []
    for key, suffix in (("cpu", "m"), ("memory", "Mi")):
        request, limit = (entry[key] for entry in (probe["requests"], case["limits"]))
        require(all(type(v) is str and re.fullmatch(r"[1-9][0-9]*" + suffix, v)
                    for v in (request, limit)), "invalid-probe-units")
        ratio = Fraction(int(limit.removesuffix(suffix)), int(request.removesuffix(suffix)))
        require(case["ratios"][key] == str(ratio), "conflicting-oracle")
        for rule in ordered:
            if key in rule and ratio > Fraction(rule[key]):
                expected.append(dict(probe["violation"], resource=key, bound=str(Fraction(rule[key]))))
    require(violation_details(probe, case["violations"]) == expected, "invalid-violations")
    return bool(expected), [case["limits"], ordered]


def validate_criteria(spec):
    fields(spec, "version fixtures requirements probe views mutations")
    require(type(spec["version"]) is int and spec["version"] == 1, "criteria-version")
    requirements = fields(spec["requirements"], "probe-ratio ordered-views")
    probe = fields(spec["probe"], "requests maximum violation reason effects cases")
    fields(probe["requests"], "cpu memory")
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
                    invalid, data = validate_probe(probe, case)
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
            fields(delta, change.required_fields)
            original, changed = cases[case][change.assertion], delta[change.assertion]
            if change.assertion == "violations":
                original = violation_details(probe, original)
                changed = violation_details(probe, changed)
            require(canonical(changed) != canonical(original), "mutation-unchanged")


def tool_material(value, field=None, *, frames=False):
    """Index native digests and whole tool records. Flow also retains their wire encodings."""
    if type(value) is dict:
        # Bare quantities and counts also occur in unrelated application data.
        whole = value.keys() - {"cpu", "memory"} and (len(value) > 1 or any(value.values()))
        children = value.items()
    elif type(value) is list:
        # Keep e.g. calls, full violations and journal traces. Do not claim
        # empty lists, case names or sequences of progress counts as evidence.
        whole = value and (field in ("calls", "observations", "effects")
                           or any(type(v) in (dict, list) for v in value))
        children = ((field, child) for child in value)
    else:
        if type(value) is str and value.startswith("sha256:"):
            yield value
        return
    if whole:
        if frames:
            yield from record_digests(canonical(value))
        else:
            yield fingerprint(value)
    for key, child in children:
        yield from tool_material(child, key, frames=frames)


def trial_projection(subject, trials):
    """Trial records and the preimage of their binding, shared by issuer and verifier."""
    yield from tool_material(trials, frames=True)
    yield from record_digests(canonical([subject, trials["controls"], trials["killed"]]))


def application_artifacts(order, artifact):
    """Business identities shared by flow and assurance. order.tool binds the tool revision."""
    facts = {order["fixture"], order["suite"], order["environment"], order["image"],
             order["previous_release"]["image"], *artifact.values()}
    if "colima" in order:
        return facts | {fingerprint(order["colima"]), order["colima"]["field"]}
    facts.update(order["admission"].values())
    for group in ("containers", "initContainers"):
        facts.update(c["image"].partition("@")[2] for c in order["probe"]["spec"].get(group, []))
    return facts


def application_references(tool, spec, suite, progress, review_observations=(), *, responses=None):
    """Check declared roles, not labels. Only order.tool is supposed to identify the tool."""
    reserved = set(tool_material(tool)) | set(tool_material(spec))
    reserved.update(sha256(path.read_bytes()) for path in assurance_files() if path.stat().st_size)

    facts = application_artifacts(progress.order, progress.artifact)
    facts.add(suite["executor"])
    responses = responses or ResponseIndex(tool["tool"])
    facts.update(review_text(item["expect"], responses) for item in suite["requirements"].values())
    facts.update(step["expect"] for _, step in progress.steps)
    facts.update(result["actual"] for result in progress.results.values())
    # A review may corroborate a measured fact. An independent original
    # cannot itself be a fact, even one only visible to application assurance.
    facts.update(review_observations)
    originals = progress.check_evidence(facts=facts)
    refs = facts | originals
    contents = responses.identities
    require(contents(refs).isdisjoint(contents(reserved)), "tool-input-in-application")
    require(refs.isdisjoint(responses.fixed), "tool-observation-in-application")
    retained = contents(originals)
    require(len(retained) == len(originals)
            and retained.isdisjoint(contents(facts | progress.facts)), "reused-evidence")
    return refs | contents(refs)


def check_trial_reuse(refs, trials, material=()):
    # This includes loaded module identities of all changed copies. Stable
    # subrecords can recur even though nonces and the run binding change.
    require(refs.isdisjoint(material) and refs.isdisjoint(tool_material(trials)),
            "tool-observation-in-application")


def frozen_suite(raw, anchor, tool, *, start, candidate, tree=None, cases=None):
    """Check the oracle before review. The formal order also binds the exact case sequence."""
    require(anchor == sha256(raw) and anchor != tool["criteria"], "wrong-application-suite")
    suite = fields(decode(raw), "version start commit tree executor requirements cases")
    if tree is not None:
        require(suite["commit"] == candidate and suite["tree"] == tree and suite["start"] == start,
                "wrong-application-suite")
    require(type(suite["version"]) is int and suite["version"] == 1
            and digest(suite["start"]) == start and suite["commit"] == candidate
            and (cases is None or canonical(suite["cases"]) == canonical(cases)), "wrong-application-order")
    validate_oracle(suite)
    return suite


def validate_oracle(suite):
    """Validate the independently supplied examples even before the candidate exists."""
    digest(suite["executor"])
    declared = validate_cases(suite["cases"])
    requirements = suite["requirements"]
    require(type(requirements) is dict and requirements, "missing-application-criteria")
    mapped = set()
    for key, item in requirements.items():
        identifier(key)
        fields(item, "expect positive negative")
        identifier(item["expect"])
        for sign in ("positive", "negative"):
            covered = item[sign]
            require(type(covered) is list and covered, "missing-polarity")
            for case in covered:
                require(identifier(case) not in mapped, "conflicting-coverage")
                mapped.add(case)
    require(mapped == declared, "unmapped-sample")


def application_suite(raw, order, tool):
    return frozen_suite(raw, order["suite"], tool, start=order.get("start"), candidate=order["candidate"],
                        cases=order["cases"])


def application(args, tool, spec, evidence):
    """Bind an independently frozen suite to a completed, formal pre-merge v1 journal."""
    local = getattr(args, "private_colima", False)
    order = validate_order(read(args.order), colima=local)
    suite = application_suite(Path(args.application).read_bytes(), order, tool)
    repo = Path(args.repo).resolve(strict=True)
    require(repo.is_dir() and not repo.samefile(ROOT.parent.parent), "wrong-application-repo")
    gitdir = checkout_gitdir(repo)
    require(not gitdir.samefile(checkout_gitdir(ROOT.parent.parent)), "wrong-application-repo")
    tree = git(repo, "rev-parse", "--verify", order["candidate"] + "^{tree}").decode().strip()
    require(commit(suite["tree"]) == tree, "wrong-application-tree")
    subject = {"version": 1, "scope": "application", "commit": order["candidate"], "tree": tree,
               "criteria": order["suite"], "tool": tool["tool"]}
    with locked(args.state) as journal:
        if local:
            from .local_acceptance import LocalProgress
            progress = LocalProgress(order, journal)
        else:
            progress = Progress(order, journal)
        require(progress.baseline is not None and progress.admission is not None,
                "formal-acceptance-required")
        require(checkout_identity(repo, gitdir) == progress.start["comparison"]["repo"],
                "wrong-application-repo")
        require(not progress.conflict and not progress.challenge and not progress.attempt
                and journal.events[-1]["action"] in ("finish", "admission"),
                "pre-merge-acceptance-required")
        progress.require_complete()
        # An admission can revoke a prior challenge. It opens a new review
        # window only for the next merge, never for a challenge already used.
        events = journal.events
        renewed = any(e["action"] == "merge" for e in events)
        if renewed:
            previous = max(e["at"] for e in events if e["action"] in ("merge", "verified", "rejected"))
            require(events[-1]["action"] == "admission"
                    and progress.admission["observed_at"] > previous, "fresh-admission-required")
        receipt = {"order": progress.binding, "head": journal.head}
        observations = set()
        reviews = check_reviews(Path(args.reviews), digest(args.anchor), subject, digest(args.round),
                                checks=suite["requirements"], acceptance=receipt,
                                started=events[0]["at"], completed=events[-1]["at"], renewed=renewed,
                                review_observations=observations, evidence=evidence, private_order=local)
        refs = application_references(tool, spec, suite, progress, observations, responses=evidence.responses)
    return subject, receipt, reviews, refs


def assure(args):
    require(not getattr(args, "private_colima", False) or args.application, "usage")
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
    evidence = None if args.offline else ReviewEvidence(subject["tool"])
    if args.application:
        target, receipt, reviews, refs = application(args, subject, spec, evidence)
    elif not args.offline:
        reviews = check_reviews(Path(args.reviews), digest(args.anchor), subject, digest(args.round),
                                evidence=evidence)

    # The synthetic builders are independently pinned and imported only for assurance.
    sys.path.insert(0, str(FIXTURES.parent))
    import delivery_support
    require(Path(delivery_support.__file__).resolve() == FIXTURES, "wrong-fixtures")
    material = set()
    frames = set() if args.trial_digests else None
    trials = experiment(subject, spec, delivery_support, material=material, frames=frames,
                        responses=evidence.responses if evidence else None)
    check_source(subject)
    if evidence:
        evidence.verify()
    if receipt:
        check_trial_reuse(refs, trials, material)
        with locked(args.state) as journal:
            require(journal.head == receipt["head"] and fingerprint(read(args.order)) == receipt["order"]
                    and sha256(Path(args.application).read_bytes()) == target["criteria"],
                    "acceptance-changed")
    result = {"subject": target, "tool_source": subject, "application_receipt": receipt,
              "quality": "offline-only" if args.offline else "evidence-consistent",
              "tool_requirements": spec["requirements"], "trials": trials, "reviews": reviews,
              "issuer_authenticated": False, "application_executed": False}
    if getattr(args, "private_colima", False):
        result["quality"] = "private-colima-evidence-consistent"
    if args.trial_digests:
        # Share only identities from this invocation, including replies that
        # disappeared in the projection to controls and killed mutations.
        material.update(frames)
        material.update(trial_projection(subject, trials))
        result["trial_digests"] = sorted(material)
    return result
