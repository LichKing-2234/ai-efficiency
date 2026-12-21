"""Synthetic inputs only. Never inherit a real HOME, Git config or kubectl."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]
CLI = DEPLOY / "ae-delivery"
sys.path.insert(0, str(DEPLOY))


def sha(value):
    return "sha256:" + hashlib.sha256(str(value).encode()).hexdigest()


def step(name="page", expect=200, mode="read"):
    return {"id": name, "expect": expect, "mode": mode}


def order(tool, candidate):
    target = {"context": "sample", "namespace": "sandbox", "workload": "server",
              "container": "main", "repository": "example.org/app", "platform": "linux/arm64"}
    resources = {"requests": {"cpu": "10m", "memory": "64Mi", "ephemeral-storage": "50Mi"},
                 "limits": {"cpu": "12m", "memory": "76Mi", "ephemeral-storage": "100Mi"}}
    image = sha("candidate")
    main = {"name": "main", "image": "example.org/app@" + image, "resources": resources}
    probe = {"apiVersion": "v1", "kind": "Pod",
             "metadata": {"name": "probe", "namespace": "sandbox"},
             "spec": {"restartPolicy": "Never", "containers": [main]}}
    return {"version": 1, "tool": tool, "target": target, "image": image, "candidate": candidate,
            "suite": sha("suite"), "environment": sha("environment"), "fixture": sha("fixture"),
            "admission": {name: sha(name) for name in ("annotations", "scheduling", "security")},
            "cases": [{"id": "example/ok + v=2,b", "steps": [step()]}], "probe": probe,
            "reserve": {"pods": "1", "requests.cpu": "100m", "requests.memory": "128Mi"}}


def policy(kind, name, spec):
    return {"kind": kind, "apiVersion": "v1", "metadata": {"namespace": "sandbox", "name": name},
            "spec": spec}


def quota(name, hard, used):
    return dict(policy("ResourceQuota", name, {"hard": hard}),
                status={"hard": hard.copy(), "used": used})


def snapshot(target):
    limits = policy("LimitRange", "bounds", {"limits": [
        {"type": "Container", "min": {"cpu": "10m", "memory": "8Mi"},
         "maxLimitRequestRatio": {"cpu": "1200m", "memory": "1.2", "ephemeral-storage": "2"}}]})
    quotas = quota("capacity", {"count/pods": "6000", "requests.cpu": "24",
                                "requests.memory": "16000Mi"},
                   {"count/pods": "1020", "requests.cpu": "7700m", "requests.memory": "2880Mi"})
    return {"target": target.copy(), "observed_at": int(time.time()) - 5,
            "challenge": "initial", "evidence": sha("initial-export"),
            "limits": {"apiVersion": "v1", "kind": "LimitRangeList",
                       "metadata": {"resourceVersion": "1"}, "items": [limits]},
            "quotas": {"apiVersion": "v1", "kind": "ResourceQuotaList",
                       "metadata": {"resourceVersion": "2"}, "items": [quotas]}}


class Sandbox(unittest.TestCase):
    executable = CLI

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "app"
        self.state = self.root / "state"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "python3").symlink_to(sys.executable)
        (self.bin / "git").symlink_to(shutil.which("git"))
        self.env = {"HOME": str(self.root), "PATH": str(self.bin), "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "",
                    "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1",
                    "GIT_NO_REPLACE_OBJECTS": "1", "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false"}
        self.repo.mkdir()
        hooks = self.root / "empty-hooks"
        hooks.mkdir()
        self.git("-c", "core.hooksPath=" + str(hooks), "init", "-q", "--template=",
                 "--initial-branch=main")
        self.git("config", "core.hooksPath", str(hooks))
        self.git("config", "user.name", "alice")
        self.git("config", "user.email", "alice@example.com")
        self.base = self.commit("baseline")
        self.candidate = self.commit("new")
        self.o = order(self.cli("version")["tool"], self.candidate)
        self.previous = {"target": self.o["target"].copy(), "commit": self.base,
                         "image": sha("managed"), "evidence": sha("release-original")}
        self.x = snapshot(self.o["target"])
        managed = {"commit": self.base, "image": sha("managed")}
        self.live = {"target": self.o["target"].copy(), "observed_at": int(time.time()) - 5,
                     "challenge": "initial", "evidence": sha("initial-live"),
                     "managed": managed, "running": [dict(managed, id="one")], "replicas": 1,
                     "build": {"commit": self.candidate, "image": self.o["image"]}}
        self.save()

    def git(self, *args):
        return subprocess.run(["git", "--no-lazy-fetch", "--no-replace-objects", *args],
                              cwd=self.repo, env=self.env, capture_output=True, timeout=30,
                              text=True, check=True).stdout.strip()

    def commit(self, message):
        self.git("commit", "-qm", message, "--allow-empty")
        return self.git("rev-parse", "HEAD")

    def put(self, name, value):
        (self.root / name).write_text(json.dumps(value))

    def save(self):
        self.put("order", self.o)
        self.put("live", self.live)
        self.put("export", self.x)

    def cli(self, command, *args, code=0, state="state"):
        cmd = [self.executable, command]
        if command != "version":
            cmd += ["--order", "intent" if command == "start" else "order"]
        if command not in ("version", "compare", "resources"):
            cmd += ["--state", state]
        result = subprocess.run([*cmd, *args], cwd=self.root, env=self.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.returncode, code, (command, result.stdout))
        response = json.loads(result.stdout)
        self.assertIs(response["deployment_authorized"], False)
        self.assertIs(response["ok"], code == 0)
        return response

    def instance(self, name):
        data = {"order": self.binding, "id": name, "image": self.o["image"],
                "suite": self.o["suite"], "fixture": self.o["fixture"],
                "environment": self.o["environment"], "evidence": sha("instance-" + name)}
        if "distribution" in self.o:
            mapping = self.o["distribution"]["mapping"]
            platform = self.o["distribution"]["acceptance_platform"]
            data.update(platform=platform, image=mapping["images"][platform],
                        index=mapping["index"], build=mapping["build"], commit=self.o["candidate"])
        return data

    def before_build(self, base=None, include_source=False):
        intent = {k: self.o[k] for k in ("version", "tool", "target")}
        if include_source:
            intent["previous_release"] = self.previous
        intent["base"] = base or self.live["managed"]["commit"]
        self.put("intent", intent)
        before = {k: v for k, v in self.live.items() if k != "build"}
        before.update(challenge="initial", observed_at=int(time.time()) - 5, evidence=sha("before"))
        self.put("before", before)

    def start(self, base=None, state="state", include_source=False):
        self.before_build(base, include_source)
        receipt = self.cli("start", "--repo", "app", "--live", "before", state=state)
        self.o["start"] = receipt["head"]
        self.o["previous_release"] = self.previous
        for data in (self.live, self.x):
            data.update(challenge=receipt["head"], observed_at=int(time.time()))
        self.save()
        return receipt

    def plan(self, offline=False, admit=True):
        if offline:
            self.save()
        else:
            self.start()
        return self.install_instances(self.cli("plan", "--offline") if offline else self.formal(), admit)

    def formal(self, repo="app", code=0):
        self.save()
        return self.cli("plan", "--repo", repo, "--live", "live", "--export", "export", code=code)

    def fresh_plan_inputs(self, attempt):
        for role, data in (("live", self.live), ("export", self.x)):
            data.update(evidence=sha(role + "-" + str(attempt)), observed_at=int(time.time()))

    def observe_after(self, cutoff):
        # A timer wake-up does not prove that the wall clock crossed the
        # boundary. Re-read the clock only, never retry a delivery command.
        deadline = time.monotonic() + 2
        while True:
            now = time.time()
            self.assertGreaterEqual(now, cutoff)
            if int(now) > cutoff:
                return int(now)
            self.assertLess(time.monotonic(), deadline, "wall clock did not advance")
            time.sleep(max(0.01, cutoff + 1 - now))

    def install_instances(self, result, admit=True):
        self.binding = result["order"]
        self.initial_time = result["baseline"]["observed_at"] if result["baseline"] else 0
        self.put("first", self.instance("first"))
        self.put("second", self.instance("second"))
        if result["baseline"]:
            observed = self.observe_after(result["admission_after"])
            self.receipt = {"source": "approved-server-dry-run", "order": self.binding,
                            "target": result["baseline"]["comparison"]["target"],
                            "plan": result["head"], "probe": result["probe"], "image": self.o["image"],
                            "dryRun": "All", "status": 201, "observed_at": observed,
                            "checks": {k: {"verified": True, "actual": v}
                                       for k, v in self.o.get("admission", {}).items()},
                            "evidence": sha("admission")}
            if admit:
                self.admit()
        return result

    def admit(self, receipt=None, code=0):
        self.put("receipt", self.receipt if receipt is None else receipt)
        return self.cli("admission", "--receipt", "receipt", code=code)

    def fresh_admission(self):
        cutoff = self.cli("status")["admission_after"]
        return self.admit(dict(self.receipt, evidence=sha("replacement-" + str(cutoff)),
                               observed_at=self.observe_after(cutoff)))

    def take(self, instance="first", code=0):
        return self.cli("claim", "--instance", instance, code=code)

    def approval(self, held, actor, steps, decision="not-sent"):
        return {"source": "independent-review", "order": self.binding,
                "token": held["token"], "instance": actor, "decision": decision,
                "evidence": sha("review-" + held["token"]),
                "checks": [{"case": held["case"], "step": s["id"],
                            "evidence": sha(held["token"] + s["id"])} for s in steps]}

    def finish(self, claim, outcome="observed", actual=None, code=0):
        result = {k: claim[k] for k in ("token", "instance", "case", "step")}
        if actual is None and outcome == "observed":
            actual = claim["expect"]
        self.put("result", dict(result, actual=actual, outcome=outcome, evidence=sha(claim["token"])))
        return self.cli("finish", "--result", "result", code=code)

    def refresh(self):
        challenge = self.cli("merge")["challenge"]
        observed = self.observe_after(self.initial_time)
        for name, data in [("live", self.live), ("export", self.x)]:
            data.update(challenge=challenge, observed_at=observed, evidence=sha(name + challenge))
        self.save()

    def gate(self, code=0):
        return self.cli("gate", "--repo", "app", "--live", "live", "--export", "export", code=code)
