"""Only synthetic peers. No model, registry, remote, account, or deployment capability."""
import copy
import os
import selectors
import socket
import subprocess
import time
import unittest
import zipfile
from contextlib import ExitStack

import test_delivery_assurance as assurance
from delivery_support import Sandbox, sha, step
from delivery.common import PLATFORMS, canonical, decode, fingerprint, sha256, tool_version
from delivery.journal import locked
from delivery.peers import session
from test_delivery_peers import example


def line(data):
    return canonical(data) + b"\n"


def put(path, value):
    path.write_bytes(line(value))
    path.chmod(0o600)
    return sha256(path.read_bytes())


class LocalChain(unittest.TestCase):
    def setUp(self):
        self.tools = assurance.AssuranceCLI()
        self.app = app = Sandbox()
        for box in (self.tools, app):
            self.addCleanup(box.doCleanups)
            box.setUp()
        self.root = app.root / "sample"
        self.root.mkdir(mode=0o700)
        self.state = self.root / "state"
        main = app.candidate
        app.git("checkout", "-q", "--detach", app.base)
        previous = app.commit("previous")
        tree = app.git("rev-parse", main + "^{tree}")
        self.base = app.git("commit-tree", tree, "-p", main, "-p", previous, "-m", "continuation")
        app.git("checkout", "-q", "--detach", self.base)
        app.previous["commit"] = previous
        app.live["managed"]["commit"] = app.live["running"][0]["commit"] = previous
        self.old = dict(version=1, target=app.previous["target"], commit=previous, image=app.previous["image"],
                        revision="prior", tag="v1.0.0-preview.0", configuration=sha("restore configuration"))
        app.previous["evidence"] = put(self.root / "previous.json", self.old)
        source = {k: self.tools.subject[k] for k in ("commit", "tree", "criteria", "tool")}
        intent = dict(version=1, tool=source["tool"], target=app.o["target"], base=self.base,
                      previous_release=app.previous)
        before = {k: v for k, v in app.live.items() if k != "build"}
        self.manifest = dict(version=1, id="isolated", source=source, intent=intent, main=main,
                             workspace=sha256(os.fsencode(self.root)), authority=sha("approver"),
                             scm="example/project", node="original-node",
                             release="v1.0.0-preview.1", lane="test", before=before)
        self.order = self.root / "flow.json"
        self.anchor = put(self.order, self.manifest)
        self.requests, self.calls, self.results, self.measured = [], [], {}, []
        self.docs = example(dict(source, version=1, scope="application"))
        self.pause = self.approval = self.drop = self.alter = None
        self.lookups = []
        self.expectation, self.observations, self.with_finding = "owner access", {}, False
        self.procedures = {}
        self.owner_expect = 200
        self.instance = "first"
        self.writes = 0
        self.renewal = None

    def events(self, which="flow"):
        with locked(self.state / which) as log:
            return log.events

    def invoke(self, *args, connected=False, code=0, encode=None, before_reply=None):
        cmd = [self.tools.exe, "flow", "--order", self.order, "--anchor", self.anchor,
               "--repo", self.app.repo, "--state", self.state, *args]
        if "--timeout" not in args:
            cmd.extend(("--timeout", "600"))
        with ExitStack() as stack:
            channels, inherited, peers = {}, [], {}
            if connected:
                selector = stack.enter_context(selectors.DefaultSelector())
                for ent in ("authority", "adapter"):
                    local, peer = socket.socketpair()
                    stack.enter_context(peer)
                    inherited.append(local)
                    stack.callback(local.close)
                    cmd += ["--" + ent + "-fd", str(local.fileno())]
                    peers[ent] = peer
                    channels[peer] = stack.enter_context(peer.makefile("rb"))
                    selector.register(peer, selectors.EVENT_READ, ent)
            process = stack.enter_context(subprocess.Popen(
                cmd, cwd=self.root, env=self.app.env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=[s.fileno() for s in inherited]))
            try:
                for sock in inherited:
                    sock.close()
                dirty = None
                while channels:
                    ready = selector.select(timeout=620)
                    self.assertTrue(ready, "delivery exceeded test budget")
                    for key, _ in ready:
                        peer = key.fileobj
                        if dirty is None:
                            raw = channels[peer].readline()
                        else:
                            # After injection neither channel may send another byte.
                            # Linux can reset the sender when flow closes with unread data.
                            try:
                                raw = channels[peer].read(1)
                            except ConnectionResetError:
                                if peer is not dirty:
                                    raise
                                raw = b""
                            self.assertEqual(raw, b"", "request after unsolicited frame")
                        if not raw:
                            selector.unregister(peer)
                            del channels[peer]
                            continue
                        msg = decode(raw)
                        self.assertEqual(raw, line(msg))
                        response = self.peer(key.data, msg)
                        if before_reply:
                            dirty = before_reply(msg, peers)
                        if response is None:
                            peer.shutdown(socket.SHUT_WR)
                        else:
                            peer.sendall(encode(msg, response) if encode else line(response))
                stdout, stderr = process.communicate(timeout=620)
            except BaseException:
                process.kill()
                process.communicate()
                raise
            self.assertEqual(stderr, b"")
            result = decode(stdout)
            self.assertIs(result["deployment_authorized"], False)
            self.assertEqual(process.returncode, code, (self.calls, result))
            self.assertIs(result["ok"], code == 0)
            return result

    def actor(self, action):
        role = {"implement": "implementation", "review-first": "first", "review-second": "second"}
        if action in role:
            return fingerprint(session(self.docs["index"]["sources"][role[action]]["session"]))
        return sha("actor-" + action)

    def permit(self, request):
        key, now = fingerprint(request), int(time.time())
        return dict(request=key, actor=self.actor(request["action"]), issuer=sha("approver"), decision="authorize",
                    method="fixture", issued_at=now, expires_at=now + 180, evidence=sha("permit-" + key))

    def peer(self, kind, msg):
        if msg["op"] == "original":
            self.assertEqual(kind, "adapter")
            self.lookups.append(msg["request"])
            return self.results[msg["request"]]
        if msg["op"] == "seal":
            self.assertEqual(kind, "authority")
            self.assertEqual(set(msg), {"op", "approval", "request"})
            record = self.results[msg["request"]]
            self.assertEqual(record["approval"], msg["approval"])
            if self.drop == self.calls[-1] or (self.drop == "write" and self.writes == 1):
                return None
            return {"request": msg["request"], "anchor": sha256(line(record))}
        request = msg["request"]
        action, key = request["action"], fingerprint(request)
        self.assertEqual(request["scope"]["lane"], "test")
        if msg["op"] == "authorize":
            self.assertEqual(kind, "authority")
            self.requests.append(copy.deepcopy(request))
            if self.pause == action:
                return {"waiting": key}
            self.approval = self.permit(request)
            return self.approval
        self.assertEqual((kind, msg["op"]), ("adapter", "perform"))
        self.assertEqual(msg["approval"], self.approval)
        self.assertNotIn(key, self.results)
        self.calls.append(action)
        started = int(time.time())
        payload = self.perform(action, request["scope"], request["arguments"])
        record = dict(request=key, approval=sha256(line(self.approval)), data=payload,
                      actor=self.actor(action), started_at=started, at=int(time.time()), evidence=sha("proof-" + key),
                      outcome="done")
        if self.alter:
            self.alter(action, record)
        self.results[key] = record
        if action == "measure":
            self.measured.append(sha256(line(record)))
        if self.drop == "reply-" + action:
            return None
        return record

    def original(self, role, stamp):
        src = self.docs["index"]["sources"][role]
        src.update(opened_at=stamp, sealed_at=stamp)
        report = self.docs[role + ".report"]
        report.update(at=stamp, subject=self.subject)
        if role != "implementation":
            findings = report["findings"] if self.with_finding and role == "first" else []
            report.update(round=self.round, findings=findings, checks={"visibility": {
                "result": "finding" if findings else "clear", "check": self.procedures.get(role, "verify " + role),
                "observed": self.observations.get(role, "observation " + role)}})
            if self.renewal:
                report.update(acceptance=self.renewal)
        for kind, key in (("report", "report"), ("done", "receipt")):
            src[key] = put(self.reviews / (role + "." + kind + ".json"), self.docs[role + "." + kind])
        return src

    def artifact(self, build):
        """Build bytes from the selected Git object, then inspect them independently."""
        images = {}
        for platform in PLATFORMS:
            path = self.root / platform.split("/")[1]
            if build:
                with zipfile.ZipFile(path, "x") as z:
                    z.writestr(zipfile.ZipInfo("policy"), self.app.git("show", self.commit + ":policy"))
                    z.writestr(zipfile.ZipInfo("platform"), platform)
            with zipfile.ZipFile(path) as z:
                self.assertEqual(z.read("platform").decode(), platform)
                self.assertEqual(z.read("policy").decode(), self.app.git("show", self.commit + ":policy"))
            images[platform] = sha256(path.read_bytes())
        return dict(repository=self.app.o["target"]["repository"], commit=self.commit, tree=self.tree,
                    build=fingerprint([self.commit, images]), index=fingerprint(images), images=images)

    def perform(self, action, scope, args):
        app, o = self.app, self.app.o
        now = int(time.time())
        if action == "implement":
            self.assertIn("start", scope)
            self.assertNotIn("candidate", scope)
            (app.repo / "policy").write_bytes(canonical({"owner": 200, "guest": 403}))
            app.git("add", "policy")
            self.commit = app.commit("application")
            self.tree = app.git("rev-parse", self.commit + "^{tree}")
            return dict(commit=self.commit, tree=self.tree, **{
                k: self.docs["implementation.report"][k] for k in ("session", "taskId", "dispatchId")})
        if action == "freeze":
            self.round = sha("round " + scope["start"])
            self.reviews = self.root / ("reviews-" + self.round[7:])
            self.reviews.mkdir(mode=0o700)
            cases = [{"id": "self +/=, view", "steps": [step("owner", self.owner_expect)]},
                     {"id": "other", "steps": [step("guest", 403, "write")]}]
            self.requirements = {"visibility": {"expect": self.expectation,
                                                "positive": [cases[0]["id"]], "negative": ["other"]}}
            suite = dict(version=1, commit=self.commit, tree=self.tree, executor=sha("reader"),
                         requirements=self.requirements, cases=cases, start=scope["start"])
            digest = put(self.root / "suite.json", suite)
            self.subject = dict(version=1, scope="application", commit=self.commit,
                                tree=self.tree, criteria=digest, tool=o["tool"])
            o.update(start=scope["start"], previous_release=app.previous, suite=digest, cases=cases,
                     candidate=self.commit)
            return dict(suite=digest, round=self.round, implementation=self.original("implementation", now))
        if action == "renew-round":
            self.renewal = args["acceptance"]
            self.round = sha("another " + self.renewal["head"])
            self.reviews = self.root / ("reviews-" + self.round[7:])
            self.reviews.mkdir(mode=0o700)
            self.docs = example(self.subject, review_offset=10)
            first = next(record["data"]["implementation"] for record in self.results.values()
                         if "implementation" in record["data"])
            self.renewed_at = now
            return dict(suite=o["suite"], round=self.round,
                        implementation=self.original("implementation", first["sealed_at"]))
        if action in ("review-first", "review-second"):
            self.assertEqual(set(args), {"subject", "freeze"})
            self.assertEqual(args["subject"], self.subject)
            opened = app.observe_after(self.renewed_at if self.renewal else
                                       self.docs["index"]["sources"]["implementation"]["sealed_at"])
            return {"source": self.original(action.split("-")[1], opened)}
        if action == "build":
            return self.artifact(True)
        if action == "inspect-artifact":
            artifact = self.artifact(False)
            mapping = {k: v for k, v in artifact.items() if k != "tree"}
            mapping.update(evidence=sha("registry-original"))
            o.update(image=mapping["images"][o["target"]["platform"]],
                     distribution=dict(acceptance_platform="linux/amd64", mapping=mapping))
            o["probe"]["spec"]["containers"][0]["image"] = mapping["repository"] + "@" + o["image"]
            app.live["build"].update(image=o["image"], commit=self.commit, mapping=mapping)
            app.binding = fingerprint(o)
            return {"artifact": artifact, "order": o}
        if action in ("observe", "recheck"):
            pair = dict(live=copy.deepcopy(app.live), export=copy.deepcopy(app.x))
            for key, doc in pair.items():
                doc.update(observed_at=now, challenge=args["challenge"], evidence=sha(action + key + self.round))
            return pair
        if action in ("dry-run", "renew-dry-run"):
            return dict(source="approved-server-dry-run", order=app.binding, target=fingerprint(o["target"]),
                        plan=args["plan"], probe=args["probe"], image=o["image"], dryRun="All", status=201,
                        observed_at=app.observe_after(args["after"]), evidence=sha(action),
                        checks={k: {"verified": True, "actual": v} for k, v in o["admission"].items()})
        if action == "resume-read":
            self.instance = "second"
            proof = app.approval(args["stopped"], self.instance, o["cases"][0]["steps"])
            return dict(instance=app.instance(self.instance), proof=proof)
        if action == "assign":
            return dict(instance=app.instance(self.instance))
        if action == "measure":
            self.assertNotIn("expect", args)
            result = {k: args[k] for k in ("case", "step", "instance", "token")}
            actual, outcome = None, "withheld"
            if self.instance == "second":
                with zipfile.ZipFile(self.root / "amd64") as artifact:
                    actual, outcome = decode(artifact.read("policy"))[args["step"]], "observed"
                if args["mode"] == "write":
                    with (self.root / "issued").open("xb") as f:
                        f.write(line(result))
                    self.writes += 1
            return dict(result, actual=actual, outcome=outcome, evidence=sha(args["token"]))
        if action == "independent-check":
            self.assertEqual(self.measured, args["measurements"])
            self.assertEqual(self.writes, 1)
            return dict(acceptance=args["acceptance"], measurements=fingerprint(self.measured),
                        checks=self.checks(action))
        if action == "adjudicate":
            index = self.docs["index"]
            when = app.observe_after(max(src["sealed_at"] for src in index["sources"].values()))
            verdict = self.docs["decision"]
            resolutions = verdict["resolutions"] if self.with_finding else []
            for resolution in resolutions:
                resolution["rechecked_at"] = when
            verdict.update(subject=self.subject, round=self.round, at=when, resolutions=resolutions,
                           acceptance=args["acceptance"],
                           reports={k: src["report"] for k, src in index["sources"].items()})
            index.update(subject=self.subject, round=self.round, shared_at=when,
                         decision=put(self.reviews / "decision.json", verdict))
            return dict(anchor=put(self.reviews / "index.json", index))
        if action == "open-pr":
            self.change = dict(args, number=1)
            return self.change
        if action in ("pr-ci", "main-ci"):
            tested = (app.git("commit-tree", self.tree, "-p", self.change["base"], "-p", self.commit,
                              "-m", "test PR") if action == "pr-ci" else self.squash)
            run = "sample-" + action
            return dict(trigger=args["trigger"], workflow=".github/workflows/ci.yml", run=run,
                        started_at=now, completed_at=now, tested=tested,
                        jobs={name: dict(run=run, conclusion="success", tested=tested, evidence=sha(run + name))
                              for name in ("backend", "ae-cli", "frontend", "deploy-static")})
        if action == "integrate":
            self.squash = app.git("commit-tree", self.tree, "-p", self.change["base"], "-m", "integrate")
            return dict(change=self.change, method="squash", commit=self.squash)
        if action == "read-main":
            return dict(change=self.change, method="squash", commit=self.squash)
        if action == "verify-pull":
            raw = (self.root / "arm64").read_bytes()
            ref = dict(node="original-node", pod_uid="sample-probe", container="main")
            event = dict(ref, result="Successfully pulled", evidence=sha("pulled-" + self.round))
            runtime = dict(ref, platform="linux/arm64", image=sha256(raw), evidence=sha("pod-" + self.round))
            return dict(subject=args, source="target-runtime-pull", pod_uid=ref["pod_uid"],
                        observed_at=now, event=event, runtime=runtime)
        if action == "verify-rollback":
            return dict(release=self.old, resolved=self.old["image"], configuration=self.old["configuration"],
                        observed_at=now, valid_until=now + 240, registry_evidence=sha("old-child" + self.round),
                        restore_evidence=sha("old-configuration" + self.round))
        if action == "publish":
            self.release = dict(args, revision="sample-revision")
            return self.release
        if action == "read-runtime":
            with zipfile.ZipFile(self.root / "arm64") as z:
                self.assertEqual(z.read("platform").decode(), "linux/arm64")
            image = sha256((self.root / "arm64").read_bytes())
            return dict(managed=self.release, observed_at=now, replicas=1, running=[
                dict(id="new", commit=self.commit, image=image, ready=200, evidence=sha("runtime"))])
        if action == "accept":
            with zipfile.ZipFile(self.root / "arm64") as z:
                self.assertEqual(decode(z.read("policy")), {"owner": 200, "guest": 403})
            return dict(release=self.release, runtime=args["runtime"], checks=self.checks(action))
        self.assertEqual(action, "close")
        return args

    def checks(self, action):
        return {"visibility": dict(positive=["self +/=, view"], negative=["other"],
                                   evidence=sha("check-" + action + self.round))}

    def test_full_chain(self):
        result = self.invoke(connected=True)
        self.assertEqual(result["result"], "test-complete")
        self.assertEqual((result["candidate"], result["integrated"]), (self.commit, self.squash))
        self.assertNotEqual(self.squash, self.commit)
        self.assertEqual(self.writes, 1)
        self.assertEqual([e["action"] for e in self.events("v1")], [
            "start", "consume", "plan", "admission-submitted", "admission",
            "claim", "finish", "resume", "claim", "finish", "claim", "finish",
            "merge", "consume", "verified"])
        assurances = [e["data"]["response"] for e in self.events()
                      if e["action"] == "returned" and "trials" in e["data"]["response"]]
        self.assertEqual([r["subject"]["scope"] for r in assurances], ["tool", "application"])
        for assurance_result in assurances:
            trials = assurance_result["trials"]
            self.assertEqual((len(trials["controls"]), len(trials["killed"]),
                              sum(map(len, trials["killed"].values()))), (27, 7, 11))
        self.assertEqual(self.calls, [
            "implement", "freeze", "review-first", "review-second", "build", "inspect-artifact",
            "observe", "dry-run", "assign", "measure", "resume-read", "measure", "assign", "measure",
            "independent-check", "adjudicate", "open-pr", "pr-ci", "integrate", "read-main", "main-ci",
            "verify-pull", "verify-rollback",
            "recheck", "publish", "read-runtime", "accept", "close"])
        previous = self.events()
        again = self.invoke("--head", result["head"], connected=True)
        self.assertEqual(again, dict(result, steps=0))
        self.assertEqual(previous, self.events())
        # An independently anchored late contradiction is sticky, including after close.
        old = self.results[fingerprint(self.requests[-1])]
        self.assertEqual(self.submit(result, old)["reason"], "duplicate-receipt")
        contradiction = self.submit(result, dict(old, outcome="unknown"))
        self.assertEqual(contradiction["reason"], "receipt-conflict")
        self.assertEqual(self.invoke("--status", code=1)["reason"], "receipt-conflict")
        self.assertEqual(self.calls.count("publish"), 1)

    def submit(self, cursor, data, **kwargs):
        path = self.root / "record.json"
        seal = put(path, data)
        return self.invoke("--head", cursor["head"], "--record", path, "--seal", seal,
                           code=1, **kwargs)

    def test_misdirected_files_cannot_consume_the_pending_original(self):
        def implement():
            cursor = self.invoke(code=1)
            request = cursor["request"]
            self.approval = self.permit(request)
            sent = self.submit(cursor, self.approval)
            self.assertEqual((sent["stage"], sent["pending"]), ("implement", "original"))
            return sent, self.peer("adapter", dict(op="perform", request=request, approval=self.approval))

        donor, other = implement()
        # A second real order on the very same application and with the same actor.
        self.root = self.app.root / "second"
        self.root.mkdir(mode=0o700)
        self.order, self.state = self.root / "flow.json", self.root / "state"
        self.manifest.update(id="second", workspace=sha256(os.fsencode(self.root)))
        self.anchor = put(self.order, self.manifest)
        put(self.root / "previous.json", self.old)
        sent, own = implement()
        self.assertEqual(donor["request"]["scope"]["repo"], sent["request"]["scope"]["repo"])
        self.assertEqual(other["actor"], own["actor"])
        self.assertNotEqual(other["request"], own["request"])
        before = self.events()
        for name, wrong, reason in (
                ("cross-file", other, "wrong-flow-receipt"),
                ("misdirected-file", dict(own, actor=sha("another")), "wrong-flow-receipt"),
                ("other-approval", dict(own, approval=other["approval"]), "wrong-flow-receipt"),
                ("repeated-approval", self.approval, "invalid-fields")):
            with self.subTest(name=name):
                rejected = self.submit(sent, wrong)
                self.assertEqual((rejected["reason"], rejected["head"]), (reason, sent["head"]))
                status = self.invoke("--status")
                self.assertEqual((status["pending"], status["request_hash"]), ("original", own["request"]))
                self.assertEqual(self.events(), before)
        correct = self.submit(sent, own)
        self.assertEqual((correct["stage"], correct["reason"]), ("freeze", "approval-required"))
        self.pause = "freeze"
        resumed = self.invoke("--head", correct["head"], connected=True, code=1)
        self.assertEqual((resumed["stage"], resumed["head"]), ("freeze", correct["head"]))
        self.assertEqual(self.calls, ["implement", "implement"])
        self.assertEqual([e["data"] for e in self.events() if e["action"] == "received"], [own])
        # A result for the right action is binding even when its outcome is unknown.
        self.approval = self.permit(correct["request"])
        sent = self.submit(correct, self.approval)
        reply = self.peer("adapter", dict(op="perform", request=correct["request"], approval=self.approval))
        unknown = self.submit(sent, dict(reply, outcome="unknown"))
        self.assertEqual((unknown["reason"], self.events()[-1]["action"]), ("unknown-action-result", "received"))
        self.assertEqual(self.submit(unknown, reply)["reason"], "receipt-conflict")
        self.assertEqual(self.invoke("--status", code=1)["reason"], "receipt-conflict")
        self.assertEqual(self.calls.count("freeze"), 1)

    def delayed_reply(self, stage, old, *args):
        def delay(msg, peers):
            if msg["op"] == "authorize" and msg["request"]["action"] == stage:
                last = self.results[next(reversed(self.results))]
                peers["adapter"].sendall(line(last) if old else b"\n")
                return peers["adapter"]

        stopped = self.invoke(*args, connected=True, code=1, before_reply=delay)
        self.assertEqual((stopped["stage"], stopped["reason"], stopped["pending"]),
                         (stage, "invalid-flow-frame", "approval"))
        self.assertEqual(self.events()[-1]["action"], "request")
        self.assertNotIn(stage, self.calls)
        self.assertNotIn(stopped["request_hash"], self.results)
        self.assertEqual(self.invoke("--status")["head"], stopped["head"])
        return stopped

    def test_delayed_executor_frames_stop_before_freeze_and_publication(self):
        first = self.delayed_reply("freeze", False)
        last = self.delayed_reply("publish", True, "--head", first["head"])
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.invoke("--head", last["head"], connected=True)["result"], "test-complete")
        for pending in (first, last):
            self.assertEqual(self.requests.count(pending["request"]), 2)
            self.assertEqual(self.calls.count(pending["stage"]), 1)
        self.assertEqual(self.lookups, [])

    def test_dirty_seal_channel_preserves_the_seen_original(self):
        def delay(msg, peers):
            if msg["op"] == "perform":
                peers["authority"].sendall(b"\n")
                return peers["authority"]

        stopped = self.invoke(connected=True, code=1, before_reply=delay)
        key = stopped["request_hash"]
        self.assertEqual((stopped["reason"], stopped["pending"]), ("invalid-flow-frame", "original"))
        self.assertEqual(self.events()[-1]["data"], sha256(line(self.results[key])))
        self.pause = "freeze"
        self.assertEqual(self.invoke("--head", stopped["head"], connected=True, code=1)["stage"], "freeze")
        self.assertEqual((self.calls, self.lookups), (["implement"], [key]))

    def test_noncanonical_seal_stops_before_next_authorization(self):
        self.pause = "freeze"
        args = []
        for name, change, reason in (
                ("seal-whitespace", lambda s: b" " + line(s), "invalid-flow-frame"),
                ("seal-reordered", lambda s: b'{"request":' + canonical(s["request"]) +
                 b',"anchor":' + canonical(s["anchor"]) + b'}\n', "invalid-flow-frame"),
                ("bad-seal", lambda s: line(dict(s, anchor=sha("other"))), "unanchored-original"),
                ("wrong-seal-request", lambda s: line(dict(s, request=sha("other"))), "unanchored-original")):
            with self.subTest(name=name):
                def encode(msg, data):
                    return change(data) if msg["op"] == "seal" else line(data)

                stopped = self.invoke(*args, connected=True, code=1, encode=encode)
                self.assertEqual((stopped["stage"], stopped["pending"], stopped["reason"]),
                                 ("implement", "original", reason))
                self.assertEqual([r["action"] for r in self.requests], ["implement"])
                self.assertEqual(self.calls, ["implement"])
                self.assertEqual(self.events()[-1]["action"], "seen")
                self.assertEqual(self.invoke("--status")["head"], stopped["head"])
                if args:
                    self.assertEqual(stopped["head"], args[1])
                args = ["--head", stopped["head"]]
        resumed = self.invoke(*args, connected=True, code=1)
        self.assertEqual((resumed["stage"], resumed["reason"]), ("freeze", "approval-required"))
        self.assertEqual([r["action"] for r in self.requests], ["implement", "freeze"])
        self.assertEqual(self.lookups, [stopped["request_hash"]] * 4)
        self.assertEqual(self.calls, ["implement"])
        self.assertEqual(sum(e["action"] == "received" for e in self.events()), 1)

    def test_approval_and_waiting_frames_do_not_reserve_results(self):
        args = []
        for pause in ("implement", "freeze"):
            self.pause = pause
            stopped = self.invoke(*args, connected=True, code=1, encode=lambda msg, data: b" " + line(data))
            self.assertEqual((stopped["reason"], self.events()[-1]["action"]), ("invalid-flow-frame", "request"))
            self.assertEqual(self.calls, [])
            args = ["--head", stopped["head"]]
        self.drop = "reply-implement"
        sent = self.invoke(*args, connected=True, code=1)
        self.assertEqual((sent["reason"], self.events()[-1]["action"]), ("channel-closed", "sent"))
        self.drop = None
        for prefix, expected in ((b" ", "invalid-flow-frame"), (b"", "original-required")):
            def waiting(msg, data):
                self.assertEqual(msg["op"], "original")
                return prefix + line({"waiting": msg["request"]})

            paused = self.invoke("--head", sent["head"], connected=True, code=1, encode=waiting)
            self.assertEqual((paused["reason"], paused["head"]), (expected, sent["head"]))
        self.assertEqual(self.invoke("--head", sent["head"], connected=True, code=1)["stage"], "freeze")
        self.assertEqual(self.calls, ["implement"])
        self.assertEqual(self.lookups, [sent["request_hash"]] * 3)

    def test_malformed_executor_reply_stays_bound_to_original_bytes(self):
        def malformed(msg, data):
            return b" " + line(data) if msg["op"] == "perform" else line(data)

        self.pause = "freeze"
        failed = self.invoke(connected=True, code=1, encode=malformed)
        self.assertEqual((failed["stage"], failed["reason"]), ("implement", "invalid-flow-frame"))
        self.assertEqual(self.events()[-1]["action"], "seen")
        again = self.invoke("--head", failed["head"], connected=True, code=1)
        self.assertEqual((again["head"], again["reason"]), (failed["head"], "receipt-conflict"))
        self.assertEqual(self.calls, ["implement"])
        self.assertEqual(self.lookups, [failed["request_hash"]])

    def test_unknown_write_with_an_extra_lf_cannot_be_replaced(self):
        bad = []

        def encode(msg, data):
            if msg["op"] == "perform" and self.writes == 1:
                self.assertEqual(msg["request"]["arguments"]["mode"], "write")
                result = dict(data["data"], outcome="unknown", actual=None)
                bad.append(line(dict(data, outcome="unknown", data=result)) + b"\n")
                return bad[-1]
            return line(data)

        stopped = self.invoke(connected=True, code=1, encode=encode)
        key = stopped["request_hash"]
        self.assertEqual((stopped["stage"], stopped["reason"]), ("measure", "invalid-flow-frame"))
        log = self.events()
        self.assertEqual([e["action"] for e in log[-3:]], ["sent", "receiving", "seen"])
        self.assertEqual((log[-2]["data"], log[-1]["data"]), (key, sha256(bad[0])))
        self.assertEqual(self.invoke("--status")["head"], stopped["head"])
        # The custodian has a different done/observed receipt for this same request.
        self.assertEqual(self.results[key]["outcome"], "done")
        self.assertEqual(self.submit(stopped, self.results[key])["reason"], "receipt-conflict")
        retry = self.invoke("--head", stopped["head"], connected=True, code=1)
        self.assertEqual((retry["reason"], self.lookups), ("receipt-conflict", [key]))
        self.assertEqual(log, self.events())
        self.assertEqual((self.writes, self.calls[-1]), (1, "measure"))
        self.assertEqual(self.events("v1")[-1]["action"], "claim")

    def test_expired_publication_does_not_discard_a_new_file_approval(self):
        def short_window(action, record):
            if action == "verify-rollback" and not self.renewal:
                record["data"]["valid_until"] = record["at"] + 6

        self.alter, self.pause = short_window, "publish"
        self.observations["first"] = '["original review"]'
        first = self.invoke(connected=True, code=1)
        self.assertEqual((first["stage"], first["pending"]), ("publish", "approval"))
        old = self.permit(first["request"])
        delay = first["request"]["until"] - time.time()
        self.assertLessEqual(delay, 6)
        time.sleep(max(0, delay + 0.05))
        renew = self.submit(first, old)
        self.assertEqual((renew["stage"], renew["pending"]), ("renew-dry-run", "approval"))
        self.assertEqual(self.submit(renew, old)["reason"], "wrong-flow-approval")
        self.assertEqual(self.invoke("--status")["head"], renew["head"])
        req = renew["request"]
        self.approval = self.permit(req)
        sent = self.submit(renew, self.approval)
        self.assertEqual((sent["pending"], sent["request_hash"]), ("original", fingerprint(req)))
        reply = self.peer("adapter", dict(op="perform", request=req, approval=self.approval))
        next_round = self.submit(sent, reply)
        self.assertEqual(next_round["stage"], "renew-round")
        self.observations["first"] = '["new review"]'
        publication = self.invoke("--head", next_round["head"], connected=True, code=1)
        self.assertEqual(publication["stage"], "publish")
        self.refuse_approvals(publication, [sha256(line([v])) for v in ("original review", "new review")])
        self.pause = None
        closed = self.invoke("--head", publication["head"], connected=True)
        self.assertEqual((closed["result"], self.writes), ("test-complete", 1))
        self.assertEqual([e["data"] for e in self.events() if e["action"] == "expired"], [old["request"]])
        self.assertNotIn(old["request"], self.results)
        for action in ("implement", "build", "integrate", "renew-dry-run", "renew-round", "publish"):
            self.assertEqual(self.calls.count(action), 1)
        for action in ("review-first", "review-second", "independent-check", "adjudicate",
                       "verify-pull", "verify-rollback", "recheck"):
            self.assertEqual(self.calls.count(action), 2)
        self.assertEqual(sum(e["action"] == "invoke" and e["data"]["command"] == "assure"
                             for e in self.events()), 3)

    def reject_internal_reference(self, stage, replace, forbidden):
        def alter(action, record):
            if action == stage:
                replace(record["data"], self.requests[-1])

        self.alter = alter
        refused = self.invoke(connected=True, code=1)
        self.assertEqual((refused["stage"], refused["reason"]), (stage, "reused-evidence"))
        self.assertEqual(self.calls[-1], stage)
        self.assertNotIn(forbidden, [e["action"] for e in self.events("v1")])
        before = self.events()
        self.assertEqual(before[-1]["action"], "received")
        for args in (("--status",), ("--head", refused["head"])):
            repeated = self.invoke(*args, connected=args[0] == "--head", code=1)
            self.assertEqual((repeated["stage"], repeated["reason"]), (stage, "reused-evidence"))
        self.assertEqual(self.events(), before)
        self.assertEqual(self.requests[-1]["action"], stage)
        self.assertEqual(self.lookups, [])
        self.assertNotIn("publish", self.calls)

    def offline(self):
        return next(e["data"]["response"] for e in self.events()
                    if e["action"] == "returned" and "trials" in e["data"]["response"])

    def mutant_versions(self):
        versions = {case["tool"] for targets in self.offline()["trials"]["killed"].values()
                    for case in targets.values()}
        self.assertEqual(len(versions), 7)
        return [dict(tool=tool, version=1, ok=True, deployment_authorized=False) for tool in sorted(versions)]

    def refuse_approvals(self, at, known):
        before = self.events()
        for digest in known:
            refused = self.submit(at, dict(self.permit(at["request"]), evidence=digest))
            self.assertEqual((refused["reason"], refused.get("head")), ("reused-evidence", at["head"]), digest)
        self.assertEqual(before, self.events())

    def stop_at(self, action):
        self.pause = action
        at = self.invoke(connected=True, code=1)
        self.assertEqual((at["stage"], at["pending"]), (action, "approval"))
        self.pause = None
        return at

    def reject_trial(self, at, stage):
        blocked = self.invoke("--head", at["head"], connected=True, code=1)
        calls, requests = list(self.calls), [r["action"] for r in self.requests]
        self.assertEqual((calls[-1], requests[-1]), (stage, stage))
        self.assertNotIn("publish", requests)
        self.assertNotIn("open-pr", requests)
        before = self.events()
        for result in (blocked, self.invoke("--status", code=1),
                       self.invoke("--head", blocked["head"], connected=True, code=1)):
            self.assertEqual((result["stage"], result["head"], result["reason"]),
                             (stage, blocked["head"], "tool-observation-in-application"))
        self.assertEqual(self.events(), before)
        self.assertEqual((self.calls, self.lookups), (calls, []))

    def stopped_at_intake(self, stage, reason, last, *args):
        stopped = self.invoke(*args, connected=True, code=1)
        self.assertEqual((stopped["stage"], stopped["reason"]), (stage, reason))
        events, calls, issued = self.events(), list(self.calls), list(self.requests)
        self.assertEqual((calls[-1], issued[-1]["action"]), (last, last))
        self.assertNotIn("publish", calls)
        for again in (self.invoke("--status", code=1),
                      self.invoke("--head", stopped["head"], connected=True, code=1)):
            self.assertEqual((again["stage"], again["reason"], again["head"]), (stage, reason, stopped["head"]))
        self.assertEqual((self.events(), self.calls, self.requests, self.lookups), (events, calls, issued, []))

    def test_implementation_session_prefix_can_differ_at_freeze(self):
        def alter(action, record):
            if action == "implement":
                record["data"]["session"] = session(record["data"]["session"])

        self.alter = alter
        stop = self.stop_at("review-first")
        self.assertEqual(self.calls, ["implement", "freeze"])
        self.assertNotEqual(self.payload("implement")["session"],
                            self.payload("freeze")["implementation"]["session"])
        self.assertEqual(self.invoke("--status")["head"], stop["head"])
        self.assertEqual(self.invoke("--head", stop["head"], connected=True)["result"], "test-complete")
        self.assertEqual([self.calls.count(name) for name in ("implement", "freeze", "publish")], [1, 1, 1])

    def test_freeze_cannot_change_the_implementation_session(self):
        def change_session(action, record):
            if action == "freeze":
                record["data"]["implementation"]["session"] = self.docs["first.report"]["session"]

        self.alter = change_session
        self.stopped_at_intake("freeze", "wrong-review-source", "freeze")
        self.assertEqual((self.calls, self.writes), (["implement", "freeze"], 0))

    def test_freeze_requires_complete_coverage_before_review(self):
        def alter(action, record):
            if action == "freeze":
                path = self.root / "suite.json"
                suite = decode(path.read_bytes())
                suite["requirements"]["visibility"]["negative"] = ["missing"]
                data = record["data"]
                data["suite"] = self.subject["criteria"] = self.app.o["suite"] = put(path, suite)
                data["implementation"] = self.original("implementation", data["implementation"]["sealed_at"])

        self.alter = alter
        self.stopped_at_intake("freeze", "unmapped-sample", "freeze")
        self.assertEqual((self.calls, self.writes), (["implement", "freeze"], 0))

    def test_frozen_coverage_checks_earlier_evidence_at_intake(self):
        self.manifest["before"]["evidence"] = fingerprint(["self +/=, view", "other"])
        self.anchor = put(self.order, self.manifest)
        self.stopped_at_intake("freeze", "reused-evidence", "freeze")
        self.assertEqual(self.calls, ["implement", "freeze"])

    def test_frozen_coverage_cannot_approve_reviews_or_build(self):
        review = self.stop_at("review-first")
        ids = [case["id"] for case in decode((self.root / "suite.json").read_bytes())["cases"]]
        self.refuse_approvals(review, [fingerprint(ids), sha256(line(ids))])
        self.pause = "build"
        build = self.invoke("--head", review["head"], connected=True, code=1)
        self.assertEqual((build["stage"], self.calls[-1]), ("build", "review-second"))
        self.refuse_approvals(build, [fingerprint(ids)])
        # An arbitrary permutation is not v1's coverage identity.
        self.approval = dict(self.permit(build["request"]), evidence=fingerprint(ids[::-1]))
        sent = self.submit(build, self.approval)
        self.assertEqual(sent["pending"], "original")
        self.assertNotIn("build", self.calls)

    def test_invalid_review_path_stops_before_second_request(self):
        self.docs["index"]["sources"]["first"]["reportPath"] = "relative/first.json"
        self.docs["first.done"]["payload"]["reportPath"] = "relative/first.json"
        self.stopped_at_intake("review-first", "invalid-review-source", "review-first")
        self.assertEqual((self.writes, self.events("v1")[-1]["action"]), (0, "start"))

    def test_renewal_rechecks_dispatch_identity_at_intake(self):
        def alter(action, record):
            if action == "recheck" and not self.renewal:
                record["data"]["live"]["observed_at"] -= 600
            if action == "review-first" and self.renewal:
                src = record["data"]["source"]
                src["taskId"] = self.docs["first.report"]["taskId"] = "other"
                self.docs["first.done"]["payload"]["taskId"] = src["taskId"]
                src["receipt"] = put(self.reviews / "first.done.json", self.docs["first.done"])
                src["report"] = put(self.reviews / "first.report.json", self.docs["first.report"])

        self.alter = alter
        self.stopped_at_intake("review-first", "invalid-review-source", "review-first")
        self.assertEqual((self.writes, self.calls.count("review-first"), self.calls.count("review-second")), (1, 2, 1))
        self.assertEqual([self.calls.count(name) for name in ("build", "integrate", "independent-check")], [1, 1, 1])

    def test_renewal_cannot_reassign_a_completed_dispatch(self):
        first = self.docs["index"]["sources"]["first"]

        def reuse(action, record):
            if action == "recheck" and not self.renewal:
                record["data"]["live"]["observed_at"] -= 600
            if action == "review-first" and self.renewal:
                source = record["data"]["source"]
                for row in (source, self.docs["first.report"], self.docs["first.done"]["payload"]):
                    row["dispatchId"] = first["dispatchId"]
                source["report"] = put(self.reviews / "first.report.json", self.docs["first.report"])
                source["receipt"] = put(self.reviews / "first.done.json", self.docs["first.done"])

        self.alter = reuse
        at = self.stop_at("renew-round")
        self.stopped_at_intake("review-first", "wrong-worker-dispatch", "review-first", "--head", at["head"])
        self.assertEqual([self.calls.count(k) for k in ("review-first", "review-second", "integrate")], [2, 1, 1])
        self.assertEqual(self.writes, 1)

    def share_review_record(self, record):
        self.procedures = dict.fromkeys(("first", "second"), "inspect the same record")
        self.observations.update(first=fingerprint(record), second=sha256(line(record)))

    def test_start_body_and_frame_do_not_make_two_independent_reviews(self):
        at = self.stop_at("review-first")
        start = next(e["data"]["response"] for e in self.events() if e["action"] == "returned")
        self.share_review_record(start)
        self.stopped_at_intake("review-second", "non-independent-review", "review-second", "--head", at["head"])
        self.assertEqual(self.writes, 0)

    def test_dry_run_reveals_aliases_used_in_earlier_reviews(self):
        self.share_review_record(dict(verified=True, actual=self.app.o["admission"]["scheduling"]))
        self.stopped_at_intake("dry-run", "non-independent-review", "dry-run")
        self.assertEqual(self.writes, 0)
        self.assertNotIn("assign", self.calls)

    def test_different_checks_can_confirm_the_same_step(self):
        at = self.stop_at("review-first")
        step = self.app.o["cases"][0]["steps"][0]
        self.observations.update(first=sha256(line(step)), second=fingerprint(step))
        self.assertEqual(self.invoke("--head", at["head"], connected=True)["result"], "test-complete")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def test_check_cannot_be_its_own_observation_in_another_encoding(self):
        at = self.stop_at("review-first")
        step = self.app.o["cases"][0]["steps"][0]
        self.procedures["first"] = sha256(line(step))
        self.observations["first"] = fingerprint(step)
        self.stopped_at_intake("review-first", "missing-review-evidence", "review-first", "--head", at["head"])
        self.assertNotIn("review-second", self.calls)

    def test_late_pr_job_invalidates_the_initial_reviews_before_integration(self):
        def alter(action, record):
            if action == "implement":
                self.share_review_record(dict(run="sample-pr-ci", conclusion="success", tested=self.commit,
                                              evidence=sha("sample-pr-cifrontend")))
            if action == "pr-ci":
                data = record["data"]
                data["tested"] = self.commit
                for job in data["jobs"].values():
                    job["tested"] = self.commit

        self.alter = alter
        self.stopped_at_intake("pr-ci", "non-independent-review", "pr-ci")
        self.assertEqual((self.writes, self.calls.count("integrate")), (1, 0))

    def test_pull_event_reveals_a_recheck_reusing_the_verdict(self):
        at = self.stop_at("review-first")
        self.with_finding = True
        self.docs["first.report"]["findings"][0]["ac"] = "visibility"
        event = dict(node="original-node", pod_uid="sample-probe", container="main",
                     result="Successfully pulled", evidence=sha("pulled-" + self.round))
        decision = self.docs["decision"]
        decision["evidence"]["observed"] = fingerprint(event)
        decision["resolutions"][0]["evidence"]["observed"] = sha256(line(event))
        self.stopped_at_intake("verify-pull", "reused-finding-evidence", "verify-pull", "--head", at["head"])
        self.assertEqual((self.writes, self.calls.count("integrate"), self.calls.count("verify-rollback")), (1, 1, 0))

    def test_renewal_can_explain_digests_in_a_previous_round(self):
        record = {"status": 200, "note": "two  spaces"}
        self.share_review_record(record)

        def renew(action, reply):
            if action == "recheck" and not self.renewal:
                reply["data"]["live"]["observed_at"] -= 600
            if action == "renew-round":
                self.observations["first"] = canonical(record).decode()

        self.alter = renew
        self.stopped_at_intake("review-first", "non-independent-review", "review-first")
        self.assertEqual([self.calls.count(k) for k in ("review-first", "review-second", "integrate")], [2, 1, 1])
        self.assertEqual(self.writes, 1)

    def test_anchored_report_body_cannot_be_a_later_observation(self):
        def alter(action, record):
            if action == "review-first":
                first = self.docs["first.report"]
                self.assertEqual(record["data"]["source"]["report"], sha256(line(first)))
                self.observations["second"] = fingerprint(first)

        self.alter = alter
        self.stopped_at_intake("review-second", "reused-evidence", "review-second")
        self.assertNotIn("build", self.calls)

    def test_later_release_document_exposes_earlier_fixture_alias(self):
        path = self.root / "previous.json"
        path.write_bytes(canonical(self.old))
        self.app.previous["evidence"] = fingerprint(self.old)
        self.anchor = put(self.order, self.manifest)
        self.app.o["fixture"] = sha256(line(self.old))
        self.stopped_at_intake("inspect-artifact", "reused-evidence", "inspect-artifact")
        self.assertEqual(self.writes, 0)
        self.assertTrue({"open-pr", "integrate", "publish"}.isdisjoint(self.calls))

    def test_release_frame_cannot_supply_the_fixture_body(self):
        self.app.o["fixture"] = fingerprint(self.old)
        self.stopped_at_intake("inspect-artifact", "reused-evidence", "inspect-artifact")
        self.assertEqual(self.writes, 0)
        self.assertTrue({"open-pr", "integrate", "publish"}.isdisjoint(self.calls))

    def test_anchored_release_is_reserved_before_start(self):
        self.manifest["before"]["evidence"] = fingerprint(self.old)
        self.anchor = put(self.order, self.manifest)
        stopped = self.invoke(connected=True, code=1)
        self.assertEqual((stopped["stage"], stopped["reason"]), ("open", "reused-evidence"))
        self.assertFalse((self.state / "v1").exists())
        self.assertEqual(self.invoke("--head", stopped["head"], connected=True, code=1), stopped)
        self.assertEqual((self.requests, self.calls, self.writes), ([], [], 0))

    def test_anchored_release_must_match_the_target_at_open(self):
        old = dict(self.old, target=dict(self.old["target"], namespace="elsewhere"))
        self.app.previous["evidence"] = put(self.root / "previous.json", old)
        self.anchor = put(self.order, self.manifest)
        stopped = self.invoke(connected=True, code=1)
        self.assertEqual((stopped["stage"], stopped["reason"]), ("open", "wrong-rollback-release"))
        self.assertFalse((self.state / "v1").exists())
        self.assertEqual(self.requests, [])

    def test_late_release_original_checks_the_accepted_order_before_dispatch(self):
        path = self.root / "previous.json"
        path.rename(self.root / "held")
        self.app.o["fixture"] = fingerprint(self.old)
        at = self.stop_at("observe")
        calls = list(self.calls)
        (self.root / "held").rename(path)
        stopped = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual((stopped["stage"], stopped["reason"]), ("observe", "reused-evidence"))
        self.assertNotEqual(stopped["head"], at["head"])
        path.rename(self.root / "held")
        self.assertFalse(self.invoke("--head", stopped["head"], connected=True, code=1)["ok"])
        (self.root / "held").rename(path)
        self.assertEqual(self.invoke("--status", code=1)["reason"], "reused-evidence")
        self.assertEqual(self.invoke("--head", stopped["head"], connected=True, code=1)["head"], stopped["head"])
        self.assertEqual((self.calls, self.writes), (calls, 0))

    def test_late_release_does_not_resend_a_pending_action(self):
        path = self.root / "previous.json"
        path.rename(self.root / "held")
        self.drop = "reply-implement"
        sent = self.invoke(connected=True, code=1)
        self.assertEqual((sent["stage"], sent["pending"]), ("implement", "original"))
        (self.root / "held").rename(path)
        self.drop = None
        waiting = self.invoke("--head", sent["head"], code=1)
        self.assertEqual(waiting["request_hash"], sent["request_hash"])
        self.assertNotEqual(waiting["head"], sent["head"])
        result = self.submit(waiting, self.results[sent["request_hash"]])
        self.assertEqual((result["stage"], result["pending"]), ("freeze", "approval"))
        self.assertEqual(self.invoke("--status")["head"], result["head"])
        self.assertEqual((self.calls, self.lookups), (["implement"], []))

    def test_status_does_not_intake_a_late_release_or_lose_the_request(self):
        path = self.root / "previous.json"
        path.rename(self.root / "held")
        at = self.stop_at("implement")
        (self.root / "held").rename(path)
        permit = dict(self.permit(at["request"]), evidence=fingerprint(self.old))
        put(path, dict(self.old, revision="changed"))
        self.assertEqual(self.invoke("--status")["head"], at["head"])
        put(path, self.old)
        refused = self.submit(at, permit)
        self.assertEqual((refused["stage"], refused["pending"], refused["reason"]),
                         ("implement", "approval", "reused-evidence"))
        self.assertNotEqual(refused["head"], at["head"])
        self.assertEqual(refused["request_hash"], at["request_hash"])
        self.assertEqual(self.calls, [])
        put(path, dict(self.old, revision="changed"))
        self.assertEqual(self.invoke("--head", refused["head"], connected=True, code=1)["reason"],
                         "unanchored-original")
        put(path, self.old)
        self.assertEqual(self.invoke("--head", refused["head"], connected=True)["result"], "test-complete")
        self.assertEqual([self.calls.count(k) for k in ("implement", "integrate", "publish")], [1, 1, 1])

    def test_step_limit_status_survives_a_late_release_before_the_request(self):
        path = self.root / "previous.json"
        path.rename(self.root / "held")
        paused = self.invoke("--max-steps", "2", connected=True, code=1)
        self.assertEqual((paused["stage"], paused["reason"]), ("implement", "flow-step-limit"))
        status = self.invoke("--status")
        self.assertNotIn("request", status)
        (self.root / "held").rename(path)
        self.assertEqual(self.invoke("--status"), status)
        pending = self.invoke("--head", paused["head"], code=1)
        self.assertEqual([e["action"] for e in self.events()[-2:]], ["previous", "request"])
        self.refuse_approvals(pending, [fingerprint(status), sha256(line(status))])
        self.assertEqual(self.calls, [])

    def test_waiting_reply_cannot_approve_an_action_by_file(self):
        first = self.invoke(code=1)
        repeat = self.invoke("--head", first["head"], code=1)
        self.assertEqual((first["reason"], first["steps"], repeat["steps"]), ("approval-required", 3, 1))
        self.assertEqual(dict(first, steps=1), repeat)
        self.refuse_approvals(first, [fingerprint(first), sha256(line(first)), fingerprint(repeat)])
        self.assertEqual(self.invoke("--status")["head"], first["head"])
        sent = self.submit(first, self.permit(first["request"]))
        self.assertEqual((sent["reason"], self.events()[-1]["action"]), ("original-required", "sent"))
        self.assertEqual(sum(e["action"] == "sent" for e in self.events()), 1)

    def mixed_case(self, outcome):
        def change(action, record):
            data = record["data"]
            if action == "freeze":
                cases = self.app.o["cases"]
                cases[0]["steps"].append(step("guest", 403, "write"))
                cases[1]["steps"][0]["mode"] = "read"
                path = self.root / "suite.json"
                suite = dict(decode(path.read_bytes()), cases=cases)
                data["suite"] = self.subject["criteria"] = self.app.o["suite"] = put(path, suite)
                data["implementation"] = self.original("implementation", data["implementation"]["sealed_at"])
            if action == "assign":
                data["instance"] = self.app.instance("second")
            if action == "measure" and data["outcome"] == "withheld":
                data["outcome"] = outcome
            if action == "resume-read" and outcome == "failed":
                proof = data["proof"]
                proof.update(decision="retry-failed-read", checks=proof["checks"][:1])

        self.alter = change

    def test_withheld_read_before_write_cannot_request_a_handoff(self):
        self.mixed_case("withheld")
        self.pause = "resume-read"
        self.stopped_at_intake("finish", "non-replayable", "measure")
        self.assertNotIn("resume-read", [r["action"] for r in self.requests])
        events = self.events("v1")
        self.assertEqual([e["action"] for e in events[-2:]], ["claim", "finish"])
        self.assertEqual(events[-1]["data"]["outcome"], "withheld")
        self.assertEqual((self.calls.count("measure"), self.writes), (1, 0))

    def test_failed_read_before_write_can_retry_that_read_only(self):
        self.mixed_case("failed")
        self.assertEqual(self.invoke(connected=True)["result"], "test-complete")
        self.assertEqual([e["data"]["write"] for e in self.events("v1") if e["action"] == "claim"],
                         [False, False, True, False])
        self.assertEqual((self.calls.count("resume-read"), self.writes), (1, 1))

    def test_waiting_reply_cannot_approve_publication_on_channels(self):
        at = self.stop_at("publish")
        before = self.events()
        permit = self.permit
        self.permit = lambda req: dict(permit(req), evidence=sha256(line(at)))
        denied = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual((denied["reason"], denied["head"]), ("reused-evidence", at["head"]))
        self.assertEqual((self.events(), self.calls.count("publish")), (before, 0))
        self.permit = permit
        self.assertEqual(self.invoke("--head", at["head"], connected=True)["result"], "test-complete")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def test_step_limit_reply_survives_a_later_request(self):
        limit = self.invoke("--max-steps", "1", code=1)
        self.assertEqual((limit["reason"], limit["steps"]), ("flow-step-limit", 1))
        at = self.invoke("--head", limit["head"], code=1)
        self.assertEqual(at["stage"], "implement")
        self.refuse_approvals(at, [fingerprint(limit), sha256(line(limit))])
        # Different step counts that never occurred are not local facts.
        other = fingerprint(dict(limit, steps=2))
        sent = self.submit(at, dict(self.permit(at["request"]), evidence=other))
        self.assertEqual((sent["reason"], self.events()[-1]["action"]), ("original-required", "sent"))

    def test_original_wait_cannot_certify_the_result(self):
        at = self.invoke(code=1)
        self.approval = self.permit(at["request"])
        sent = self.submit(at, self.approval)
        receipt = self.peer("adapter", dict(op="perform", request=at["request"], approval=self.approval))
        blocked = self.submit(sent, dict(receipt, evidence=sha256(line(sent))))
        self.assertEqual((blocked["stage"], blocked["reason"]), ("implement", "reused-evidence"))
        events = self.events()
        self.assertEqual(events[-1]["action"], "received")
        again = self.invoke("--head", blocked["head"], connected=True, code=1)
        self.assertEqual((again["reason"], again["head"]), ("reused-evidence", blocked["head"]))
        self.assertEqual((self.events(), self.calls, self.lookups), (events, ["implement"], []))

    def test_observed_reply_survives_seal_loss_and_file_recovery(self):
        self.drop = "implement"
        seen = self.invoke(connected=True, code=1)
        self.assertEqual(self.events()[-1]["action"], "seen")
        waiting = self.invoke("--head", seen["head"], code=1)
        self.assertEqual(waiting["reason"], "original-required")
        at = self.submit(waiting, self.results[seen["request_hash"]])
        self.assertEqual(at["stage"], "freeze")
        self.refuse_approvals(at, [fingerprint(seen), sha256(line(waiting))])
        self.assertEqual((self.calls, self.lookups), (["implement"], []))

    def test_waiting_reply_is_one_observation_across_both_reviews(self):
        at = self.stop_at("review-first")
        self.share_review_record(at)
        self.stopped_at_intake("review-second", "non-independent-review", "review-second", "--head", at["head"])
        self.assertEqual(self.writes, 0)

    def test_waiting_reply_cannot_be_both_check_and_observation(self):
        at = self.stop_at("review-first")
        self.procedures["first"] = fingerprint(at)
        self.observations["first"] = sha256(line(at))
        self.stopped_at_intake("review-first", "missing-review-evidence", "review-first", "--head", at["head"])
        self.assertNotIn("review-second", self.calls)

    def test_waiting_reply_cannot_repeat_a_resolution_as_a_verdict(self):
        at = self.stop_at("review-first")
        self.with_finding = True
        self.docs["first.report"]["findings"][0]["ac"] = "visibility"
        decision = self.docs["decision"]
        decision["evidence"]["observed"] = sha256(line(at))
        decision["resolutions"][0]["evidence"]["observed"] = fingerprint(at)
        self.stopped_at_intake("adjudicate", "reused-finding-evidence", "adjudicate", "--head", at["head"])
        self.assertEqual((self.writes, self.calls.count("open-pr")), (1, 0))

    def test_renewal_retains_the_first_round_waiting_reply(self):
        at = self.stop_at("review-first")

        def renew(action, reply):
            if action == "recheck" and not self.renewal:
                reply["data"]["live"]["observed_at"] -= 600
            if action == "renew-round":
                self.share_review_record(at)

        self.alter = renew
        self.stopped_at_intake("review-second", "non-independent-review", "review-second", "--head", at["head"])
        self.assertEqual([self.calls.count(k) for k in ("review-second", "implement", "integrate")], [2, 1, 1])
        self.assertEqual(self.writes, 1)

    def test_actual_waits_are_recorded_once_and_status_is_read_only(self):
        first = self.invoke(code=1)
        later = self.invoke("--head", first["head"], code=1)
        self.assertTrue((self.state / "stops" / "events").is_file())
        replies = self.events("stops")
        self.assertEqual([row["data"] for row in replies if row["action"] == "reply"], [first, later])
        for _ in range(2):
            self.assertEqual(self.invoke("--status")["head"], first["head"])
            self.assertEqual(self.invoke("--head", first["head"], code=1), later)
        self.assertEqual(self.events("stops"), replies)

    def test_channel_timeout_returns_the_persisted_stop(self):
        at = self.invoke(code=1)
        before = self.events()
        authority, custodian = socket.socketpair()
        adapter, executor = socket.socketpair()
        with authority, custodian, adapter, executor:
            # Hold the approval open across the socket and process deadlines.
            call = subprocess.run(
                [self.tools.exe, "flow", "--order", self.order, "--anchor", self.anchor,
                 "--repo", self.app.repo, "--state", self.state, "--head", at["head"], "--timeout", "6",
                 "--authority-fd", str(authority.fileno()), "--adapter-fd", str(adapter.fileno())],
                pass_fds=(authority.fileno(), adapter.fileno()), cwd=self.root, env=self.app.env,
                stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            self.assertEqual((call.returncode, call.stderr), (1, b""))
            self.assertEqual(call.stdout, line(dict(at, steps=1, reason="flow-time-limit")))
            self.assertEqual(line(self.events("stops")[-1]["data"]), call.stdout)
            self.assertEqual(self.events(), before)
        self.assertEqual(self.invoke("--status")["head"], at["head"])
        self.refuse_approvals(at, [sha256(call.stdout)])

    def test_incomplete_reply_journal_stops_before_any_handoff(self):
        at = self.invoke(code=1)
        before = self.events()
        tail = self.state / "stops" / "head"
        self.assertTrue(tail.is_file())
        tail.rename(self.root / "missing-tail")
        blocked = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual(blocked["reason"], "incomplete-state")
        self.assertEqual((self.events(), self.requests, self.calls), (before, [], []))

    def test_pending_status_cannot_authorize_publication(self):
        at = self.stop_at("publish")
        status = self.invoke("--status")
        self.assertEqual((status["head"], status["steps"]), (at["head"], 0))
        self.refuse_approvals(at, [fingerprint(status)])
        permit = self.permit
        self.permit = lambda req: dict(permit(req), evidence=sha256(line(status)))
        denied = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual((denied["reason"], denied["head"]), ("reused-evidence", at["head"]))
        self.assertEqual(self.invoke("--status"), status)
        self.assertNotIn("publish", self.calls)
        self.permit = permit
        self.assertEqual(self.invoke("--head", at["head"], connected=True)["result"], "test-complete")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def test_sent_status_cannot_certify_the_original(self):
        at = self.invoke(code=1)
        self.approval = self.permit(at["request"])
        sent = self.submit(at, self.approval)
        status = self.invoke("--status")
        self.assertEqual((status["head"], status["pending"]), (sent["head"], "original"))
        receipt = self.peer("adapter", dict(op="perform", request=at["request"], approval=self.approval))
        blocked = self.submit(sent, dict(receipt, evidence=sha256(line(status))))
        self.assertEqual((blocked["stage"], blocked["reason"]), ("implement", "reused-evidence"))
        events = self.events()
        self.assertEqual(events[-1]["action"], "received")
        for retry in (self.invoke("--status", code=1),
                      self.invoke("--head", blocked["head"], connected=True, code=1)):
            self.assertEqual((retry["reason"], retry["head"]), ("reused-evidence", blocked["head"]))
        self.assertEqual((self.events(), self.calls, self.lookups), (events, ["implement"], []))

    def test_seen_status_remains_reserved_after_sealing(self):
        self.drop = "implement"
        seen = self.invoke(connected=True, code=1)
        self.assertEqual(self.events()[-1]["action"], "seen")
        status = self.invoke("--status")
        self.drop = None
        at = self.submit(seen, self.results[seen["request_hash"]])
        self.assertEqual(at["stage"], "freeze")
        self.refuse_approvals(at, [fingerprint(status), sha256(line(status))])
        self.assertEqual((self.calls, self.lookups), (["implement"], []))

    def test_earlier_external_evidence_cannot_use_a_later_limit_rule(self):
        rule = self.app.x["limits"]["items"][0]["spec"]["limits"][0]
        rule["min"]["memory"] = "7Mi"
        self.manifest["before"]["evidence"] = fingerprint(rule)
        self.anchor = put(self.order, self.manifest)
        self.stopped_at_intake("observe", "reused-evidence", "observe")
        self.assertNotIn("dry-run", self.calls)
        self.assertEqual(self.events("v1")[-1]["action"], "start")

    def test_resource_rows_cannot_approve_publication(self):
        spec = self.app.o["probe"]["spec"]
        helper = copy.deepcopy(spec["containers"][0])
        helper.update(name="helper", image="example.org/aux@" + sha("helper"))
        helper["resources"]["limits"]["memory"] = "75Mi"
        spec["containers"].append(helper)
        rules = self.app.x["limits"]["items"][0]["spec"]["limits"]
        rules[0]["min"]["memory"] = "7Mi"
        quota = self.app.x["quotas"]["items"][0]
        quota["status"]["used"]["requests.cpu"] = "7021m"
        at = self.stop_at("publish")
        report = self.events("v1")[2]["data"]["baseline"]["resources"]
        row = report["quotas"][0]["requests.cpu"]
        self.assertEqual(row["probe"], "20m")
        self.assertNotEqual(helper["resources"], report["quota_usage"])
        proofs = [rules, rules[0], quota["status"], helper["resources"], row, report["quotas"][0]["count/pods"]]
        self.refuse_approvals(at, [value for item in proofs for value in (fingerprint(item), sha256(line(item)))])
        self.assertEqual((self.events()[-1]["action"], self.calls.count("publish")), ("request", 0))
        self.assertEqual(self.invoke("--head", at["head"], connected=True)["result"], "test-complete")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def test_trial_subrecords_and_initial_scope_cannot_authorize_implementation(self):
        from delivery_support import order

        at = self.invoke(code=1)
        result = self.offline()
        source = result["tool_source"]
        probe = order(source["tool"], source["commit"])["probe"]
        containers = probe["spec"]["containers"]
        trials = result["trials"]
        binding = [source, trials["controls"], trials["killed"]]
        self.assertEqual(fingerprint(binding), trials["binding"])
        rows = [probe["spec"], containers, containers[0], [0, "cpu", 0, "6/5"], binding]
        known = {h for item in rows for h in (fingerprint(item), sha256(line(item)))}
        self.assertTrue(known.issubset(result["trial_digests"]))
        initial = self.events()[0]["data"]["scope"]
        self.refuse_approvals(at, known | {fingerprint(initial), sha256(line(initial))})
        self.assertEqual(self.submit(at, self.permit(at["request"]))["pending"], "original")
        self.assertEqual(self.calls, [])

    def test_checked_trial_condition_cannot_define_the_application_oracle(self):
        at = self.stop_at("freeze")
        row = [0, "cpu", 0, "6/5"]
        self.assertIn(sha256(line(row)), self.offline()["trial_digests"])
        self.expectation = canonical(row).decode()
        self.reject_trial(at, "freeze")

    def test_tool_trial_cannot_define_a_step(self):
        at = self.stop_at("freeze")
        self.owner_expect = self.offline()["trials"]["controls"]["ordered"]["evidence"]
        self.reject_trial(at, "freeze")
        self.assertEqual(self.calls, ["implement", "freeze"])

    def test_tool_trial_frame_cannot_define_an_ac(self):
        at = self.stop_at("freeze")
        known = self.offline()["trials"]["controls"]["ordered"]["actual"]
        self.expectation = " SHA-256 = " + sha256(line(known))[7:].upper()
        self.reject_trial(at, "freeze")

    def test_tool_trial_cannot_substitute_for_a_measurement(self):
        at = self.stop_at("measure")
        proof = self.offline()["trials"]["controls"]["ordered"]["evidence"]

        def alter(action, record):
            if action == "measure" and record["data"]["outcome"] == "observed":
                record["data"]["actual"] = proof
                self.pause = "resume-read"

        self.alter = alter
        self.reject_trial(at, "measure")
        self.assertEqual((self.events("v1")[-1]["action"], self.writes), ("claim", 0))

    def test_tool_trial_input_cannot_supply_a_review_after_restart(self):
        at = self.stop_at("review-first")
        offline = self.offline()
        # Reconstruct this trial's resource input from the tested fixture,
        # bounded by the real command timestamps. The summary omits this file.
        spec = decode(assurance.CRITERIA.read_bytes())
        self.tools.resource_identities(offline["trials"], spec, int(time.time()))
        export = decode((self.tools.root / "export").read_bytes())
        events = self.events()
        pos = next(i for i, e in enumerate(events) if e["action"] == "invoke" and e["data"]["command"] == "assure")
        begin, end = events[pos]["at"], events[pos + 1]["at"]
        # delivery_support.snapshot timestamps the observation five seconds earlier.
        inputs = {fingerprint(dict(export, observed_at=t - 5)): t - 5 for t in range(begin, end + 1)}
        hits = inputs.keys() & set(offline["trial_digests"])
        self.assertEqual(len(hits), 1)
        export["observed_at"] = inputs[hits.pop()]
        frame = sha256(line(export))
        self.assertIn(frame, offline["trial_digests"])
        self.observations["first"] = frame
        self.reject_trial(at, "review-first")

    def test_tool_trial_cannot_supply_a_resolution(self):
        self.with_finding = True
        self.docs["first.report"]["findings"][0]["ac"] = "visibility"
        at = self.stop_at("adjudicate")
        actual = self.offline()["trials"]["controls"]["ordered"]["actual"]
        self.docs["decision"]["resolutions"][0]["evidence"]["observed"] = canonical(actual).decode()
        self.reject_trial(at, "adjudicate")
        self.assertEqual(sum(e["action"] == "invoke" and e["data"]["command"] == "assure"
                             for e in self.events()), 1)

    def test_application_trial_cannot_supply_a_renewed_review(self):
        def shorten(action, record):
            if action == "verify-rollback" and not self.renewal:
                record["data"]["valid_until"] = record["at"] + 6

        self.alter = shorten
        at = self.stop_at("publish")
        responses = (e["data"]["response"] for e in self.events() if e["action"] == "returned")
        first, application = [r["trials"]["controls"]["ordered"]["evidence"] for r in responses if "trials" in r]
        self.assertNotEqual(first, application)
        self.observations["first"] = application
        delay = at["request"]["until"] - time.time()
        self.assertLessEqual(delay, 6)
        time.sleep(max(0, delay + 0.05))
        denied = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual((denied["stage"], denied["reason"]), ("review-first", "tool-observation-in-application"))
        self.assertEqual(self.invoke("--status", code=1)["head"], denied["head"])
        self.assertEqual((self.calls.count("review-first"), self.calls.count("review-second")), (2, 1))
        self.assertEqual((self.writes, self.calls.count("integrate"), self.calls.count("publish")), (1, 1, 0))

    def test_independent_application_can_corroborate_its_own_vector(self):
        def vector(action, record):
            if action == "measure" and record["data"]["actual"] == 200:
                record["data"]["actual"] = fingerprint(["owner", record["data"]["actual"]])

        at = self.stop_at("freeze")
        self.alter = vector
        self.expectation = self.owner_expect = fingerprint(["owner", 200])
        self.observations["first"] = '["owner", 200]'
        self.observations["second"] = "Separate check, tool " + self.manifest["source"]["tool"]
        result = self.invoke("--head", at["head"], connected=True)
        self.assertEqual((result["result"], self.writes), ("test-complete", 1))

    def test_trial_versions_cannot_authorize_implementation(self):
        at = self.invoke(code=1)
        self.refuse_approvals(at, [h for v in self.mutant_versions() for h in (fingerprint(v), sha256(line(v)))])
        sent = self.submit(at, self.permit(at["request"]))
        self.assertEqual((sent["pending"], self.calls), ("original", []))

    def test_trial_responses_cannot_authorize_implementation(self):
        at = self.invoke(code=1)
        offline = self.offline()
        # Reproduce both a passing and a failing full resource response. The
        # fixture checks their command bindings against this order's trials.
        spec = decode(assurance.CRITERIA.read_bytes())
        replies = self.tools.resource_identities(offline["trials"], spec, int(time.time()))
        known = [digest for pair in replies for digest in pair]
        self.assertTrue(set(known) <= set(offline["trial_digests"]))
        self.refuse_approvals(at, known)
        sent = self.submit(at, self.permit(at["request"]))
        self.assertEqual((sent["pending"], self.calls), ("original", []))

    def test_incomplete_trial_index_stops_before_handoff(self):
        path = self.tools.exe.parent / "delivery/assurance.py"
        changed = 'sorted(material - ResponseIndex(subject["tool"]).fixed)'
        path.write_text(path.read_text().replace("sorted(material)", changed))
        self.tools.git("add", "deploy/delivery/assurance.py")
        tool = tool_version(path.parent)
        self.manifest["source"].update(tool=tool, commit=self.tools.commit("fault injection"),
                                       tree=self.tools.git("rev-parse", "HEAD^{tree}"))
        self.manifest["intent"]["tool"] = tool
        self.anchor = put(self.order, self.manifest)
        denied = self.invoke(connected=True, code=1)
        self.assertEqual((denied["stage"], denied["reason"]), ("assure", "incomplete-flow-trials"))
        self.assertTrue(self.offline()["ok"])
        self.assertEqual(self.invoke("--status", code=1)["head"], denied["head"])
        self.assertEqual((self.requests, self.calls), ([], []))

    def test_trial_version_cannot_certify_main(self):
        self.pause = "main-ci"
        at = self.invoke(connected=True, code=1)
        self.assertEqual(at["stage"], self.pause)
        version = self.mutant_versions()[0]

        def alter(action, record):
            if action == "main-ci":
                record["data"]["jobs"]["deploy-static"]["evidence"] = sha256(line(version))

        self.pause, self.alter = None, alter
        refused = self.invoke("--head", at["head"], connected=True, code=1)
        self.assertEqual((refused["stage"], refused["reason"]), ("main-ci", "reused-evidence"))
        self.assertEqual(self.invoke("--status", code=1)["head"], refused["head"])
        self.assertEqual(self.calls[-1], "main-ci")
        self.assertNotIn("publish", self.calls)

    def test_requirement_cannot_supply_an_independent_check(self):
        expected = fingerprint({"roles": ["owner", "guest"], "visible": [True, False]})
        self.expectation = " SHA-256 = " + expected[7:].upper()

        def replace(data, request):
            data["checks"]["visibility"]["evidence"] = expected

        self.reject_internal_reference("independent-check", replace, "merge")
        self.assertNotIn("adjudicate", self.calls)

    def test_freeze_detects_a_previous_original_used_as_an_expectation(self):
        self.expectation = ' [ "owner", { "other": 403 } ] '
        self.manifest["before"]["evidence"] = sha256(line(["owner", {"other": 403}]))
        self.anchor = put(self.order, self.manifest)
        refused = self.invoke(connected=True, code=1)
        self.assertEqual((refused["stage"], refused["reason"]), ("freeze", "reused-evidence"))
        self.assertEqual(self.calls, ["implement", "freeze"])

    def test_first_review_reveals_an_earlier_alias_before_the_second_review(self):
        self.observations["first"] = '{"message":"a  b", "status": 200}'
        self.manifest["before"]["evidence"] = sha256(line({"status": 200, "message": "a  b"}))
        self.anchor = put(self.order, self.manifest)
        refused = self.invoke(connected=True, code=1)
        self.assertEqual((refused["stage"], refused["reason"]), ("review-first", "reused-evidence"))
        self.assertEqual(self.requests[-1]["action"], "review-first")
        self.assertEqual(self.invoke("--status", code=1)["head"], refused["head"])

    def test_material_aliases_cannot_approve_publication_after_restart(self):
        self.expectation = sha("access outcomes")
        self.observations.update(first='{"text":"a  b","ids": [2, 3]}', second='[ "self", 200 ]')
        self.with_finding = True
        issue = self.docs["first.report"]["findings"][0]
        issue.update(ac="visibility", detail='["denied"]')
        issue["evidence"]["check"] = '{"check":"first"}'
        decision = self.docs["decision"]
        decision["evidence"]["observed"] = '{"accepted":true}'
        decision["resolutions"][0]["evidence"]["observed"] = '["rechecked"]'
        self.pause = "publish"
        at = self.invoke(connected=True, code=1)
        self.assertEqual(at["stage"], "publish")
        known = [self.expectation, fingerprint(self.docs["second.report"])]
        resolution = decision["resolutions"][0]
        for record in (self.mutant_versions()[-1], {"ids": [2, 3], "text": "a  b"},
                       ["self", 200], {"accepted": True}, ["denied"], {"check": "first"}, ["rechecked"],
                       self.requirements["visibility"], self.docs["second.report"]["checks"]["visibility"],
                       issue, issue["evidence"], decision["evidence"], resolution, resolution["evidence"],
                       self.checks("independent-check")["visibility"]):
            known.extend((fingerprint(record), sha256(line(record))))
        self.refuse_approvals(at, known)
        self.assertNotIn("publish", self.calls)
        # Whitespace inside a string changes the content of this independent record.
        self.approval = dict(self.permit(at["request"]), evidence=sha256(line({"ids": [2, 3], "text": "a b"})))
        sent = self.submit(at, self.approval)
        self.assertEqual(sent["pending"], "original")
        result = self.peer("adapter", dict(op="perform", request=at["request"], approval=self.approval))
        accepted = self.submit(sent, result)
        self.assertEqual(accepted["stage"], "read-runtime")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def payload(self, action):
        request = next(req for req in self.requests if req["action"] == action)
        return self.results[fingerprint(request)]["data"]

    def test_pr_job_body_cannot_certify_push(self):
        def replace(data, request):
            row = self.payload("pr-ci")["jobs"]["frontend"]
            data["jobs"]["frontend"]["evidence"] = fingerprint(row)

        self.reject_internal_reference("main-ci", replace, "merge")
        self.assertNotIn("verify-pull", self.calls)

    def test_pull_event_cannot_verify_runtime_in_the_same_receipt(self):
        def replace(data, request):
            data["runtime"]["evidence"] = sha256(line(data["event"]))

        self.reject_internal_reference("verify-pull", replace, "merge")
        self.assertNotIn("verify-rollback", self.calls)

    def test_pull_runtime_cannot_certify_rollback(self):
        def replace(data, request):
            data["registry_evidence"] = sha256(line(self.payload("verify-pull")["runtime"]))

        self.reject_internal_reference("verify-rollback", replace, "merge")

    def test_later_job_exposes_an_earlier_evidence_collision(self):
        def alter(action, record):
            if action == "read-main":
                row = dict(run="sample-main-ci", tested=self.squash, conclusion="success",
                           evidence=sha("sample-main-cifrontend"))
                record["evidence"] = fingerprint(row)

        self.alter = alter
        blocked = self.invoke(connected=True, code=1)
        self.assertEqual((blocked["stage"], blocked["reason"]), ("main-ci", "reused-evidence"))
        self.assertEqual(self.invoke("--status", code=1)["head"], blocked["head"])
        self.assertNotIn("verify-pull", self.calls)

    def test_named_proofs_cannot_authorize_publication(self):
        at = self.stop_at("publish")
        jobs = self.payload("pr-ci")["jobs"]
        checks = self.payload("resume-read")["proof"]["checks"]
        admission = self.payload("dry-run")["checks"]
        known = (jobs, jobs["frontend"], checks, checks[0], admission, admission["security"],
                 self.payload("review-first")["source"], self.payload("build")["images"],
                 self.payload("observe")["live"]["running"][0], self.manifest["intent"]["previous_release"])
        self.refuse_approvals(at, (digest for row in known for digest in (fingerprint(row), sha256(line(row)))))
        self.assertEqual(self.events()[-1]["action"], "request")
        self.assertNotIn("publish", self.calls)
        self.assertEqual(self.invoke("--head", at["head"], connected=True)["result"], "test-complete")
        self.assertEqual((self.writes, self.calls.count("publish")), (1, 1))

    def test_running_record_cannot_certify_acceptance(self):
        at = self.stop_at("accept")
        self.approval = self.permit(at["request"])
        sent = self.submit(at, self.approval)
        record = self.peer("adapter", dict(op="perform", request=at["request"], approval=self.approval))
        row = self.payload("read-runtime")["running"][0]
        record["data"]["checks"]["visibility"]["evidence"] = sha256(line(row))
        blocked = self.submit(sent, record)
        self.assertEqual((blocked["stage"], blocked["reason"]), ("accept", "reused-evidence"))
        again = self.invoke("--head", blocked["head"], connected=True, code=1)
        self.assertEqual((again["head"], again["reason"]), (blocked["head"], "reused-evidence"))
        self.assertEqual((self.writes, self.calls.count("publish"), self.calls.count("accept")), (1, 1, 1))
        self.assertNotIn("close", self.calls)

    def test_checkout_identity_is_not_a_pr_job_original(self):
        def replace(data, request):
            data["jobs"]["deploy-static"]["evidence"] = request["scope"]["repo"]

        self.reject_internal_reference("pr-ci", replace, "merge")
        self.assertNotIn("integrate", self.calls)

    def test_mapping_cannot_use_a_flow_head(self):
        def replace(data, request):
            data["order"]["distribution"]["mapping"]["evidence"] = request["previous"]
            self.app.binding = fingerprint(data["order"])

        self.reject_internal_reference("inspect-artifact", replace, "plan")

    def test_first_assignment_cannot_use_the_authority(self):
        def replace(data, request):
            data["instance"]["evidence"] = request["scope"]["authority"]

        self.reject_internal_reference("assign", replace, "claim")

    def test_resume_instance_cannot_use_the_request(self):
        def replace(data, request):
            data["instance"]["evidence"] = fingerprint(request)

        self.reject_internal_reference("resume-read", replace, "resume")
        self.assertEqual(self.writes, 0)

    def test_recheck_export_cannot_use_the_request_frame(self):
        def replace(data, request):
            data["export"]["evidence"] = sha256(line(request))

        self.reject_internal_reference("recheck", replace, "verified")
        self.assertEqual(self.events("v1")[-1]["action"], "merge")

    def test_an_original_cannot_later_supply_the_executor_identity(self):
        self.manifest["before"]["evidence"] = sha("reader")
        self.anchor = put(self.order, self.manifest)
        blocked = self.invoke(connected=True, code=1)
        self.assertEqual((blocked["stage"], blocked["reason"]), ("freeze", "reused-evidence"))
        self.assertEqual(self.invoke("--status", code=1)["reason"], "reused-evidence")
        self.assertEqual(self.calls, ["implement", "freeze"])

    def test_previous_release_cannot_double_as_authority(self):
        self.manifest["authority"] = self.app.previous["evidence"]
        self.anchor = put(self.order, self.manifest)
        self.assertEqual(self.invoke(code=1)["reason"], "reused-evidence")
        self.assertFalse((self.state / "v1").exists())

    def test_restart_and_lost_write_receipt_never_repeat_the_action(self):
        first = self.invoke("--max-steps", "1", code=1)
        self.assertEqual((first["reason"], first["stage"]), ("flow-step-limit", "assure"))
        self.assertIsNotNone(first["start"])
        self.assertEqual(len(self.events("v1")), 1)
        self.assertEqual(self.invoke("--status")["head"], first["head"])
        self.assertEqual(self.invoke("--head", sha("old"), code=1)["reason"], "wrong-flow-head")
        with locked(self.state / "flow"):
            self.assertEqual(self.invoke("--head", first["head"], code=1)["reason"], "flow-busy")
        cursor = self.invoke("--head", first["head"], code=1)
        self.assertEqual((cursor["stage"], cursor["reason"]), ("implement", "approval-required"))
        request = cursor["request"]
        expired = dict(self.permit(request), issued_at=1, expires_at=10)
        self.assertEqual(self.submit(cursor, expired)["reason"], "expired-flow-approval")
        self.assertEqual(self.submit(cursor, dict(self.permit(request), request=sha("other")))["reason"],
                         "wrong-flow-approval")
        for field, value in (("issuer", sha("self")), ("decision", "hold"), ("method", "policy"),
                             ("actor", sha("approver"))):
            with self.subTest(field=field):
                invalid = dict(self.permit(request), **{field: value})
                self.assertEqual(self.submit(cursor, invalid)["reason"], "wrong-flow-approval")
        self.assertEqual(self.submit(cursor, dict(self.permit(request), command="invalid"))["reason"],
                         "invalid-fields")
        version = line(dict(version=1, tool=self.manifest["source"]["tool"], ok=True,
                            deployment_authorized=False))
        for reused in (cursor["head"], cursor["v1_head"], self.actor("implement"), self.anchor,
                       request["scope"]["repo"], fingerprint(request["scope"]),
                       sha256(line({"op": "authorize", "request": request})),
                       self.events()[0]["data"]["location"], self.events()[1]["data"]["inputs"],
                       self.events("v1")[0]["data"]["run"], sha256(line(self.events("v1")[0])),
                       self.old["image"], self.app.previous["evidence"], self.manifest["before"]["evidence"],
                       sha256(line(request)), sha256(version), sha256(version[:-1]), sha256(self.tools.exe.read_bytes())):
            with self.subTest(reused=reused):
                blocked = self.submit(cursor, dict(self.permit(request), evidence=reused))
                self.assertEqual((blocked["reason"], blocked["head"]), ("reused-evidence", cursor["head"]))
        self.approval = self.permit(request)
        sent = self.submit(cursor, self.approval)
        self.assertEqual(sent["reason"], "original-required")
        self.assertEqual(self.calls, [])
        record = self.peer("adapter", dict(op="perform", request=request, approval=self.approval))
        cursor = self.submit(sent, record)
        self.assertEqual(cursor["stage"], "freeze")
        self.drop = "reply-build"
        lost_build = self.invoke("--head", cursor["head"], connected=True, code=1)
        self.assertEqual((lost_build["stage"], lost_build["pending"]), ("build", "original"))
        self.assertEqual(self.events()[-1]["action"], "sent")
        self.drop, self.pause = None, "dry-run"
        cursor = self.invoke("--head", lost_build["head"], connected=True, code=1)
        self.assertEqual(cursor["reason"], "approval-required")
        self.assertNotIn("dry-run", self.calls)
        path = self.root / "suite.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        self.assertEqual(self.invoke("--head", cursor["head"], connected=True, code=1)["reason"],
                         "unanchored-original")
        path.write_bytes(original)
        self.drop, self.pause = "write", None
        lost = self.invoke("--head", cursor["head"], connected=True, code=1)
        self.assertEqual((lost["stage"], lost["pending"], lost["reason"]),
                         ("measure", "original", "channel-closed"))
        self.assertEqual(self.events()[-1]["action"], "seen")
        self.assertEqual(self.events("v1")[-1]["action"], "claim")
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.invoke("--head", lost["head"], code=1)["reason"], "original-required")
        different = dict(self.results[lost["request_hash"]], evidence=sha("other"))
        self.assertEqual(self.submit(lost, different)["reason"], "receipt-conflict")
        self.drop, self.pause = None, "publish"
        cursor = self.invoke("--head", lost["head"], connected=True, code=1)
        self.assertEqual(self.lookups, [lost_build["request_hash"], lost["request_hash"]])
        self.assertEqual(self.calls.count("build"), 1)
        self.assertEqual((cursor["stage"], cursor["reason"]), ("publish", "approval-required"))
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.calls.count("measure"), 3)
        bad = dict(self.permit(cursor["request"]), evidence=request["scope"]["repo"])
        self.assertEqual(self.submit(cursor, bad)["reason"], "reused-evidence")
        self.assertEqual(self.invoke("--status")["head"], cursor["head"])
        # A v1 contradiction arriving after gate invalidates even a previously admitted flow.
        app = self.app
        app.executable = self.tools.exe
        app.save()
        result = self.results[lost["request_hash"]]["data"]
        app.put("result", dict(result, actual=200, evidence=sha("contradiction")))
        self.assertEqual(app.cli("finish", "--result", "result", state=self.state / "v1",
                                 code=1)["reason"], "receipt-conflict")
        self.pause = None
        self.assertEqual(self.invoke("--head", cursor["head"], connected=True,
                                     code=1)["reason"], "receipt-conflict")
        self.assertNotIn("publish", self.calls)

    def test_unknown_write_is_a_durable_v1_stop(self):
        def unknown(action, record):
            if action == "measure" and self.writes:
                record["data"].update(outcome="unknown", actual=None)

        self.alter = unknown
        stopped = self.invoke(connected=True, code=1)
        self.assertEqual(stopped["reason"], "non-replayable")
        self.assertEqual(self.events("v1")[-1]["data"]["outcome"], "unknown")
        again = self.invoke("--head", stopped["head"], connected=True, code=1)
        self.assertEqual((again["reason"], again["head"]), ("non-replayable", stopped["head"]))
        self.assertEqual(self.writes, 1)
        self.assertEqual(self.calls[-1], "measure")

    def test_changed_mapping_cannot_reach_the_initial_plan(self):
        def change(action, record):
            if action == "observe":
                record["data"]["live"]["build"]["mapping"]["evidence"] = sha("other registry proof")
        self.alter = change
        self.stopped_at_intake("observe", "candidate-build-mismatch", "observe")
        self.assertEqual((self.events("v1")[-1]["action"], self.writes), ("start", 0))

    def test_recheck_mapping_drift_cannot_trigger_renewal(self):
        def change(action, record):
            if action == "recheck" and not self.renewal:
                live = record["data"]["live"]
                live["observed_at"] -= 600
                live["build"]["mapping"]["evidence"] = sha("other registry proof")
        self.alter = change
        self.stopped_at_intake("recheck", "candidate-build-mismatch", "recheck")
        self.assertNotIn("renew-dry-run", self.calls)
        self.assertEqual(self.writes, 1)

    def rejected_recheck(self, alter, reason):
        def change(action, record):
            if action == "recheck" and not self.renewal:
                alter(record["data"]["live"], record["data"]["export"])
        self.alter = change
        self.stopped_at_intake("gate", reason, "recheck")
        consume, rejected = self.events("v1")[-2:]
        self.assertEqual((consume["action"], rejected["action"]), ("consume", "rejected"))
        self.assertEqual(rejected["data"]["reason"], "stale-or-future-evidence")
        self.assertEqual(consume["data"]["sources"], [self.app.o["distribution"]["mapping"]["evidence"]])
        for k in ("live", "export"):
            self.assertEqual(consume["data"][k], self.payload("recheck")[k]["evidence"])
        self.assertEqual(self.writes, 1)
        self.assertNotIn("renew-dry-run", self.calls)

    def test_future_recheck_cannot_trigger_renewal(self):
        def change(live, export):
            live["observed_at"] += 600
        self.rejected_recheck(change, "stale-or-future-evidence")

    def test_stale_live_cannot_mask_a_non_integer_export_time(self):
        def change(live, export):
            live["observed_at"] -= 600
            export["observed_at"] = str(export["observed_at"])
        self.rejected_recheck(change, "stale-or-future-evidence")

    def test_stale_live_cannot_mask_a_fresh_export_from_before_dispatch(self):
        permit = self.permit

        def wait_to_approve(request):
            if request["action"] == "recheck":
                self.before_dispatch = int(time.time())
                self.app.observe_after(self.before_dispatch)
            return permit(request)

        def change(live, export):
            live["observed_at"] -= 600
            export["observed_at"] = self.before_dispatch

        self.permit = wait_to_approve
        self.rejected_recheck(change, "stale-or-future-evidence")

    def test_stale_live_cannot_mask_release_drift(self):
        def change(live, export):
            live["observed_at"] -= 600
            live["managed"]["image"] = sha("unexpected managed child")
        self.rejected_recheck(change, "release-drift")

    def test_stale_export_cannot_mask_resource_drift(self):
        def change(live, export):
            export["observed_at"] -= 600
            export["quotas"]["items"][0]["status"]["used"]["requests.cpu"] = "8"
        self.rejected_recheck(change, "resource-drift")

    def test_gate_consumes_both_originals_on_resource_drift(self):
        def drift(action, record):
            if action == "recheck":
                if not self.renewal:
                    record["data"]["live"]["observed_at"] -= 600
                else:
                    q = record["data"]["export"]["quotas"]["items"][0]
                    q["status"]["used"]["requests.cpu"] = "8"

        self.alter = drift
        stopped = self.invoke(connected=True, code=1)
        self.assertEqual(stopped["reason"], "resource-drift")
        consume, rejected = self.events("v1")[-2:]
        self.assertEqual((consume["action"], rejected["action"]), ("consume", "rejected"))
        for key in ("live", "export"):
            self.assertEqual(consume["data"][key], sha("recheck" + key + self.round))
        self.assertEqual([e["data"]["reason"] for e in self.events("v1") if e["action"] == "rejected"],
                         ["stale-or-future-evidence", "resource-drift"])
        for name in ("review-first", "review-second", "adjudicate", "verify-pull", "verify-rollback"):
            self.assertEqual(self.calls.count(name), 2)
        for name in ("implement", "build", "open-pr", "integrate", "main-ci", "renew-dry-run"):
            self.assertEqual(self.calls.count(name), 1)
        self.assertEqual(self.writes, 1)
        self.assertNotIn("publish", self.calls)

    def test_wrong_source_unsafe_input_and_same_tree_without_real_parents(self):
        for number in ("-1", "2", str(2**63)):
            refused = self.invoke("--authority-fd", number, "--adapter-fd", "4", code=2)
            self.assertEqual(refused["reason"], "usage")
            self.assertFalse(self.state.exists())
        saved = copy.deepcopy(self.manifest)
        for key, value, reason in (
                ("source", dict(saved["source"], tool=sha("old")), "tool-mismatch"),
                ("source", dict(saved["source"], commit=self.app.base), "wrong-assurance-revision"),
                ("workspace", sha("other"), "flow-moved"),
                ("release", "ae-cli/v1.0.0", "invalid-flow-release"),
                ("intent", dict(saved["intent"], base=self.app.base), "wrong-continuation"),
                ("command", "invalid", "invalid-fields")):
            with self.subTest(reason=reason):
                self.anchor = put(self.order, dict(saved, **{key: value}))
                self.assertEqual(self.invoke(code=1)["reason"], reason)
                self.assertFalse(self.state.exists())
        self.anchor = put(self.order, saved)
        self.order.write_bytes(self.order.read_bytes() + b" ")
        self.assertEqual(self.invoke(code=1)["reason"], "unanchored-order")
        self.assertFalse(self.state.exists())
        self.anchor = put(self.order, dict(saved, intent=dict(saved["intent"], base=saved["main"])))
        # The previous release and main have equal trees but divergent ancestry.
        self.assertEqual(self.invoke(code=1)["reason"], "diverged")
        self.assertFalse((self.state / "v1").exists())

    def test_zero_exit_with_a_false_start_report_is_not_success(self):
        path = self.tools.exe
        raw = path.read_text()
        path.write_text(raw.replace('"stage": "development-only"', '"stage": "verified"'))
        self.tools.git("add", "deploy/ae-delivery")
        tool = tool_version(path.parent / "delivery")
        self.manifest["source"].update(tool=tool, commit=self.tools.commit("fault injection"),
                                       tree=self.tools.git("rev-parse", "HEAD^{tree}"))
        self.manifest["intent"]["tool"] = tool
        self.anchor = put(self.order, self.manifest)
        refused = self.invoke(code=1)
        self.assertEqual(refused["reason"], "inconsistent-flow-result")
        self.assertEqual(self.events()[-1]["data"]["code"], 0)
        self.assertEqual(self.invoke("--head", refused["head"], code=1)["reason"], "uncertain-command")
        self.assertEqual(len(self.events("v1")), 1)

    def test_interrupted_local_call_cannot_be_inferred_from_the_old_head(self):
        result = self.invoke("--max-steps", "1", code=1)
        opts = {**self.manifest["source"], "offline": True, "trial-digests": True}
        with locked(self.state / "flow") as journal:
            journal.append("invoke", dict(command="assure", inputs=fingerprint([{}, opts]),
                                          before=result["v1_head"]))
            head = journal.head
        for flags in (("--head", head), ("--status",)):
            stopped = self.invoke(*flags, code=1)
            self.assertEqual((stopped["reason"], stopped["head"]), ("uncertain-command", head))
        self.assertEqual(self.events()[-1]["action"], "invoke")
        self.assertEqual(len(self.events("v1")), 1)
        self.state.rename(self.root / "lost")
        self.assertEqual(self.invoke(code=1)["reason"], "missing-flow-state")
        self.assertFalse(self.state.exists())

    def test_same_tree_with_reversed_or_extra_parents_cannot_start(self):
        app, main = self.app, self.manifest["main"]
        tree = app.git("rev-parse", main + "^{tree}")
        previous = app.previous["commit"]
        for parents in ((previous, main), (main, previous, app.base)):
            args = [word for oid in parents for word in ("-p", oid)]
            fake = app.git("commit-tree", tree, *args, "-m", "same tree")
            self.manifest["intent"]["base"] = fake
            self.anchor = put(self.order, self.manifest)
            self.assertEqual(self.invoke(code=1)["reason"], "wrong-continuation")
            self.assertFalse(self.state.exists())


class ReleaseProofs(unittest.TestCase):
    """Focused validator negatives, separate from the real CLI chain above."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from delivery.experiments import ResponseIndex
        from delivery.flow import Flow

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runbook = run = object.__new__(Flow)
        run.stops, run.stop_cursor = SimpleNamespace(events=[]), 0
        run.root = Path(temp.name).resolve()
        run.scope = dict(admission=sha("dry"), probe=sha("probe"), node="original-node")
        run.responses = ResponseIndex(sha("tool"))
        run.review_rounds = {}
        run.spent, run.facts, run.files = set(), set(), {}
        run.tool_facts, run.application_facts = set(), set()
        self.post = dict(event="push", ref="refs/heads/main", repository="example/project",
                         before="a" * 40, after="b" * 40, tree="c" * 40)
        self.report = dict(trigger=self.post, workflow=".github/workflows/ci.yml", run="new-run",
                           tested=self.post["after"], started_at=100, completed_at=120, jobs={
                               name: dict(run="new-run", conclusion="success", tested=self.post["after"],
                                          evidence=sha(name))
                               for name in ("backend", "ae-cli", "frontend", "deploy-static")})
        self.window = SimpleNamespace(at=125, data=self.report)

    def test_later_tool_material_conflicts_with_an_earlier_application_fact(self):
        from delivery.common import Blocked
        from delivery.peers import ReviewEvidence
        from delivery.workflow import reserve_review

        run = self.runbook
        facts = ReviewEvidence(sha("tool"))
        reserve_review(run, facts, texts=('{"result": [ 200, 403 ], "text": "a  b"}',))
        run.fact(sha256(line({"text": "a b", "result": [200, 403]})), origin=run.tool_facts)
        with self.assertRaisesRegex(Blocked, "tool-observation-in-application"):
            run.fact(sha256(line({"text": "a  b", "result": [200, 403]})), origin=run.tool_facts)

    def test_frozen_cases_share_the_formal_order_grammar(self):
        from delivery.assurance import frozen_suite
        from delivery.common import Blocked

        cases = [dict(id="allowed", steps=[step()]), dict(id="denied", steps=[step(expect=403)])]
        rule = dict(expect="authorization", positive=["allowed"], negative=["denied"])
        source = dict(version=1, start=sha("start"), tree="a" * 40, commit="b" * 40,
                      executor=sha("executor"), requirements={"access": rule}, cases=cases)

        def check(value):
            return frozen_suite(line(value), sha256(line(value)), {"criteria": sha("tool")},
                                start=source["start"], candidate=source["commit"], tree=source["tree"])

        self.assertEqual(check(source), source)
        for key in ("commit", "tree", "start"):
            with self.subTest(key=key), self.assertRaisesRegex(Blocked, "wrong-application-suite"):
                check(dict(source, **{key: sha("other") if key == "start" else "c" * 40}))
        for wrong, reason in ((dict(negative=[]), "missing-polarity"),
                              (dict(negative=["allowed"]), "conflicting-coverage"),
                              (dict(negative=["unknown"]), "unmapped-sample")):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(Blocked, reason):
                check(dict(source, requirements={"access": dict(rule, **wrong)}))
        for steps, reason in (([], "empty-case"), ([step(), step()], "duplicate-step"),
                              ([step(mode="other")], "invalid-mode"), ([step(expect=600)], "invalid-observation")):
            with self.subTest(steps=steps), self.assertRaisesRegex(Blocked, reason):
                check(dict(source, cases=[dict(cases[0], steps=steps), cases[1]]))

    def test_idle_check_preserves_queued_bytes_and_detects_eof(self):
        from delivery.common import Blocked
        from delivery.flow import check_idle

        reader, writer = socket.socketpair()
        with reader, writer:
            check_idle(reader)
            writer.sendall(b"\n")
            with self.assertRaisesRegex(Blocked, "invalid-flow-frame"):
                check_idle(reader)
            self.assertEqual(reader.recv(1), b"\n")
            writer.shutdown(socket.SHUT_WR)
            with self.assertRaisesRegex(Blocked, "channel-closed"):
                check_idle(reader)

    def test_canonical_frame_requires_literal_utf8_and_one_lf(self):
        from delivery.common import Blocked
        from delivery.flow import frame

        packet = {"waiting": "原件"}
        raw = line(packet)
        self.assertEqual(frame(raw), packet)
        for wrong in (raw[:-1], raw + b"\n", raw[:-1] + b"\r\n", raw[:-1] + b" \n",
                      b'{"waiting":"\\u539f\\u4ef6"}\n', b'{"n":1,"n":1}\n', b'{"n":1.0}\n',
                      raw + raw, b'{"n":"\xff"}\n'):
            with self.subTest(frame=wrong), self.assertRaises((Blocked, ValueError)):
                frame(wrong)

    def test_direct_framing_errors_retain_a_bounded_digest(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from delivery.common import Blocked

        run = self.runbook
        run.args = SimpleNamespace(status=False)
        now = int(time.time())
        request = {"op": "perform", "request": {"action": "measure", "until": None},
                   "approval": {"issued_at": now, "expires_at": now + 60}}
        for i, raw in enumerate((b"{}\n\n", b"{}\nx", b"{}\n{}\n", b"x" * 256, b"{", b"")):
            a, b = socket.socketpair()
            with self.subTest(i=i), a, b, locked(run.root / str(i), create=True) as log, \
                    patch("delivery.flow.LIMIT", 128):
                run.journal, run.cursor, run.deadline = log, 0, time.monotonic() + 2
                b.sendall(raw)
                b.shutdown(socket.SHUT_WR)
                with self.assertRaises(Blocked):
                    run.exchange(a, request)
                if raw:
                    self.assertEqual([e["action"] for e in log.events], ["receiving", "seen"])
                    self.assertEqual(log.events[-1]["data"], sha256(raw[:129]))
                else:
                    self.assertEqual(log.events, [])

    def test_handoff_requires_a_real_independent_authority_and_bounded_wait(self):
        from delivery.common import Blocked
        run = self.runbook
        run.order = {"lane": "handoff"}
        run.scope["authority"] = sha("issuer")
        key = sha("request")
        approval = dict(request=key, actor=sha("actor"), issuer=sha("issuer"), decision="authorize",
                        method="human", issued_at=100, expires_at=200, evidence=sha("approval"))
        run.authorize(approval, key, 99, True, 101)
        for wrong in (dict(method="fixture"), dict(method="policy"), dict(issued_at=98),
                      dict(expires_at=101), dict(issuer=sha("another")), dict(decision="denied")):
            with self.subTest(wrong=wrong), self.assertRaises(Blocked):
                run.authorize(dict(approval, **wrong), key, 99, True, 101)
        a, b = socket.socketpair()
        with a, b:
            run.deadline = time.monotonic() + 0.1
            with self.assertRaises((Blocked, TimeoutError)):
                run.exchange(a, {"op": "authorize"})

    def timed_handoff(self, step, until, now, *, persist=None, record=None, reason=None):
        from types import SimpleNamespace
        from unittest.mock import patch
        from delivery.common import Blocked

        run = copy.deepcopy(self.runbook)
        run.scope.update(lane="test", authority=sha("issuer"))
        run.order = {"lane": "test"}
        run.head, run.steps, run.cursor = sha("v1"), 0, 0
        run.args = SimpleNamespace(status=False, max_steps=1)
        run.authority = run.adapter = None
        run.references = {}
        run.record = record
        run.guard = run.receive_previous = lambda: None
        path = run.root / step
        # Advance only when the journal builds the event, after preflight.
        with locked(path, create=not path.exists()) as log, \
                patch("delivery.flow.time.time", return_value=now), \
                patch("delivery.journal.time") as clock:
            clock.time.return_value = now if persist is None else persist
            run.journal = log
            if not log.events:
                log.append("open", {}, at=90)
            run.consume("open")
            try:
                result = run.external(step, {}, until=until, human=True)
            except Blocked as error:
                self.assertEqual(error.reason, reason)
            else:
                self.assertIsNone(reason)
                if record and record.get("outcome") == "done":
                    self.assertEqual(result.anchor, sha256(line(record)))
                else:
                    self.assertIsNone(result)
            return log.events

    def test_ordinary_handoff_checks_the_receipt_event_second_after_a_long_action(self):
        for delay, reason in ((300, None), (301, "stale-flow-receipt")):
            step = "example-" + str(delay)
            with self.subTest(delay=delay):
                first = self.timed_handoff(step, None, 99, reason="approval-required")
                key = fingerprint(first[-1]["data"])
                permit = dict(request=key, actor=sha("actor"), issuer=sha("issuer"), decision="authorize",
                              method="fixture", issued_at=99, expires_at=100, evidence=sha("approval"))
                sent = self.timed_handoff(step, None, 99, record=permit, reason="original-required")
                record = dict(request=key, approval=sha256(line(permit)), actor=permit["actor"], started_at=99,
                              at=1099, evidence=sha("original"), outcome="done", data={})
                events = self.timed_handoff(step, None, 1398, persist=1099 + delay, record=record, reason=reason)
                self.assertEqual(events[:len(sent)], sent)
                self.assertEqual([e["action"] for e in events[len(sent):]], ["seen"] if reason else ["seen", "received"])
                self.assertEqual(events[len(sent)]["data"], sha256(line(record)))

    def test_challenge_expires_at_issue_before_sent(self):
        for step in ("recheck", "publish"):
            with self.subTest(step=step):
                initial = self.timed_handoff(step, 100, 99, reason="approval-required")
                key = fingerprint(initial[-1]["data"])
                permit = dict(request=key, actor=sha("actor"), issuer=sha("issuer"), decision="authorize",
                              method="fixture", issued_at=99, expires_at=120, evidence=sha("permission"))
                events = self.timed_handoff(step, 100, 99, persist=100, record=permit)
                self.assertEqual(events, [*initial, dict(previous=fingerprint(initial[-1]), action="expired",
                                                       at=100, data=key)])
                self.assertEqual(self.timed_handoff(step, 100, 150), events)

    def test_approval_expires_at_issue_and_can_be_replaced_before_sent(self):
        for step, until in (("recheck", 110), ("publish", 110), ("measure", None)):
            with self.subTest(step=step):
                initial = self.timed_handoff(step, until, 99, reason="approval-required")
                key = fingerprint(initial[-1]["data"])
                old = dict(request=key, actor=sha("actor"), issuer=sha("issuer"), decision="authorize",
                           method="fixture", issued_at=99, expires_at=100, evidence=sha("old"))
                self.assertEqual(self.timed_handoff(step, until, 99, persist=100, record=old,
                                                    reason="expired-flow-approval"), initial)
                new = dict(old, issued_at=100, expires_at=110, evidence=sha("new"))
                sent = self.timed_handoff(step, until, 100, persist=109, record=new, reason="original-required")
                self.assertEqual(sent, [*initial, dict(previous=fingerprint(initial[-1]), action="sent",
                                                      at=109, data=new)])
                self.assertEqual(self.timed_handoff(step, until, 111, reason="original-required"), sent)

    def test_expiry_during_sent_sync_never_transmits_a_late_perform(self):
        from unittest.mock import patch
        from delivery.common import Blocked

        for until, end, reason in ((100, 110, "expired-challenge"), (None, 100, "expired-flow-approval")):
            local, peer = socket.socketpair()
            with self.subTest(until=until), local, peer, patch("delivery.flow.time.time", return_value=100):
                self.runbook.deadline = time.monotonic() + 1
                perform = dict(op="perform", request=dict(until=until), approval=dict(issued_at=99, expires_at=end))
                with self.assertRaisesRegex(Blocked, reason):
                    self.runbook.exchange(local, perform)
                peer.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    peer.recv(1)

    def test_push_ci_requires_its_own_fresh_four_jobs(self):
        from delivery.common import Blocked
        from delivery.workflow import ci_report
        run = self.runbook
        for problem in ("pull_request", "wrong-branch", "stale", "wrong-commit", "other-repo",
                        "wrong-tree", "old-run", "shared-proof", "wrong-workflow"):
            data = copy.deepcopy(self.report)
            if problem == "pull_request":
                data["trigger"]["event"] = "pull_request"
            elif problem == "wrong-branch":
                data["trigger"]["ref"] = "refs/heads/sample"
            elif problem == "stale":
                data["started_at"] -= 1
            elif problem == "wrong-commit":
                data["tested"] = self.post["before"]
            elif problem == "other-repo":
                data["trigger"]["repository"] = "another/project"
            elif problem == "wrong-tree":
                data["trigger"]["tree"] = self.post["before"]
            elif problem == "old-run":
                data["run"] = "pr-run"
            elif problem == "shared-proof":
                data["jobs"]["deploy-static"]["evidence"] = sha("frontend")
            else:
                data["workflow"] = "manual"
            self.window.data = data
            run.spent.clear()
            with self.subTest(problem=problem), self.assertRaises(Blocked):
                ci_report(run, self.window, self.post, 100, "pr-run")
        for job in self.report["jobs"]:
            for wrong in (None, {"run": "pr-run"}, {"conclusion": "failure"},
                          {"conclusion": "skipped"}, {"tested": self.post["before"]}):
                data = copy.deepcopy(self.report)
                if wrong is None:
                    del data["jobs"][job]
                else:
                    data["jobs"][job].update(wrong)
                self.window.data = data
                run.spent.clear()
                with self.subTest(job=job, wrong=wrong), self.assertRaises(Blocked):
                    ci_report(run, self.window, self.post, 100, "pr-run")
        run.spent.clear()
        self.window.data = self.report
        self.assertEqual(ci_report(run, self.window, self.post, 100, "pr-run"), "new-run")

    def test_real_pull_and_available_rollback_are_distinct_from_dry_run(self):
        from delivery.common import Blocked
        from delivery.flow import Receipt
        from delivery.workflow import readiness
        run = self.runbook
        target = dict(platform="linux/arm64", namespace="sample", repository="example.org/app", container="main")
        release = dict(version=1, target=target, commit="a" * 40, image=sha("old-image"), revision="previous",
                       tag="v1.0.0", configuration=sha("configuration"))
        run.scope.update(release="v1.1.0")
        original = run.root / "previous.json"
        old = {k: release[k] for k in ("target", "image", "commit")}
        old["evidence"] = put(original, release)
        order = dict(target=target, image=sha("child"), candidate="b" * 40, previous_release=old)
        subject = dict(target=target, node=run.scope["node"], image=order["image"], commit=order["candidate"],
                       admission=run.scope["admission"], probe=run.scope["probe"])
        ref = dict(node=run.scope["node"], pod_uid="sample", container="main")
        event = dict(ref, result="Successfully pulled", evidence=sha("pull"))
        runtime = dict(ref, platform=target["platform"], image=order["image"], evidence=sha("running"))
        pull = dict(subject=subject, source="target-runtime-pull", pod_uid=ref["pod_uid"],
                    observed_at=100, event=event, runtime=runtime)
        rollback = dict(release=release, resolved=release["image"], configuration=release["configuration"],
                        observed_at=100, valid_until=160, registry_evidence=sha("registry"),
                        restore_evidence=sha("restore"))
        for wrong, other in (
                ({"status": 201}, {}), ({"verified": True}, {}), ({"runtime": dict(runtime, platform="linux/amd64")}, {}),
                ({"subject": dict(subject, target=dict(target, namespace="other"))}, {}),
                ({"observed_at": 99}, {}), ({"runtime": dict(runtime, image=sha("index"))}, {}),
                ({"subject": dict(subject, node="elsewhere")}, {}), ({"pod_uid": "other"}, {}),
                ({"event": dict(event, pod_uid="other")}, {}), ({"runtime": dict(runtime, pod_uid="other")}, {}),
                ({"event": dict(event, node="other")}, {}), ({"runtime": dict(runtime, node="other")}, {}),
                ({"event": dict(event, container="helper")}, {}), ({"runtime": dict(runtime, container="helper")}, {}),
                ({"event": dict(event, result="Image already present on machine")}, {}),
                ({"event": dict(event, result="Pulled")}, {}), ({"event": dict(event, result="cached")}, {}),
                ({"event": dict(event, result=1)}, {}), ({"event": {"received_bytes": 10}}, {}),
                ({}, {"confirmed": True}), ({}, {"valid_until": 101}),
                ({}, {"release": dict(release, target=dict(target, platform="linux/amd64"))}),
                ({}, {"release": dict(release, target=dict(target, namespace="other"))}),
                ({}, {"configuration": sha("other")}), ({}, {"resolved": order["image"]}),
                ({}, {"registry_evidence": sha("pull")}), ({}, {"restore_evidence": sha("registry")})):
            claims = {"verify-pull": dict(pull, **wrong), "verify-rollback": dict(rollback, **other)}
            run.external = lambda name, *_args, **_kw: Receipt(claims[name], sha(name), sha(name+"a"), 100, 101)
            run.spent.clear()
            with self.subTest(pull=wrong, rollback=other), self.assertRaises(Blocked):
                readiness(run, order, set())
        claims = {"verify-pull": pull, "verify-rollback": rollback}
        run.spent.clear()
        original.unlink()
        with self.assertRaises(FileNotFoundError):
            readiness(run, order, set())
        run.spent.clear()
        put(original, dict(release, tag="v0.9.0"))
        with self.assertRaisesRegex(Blocked, "unanchored-original"):
            readiness(run, order, set())
        run.spent.clear()
        put(original, release)
        self.assertEqual(readiness(run, order, set())[0], 160)
