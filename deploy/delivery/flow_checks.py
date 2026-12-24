"""Meaning of a successful child process, independent of its exit code."""
from .acceptance import Progress
from .assurance import CRITERIA
from .common import (MAX_AGE, canonical, digest, envelope, envelope_fields, fields, fingerprint, read,
                     require, response_bytes)
from .experiments import MUTATIONS
from .journal import locked
from .resources import assessment, resource_records


def equal(observed, expected):
    require(canonical(observed) == canonical(expected), "inconsistent-flow-result")


def verify_assurance(run, result, application=None):
    """Check the measured matrix, including the exact mutation targets, for both runs."""
    spec = read(CRITERIA)
    subject = dict(run.source, version=1, scope="tool")
    trials = fields(result["trials"], "scope controls killed binding")
    controls, killed = trials["controls"], trials["killed"]
    require(type(controls) is type(killed) is dict and trials["scope"] == "tool"
            and trials["binding"] == fingerprint([subject, controls, killed])
            and controls.keys() == spec["probe"]["cases"].keys() | spec["views"]["cases"].keys()
            and killed.keys() == MUTATIONS.keys(), "incomplete-flow-trials")
    for name, targets in spec["mutations"].items():
        require(type(killed[name]) is dict and killed[name].keys() == targets.keys(),
                "incomplete-flow-trials")
        for case in targets:
            observed, baseline = killed[name][case], controls[case]
            key = MUTATIONS[name].assertion
            require(observed["input"] == baseline["input"] and observed["coverage"]["hits"] > 0
                    and observed["coverage"]["source"] != baseline["coverage"]["source"]
                    and canonical(observed["actual"][key]) != canonical(baseline["actual"][key]),
                    "mutant-survived")
    expected = dict(subject=subject, tool_source=subject, application_receipt=None,
                    quality="offline-only", reviews={"status": "not-checked"},
                    tool_requirements=spec["requirements"], trials=trials,
                    issuer_authenticated=False, application_executed=False)
    if application:
        expected.update(application, quality=("private-colima-evidence-consistent" if run.native
                                               else "evidence-consistent"))
    equal(result, dict(expected, ok=True, deployment_authorized=False))


def verify_resources(run, files, result, *, replay):
    order, export = files["order"], files["export"]
    if not replay:
        envelope(export, order, "limits quotas", order["start"])
    report, applied = assessment(order, export)
    equal(result, dict(report, ok=True, deployment_authorized=False))
    run.bind(*resource_records(report))
    if applied:
        run.bind(applied, *applied)


def verify_expiry(run, order, initial, reply, merged, reason):
    """A v1 time rejection alone does not distinguish stale from invalid."""
    consume, rejected = run.v1_tail
    challenge, since, now = merged["data"]["challenge"], merged["at"], rejected["at"]
    require(merged["action"] == "merge" and consume["action"] == "consume" and rejected["action"] == "rejected"
            and consume["previous"] == fingerprint(merged) and rejected["previous"] == fingerprint(consume)
            and consume["data"]["challenge"] == rejected["data"]["challenge"] == challenge
            and rejected["data"]["reason"] == reason and since <= reply.sent <= reply.at <= consume["at"] <= now
            and now <= run.at and all(consume["data"][k] == v["evidence"] for k, v in reply.data.items()),
            "unexpected-v1-event")
    # Use the original receipt and gate clocks on replay. An invalid second
    # input cannot be hidden behind expiry of the first or of the challenge.
    times = [doc["observed_at"] for doc in reply.data.values()]
    after = max(doc["observed_at"] for doc in initial.values()) + 1
    oldest = now - MAX_AGE
    # A recent observation from before this call was never in scope.
    require(all(type(t) is int and 0 < t <= reply.at and (t < oldest or t >= max(after, reply.sent))
                for t in times), reason)
    require(since < oldest if reason == "expired-challenge" else min(times) < oldest, reason)
    live = fields(reply.data["live"], envelope_fields("managed replicas running build"))
    export = fields(reply.data["export"], envelope_fields("limits quotas"))
    for item in (live, export):
        require(item["target"] == order["target"], "wrong-target")
        require(item["challenge"] == challenge, "wrong-challenge")

    def deployment(record):
        return canonical([record["managed"], record["build"], record["replicas"],
                          sorted(record["running"], key=canonical)])

    # Preserve v1's unordered inventory and its effective quota/limit rules.
    require(deployment(live) == deployment(initial["live"]), "release-drift")
    require(assessment(order, export)[0] == assessment(order, initial["export"])[0], "resource-drift")


def verify_v1(run, command, files, result, before):
    """Cross-check the state on disk while the flow still owns the order."""
    order = files["order"]
    if command == "compare":
        require(result["commit_graph"] == result["snapshots"] == "complete"
                and result["covered"] is True and result["left"] == 0
                and result["source_checked"] is True and result["order"] == fingerprint(order)
                and result["image"] == order["image"] and result["candidate"] == order["candidate"]
                and result["repo"] == run.checkout, "inconsistent-flow-result")
        return
    with locked(run.v1) as log:
        require(log.head == result["head"] and log.events[-1]["action"] != "conflict",
                "v1-head-changed")
        local = run.native and command != "start"
        actions = {"status": [], "plan": ["consume", "plan"],
                   "admission": ["colima-ready"] if local else ["admission-submitted", "admission"],
                   "gate": ["consume", "verified" if result["ok"] else "rejected"]}.get(command, [command])
        if actions:
            tail = log.events[-len(actions):]
            require([e["action"] for e in tail] == actions
                    and (command == "start" or tail[0]["previous"] == before), "unexpected-v1-event")
        else:
            require(before == log.head, "unexpected-v1-event")
        last = log.events[-1]
        if command == "start":
            require(len(log.events) == 1 and last["action"] == "start", "invalid-start")
            comparison = last["data"]["comparison"]
            live = files["live"]
            require(comparison["repo"] == run.checkout and comparison["order"] == fingerprint(order)
                    and comparison["base"] == order["base"] and comparison["source_checked"] is True
                    and comparison["target"] == fingerprint(order["target"])
                    and comparison["previous_release"] == fingerprint(order["previous_release"])
                    and comparison["live"] == live["managed"]["commit"]
                    and comparison["managed_image"] == live["managed"]["image"]
                    and comparison["inventory"] == fingerprint(sorted(item["id"] for item in live["running"]))
                    and last["data"]["evidence"] == live["evidence"]
                    and last["data"]["observed_at"] == live["observed_at"]
                    and comparison["commit_graph"] == comparison["snapshots"] == "complete"
                    and comparison["covered"] is True and comparison["left"] == 0, "invalid-start")
            expected = dict(comparison=comparison, stage="development-only", head=log.head)
        else:
            if local:
                from .local_acceptance import LocalProgress
                progress = LocalProgress(order, log)
            else:
                progress = Progress(order, log)
            require(not progress.conflict and progress.baseline is not None, "receipt-conflict")
            if command == "gate" and not result["ok"]:
                require(last["data"]["reason"] == result["reason"]
                        and progress.challenge is None and progress.attempt is None,
                        "unexpected-v1-event")
                equal(result, dict(head=log.head, reason=last["data"]["reason"], ok=False,
                                   deployment_authorized=False))
                return
            expected = dict(progress.summary(), head=log.head)
            if command == "status":
                current = (progress.current() if progress.position < len(progress.steps)
                           and not progress.pending and not progress.stop else None)
                expected.update(pending=progress.pending, stopped=progress.stop, next=current)
            if command == "plan":
                expected = dict(order=progress.binding, head=log.head, baseline=progress.baseline,
                                rejected_plans=0, admission_after=progress.admission_after,
                                **(dict(site=fingerprint(order["colima"])) if local
                                   else dict(probe=fingerprint(order["probe"]), projections_frozen=True)),
                                planned=len(order["cases"]), offline=False)
            elif command == "claim":
                expected = dict(progress.pending, head=log.head)
                equal(last["data"]["instance"], files["instance"])
            elif command == "finish":
                equal(last["data"], files["result"])
                if progress.stop:
                    expected.update(reason="step-stopped", stopped=progress.stop)
            elif command == "admission":
                equal(last["data"], files["receipt"])
            elif command == "resume":
                equal(last["data"], dict(instance=files["instance"], proof=files.get("proof")))
            elif command == "merge":
                expected.update(challenge=digest(progress.challenge))
            elif command == "gate":
                live, export = files["live"], files["export"]
                verified = dict(progress.baseline, live=live["evidence"], export=export["evidence"],
                                observed_at=max(live["observed_at"], export["observed_at"]))
                expected = dict(head=log.head, acceptance=progress.summary(), observations=verified,
                                review="evidence-consistent")
            progress.check_evidence()
        require(response_bytes(expected, "reason" not in expected) == canonical(result) + b"\n",
                "inconsistent-flow-result")
