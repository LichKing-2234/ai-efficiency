"""Anonymous post-merge inputs. No issuance, browser, API, runtime or external validator."""
import os
import time
from copy import deepcopy
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import test_delivery_isolated as unit
import test_delivery_isolated_intake as supplied
from test_delivery_isolated_business import synthetic_entry, synthetic_packet
from test_delivery_isolated_observations import Stream, VERSION, raw, settings
from test_delivery_isolated_prepare import temporary
from delivery import assurance, peers, workflow
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.field_port import FieldJob
from delivery.flow import frame, wire
from delivery.private_order import suite_for
from isolated import actions, business, field, formal, policy, preparation, probe, promotion, readback, relay
from isolated import scenarios, site_check, site_effects, site_probe, site_window, store


class Read(Stream):
    """An ordinary application stream. Proofs and the passive ledger are made from separate sources."""

    def __init__(self, number, site, key, change):
        self.change = change
        super().__init__(number, site=site, key=key)

    def snapshot(self):
        view = super().snapshot()
        if self.n == 24:
            view["section"] = 0
        if self.n == 11:
            view["label"] = self.cat.path(999)
        return view

    def perform(self, step):
        if step == "cold":
            self.state("cold-entry")
            self.exchange(probe.lookup(selected=self.cat.target))
            data = decode(self.rows[-1]["body"].encode())
            data["data"]["selected"] = dict(external_id=self.cat.target, name=self.cat.name,
                                             display_path=self.cat.path(999))
            self.rows[-1].update(probe.body_fact(probe.OPTIONS, canonical(data)))
            if self.change.get("members"):
                self.exchange(probe.candidates(self.db["source"], self.cat.target))
            self.pause("cold-readback")
            self.state("cold-resolved")
            return
        super().perform(step)
        if step == "permissions" and "notice" in self.change:
            status = self.change["notice"]
            rid = self.emit("service", channel="browser", method="GET", path=probe.NOTIFY,
                            query="", query_keys=[], body=None)
            self.emit("response", request=rid, path=probe.NOTIFY, channel="browser", status=status)
            if status >= 400:
                self.emit("error", request=rid, status=status)
        if step == "wait-700":
            if self.change.get("preload"):
                self.exchange(probe.lookup())
            if self.change.get("legacy"):
                self.exchange(probe.LEGACY+"?source_id=10")
                self.rows[-1].update(probe.body_fact(probe.LEGACY, canonical(dict(code=200, data=dict(items=[])))))
            if "source" in self.change:
                rid = self.exchange(probe.CONFIGS)
                source = self.change["source"]
                if source is None:
                    self.rows.pop()
                    self.rows[-1]["status"] = 503
                    self.emit("error", request=rid, status=503)
                    self.emit("body", request=rid, **probe.body_fact(probe.CONFIGS, canonical(dict(code=503))))
                else:
                    self.rows[-1].update(probe.body_fact(probe.CONFIGS, canonical(settings(self.data(source == "B")))))


def response(status=200, size=0, sha=None):
    return dict(status=status, size=size, sha=sha, encoding=None)


class Guest:
    """Exercise the actual journal appender and window readers against a private synthetic filesystem."""

    def __init__(self, test, site):
        self.calls, self.originals, self.change = [], {}, {}
        self.witnesses = {}
        self.site = site
        self.path = temporary(test)
        self.database = probe.Directory(site).expected([10, 11], [1, 2, 3, 4, 5])
        self.audit = dict(directory=dict(self.database, stamp=[3, "1"*32], clock=[3000000, 2000000]),
                          approval=dict(active=True, writes=[], rows=self.database["all"]),
                          sources=[[i, i+1, False, False, False, "100"] for i in (10, 11)],
                          notifications=[[1, False, "generic_webhook", "none", False, False, "103"]])
        for part in (patch.dict(os.environ, AE_ISOLATED_PACKAGES="1", AE_ISOLATED_SLOT="promoted",
                                AE_ISOLATED_SITE=site), patch.object(probe, "RECEIPTS", self.path),
                     patch.object(relay, "RECEIPTS", self.path),
                     patch.object(probe, "database", side_effect=lambda arg: self.audit if arg == "audit" else None)):
            part.start()
            test.addCleanup(part.stop)
        self.audit_log = relay.Audit()
        test.addCleanup(self.audit_log.tail.close)
        test.addCleanup(self.audit_log.traffic.close)
        self.call("GET", probe.READY, response())
        for _ in range(2):
            self.call("POST", relay.LOGIN, response())
            self.call("GET", probe.ME, response())

    def call(self, method, path, reply, pending=False):
        request = self.audit_log.mark("receive", method=method, target=relay.route(path))
        if not pending:
            self.audit_log.mark("complete", request=request, reply=reply)
        return request

    def run_probe(self, holder, code, command, *args):
        self.calls.append(command)
        if command == "original":
            b = (self.witnesses if args[0] in self.witnesses else self.originals)[args[0]]
            return dict(raw=b.decode(), sha=sha256(b))
        if command in ("site-window", "site-verify"):
            assert code == site_window.driver()
            return site_probe.sample(int(args[0]), *args[1:])
        if command == "read-fixture":
            return self.database
        if command in ("read-audit", "witness"):
            audit = probe.audit()
            audit["database"] = audit["database"]["approval"]
            if command == "read-audit":
                return audit
            key, point = args
            assert key not in self.witnesses
            now = time.time_ns()
            data = {k: self.runtime[k] for k in ("network", "health")} if point == "runtime" else audit
            start = 1 if point == "before" and self.change.get("overlap") else now
            self.witnesses[key] = wire(dict(key=key, point=point, data=data, started_ns=start, at_ns=now))
            return sha256(self.witnesses[key])
        key, params = args
        n = decode(params.encode())["number"]
        assert command == scenarios.NAMES[n]
        assert key not in self.originals
        stream = Read(n, self.site, key, {} if self.witnesses else self.change)
        rows = stream.rows
        rows[0]["at_ns"] = time.time_ns()
        replies = {r["request"]: r for r in rows if r["event"] == "response"}
        bodies = {r["request"]: r for r in rows if r["event"] == "body"}
        requests = [r for r in rows if r["event"] == "service" and r["channel"] != "relay"]
        if self.change.get("swapped"):
            requests[:2] = reversed(requests[:2])
        for r in requests:
            target = r["path"]
            reply = replies[r["seq"]]
            if r["channel"] == "browser":
                target += "?" + r.get("document", r["query"])
            fact = response(reply["status"])
            if urlsplit(target).path in relay.TRACKED:
                content = bodies.get(r["seq"], reply)
                fact.update(size=content["size"], sha=content["sha"])
                if self.change.get("conflict"):
                    fact["sha"] = fingerprint("unrelated")
            self.call(r["method"], target, fact)
        if self.change.get("write"):
            assert not self.audit_log.allows("PUT", relay.SAVE, b"")
        if self.change.get("missing"):
            self.call("GET", probe.CONFIGS, None, pending=True)
        if self.change.get("extra"):
            self.call("GET", probe.NOTIFY, response())
        if self.change.get("source_change"):
            self.audit["sources"][0][1] += 1
        if self.change.get("notice_change"):
            self.audit["notifications"][0][-1] = "104"
        if self.change.get("config_change"):
            self.audit["directory"]["stamp"][1] = "2"*32
        rows[-1]["at_ns"] = time.time_ns()
        self.originals[key] = raw(rows)
        return stream.result


class Site(unit.Offline):
    def prepare(self, numbers=(11, 24, 2), *, split=False):
        source = supplied.Intake()
        self.addCleanup(source.doCleanups)
        source.setUp()
        self.root, self.repo, self.source = source.root, source.repo, source.source
        self.custody = temporary(self)
        doc = frame(source.kw["originals"]["oracle.json"])
        rows = doc["bindings"]["candidate"]
        if split:
            positive = doc["requirements"]["example"]["positive"]
            doc["requirements"]["another"] = dict(expect="separate sample", positive=[positive.pop()],
                                                  negative=[positive.pop()])
        doc["bindings"]["promoted"] = [
            dict(rows[n-1], case=case, step=kind) for case in doc["requirements"]
            for kind, n in zip(site_check.COLUMNS, numbers)]
        self.oracle = wire(doc)
        source.kw["originals"]["oracle.json"] = self.oracle
        source.kw["references"]["oracle.json"] = sha256(self.oracle)
        self.files = source.compile()["files"]
        self.config = frame(self.files["field.json"])
        self.flow = frame(self.files["flow.json"])
        self.requirement = frame(self.files["requirement.json"])
        self.inspector = doc["inspector"]
        for k, v in self.files.items():
            store.put(self.root / k, v)
        original = patch.object(assurance, "check_source")
        original.start()
        self.addCleanup(original.stop)
        # Define independent synthetic choices before constructing any guest stream.
        plans = {}
        for row in doc["bindings"]["promoted"]:
            d = business.definition_for(self.config["prepare"], row["probe"], row["parameters"])
            spec = synthetic_packet(d)
            if row["parameters"]["number"] == 2:
                spec["checks"] = synthetic_entry()["checks"]
            plans.setdefault(row["case"], {})[row["step"]] = dict(action=fingerprint(row), predicates=spec,
                    effects={k: True for k in site_effects.effects_for(definition=d)})
        self.private = dict(version=1, source=self.source, commission=fingerprint("test-commission"),
                            inspector=self.inspector, oracle=sha256(self.oracle), nonce=fingerprint("example-only")[7:],
                            checks=plans)
        self.secret = self.packet(self.private)
        self.early = site_check.precheck(source=self.source, oracle=self.oracle, **self.secret)
        self.bound = site_check.bind(files=self.files, **self.secret)
        self.assertEqual(self.early, {k: self.bound[k] for k in self.early})
        self.binding = sha256(wire(self.bound))

    @staticmethod
    def packet(doc):
        raw = wire(doc)
        return dict(packet=raw, anchor=sha256(raw), inspector=doc["inspector"], commission=doc["commission"])

    def test_before_and_after_registration_without_publishing_private_point_values(self):
        self.prepare()
        self.assertEqual(set(self.early), set("version source commission inspector oracle anchor promoted".split()))
        self.assertEqual(set(self.bound)-set(self.early), {"order", "field", "requirement", "previous"})
        rows = frame(self.oracle)["bindings"]["promoted"]
        self.assertEqual(self.early["promoted"], fingerprint(rows))
        self.assertEqual(self.bound["order"], sha256(self.files["flow.json"]))
        self.assertNotEqual(self.bound["order"], fingerprint(self.flow))
        for value in (self.private["nonce"], "checks", "predicates", "effects", "entry.source"):
            self.assertNotIn(value.encode(), wire(self.bound))
        other = frame(self.oracle)
        other["red"]["step"] = other["bindings"]["candidate"][0]["step"]
        other["red"]["case"] = other["bindings"]["candidate"][0]["case"]
        private = dict(self.private, oracle=sha256(wire(other)))
        with self.assertRaisesRegex(Blocked, "wrong-red-comparison"):
            site_check.precheck(source=self.source, oracle=wire(other), **self.packet(private))
        for issue in ("other", "empty", "action", "omission", "predicate", "effects", "weaken", "retain", "nonce"):
            doc = deepcopy(self.private)
            plans = doc["checks"]["example"]
            if issue == "other":
                doc["oracle"] = fingerprint("different")
            if issue == "empty":
                doc["checks"].clear()
            if issue == "action":
                plans["positive"]["action"] = plans["negative"]["action"]
            if issue == "omission":
                del plans["side_effects"]
            if issue == "predicate":
                plans["negative"]["predicates"]["checks"].pop("deny.no-section")
            if issue == "effects":
                plans["positive"]["effects"].pop("effect/no-members")
            if issue == "weaken":
                plans["positive"]["effects"]["effect/no-members"] = 1
            if issue == "retain":
                entry = plans["side_effects"]["predicates"]
                entry["record_only"] = dict(binding=entry["binding"], inspector=doc["inspector"],
                                            basis=fingerprint("alternative"), relations=["entry.expanded"])
                del entry["checks"]["entry.expanded"]
            if issue == "nonce":
                doc["nonce"] = "0"*64
            args = self.packet(doc)
            with self.subTest(issue), self.assertRaises(Blocked):
                site_check.precheck(source=self.source, oracle=self.oracle, **args)
            with self.subTest(issue), self.assertRaises(Blocked):
                site_check.bind(files=self.files, **args)
        for k in ("inspector", "commission", "anchor"):
            with self.subTest(k), self.assertRaises(Blocked):
                site_check.bind(files=self.files, **dict(self.secret, **{k: fingerprint(k)}))
        for name in self.files:
            with self.subTest(name), self.assertRaises(Blocked):
                site_check.bind(files=dict(self.files, **{name: wire({})}), **self.secret)
        self.assertFalse(list(self.custody.iterdir()))

    def arrange(self, **change):
        """Mock authority, deployment and the guest. Keep the separate comparison, reads and recovery real."""
        c = self.flow["control"]
        root = self.root
        self.guest = guest = Guest(self, c["local"]["name"])
        guest.change.update(change)
        scope = dict(anchor=self.bound["order"], lane=policy.PUBLIC, source=self.source,
                     target=self.flow["intent"]["target"], candidate=VERSION["commit"], tree="7"*40, number=17,
                     site={k: c[k] for k in ("local", "field", "capacity")})
        scope.update({k: fingerprint(k) for k in ("start", "grant", "provision", "environment", "fixture", "round",
                     "build", "artifact", "index", "image", "application", "pr", "pr_ci", "merge", "integrated",
                     "main_receipt", "main_ci")})
        suite = suite_for(self.requirement, scope["start"], scope["candidate"], scope["tree"])
        review = store.folder(root / ("reviews-"+scope["round"][7:]), create=True)
        scope["suite"] = store.put(review / "suite.json", wire(suite))
        platform = scope["target"]["platform"]
        base = dict(anchor=scope["anchor"], start=scope["start"], commit=scope["candidate"], tree=scope["tree"],
                    engine=fingerprint("engine"),
                    platform=platform, repo=fingerprint("repo"), refs={}, adapter=self.config["adapter"], slot="candidate",
                    limits=self.config["limits"], helpers=dict(builder=fingerprint("builder")), local=c["local"],
                    executors=dict(candidate=suite["executor"]))
        spec = policy.build_spec(base)
        scope["build_id"] = fingerprint(spec)
        self.proof = dict(artifact=dict(commit=scope["candidate"], tree=scope["tree"], repository=spec["repository"],
                                       build=scope["build_id"], index=scope["index"], images={platform: scope["image"]}),
                          version=VERSION["version"], config=fingerprint("config"), binary=fingerprint("binary"))
        ctx = SimpleNamespace(action="inspect-promotion", flow=self.flow, scope=scope, plan=self.config["prepare"],
                              bindings=self.config["bindings"], base=base, subject=lambda slot: dict(base, slot=slot),
                              site=scope["site"], baseline=fingerprint("separate"), policy=dict(expires_at=10**10))
        origin = fingerprint("promote-job")
        instance = dict(origin=origin, resources=dict(probe=dict(id="sample"), app=dict(id="app", started="sample",
                        image=scope["image"], config=self.proof["config"])))
        health = {k: dict(version=VERSION, http=200, status=k) for k in ("ready", "live")}
        health["ready"]["checks"] = [dict(name=k, status="up") for k in ("redis", "database", "relay")]
        runtime = dict(**VERSION, source="colima-isolated", network=dict(interfaces=["lo"], socket=False,
                       outbound="no-route", relay=200), health=health, platform=platform, image=scope["image"],
                       binary=self.proof["binary"], config=self.proof["config"], instance=fingerprint(instance))
        guest.runtime = runtime
        state = dict(runtime=runtime, inventory={})
        previous = frame(self.files["previous.json"])
        old = dict(configuration=previous["configuration"], reproduce=policy.baseline_plan(
            self.config, c["field_actors"], previous, platform),
            artifact=dict(commit=previous["commit"], index=c["red"]["index"], images={platform: previous["image"]}))
        ctx.originals = dict(previous=old)
        ctx.baseline = policy.public_baseline(self.flow, self.config, old)
        arguments = dict(promotion=fingerprint("launch"), baseline=ctx.baseline)
        job = FieldJob(root, self.repo, dict(scope=scope, action=ctx.action, arguments=arguments), {},
                       dict(request=fingerprint("inspection"), approval=fingerprint("test-double"),
                            actor=c["field_actors"][ctx.action], operation=fingerprint("effect")), self.config)
        ctx.job, ctx.args = job, arguments
        self.job = job
        seed = dict(site=guest.site, script=actions.fixture(guest.site, prepared=True),
                    count=1000, roles=["admin", "user"], database=guest.database)
        records = dict(instance=instance, seed=seed, site=dict(state=state))
        launch = SimpleNamespace(key=origin, get=records.get)
        start = fingerprint("original-launch")
        provision = SimpleNamespace(key=start, get=dict(instance=dict(id=guest.site, origin=start), seed=seed).get)
        scope.update(formal.identity(ctx, provision))
        scope.update(formal.projection(formal.inspected(ctx, self.proof)))

        class Local(actions.Station):
            def __init__(self, context, facts, slot):
                self.ctx, self.facts, self.id = context, facts, facts.key
                self.s, self.machine = context.subject(slot), guest

            def capacity(self):
                return {}

            def active(self, **kw):
                pass

            def verify_executable(self, creation, proof):
                assert creation is launch and proof["binary"] == runtime["binary"]

            def runtime(self, target, proof):
                assert target == instance and proof["config"] == runtime["config"]
                return runtime

        def prior(_, effect):
            if effect == ["provision"]:
                return provision
            if effect == ["promote"]:
                return launch
            if effect == ["inspect-artifact"]:
                return SimpleNamespace(intent=dict(action="inspect-artifact", actor=c["field_actors"]["inspect-artifact"]),
                                       terminal=lambda data: scope["artifact"])
            raise AssertionError(effect)

        for part in (patch.object(field, "Scope", return_value=ctx), patch.object(policy, "issued"),
                     patch.object(field, "permit"), patch.object(preparation, "resume"),
                     patch.object(field, "inspection", return_value=self.proof),
                     patch.object(field, "previous", return_value={}), patch.object(field, "created",
                        return_value=dict(instance=dict(id="sample-candidate"))),
                     patch.object(field, "Station", Local), patch.object(promotion, "Station", Local),
                     patch.object(store.Facts, "prior", prior), patch.object(promotion, "dependency"),
                     patch.object(promotion, "state", return_value=state), patch.object(promotion, "baseline", return_value={}),
                     patch.object(readback, "Station", Local)):
            part.start()
            self.addCleanup(part.stop)

    def inspect(self, **change):
        self.arrange(**change)
        receipt = field.perform(self.job)
        self.assertEqual(receipt["outcome"], "done", receipt["data"])
        self.assertEqual(field.original(self.job), receipt)
        field.wait(self.job, 1)
        self.assertEqual(field.verify(self.job), receipt)
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            field.perform(self.job)
        self.assertEqual(len(self.guest.originals), len(self.config["bindings"]["promoted"])+1)
        self.assertEqual(len(self.guest.witnesses), 3)
        self.terminal = dict(receipt)
        del self.terminal["operation"]
        self.args = dict(job=self.job, terminal=sha256(wire(self.terminal)),
                         validator_request=fingerprint("independent-action"), custody=self.custody,
                         **self.secret, binding=self.binding)
        self.guest.calls.clear()
        with self.assertRaisesRegex(Blocked, "missing-site-record"):
            site_check.locate(**self.args)
        self.assertFalse(list(self.custody.iterdir()))
        sealed = site_check.seal(**self.args)
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            site_check.seal(**self.args)
        self.assertEqual(site_check.locate(**self.args), sealed)
        self.assertEqual(site_check.reopen(receipt=sealed["receipt"], **self.args), sealed)
        self.assertFalse(self.guest.calls)
        self.sealed = sealed
        self.assertFalse(sealed["record"]["replay"])
        return sealed["record"]["requirements"]["example"]["columns"]

    def test_three_fresh_reads_dual_projection_and_read_only_reopen(self):
        self.prepare()
        cols = self.inspect(notice=403, source="A")
        self.assertEqual(self.guest.calls, [])
        proofs = self.terminal["data"]["checks"]["example"]
        self.assertEqual(len(set(proofs.values())), 3)
        baseline = self.job.request["arguments"]["baseline"]
        comparison = readback.read_key(self.terminal["request"], "comparison", "inspect-promotion",
                                       baseline["case"], baseline["step"])
        self.assertEqual({c["key"] for c in cols.values()}, self.guest.originals.keys()-{comparison})
        self.assertNotIn(comparison, {c["key"] for c in cols.values()})
        self.assertEqual([cols[k]["proof"] for k in cols], list(proofs.values()))
        self.assertFalse(self.sealed["record"]["must_stop"])
        self.assertTrue(all(c["verdict"] == "passed" for c in cols.values()))
        item = self.sealed["validator_checks"]["example"]
        self.assertEqual(item.keys(), set("positive negative check observed side_effects".split()))
        self.assertEqual(len({peers.review_text(item[k]) for k in ("check", "observed", "side_effects")}), 3)
        self.assertEqual(decode(item["observed"].encode()), {k: proofs[k] for k in ("positive", "negative")})
        self.assertEqual(item["side_effects"], proofs["side_effects"])
        proof = self.sealed["checks"]["example"]["evidence"]
        for sign in ("positive", "negative"):
            self.assertIsNot(self.sealed["checks"]["example"][sign], item[sign])
        self.assertEqual(proof, sha256(wire(dict(ac="example", **item))))
        self.assertEqual(len({proof, self.sealed["receipt"], item["check"], *proofs.values()}), 6)
        self.assertEqual({k: item[k] for k in ("positive", "negative")},
                         {k: self.requirement["oracle"]["requirements"]["example"][k] for k in ("positive", "negative")})
        for k, value in (("validator_request", self.terminal["request"]), ("terminal", self.terminal["evidence"]),
                         ("validator_request", fingerprint("another")), ("binding", fingerprint("another"))):
            with self.subTest(k), self.assertRaises(Blocked):
                site_check.reopen(receipt=self.sealed["receipt"], **dict(self.args, **{k: value}))
        with self.assertRaises(Blocked):
            site_check.reopen(receipt=item["check"], **self.args)
        path = self.custody / ("site-" + self.terminal["request"][7:])
        original = path / ("item-" + fingerprint("example")[7:] + ".json")
        self.assertEqual(sha256(original.read_bytes()), item["check"])
        original.write_bytes(wire({"substitute": True}))
        with self.assertRaisesRegex(Blocked, "changed-site-record"):
            site_check.reopen(receipt=self.sealed["receipt"], **self.args)
        (path / "receipt.json").unlink()
        with self.assertRaises(Blocked):
            site_check.locate(**self.args)
        with self.assertRaises(Blocked):
            site_check.seal(**self.args)
        self.assertFalse((path / "receipt.json").exists())
        self.assertFalse(self.guest.calls)

    def test_reusing_a_definition_never_reuses_a_column_or_replaces_the_original_anchor(self):
        self.prepare((2, 2, 2))
        alternate = deepcopy(self.private)
        alternate["checks"]["example"]["positive"]["predicates"]["checks"]["entry.after"] = "none"
        secret = self.packet(alternate)
        other = site_check.bind(files=self.files, **secret)
        self.assertNotEqual(other["anchor"], self.bound["anchor"])
        columns = self.inspect()
        self.assertEqual(len({c["key"] for c in columns.values()}), 3)
        self.assertEqual(len({c["actual"] for c in columns.values()}), 1)
        self.assertEqual(self.sealed["record"]["reasons"], [])
        with self.assertRaisesRegex(Blocked, "unbound-site-order"):
            site_check.locate(**dict(self.args, **secret))
        with self.assertRaisesRegex(Blocked, "changed-site-record"):
            site_check.locate(**dict(self.args, **secret, binding=sha256(wire(other))))
        self.assertFalse(self.guest.calls)

    def test_each_requirement_owns_a_fresh_triple_even_for_the_same_definitions(self):
        self.prepare(split=True)
        moved = deepcopy(self.private)
        moved["checks"]["another"]["negative"] = moved["checks"]["example"]["negative"]
        with self.assertRaisesRegex(Blocked, "wrong-site-action"):
            site_check.precheck(source=self.source, oracle=self.oracle, **self.packet(moved))
        self.inspect()
        self.assertEqual(len(self.guest.originals), 7)
        links = [v for case in self.terminal["data"]["checks"].values() for v in case.values()]
        self.assertEqual(len(set(links)), 6)
        checks = self.sealed["checks"]
        self.assertEqual(checks.keys(), {"example", "another"})
        retained = []
        # Exercise the real three-field consumer, without a native report or approval.
        run = SimpleNamespace(application_facts=[], original=retained.append, bind=lambda *args, **kw: None)
        workflow.checks(run, self.requirement["oracle"], checks)
        self.assertEqual(len(set(retained)), 2)
        for case, item in self.sealed["validator_checks"].items():
            self.assertEqual(checks[case]["evidence"], sha256(wire(dict(ac=case, **item))))
        with self.assertRaisesRegex(Blocked, "incomplete-review-coverage"):
            workflow.checks(run, self.requirement["oracle"], {"example": checks["example"]})

    def test_real_differences_stay_separate_per_column(self):
        self.prepare()
        cols = self.inspect(notice=200, source="B", members=True)
        self.assertIn("deny.no-browser-data", cols["negative"]["confirmed_differences"])
        self.assertIn("entry.source", cols["side_effects"]["confirmed_differences"])
        self.assertIn("cold.no-members", cols["positive"]["confirmed_differences"])
        self.assertEqual(self.sealed["record"]["reasons"], ["business-failure"])
        self.assertEqual((self.sealed["checks"], self.sealed["validator_checks"]), ({}, {}))

    def test_unproven_source_alone_never_produces_a_success_projection(self):
        self.prepare()
        cols = self.inspect(source=None)
        self.assertEqual(cols["side_effects"]["verdict"], "unknown")
        self.assertFalse(cols["side_effects"]["confirmed_differences"])
        self.assertIn("entry.source", cols["side_effects"]["unproven"])
        self.assertEqual(self.sealed["record"]["reasons"], ["unproven"])
        self.assertTrue(self.sealed["record"]["must_stop"])
        self.assertEqual((self.sealed["checks"], self.sealed["validator_checks"]), ({}, {}))

    def test_unproven_source_cannot_mask_a_confirmed_preload(self):
        self.prepare()
        cols = self.inspect(source=None, preload=True)
        self.assertIn("entry.source", cols["side_effects"]["unproven"])
        self.assertIn("effect/on-demand", cols["side_effects"]["confirmed_differences"])
        self.assertEqual(self.sealed["record"]["reasons"], ["business-failure", "unproven"])
        self.assertEqual(self.sealed["checks"], {})

    def test_matrix_and_active_choice_keep_separate_action_windows(self):
        self.prepare((1, 5, 29))
        # Sparse synthetic product replies need not meet the independent UI
        # predicates. Still check their complete action and effect evidence.
        cols = self.inspect()
        self.assertTrue(all(all(v is True for v in c["effects"].values()) for c in cols.values()))
        self.assertTrue(self.sealed["record"]["must_stop"])
        self.assertEqual(self.sealed["validator_checks"], {})
        self.assertNotIn("effect/on-demand", cols["positive"]["effects"])
        self.assertIn("effect/on-demand", cols["side_effects"]["effects"])

    def test_unknown_source_and_legacy_request_do_not_generate_success_records(self):
        self.prepare()
        cols = self.inspect(source=None, legacy=True)
        self.assertIn("effect/no-legacy", cols["side_effects"]["confirmed_differences"])
        self.assertIn("effect/configuration", cols["side_effects"]["unproven"])
        self.assertFalse(self.sealed["validator_checks"])

    def test_missing_ack_and_unchanged_counts_do_not_prove_read_only(self):
        for change, reason in (("write", "site-write-attempt"), ("missing", "pending-site-response"),
                               ("extra", "unmatched-site-ingress"), ("swapped", "unmatched-site-ingress"),
                               ("conflict", "unmatched-site-ingress"), ("source_change", "changed-site-projection"),
                               ("notice_change", "changed-site-projection"), ("config_change", "changed-site-projection")):
            with self.subTest(change):
                case = Site()
                try:
                    case.setUp()
                    case.stopped(change, reason)
                finally:
                    case.doCleanups()

    def stopped(self, change, reason):
        self.prepare()
        self.arrange(**{change: True})
        reply = field.perform(self.job)
        self.assertEqual((reply["outcome"], reply["data"]), ("unknown", {"reason": reason}))
        self.assertEqual(field.original(self.job), reply)
        self.assertEqual(field.verify(self.job), reply)
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            field.perform(self.job)
        self.assertEqual(len(self.guest.originals), 1)
        originals = store.Facts(self.root, self.job.accepted["request"]).load()
        key = next(iter(self.guest.originals))
        self.assertEqual(originals.raw(key+"-events"), self.guest.originals[key])
        self.assertNotIn(key+"-proof", originals.index)
        self.assertIn(key+"-after", originals.index)
        self.assertFalse(list(self.custody.iterdir()))

    def test_last_prefix_cannot_be_substituted_or_verified_by_a_new_sample(self):
        self.prepare()
        self.arrange()
        reply = field.perform(self.job)
        self.assertEqual(reply["outcome"], "done")
        log = self.guest.path / "site-traffic"
        # Later health reads are outside the columns. They cannot replace
        # the original prefix. Verification may not append a new boundary.
        self.guest.call("GET", probe.READY, response())
        saved = log.read_bytes()
        self.assertEqual(field.verify(self.job), reply)
        self.assertEqual(log.read_bytes(), saved)
        log.write_bytes(saved.replace(b'"promoted"', b'"replayed"', 1))
        with self.assertRaisesRegex(Blocked, "changed-site-journal"):
            field.verify(self.job)
        self.assertEqual(field.original(self.job), reply)
        self.assertEqual(len(self.guest.originals), 4)

    def test_comparison_must_follow_the_last_new_column_on_the_original_guest(self):
        self.prepare()
        self.arrange(overlap=True)
        reply = field.perform(self.job)
        self.assertEqual((reply["outcome"], reply["data"]), ("unknown", {"reason": "disjoint-site-comparison"}))
        self.assertEqual(field.original(self.job), reply)
        self.assertEqual(field.verify(self.job), reply)
        self.assertEqual(len(self.guest.originals), 3)
        self.assertEqual(len(self.guest.witnesses), 1)


class Ingress(unit.Offline):
    def test_passive_bytes_and_failed_transfer_without_a_second_request(self):
        guest = Guest(self, self.s["local"]["name"])
        path = guest.path / "site-traffic"
        offset = path.stat().st_size
        h = object.__new__(relay.Ingress)
        h.server = SimpleNamespace(audit=guest.audit_log)
        h.request_version = "HTTP/1.1"
        h.command, h.path, h.headers = "GET", probe.lookup("sample"), Message()
        h.headers["Host"] = "127.0.0.1:8081"
        h.headers["X-Test"] = "not-part-of-the-projection"
        h.wfile = BytesIO()
        with patch.object(relay.http.client, "HTTPConnection") as connect:
            conn = connect.return_value
            upstream = conn.getresponse.return_value
            upstream.status, upstream.length, upstream.reason = 200, None, "OK"
            upstream.getheaders.return_value = []
            upstream.getheader.return_value = None
            upstream.read.side_effect = [b"abc", b"d", b"", b"ab", OSError()]
            h.forward()
            h.forward()
            self.assertEqual(conn.request.call_count, 2)
            self.assertEqual(conn.close.call_count, 2)
        captured = path.read_bytes()[offset:]
        self.assertNotIn(b"not-part-of-the-projection", captured)
        self.assertNotIn(b"sample", captured)
        lines = []
        for line in captured.splitlines(keepends=True):
            lines.append((offset, frame(line)))
            offset += len(line)
        (first, request, reply), (second, other, incomplete) = site_window.exchanges(lines, 0, time.time_ns())
        self.assertNotEqual(first, second)
        self.assertEqual(request["target"], other["target"])
        self.assertEqual(reply, response(200, 4, sha256(b"abcd")))
        self.assertIsNone(incomplete)
        with self.assertRaisesRegex(Blocked, "orphan-site-response"):
            site_window.exchanges(lines+[lines[-1]], 0, time.time_ns())

    def test_boundaries_do_not_infer_a_response_or_force_fifo_on_concurrent_gets(self):
        def service(i, path):
            return dict(event="service", seq=i, path=path, channel="api", method="GET")

        browser = dict(channel="browser", query="", query_keys=[])
        log = [dict(event="begin", at_ns=1), service(2, probe.ME), dict(event="response", request=2, status=200),
               dict(event="context"), dict(service(5, "/page"), **browser), dict(service(6, "/script"), **browser),
               dict(event="response", request=6, status=200), dict(event="response", request=5, status=200),
               dict(event="closed"), dict(event="end", at_ns=25)]

        def receive(n, path):
            return n, dict(event="receive", at_ns=n, method="GET", target=relay.route(path))

        def complete(n, target):
            return n, dict(event="complete", at_ns=n, request=target, reply=response())

        lines = [receive(2, probe.ME), complete(3, 2), receive(4, "/script"),
                 receive(5, "/page"), complete(6, 5), complete(7, 4)]
        site_window.link(lines, log, 0, 30)
        for i, k, value in ((2, "at_ns", 26), (2, "method", "PUT"), (3, "target", relay.route("/script")),
                            (5, "at_ns", 31), (5, "reply", None)):
            mutated = deepcopy(lines)
            mutated[i][1][k] = value
            with self.subTest(i=i, k=k), self.assertRaises(Blocked):
                site_window.link(mutated, log, 0, 30)

    def test_effect_scope_and_wire_drivers(self):
        with self.assertRaisesRegex(Blocked, "missing-site-ingress"):
            site_window.projection(dict(database={}, ingress=[]), "site", {}, 17)
        self.assertEqual(relay.TRACKED, {probe.OPTIONS, probe.CANDIDATES, probe.CONFIGS, probe.LEGACY})
        self.assertIn("ae_directory_read", site_probe.projection(probe.DB_AUDIT))
        self.assertEqual(site_probe.projection(probe.DB_AUDIT).count(";"), 1)
        for driver in (site_window.driver(), site_window.script("relay.py")):
            self.assertLess(len(driver.encode()), 128*1024)
            compile(driver, "<promoted>", "exec")
        page = dict(page=["1"], page_size=["20"])
        body = [200, 1, 20, 1000, [None]*20, None]
        self.assertTrue(site_effects.bounded(page, 200, body))
        self.assertIsNone(site_effects.bounded(page, 500, None))
        for fields in (dict(page=["0"]), dict(page_size=["20", "1000"]), dict(page_size=["1000"])):
            self.assertFalse(site_effects.bounded(dict(page, **fields), 200, body))
        body[4].append(None)
        self.assertFalse(site_effects.bounded(page, 200, body))
