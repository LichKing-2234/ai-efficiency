"""One synthetic source stream behind the real write-once store, collector and reducers."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_isolated as unit
import test_delivery_isolated_directory as sample
from test_delivery_isolated_observations import Stream, SITE, raw
from test_delivery_isolated_catalog import model
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from isolated import actions, directory, field, policy, preparation, store


class Reopen(unit.Offline):
    """No authority, Git, controller, process, socket or browser. The order and machine edges are doubles."""

    def setUp(self):
        super().setUp()
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.rows, source, ops = sample.sample()
        self.freeze = dict(directory=directory.bind(source, self.rows), operations=ops)
        self.actor = fingerprint("actor")
        self.instance = dict(id=SITE+"-candidate", resources=dict(probe=dict(id="sample")))
        self.audit = dict(database=dict(writes=[], active=True, rows=model()["all"]),
                          ingress=[dict(event="open", site=SITE, slot="candidate", at_ns=1)])
        self.calls, self.originals = [], {}
        self.damage = False
        owner = self
        prior = store.Facts.prior

        def previous(facts, operation):
            if operation in (["provision"], ["build"]):
                return dict(preflight=dict(inventory={}), inputs=dict(builder="example"))
            return prior(facts, operation)

        class Local(actions.Station):
            def __init__(self, context, facts, slot):
                self.ctx, self.facts, self.id = context, facts, facts.key
                self.s = dict(local=context.site["local"], slot=slot, adapter=fingerprint("sample"),
                              executors=dict(candidate=context.args["executor"]))
                self.machine = SimpleNamespace(run_probe=owner.probe)

            def active(self, **kwargs):
                pass

            def runtime(self, instance, proof):
                return dict(instance=fingerprint(instance))

            def capacity(self):
                return {}

        for mocked in (patch.object(field, "Scope", lambda job: job.ctx), patch.object(field, "permit"),
                       patch.object(field, "assigned", return_value=self.instance), patch.object(field, "Station", Local),
                       patch.object(field, "created", return_value=dict(instance=self.instance)),
                       patch.object(field, "inspection", return_value={}), patch.object(field, "previous", return_value={}),
                       patch.object(field, "unaffected", return_value={}), patch.object(preparation, "resume"),
                       patch.object(store.Facts, "prior", previous)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def probe(self, holder, script, command, *args):
        if command == "read-audit":
            return self.audit
        key = args[0]
        if command == "original":
            value = self.originals[key]
            return dict(raw=value.decode(), sha=sha256(value))
        self.assertNotIn(key, self.originals)
        if command == "witness":
            point = args[1]
            stamp = 1 if point == "before" else 10**12+1
            value = canonical(dict(point=point, at_ns=stamp, started_ns=stamp, key=key, data=self.audit))
            self.originals[key] = value
            return sha256(value)
        params = decode(args[1].encode())
        self.assertEqual(script, actions.probe_source(command, params))
        self.calls.append(params["number"])
        stream = Stream(params["number"], key=key)
        self.assertEqual(stream.probe, command)
        if self.damage:
            stream.replace("principal", role="user")
        self.originals[key] = raw(stream.rows)
        return stream.result

    def job(self, n):
        item = next(x for x in self.rows if x["parameters"]["number"] == n)
        scope = dict(anchor=fingerprint("anchor"))
        args = dict(case=item["case"], step=item["step"], instance=self.instance["id"],
                    mode="write" if n in (12, 210) else "read", token=fingerprint(["token", n]),
                    executor=policy.executor(fingerprint("sample"), "candidate", self.rows),
                    assignment=fingerprint(["assignment", n]))
        job = SimpleNamespace(root=self.root, accepted=dict(request=fingerprint(n), operation=fingerprint(["sample", n]),
             actor=self.actor, approval=fingerprint("example")), request=dict(scope=scope, arguments=args, action="measure"))
        job.ctx = SimpleNamespace(action="measure", job=job, args=args, scope=scope, plan=dict(freeze=self.freeze),
            baseline={}, site=dict(local=dict(name=SITE)), bindings=dict(candidate=self.rows),
            base=dict(limits=dict(evidence=8*1024**2)), policy=dict(expires_at=10**12),
            flow=dict(control=dict(field_actors=dict(measure=self.actor))))
        return job

    def test_entry_original_wait_verify_do_not_measure_again(self):
        for n in (1, 2):
            job = self.job(n)
            response = field.perform(job)
            self.assertEqual(response["data"].get("outcome"), "observed", response["data"])
            facts = store.Facts(self.root, job.accepted["request"]).load()
            self.assertEqual(facts.get("directory-step")["number"], n)
            self.assertEqual(facts.get("measurement-proof")["directory-step"], facts.index["directory-step"])
            field.wait(job, 1)
            self.assertEqual(field.original(job), response)
            self.assertEqual(field.verify(job), response)
            with self.assertRaises(Blocked):
                field.perform(job)
        self.assertIn("driver-exit", facts.get("measurement-proof"))
        self.originals[job.accepted["request"][7:]] += b" "
        with self.assertRaisesRegex(Blocked, "changed-isolated-measurement"):
            field.verify(job)
        self.assertEqual(self.calls, [1, 2])

    def test_first_failure_seals_raw_no_success_no_following_write(self):
        self.damage = True
        job = self.job(1)
        failed = field.perform(job)
        self.assertEqual(failed["outcome"], "unknown")
        self.assertEqual(failed["data"]["reason"], "wrong-directory-actor")
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("events"), self.originals[facts.key[7:]])
        self.assertFalse({"measurement-proof", "counts"} & facts.index.keys())
        field.wait(job, 1)
        self.assertEqual(field.original(job), failed)
        self.assertEqual(field.verify(job), failed)
        with self.assertRaises(Blocked):
            field.perform(job)
        for n in (2, 12, 210):
            missing = self.job(n)
            self.assertEqual(field.perform(missing)["outcome"], "unknown")
            self.assertNotIn("measurement-proof", store.Facts(self.root, missing.accepted["request"]).load().index)
        self.assertEqual(self.calls, [1])
