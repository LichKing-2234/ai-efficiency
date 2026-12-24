"""Order of work. Local steps call v1, external steps consume separately sealed originals."""
import re
from pathlib import Path
from typing import NamedTuple

from .assurance import (CRITERIA, application_artifacts, application_suite, check_source,
                        checkout_gitdir, frozen_suite, git, tool_material, trial_projection)
from .common import (MAX_AGE, PLATFORMS, ROOT, acceptance_artifact, canonical, commit, decode,
                     digest, fields, fingerprint, identifier, observation, read, require,
                     record_digests, reserved, sha256, source_evidence, tool_version, validate_order)
from .experiments import ResponseIndex
from .flow_checks import equal, verify_assurance, verify_expiry
from .peers import (ReviewEvidence, admitted, check_dispatch, check_initial, check_report, check_reviews,
                    check_source_record, distinct_sources, review_content, review_text, session, worker_message)
from .provenance import graph
from .resources import resource_records


def platform_tag(tag):
    return (re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?",
                         identifier(tag)) and "-cli." not in tag)


def revision(repo, oid):
    parts = git(repo, "show", "--no-patch", "--no-show-signature", "--format=%H %T %P",
                commit(oid), "--").decode().split()
    require(parts[0] == oid, "not-a-commit")
    return parts[1], parts[2:]


def manifest(obj, repo, *, private=False):
    fields(obj, "version id lane release workspace authority scm node source main intent before"
           + (" control" if private else ""))
    digest(obj["authority"])
    identifier(obj["node"])
    require(type(obj["version"]) is int and obj["version"] == 1, "order-version")
    require(obj["lane"] in (("private", "public-rehearsal") if private else ("test", "handoff")) and identifier(obj["id"])
            and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", identifier(obj["scm"]))
            and platform_tag(obj["release"]), "invalid-flow-release")
    source = fields(obj["source"], "commit tree tool criteria")
    commit(source["commit"])
    commit(source["tree"])
    require(source["tool"] == tool_version() and source["criteria"] == sha256(CRITERIA.read_bytes()),
            "tool-mismatch")
    check_source(source)
    require(repo.is_dir() and not repo.samefile(ROOT.parent.parent)
            and not checkout_gitdir(repo).samefile(checkout_gitdir(ROOT.parent.parent)),
            "wrong-application-repo")
    intent = validate_order(obj["intent"], starting=True)
    require("previous_release" in intent, "previous-release-required")
    base, main = intent["base"], commit(obj["main"])
    if base != main:
        # An independently admitted continuation has *real* parents. Tree equality
        # is an extra constraint, never an alternate ancestry test.
        tree, parents = revision(repo, base)
        require(parents == [main, intent["previous_release"]["commit"]]
                and tree == revision(repo, main)[0], "wrong-continuation")
    return obj


def assure(run, options, *, files=None, application=None):
    # The pinned child generates the index. No peer supplies it. Keep the
    # journal's exact response intact and verify the usual projection as well.
    response = run.cli("assure", files=files, options={**options, "trial-digests": True})
    result = response.copy()
    retained = result.pop("trial_digests", None)
    verify_assurance(run, result, application)
    require(type(retained) is list and retained == sorted({digest(item) for item in retained}),
            "incomplete-flow-trials")
    trials = result["trials"]
    material = set(retained)
    tools = {row["tool"] for targets in trials["killed"].values() for row in targets.values()}
    for tool in tools | {run.source["tool"]}:
        require(ResponseIndex(digest(tool)).fixed <= material, "incomplete-flow-trials")
    # Rebuild the union from every checked response, including earlier
    # rounds. Never attribute the application's own review anchors to a trial.
    run.bind(response, result, retained, origin=run.tool_facts)
    require(material.issuperset(trial_projection(result["tool_source"], trials)), "incomplete-flow-trials")
    if not application:
        material.update(tool_material(result, frames=True))
    run.fact(*material, origin=run.tool_facts)


def original_document(run, path, anchor):
    """The anchored bytes already have an owner. Neither spelling is a fresh proof."""
    retained = anchor in run.files.values()
    return decode_original(run, run.track(path, anchor), anchor, retained)


def decode_original(run, raw, anchor, retained=False):
    """Only called with the raw bytes returned by Flow.track."""
    value = decode(raw)
    if not retained:
        # The raw anchor was spent at source intake. The same document may
        # be cited again on renewal, but neither encoding can change roles.
        for alias in set(record_digests(canonical(value))) - {anchor}:
            run.original(alias)
    return value


def reserve_review(run, evidence, *, texts=(), entries=()):
    # The index relates complete JSON bodies to frames. A later role can
    # reveal the other encoding of a digest already spent by an earlier one.
    if entries:
        # A whole finding or resolution and its proof are also attributable.
        run.bind(entries, *entries, *(item["evidence"] for item in entries), origin=run.application_facts)
    index = evidence.responses
    values = {review_text(text, index) for text in texts}
    values.update(*evidence.originals.values(), *evidence.pairs)
    # The index also contains fixed tool responses. Only associate aliases
    # of records actually used in the suite or the review with the application.
    values.update(index.identities(values))
    aliases = {line for line, body in index.lines.items() if body in values}
    run.fact(*values, *aliases, origin=run.application_facts)
    run.recheck_reviews()  # A whole JSON field can also explain earlier digests.


def implementation(run, repair=None):
    r = (run.external("repair", repair) if repair else
         run.external("implement", {"assurance": run.references["assure"]}))
    candidate = fields(r.data, "commit tree session taskId dispatchId")
    check_dispatch(candidate)
    repo, intent = run.repo, run.order["intent"]
    head = commit(candidate["commit"])
    require(head not in (intent["base"], run.source["commit"])
            and revision(repo, head)[0] == commit(candidate["tree"]), "wrong-application-tree")
    history = graph(repo, intent["previous_release"]["commit"], head, intent["base"], run.checkout)
    require(history["covered"] and history["base_right"] > 0, "candidate-does-not-extend-base")
    if repair:
        # Public retries keep rejected commits local. Only the newly reviewed
        # tree directly above the authorized control overlay can be published.
        parent = intent["base"] if run.native and run.order["lane"] == "public-rehearsal" else repair["previous"]
        require(head != repair["previous"] and candidate["tree"] != repair["tree"]
                and revision(run.repo, head)[1] == [parent], "wrong-repair")
    require(r.actor == fingerprint(session(candidate["session"])), "wrong-flow-actor")
    run.scope.update(candidate=head, tree=candidate["tree"])
    return r


class Reviews(NamedTuple):
    subject: dict
    sources: dict
    actors: set
    directory: Path
    raw: bytes
    after: int


def review_source(run, directory, role, source, subject, actor, sent, at, retained=False):
    check_source_record(source)
    require(actor == fingerprint(session(source["session"])), "wrong-review-sender")
    native_review = run.native and role != "implementation"
    require(type(source["opened_at"]) is type(source["sealed_at"]) is int
            and sent <= source["opened_at"] <= source["sealed_at"]
            and (at <= source["sealed_at"] <= at + MAX_AGE if native_review else source["sealed_at"] <= at),
            "review-out-of-order")
    run.bind(source)
    docs = {}
    for name, key in (("done", "receipt"), ("report", "report"), ("mapping", "mapping")):
        if key in source:
            if not retained:
                run.original(source[key])
            docs[name] = original_document(run, directory / (role + "." + name + ".json"), source[key])
    report = docs["report"]
    check_report(report, source, subject)
    model = admitted(docs["done"], source, directory=directory, role=role, at=report["at"])
    sender, payload = worker_message(docs["done"])
    settings = payload["workerSettings"]
    run.bind(payload, settings, settings["runtime"])
    if "mapping" in docs:
        mapping = docs["mapping"]
        if native_review:
            from .peers import worker_time
            require(worker_time(mapping["dispatch"]["completedAt"], completion=True)[0] == at,
                    "review-out-of-order")
        options = mapping["worker"]["startOptions"]
        run.bind(mapping["dispatch"], mapping["worker"], mapping["terminalResource"], options, options["runtime"])
    # A renewal can cite the implementation again, but a completed
    # dispatch still names the same task, session and admitted process.
    worker = session(source["session"])
    identity = (source["taskId"], worker, sender if "mapping" in docs else None)
    require(run.review_dispatches.setdefault(source["dispatchId"], identity) == identity, "wrong-worker-dispatch")
    return report, model, sender


def reviews(run, author, previous=None, after=None):
    args = {"implementation": author.anchor}
    if previous:
        args["acceptance"] = dict(order=run.scope["order"], head=run.head)
    frozen = run.external("renew-round" if previous else "freeze", args,
                          independent={author.actor}, human=bool(previous))
    data = fields(frozen.data, "suite round implementation")
    suite_hash, challenge = digest(data["suite"]), digest(data["round"])
    run.original(challenge)
    run.fact(suite_hash, origin=run.application_facts)
    directory = run.root / ("reviews-" + challenge[7:])
    run.suite_path = (directory if run.native else run.root) / "suite.json"
    raw = run.track(run.suite_path, suite_hash)
    subject = dict(version=1, scope="application", criteria=suite_hash, tool=run.source["tool"],
                   commit=run.scope["candidate"], tree=run.scope["tree"])
    suite = frozen_suite(raw, suite_hash, run.source, start=run.scope["start"],
                         candidate=subject["commit"], tree=subject["tree"])
    requirements = suite["requirements"]
    evidence = ReviewEvidence(run.source["tool"], responses=run.responses)
    reserve_review(run, evidence, texts=(item["expect"] for item in requirements.values()))
    run.fact(digest(suite["executor"]), origin=run.application_facts)
    cases = suite["cases"]
    # The ordered coverage reserved by v1 is already fixed by this suite.
    run.bind([case["id"] for case in cases])
    run.bind(suite, subject, requirements, *requirements.values(), cases, origin=run.application_facts)
    for case in cases:
        steps = case["steps"]
        run.bind(case, steps, *steps, origin=run.application_facts)
        run.fact(*(observation(step["expect"]) for step in steps), origin=run.application_facts)
    run.scope.update(suite=suite_hash, round=challenge)
    original = data["implementation"]
    require(session(original["session"]) == session(author.data["session"])
            and all(original[k] == author.data[k] for k in ("taskId", "dispatchId")),
            "wrong-review-source")
    if previous:
        equal(subject, previous.subject)
        equal(original, previous.sources["implementation"])
    _, implementation_model, sender = review_source(run, directory, "implementation", original, subject,
                                                    author.actor, author.sent, frozen.at, retained=bool(previous))
    sources, actors = {"implementation": original}, {author.actor, frozen.actor}
    senders, models = {sender}, {implementation_model} if run.native else set()
    run.findings = {}
    if previous:
        actors.update(previous.actors)
    def request(role):
        # Only the common frozen inputs cross the blind-review boundary.
        reply = run.external("review-" + role, {"subject": subject, "freeze": frozen.anchor},
                             independent=actors)
        actors.add(reply.actor)
        return reply

    roles = ("first", "second")
    if run.native:
        # The two private jobs have separate originals and separate authority
        # seals. Only then does one durable release open the common directory.
        replies = {role: request(role) for role in roles}
        references = {role: reply.anchor for role, reply in replies.items()}
        release = run.external("share-reviews", references, independent=actors)
        equal(release.data, dict(references, shared_at=release.at))
        marker = dict(round=challenge, sources={role: reply.data["source"] for role, reply in replies.items()},
                      released=release.sent)
        path = directory / "shared.json"
        run.track(path, sha256(canonical(marker) + b"\n"))
        require(int(path.lstat().st_mtime) == release.at, "review-out-of-order")
        run.bind(marker)
        run.scope.update(shared_at=release.at)
    for role in roles:
        reply = replies[role] if run.native else request(role)
        src = fields(reply.data, "source")["source"]
        if run.native:
            require(src["sealed_at"] < release.at, "review-out-of-order")
        report, model, sender = review_source(run, directory, role, src, subject, reply.actor,
                                              reply.sent, reply.at)
        sources[role] = src
        senders.add(sender)
        distinct_sources(sources, senders)
        check_initial(report, src, original, challenge, renewed=bool(previous),
                      acceptance=args.get("acceptance"), completed=after)
        review_content(report, requirements, evidence, role)
        if report["findings"]:
            run.findings[role] = report["findings"]
        run.bind(report["checks"], *report["checks"].values(), origin=run.application_facts)
        run.review_rounds[challenge] = evidence
        reserve_review(run, evidence, entries=report["findings"])
        require(model not in models, "same-review-model")
        models.add(model)
    run.bind(sources)
    return Reviews(subject, sources, actors, directory, raw, after or 0)


def build(run, author, raw):
    target = run.scope["target"]
    builder = run.external("build", {"implementation": author.anchor,
                                     "repository": target["repository"]})
    artifact = fields(builder.data, "repository commit tree build index images")
    images = artifact["images"]
    require(artifact["repository"] == target["repository"] and artifact["commit"] == run.scope["candidate"]
            and artifact["tree"] == run.scope["tree"] and type(images) is dict
            and images.keys() in ({target["platform"]}, set(PLATFORMS)), "wrong-build-source")
    ids = [artifact["build"], artifact["index"], *images.values()]
    require(len({digest(v) for v in ids}) == len(ids), "ambiguous-distribution")
    run.bind(images)
    run.fact(*ids, origin=run.application_facts)
    inspector = run.external("inspect-artifact", {"build": builder.anchor},
                             independent={builder.actor, author.actor})
    data = fields(inspector.data, "artifact order")
    equal(data["artifact"], artifact)
    order = validate_order(data["order"], colima=bool(run.native))
    require(order["target"] == target and order["candidate"] == artifact["commit"]
            and order["previous_release"] == run.order["intent"]["previous_release"]
            and order["image"] == images[target["platform"]] and order["suite"] == run.scope["suite"]
            and order["start"] == run.scope["start"],
            "wrong-application-order")
    require(("distribution" in order) == (len(images) == 2), "wrong-distribution")
    # v1 reserves both facts and sources. The previous release is already
    # bound at start. Only the registry mapping introduces a new original.
    if run.native:
        require(order["colima"] == run.native.site and order["environment"] == run.scope["environment"]
                and order["fixture"] == run.scope["fixture"], "wrong-local-environment")
        run.bind(order, order["colima"])
        run.scope.update(build=builder.anchor, index=artifact["index"], build_id=artifact["build"])
    else:
        require("admission" in order, "wrong-application-order")
        run.bind(order, order["admission"], *resource_records(order["probe"]))
    run.fact(*(reserved(order) - set(source_evidence(order))))
    run.fact(*application_artifacts(order, acceptance_artifact(order)), origin=run.application_facts)
    if len(images) == 2:
        mapping = order["distribution"]["mapping"]
        equal({k: mapping[k] for k in artifact if k != "tree"},
              {k: v for k, v in artifact.items() if k != "tree"})
        run.bind(order["distribution"], mapping, mapping["images"])
        run.original(mapping["evidence"])
        run.mapping_source = mapping["evidence"]
    suite = application_suite(raw, order, run.source)
    run.scope.update(order=fingerprint(order), image=order["image"], artifact=inspector.anchor)
    return order, suite, {author.actor, builder.actor, inspector.actor}


def live_proofs(run, live):
    run.bind(live, live["managed"])
    run.bind_rows(live["running"])
    if "build" in live:
        run.bind(live["build"])


def observations(run, order, r):
    data = fields(r.data, "live export")
    live_proofs(run, data["live"])
    # Reuse only the complete mapping admitted with the order. A time
    # rejection in v1 can otherwise hide a source or child substitution.
    build = data["live"]["build"]
    require(type(build) is dict and ("mapping" in build) == ("distribution" in order)
            and ("mapping" not in build or build["mapping"] == order["distribution"]["mapping"]),
            "candidate-build-mismatch")
    run.bind(*resource_records(data["export"]))
    for record in data.values():
        run.original(record["evidence"])
    return data


def check_observation_time(r):
    for record in r.data.values():
        require(type(record["observed_at"]) is int and r.sent <= record["observed_at"] <= r.at,
                "stale-flow-observation")


def plan(run, order):
    reply = run.external("observe", {"challenge": order["start"]})
    if run.native:
        from .local_acceptance import assessment
        data = fields(reply.data, "live export")
        check_observation_time(reply)
        live_proofs(run, data["live"])
        export = data["export"]
        run.bind(export, export["available"])
        run.original(data["live"]["evidence"])
        run.original(export["evidence"])
        resources = assessment(order, export)
        run.fact(resources["snapshot"])
        install = run.cli("plan", files=dict(order=order, **data))
        baseline = install["baseline"]
        equal(baseline["resources"], resources)
        require(not install["offline"] and baseline["live"] == data["live"]["evidence"]
                and baseline["export"] == export["evidence"] and install["order"] == run.scope["order"]
                and install["site"] == fingerprint(run.native.site), "wrong-plan-evidence")
        return dict(plan=install["head"], site=install["site"], after=install["admission_after"]), data
    data = observations(run, order, reply)
    check_observation_time(reply)
    common = {"order": order}
    compare = run.cli("compare", files=dict(common, live=data["live"]))
    resources = run.cli("resources", files=dict(common, export=data["export"]))
    install = run.cli("plan", files=dict(common, **data))
    baseline = install["baseline"]
    equal(dict(baseline["resources"], ok=True, deployment_authorized=False), resources)
    comparison = {k: v for k, v in baseline["comparison"].items()
                  if k not in ("base", "base_left", "base_right")}
    equal(dict(comparison, ok=True, deployment_authorized=False), compare)
    require(not install["offline"] and baseline["live"] == data["live"]["evidence"]
            and baseline["export"] == data["export"]["evidence"]
            and install["order"] == run.scope["order"], "wrong-plan-evidence")
    run.fact(resources["snapshot"])
    return dict(plan=install["head"], probe=install["probe"], after=install["admission_after"]), data


def admission(run, order, request, renewed=False):
    if run.native:
        require(not renewed, "unsupported-native-action")
        proof = run.external("verify-local", request, independent={run.native.actor("build")})
        require(proof.sent <= proof.data["observed_at"] <= proof.at, "stale-flow-observation")
        run.original(proof.data["evidence"])
        run.cli("admission", files=dict(order=order, receipt=proof.data))
        run.scope.update(local_verification=proof.anchor)
        return proof.actor
    dry = run.external("renew-dry-run" if renewed else "dry-run", request, human=True)
    require(dry.sent <= dry.data["observed_at"] <= dry.at, "stale-flow-observation")
    run.bind_rows(dry.data["checks"])
    run.original(dry.data["evidence"])
    run.cli("admission", files=dict(order=order, receipt=dry.data))
    run.scope.update(admission=dry.data["evidence"], probe=request["probe"])
    return dry.actor


def exercise(run, order, suite, independent):
    stopped, previous, operator = None, None, None
    measured, testers, instances = [], set(), {}
    for case in order["cases"]:
        for index, step in enumerate(case["steps"]):
            item = {"case": case["id"], "step": step["id"], "mode": step["mode"]}
            write = step["mode"] == "write"
            while True:
                if stopped:
                    assignment = run.external("resume-read", dict(item, stopped=stopped),
                                              human=True, independent={operator})
                    fields(assignment.data, "instance proof")
                    proof = assignment.data["proof"]
                    run.bind(proof)
                    run.bind_rows(proof["checks"])
                    run.original(proof["evidence"])
                    for check in proof["checks"]:
                        run.original(check["evidence"])
                else:
                    assignment = run.external("assign", item, human=write)
                    fields(assignment.data, "instance")
                instance = assignment.data["instance"]
                # An existing instance may be cited again only as the exact
                # retained receipt. Each new instance needs its own original.
                run.bind(instance)
                name = identifier(instance["id"])
                run.fact(name)
                if name in instances:
                    require(instances[name] == instance, "instance-drift")
                else:
                    run.original(instance["evidence"])
                    instances[name] = instance
                if stopped or (previous is not None and previous != instance["id"]):
                    run.cli("resume", files=dict(order=order, **assignment.data))
                options = {"write-case": case["id"], "write-step": step["id"]} if write else {}
                claim = run.cli("claim", files=dict(order=order, instance=instance), options=options)
                require(all(claim[k] == value for k, value in item.items())
                        and claim["instance"] == instance["id"], "wrong-or-finished-claim")
                run.fact(claim["token"])
                # The executor gets a claim, never the answer from the oracle.
                task = dict(item, instance=claim["instance"], token=claim["token"],
                            executor=suite["executor"], assignment=assignment.anchor)
                result = run.external("measure", task, human=write,
                                      independent=independent | {assignment.actor})
                previous, operator = instance["id"], result.actor
                testers.add(operator)
                run.fact(result.data["actual"], origin=run.application_facts)
                run.original(result.data["evidence"])
                measured.append(result.anchor)
                end = run.cli("finish", files=dict(order=order, result=result.data))
                if end["ok"]:
                    stopped = None
                    break
                stopped = end["stopped"]
                require(not write and stopped["outcome"] in ("failed", "withheld"), "non-replayable")
                # v1 needs proof for the entire unissued suffix of this case.
                # A known failed read needs proof for this step alone.
                if stopped["outcome"] == "withheld":
                    require(all(s["mode"] == "read" for s in case["steps"][index + 1:]), "non-replayable")
    return measured, testers


def validate(run, order, suite, review, measurements):
    measured, testers = measurements
    status = run.cli("status", files={"order": order})
    require(status["completed"] == status["planned"] == len(order["cases"])
            and status["completed_steps"] == sum(len(c["steps"]) for c in order["cases"])
            and not any(status[k] for k in ("stopped", "pending", "next", "conflict", "offline")),
            "incomplete-suite")
    acceptance = dict(order=run.scope["order"], head=run.head)
    run.bind(acceptance, measured)
    proof = run.external("independent-check", {"acceptance": acceptance, "measurements": measured},
                         independent=review.actors | testers)
    data = fields(proof.data, "acceptance measurements checks" + (" model source" if run.native else ""))
    if run.native:
        report, model, _ = review_source(run, review.directory, "validator", data["source"], review.subject,
                                         proof.actor, proof.sent, proof.at)
        require(model == data["model"] == run.native.config["workers"]["validator"]["model"]
                and report["measurements"] == data["measurements"], "wrong-worker-runtime")
    equal(data["acceptance"], acceptance)
    require(data["measurements"] == fingerprint(measured), "wrong-acceptance-receipt")
    checks(run, suite, data["checks"])
    adjudicate(run, order, suite, review, acceptance, proof)


def checks(run, suite, evidence):
    require(type(evidence) is dict and evidence.keys() == suite["requirements"].keys(),
            "incomplete-review-coverage")
    run.bind(evidence, *evidence.values(), origin=run.application_facts)
    for ac, spec in suite["requirements"].items():
        observed = fields(evidence[ac], "positive negative evidence")
        for sign in ("positive", "negative"):
            equal(observed[sign], spec[sign])
        run.original(observed["evidence"])


def adjudicate(run, order, suite, review, acceptance, validation):
    subject, sources, actors, directory, _, after = review
    decision = run.external("adjudicate", {"acceptance": acceptance, "validation": validation.anchor,
                                            "sources": sources}, human=True,
                            independent=actors | {validation.actor})
    anchor = digest(fields(decision.data, "anchor")["anchor"])
    run.original(anchor)
    index = original_document(run, directory / "index.json", anchor)
    equal(index["sources"], sources)
    if run.native:
        equal(index["shared_at"], run.scope["shared_at"])
        equal(index["validator"], validation.data["source"])
    run.original(index["decision"])
    record = original_document(run, directory / "decision.json", index["decision"])
    require(decision.sent <= record["at"] <= decision.at, "review-out-of-order")
    evidence = ReviewEvidence(run.source["tool"], responses=run.responses)
    reviews = check_reviews(directory, anchor, subject, run.scope["round"],
                            checks=suite["requirements"], acceptance=acceptance, started=run.opened,
                            completed=after or validation.sent, renewed=bool(after),
                            evidence=evidence, private_order=bool(run.native))
    run.review_rounds[run.scope["round"]] = evidence
    run.bind(record["reports"], reviews, reviews["models"])
    run.bind(record["evidence"], origin=run.application_facts)
    resolutions = record["resolutions"]
    reserve_review(run, evidence, texts=(item["reason"] for item in resolutions), entries=resolutions)
    opts = dict(run.source, application=str(run.suite_path), reviews=str(directory),
                anchor=anchor, round=run.scope["round"], repo=str(run.repo), state=str(run.v1))
    assure(run, opts, files={"order": order},
           application=dict(subject=subject, reviews=reviews, application_receipt=acceptance))
    run.scope.update(application=run.references["assure"])


def ci_report(run, receipt, trigger, since, previous=None):
    result = fields(receipt.data, "trigger workflow run tested started_at completed_at jobs")
    equal(result["trigger"], trigger)
    require(result["workflow"] == ".github/workflows/ci.yml"
            and identifier(result["run"]) != previous, "wrong-ci-run")
    start, end = result["started_at"], result["completed_at"]
    require(type(start) is type(end) is int and since <= start <= end <= receipt.at, "stale-ci-run")
    tested = commit(result["tested"])
    if trigger["event"] == "push":
        require(tested == trigger["after"], "wrong-ci-revision")
    elif tested != trigger["head"]:
        tree, parents = revision(run.repo, tested)
        require(tree == trigger["tree"] and parents == [trigger["base"], trigger["head"]],
                "wrong-ci-revision")
    jobs = fields(result["jobs"], "backend ae-cli frontend deploy-static")
    run.fact(result["run"])
    run.bind(trigger)
    run.bind_rows(jobs)
    for row in jobs.values():
        fields(row, "run conclusion tested evidence")
        require(row["run"] == result["run"] and row["conclusion"] == "success"
                and row["tested"] == tested, "ci-not-green")
        run.original(row["evidence"])
    return result["run"]


def integrate(run, author):
    scope = run.scope
    source = dict(repository=scope["scm"], base=scope["main"], head=scope["candidate"], tree=scope["tree"])
    integration = "main"
    if run.native:
        c = run.order["control"]
        integration = c["integration"]
        initial = dict(repository=scope["scm"], branch=integration, base=scope["main"],
                       tree=revision(run.repo, scope["main"])[0], protection=c["protection"])
        seeded = run.external("seed-integration", initial)
        equal(seeded.data, initial)
        run.scope.update(seed=seeded.anchor)
        source.update(base_ref=integration, head_ref=c["branch"])
        proposed = dict(source, branch=c["branch"])
        pushed = run.external("push-branch", proposed)
        equal(pushed.data, proposed)
        run.scope.update(push=pushed.anchor)
    pr = run.external("open-pr", source, human=True)
    number = pr.data["number"]
    require(type(number) is int and number > 0, "wrong-flow-pr")
    change = dict(source, number=number)
    equal(pr.data, change)
    pull = dict(event="pull_request", **change)
    ci = run.external("pr-ci", dict(pr=pr.anchor, trigger=pull), independent={author.actor, pr.actor})
    pr_run = ci_report(run, ci, pull, pr.sent)
    merge = run.external("integrate", dict(pr=pr.anchor, ci=ci.anchor, **change), human=True,
                         independent={author.actor, ci.actor})
    landed = fields(merge.data, "change commit method")
    equal(landed["change"], change)
    current = run.external("read-main", {"integration": merge.anchor, "number": number},
                           independent={author.actor, merge.actor})
    equal(current.data, landed)
    tree, parents = revision(run.repo, landed["commit"])
    require(tree == source["tree"] and
            ((landed["method"] == "squash" and parents == [source["base"]]) or
             (landed["method"] == "fast-forward" and landed["commit"] == source["head"])),
            "wrong-integration")
    push = dict(event="push", ref="refs/heads/" + integration, repository=scope["scm"],
                before=source["base"], after=landed["commit"], tree=tree)
    post = run.external("main-ci", dict(main=current.anchor, trigger=push),
                        independent={author.actor, merge.actor})
    ci_report(run, post, push, merge.sent, pr_run)
    run.scope.update(integrated=landed["commit"], main_receipt=current.anchor,
                     pr_ci=ci.anchor, main_ci=post.anchor)
    if run.native:
        run.scope.update(pr=pr.anchor, number=number, merge=merge.anchor)


def previous_release(run, previous, *, received=None):
    """Validate static release identity separately from fresh proof of recoverability."""
    anchor = previous["evidence"]
    old = (original_document(run, run.root / "previous.json", anchor) if received is None
           else decode_original(run, received, anchor))
    fields(old, "version target commit image revision tag configuration")
    require(type(old["version"]) is int and old["version"] == 1
            and all(old[k] == previous[k] for k in ("target", "commit", "image"))
            and identifier(old["revision"]) and platform_tag(old["tag"]) and old["tag"] != run.scope["release"],
            "wrong-rollback-release")
    run.fact(old["revision"])
    run.fact(digest(old["configuration"]), origin=run.application_facts)
    return old


def readiness(run, order, excluded):
    """A real target-child pull and a still usable retained release are separate originals."""
    target, previous = order["target"], order["previous_release"]
    wanted = dict(target=target, node=run.scope["node"], image=order["image"], commit=order["candidate"],
                  probe=run.scope["probe"], admission=run.scope["admission"])
    pull = run.external("verify-pull", wanted, independent=excluded)
    data = fields(pull.data, "subject source pod_uid event runtime observed_at")
    equal(data["subject"], wanted)
    # Pulled also occurs for a cached image. Match the explicit success event
    # and the running child's digest to the same probe and target container.
    event = fields(data["event"], "node pod_uid container result evidence")
    runtime = fields(data["runtime"], "node pod_uid container platform image evidence")
    ref = dict(node=wanted["node"], pod_uid=identifier(data["pod_uid"]), container=target["container"])
    run.fact(ref["pod_uid"])
    require(data["source"] == "target-runtime-pull" and event["result"] == "Successfully pulled"
            and all(item[k] == v for item in (event, runtime) for k, v in ref.items())
            and runtime["platform"] == target["platform"] and runtime["image"] == order["image"]
            and type(data["observed_at"]) is int and pull.sent <= data["observed_at"] <= pull.at,
            "target-pull-required")
    run.bind(wanted, event, runtime)
    run.original(event["evidence"])
    run.original(runtime["evidence"])
    run.stage = "verify-rollback"
    old = previous_release(run, previous)
    rollback = run.external("verify-rollback", {"previous_release": previous},
                            independent=excluded | {pull.actor})
    proof = fields(rollback.data, "release resolved configuration observed_at valid_until "
                                  "registry_evidence restore_evidence")
    equal(proof["release"], old)
    observed, expires = proof["observed_at"], proof["valid_until"]
    require(proof["resolved"] == old["image"] and proof["configuration"] == old["configuration"]
            and type(observed) is type(expires) is int and rollback.sent <= observed <= rollback.at < expires,
            "rollback-unavailable")
    run.original(proof["registry_evidence"])
    run.original(proof["restore_evidence"])
    run.scope.update(pull=pull.anchor, rollback=rollback.anchor, previous_revision=old["revision"])
    return min(expires, data["observed_at"] + MAX_AGE, observed + MAX_AGE), {pull.actor, rollback.actor}


def gate(run, order, expires, initial):
    merge = run.cli("merge", files={"order": order})
    merged = run.v1_tail[-1]
    challenge = digest(merge["challenge"])
    until = min(expires, merged["at"] + MAX_AGE)
    run.fact(challenge)
    reply = run.external("recheck", {"challenge": challenge}, until=until)
    if reply is None:
        return None
    # Reject role collisions before gate. Let v1 consume both originals
    # before considering a renewal for stale or drifting observations.
    observed = observations(run, order, reply)
    result = run.cli("gate", files=dict(order=order, **observed))
    if not result["ok"]:
        verify_expiry(run, order, initial, reply, merged, result["reason"])
        return None
    check_observation_time(reply)
    require(result["review"] == "evidence-consistent" and result["acceptance"]["conflict"] is False,
            "invalid-flow-gate")
    run.scope.update(gate=run.references["gate"])
    return until


def publish(run, author, order, suite, until, excluded):
    # The platform tag and image name the built commit, even on squash-only main.
    expected = dict(tag=run.scope["release"], commit=order["candidate"], image=order["image"],
                    target=order["target"])
    release = run.external("publish", expected, human=True, independent=excluded | {author.actor}, until=until)
    if release is None:
        return None
    revision_id = identifier(release.data["revision"])
    run.fact(revision_id)
    require(revision_id != run.scope["previous_revision"], "wrong-runtime-receipt")
    published = dict(expected, revision=revision_id)
    equal(release.data, published)
    runtime = run.external("read-runtime", {"publication": release.anchor},
                           independent={author.actor, release.actor})
    live = fields(runtime.data, "managed running replicas observed_at")
    equal(live["managed"], published)
    require(type(live["observed_at"]) is int and runtime.sent <= live["observed_at"] <= runtime.at
            and type(live["running"]) is list and type(live["replicas"]) is int
            and len(live["running"]) == live["replicas"] > 0, "incomplete-replicas")
    live_proofs(run, live)
    seen = set()
    for instance in live["running"]:
        fields(instance, "id commit image ready evidence")
        require(identifier(instance["id"]) not in seen and instance["commit"] == order["candidate"]
                and instance["image"] == order["image"] and instance["ready"] == 200,
                "runtime-mismatch")
        seen.add(instance["id"])
        run.fact(instance["id"])
        run.original(instance["evidence"])
    acceptance = run.external("accept", {"publication": release.anchor, "runtime": runtime.anchor},
                              human=True, independent={author.actor, release.actor, runtime.actor})
    data = fields(acceptance.data, "release runtime checks")
    equal(data["release"], published)
    require(data["runtime"] == runtime.anchor, "wrong-runtime-receipt")
    checks(run, suite, data["checks"])
    handoff = dict(publication=release.anchor, runtime=runtime.anchor, acceptance=acceptance.anchor,
                   main=run.scope["main_receipt"], application=run.scope["application"],
                   gate=run.scope["gate"], pr_ci=run.scope["pr_ci"], main_ci=run.scope["main_ci"],
                   pull=run.scope["pull"], rollback=run.scope["rollback"])
    closure = run.external("close", handoff, human=True, independent={author.actor, release.actor})
    equal(closure.data, handoff)
    run.stage = "closed"
    return dict(result="test-complete" if run.scope["lane"] == "test" else "handoffs-verified",
                receipts=dict(handoff, close=closure.anchor), candidate=order["candidate"],
                integrated=run.scope["integrated"], image=order["image"])


def starting_observation(run, intent):
    if not run.native:
        return run.order["before"]
    args = dict(local=run.order["control"]["local"], target=intent["target"],
                previous_release=intent["previous_release"], required=run.native.site["capacity"])
    public = run.order["lane"] == "public-rehearsal"
    if public:
        args["baseline"] = run.native.baseline
    check = run.external("preflight", args)
    proof = fields(check.data, "local target observed_at available isolated vacant" + (" baseline" if public else ""))
    if public:
        equal(proof["baseline"], args["baseline"])
    from .local_acceptance import capacity
    capacity(args["required"], proof["available"])
    run.bind(proof["available"])
    require(proof["local"] == args["local"] and proof["target"] == args["target"]
            and proof["isolated"] is proof["vacant"] is True
            and type(proof["observed_at"]) is int and check.sent <= proof["observed_at"] <= check.at,
            "unsafe-local-environment")
    result = run.external("provision", dict(args, preflight=check.anchor),
                          independent={check.actor}, until=proof["observed_at"] + MAX_AGE)
    require(result is not None, "expired-local-preflight")
    observed = fields(result.data, "local target observed_at before environment fixture" +
                      (" comparison" if public else ""))
    require(observed["local"] == args["local"] and observed["target"] == args["target"]
            and type(observed["observed_at"]) is int and result.sent <= observed["observed_at"] <= result.at
            and observed["before"]["observed_at"] == observed["observed_at"], "wrong-local-environment")
    environment, fixture = digest(observed["environment"]), digest(observed["fixture"])
    require(environment != fixture, "wrong-local-environment")
    run.fact(environment, fixture, origin=run.application_facts)
    run.scope.update(provision=result.anchor, site=run.native.site, environment=environment, fixture=fixture)
    if public:
        from .public_baseline import compare
        expected = {k: args["baseline"][k] for k in ("commit", "image")}
        before = observed["before"]
        require(before["managed"] == expected and before["running"]
                and all(all(row[k] == v for k, v in expected.items()) for row in before["running"]),
                "wrong-red-runtime")
        compare(run, observed)
    return observed["before"]


def deliver(run):
    intent = run.order["intent"]
    run.fact(*tool_material(read(CRITERIA), frames=True), origin=run.tool_facts)
    run.fact(*(reserved(intent) - set(source_evidence(intent))))
    run.fact(intent["previous_release"]["image"], origin=run.application_facts)
    run.bind(intent, intent["target"], intent["previous_release"])
    run.original(intent["previous_release"]["evidence"])
    if run.previous_at_open:
        previous_release(run, intent["previous_release"])
    else:
        run.receive_previous()
    before = starting_observation(run, intent)
    live_proofs(run, before)
    run.original(before["evidence"])
    start = run.cli("start", files={"order": intent, "live": before})
    run.scope.update(start=start["head"])
    assure(run, dict(run.source, offline=True))
    author = implementation(run)
    review = reviews(run, author)
    while run.native and run.findings:
        # No build, business write or PR yet. Keep the old candidate, raw
        # reports and suite immutable. The same v1 start covers each revision.
        require(run.scope["attempt"] < run.order["control"]["repairs"], "repair-budget-exhausted")
        run.scope["attempt"] += 1
        repair = dict(previous=run.scope["candidate"], tree=run.scope["tree"],
                      round=run.scope["round"], findings=run.findings)
        author = implementation(run, repair)
        for key in ("round", "suite", "shared_at"):
            del run.scope[key]
        review = reviews(run, author)
    order, suite, excluded = build(run, author, review.raw)
    request, initial = plan(run, order)
    excluded.add(admission(run, order, request))
    measurements = exercise(run, order, suite, review.actors)
    validate(run, order, suite, review, measurements)
    integrate(run, author)
    if run.native:
        from .promotion import finish_private
        return finish_private(run, order, suite, excluded | review.actors)
    while True:
        expires, observers = readiness(run, order, excluded)
        until = gate(run, order, expires, initial)
        if until:
            result = publish(run, author, order, suite, until, observers)
            if result:
                return result
        # Keep the order and all measured actions. Renew the authorization
        # window with a new admission, two new reviews and another real assure.
        run.scope.pop("gate", None)
        excluded.add(admission(run, order, dict(request, after=run.at), renewed=True))
        review = reviews(run, author, review, after=run.at)
        validate(run, order, suite, review, measurements)
