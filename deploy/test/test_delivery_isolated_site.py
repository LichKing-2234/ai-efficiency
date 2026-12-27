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
from test_delivery_isolated_business import definition, read, synthetic_entry, synthetic_packet
from test_delivery_isolated_observations import MouseStream, Stream, VERSION, fixture_reply, raw, settings
from test_delivery_isolated_prepare import temporary
from delivery import assurance, peers, workflow
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.field_port import FieldJob
from delivery.flow import frame, wire
from delivery.private_order import suite_for
from isolated import actions, business, evidence, field, formal, policy, preparation, probe, promotion, readback, relay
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
            self.emit("wait", point="cold-readback")
            self.exchange(probe.lookup(selected=self.cat.target))
            data = decode(self.rows[-1]["body"].encode())
            data["data"]["selected"] = dict(external_id=self.cat.target, name=self.cat.name,
                                             display_path=self.cat.path(999))
            self.rows[-1].update(probe.body_fact(probe.OPTIONS, canonical(data)))
            if self.change.get("members"):
                self.exchange(probe.candidates(self.db["source"], self.cat.target))
            self.emit("resume", point="cold-readback")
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
        for role in ("admin", "user"):
            login = dict(data=dict(tokens=dict(access_token="sample")))
            identity = dict(data=dict(role=role, email=relay.account(role, site)+"@example.com"))
            self.call("POST", relay.LOGIN, response(size=len(canonical(login))))
            self.call("GET", probe.ME, response(size=len(canonical(identity))))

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
        assets = {r["request"]: r for r in rows if r["event"] == "asset"}
        requests = [r for r in rows if r["event"] == "service" and r["channel"] != "relay"]
        if self.change.get("swapped"):
            requests[:2] = reversed(requests[:2])
        issued = iter(requests)
        for row in rows:
            if row["event"] in ("service", "response", "source-read", "upstream", "source-upstream"):
                row["at_ns"] = time.time_ns()
            if row["event"] != "service" or row["channel"] == "relay":
                continue
            r = next(issued)
            target = r["path"]
            reply = replies[r["seq"]]
            if r["channel"] == "browser":
                target += "?" + r.get("document", r["query"])
            fact = response(reply["status"], reply.get("size", 0))
            if r["channel"] == "api" and target == probe.ME:
                identity = fixture_reply(target, stream.cat, stream.db, denied=n == 24)
                fact["size"] = 1 if self.change.get("short_identity") else len(canonical(identity))
            if r["seq"] in assets:
                fact["size"] = assets[r["seq"]]["size"] + 1
                if self.change.get("empty_asset") and r["path"].endswith(".js"):
                    fact["size"] = 0
            if urlsplit(target).path in relay.TRACKED:
                content = bodies.get(r["seq"], reply)
                fact.update(size=content["size"], sha=content["sha"])
                if self.change.get("conflict"):
                    fact["sha"] = fingerprint("unrelated")
            self.call(r["method"], target, fact)
        if self.change.get("early"):
            first = next(r for r in requests if r["channel"] == "browser")
            # Preserve seq, all counts, the two wall bounds and the actual
            # ingress bytes. Move just the last API reply and page opening.
            last = requests[requests.index(first)-1]
            replies[last["seq"]]["at_ns"] = first["at_ns"] = replies[first["seq"]]["at_ns"]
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

    def test_promotion_uses_the_original_event_numbers_and_keeps_the_ingress_clock(self):
        class MouseRead(Read, MouseStream):
            pass

        self.prepare()
        with patch(__name__+".Read", MouseRead):
            cols = self.inspect(notice=403, source="A")
        self.assertTrue(all(col["verdict"] == "passed" for col in cols.values()))
        positioned = [original for original in self.guest.originals.values() if b'"x":2.75' in original]
        self.assertTrue(positioned)
        for original in positioned:
            rows = [evidence.event_row(line) for line in original.splitlines()]
            self.assertEqual(raw(rows), original)
            self.assertTrue(all("at_ns" in row for row in rows if row["event"] in probe.HTTP_CLOCK))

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
                               ("extra", "unmatched-site-ingress"), ("swapped", "wrong-site-receive"),
                               ("early", "wrong-site-receive"), ("empty_asset", "empty-site-asset"),
                               ("short_identity", "wrong-site-receive"),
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


class ResponseUse(unit.Offline):
    @staticmethod
    def call(s, path, index=0):
        return [r["seq"] for r in s.rows if r.get("channel") == "api" and urlsplit(r["path"]).path == path][index]

    @staticmethod
    def relink(s):
        # Keep the actual request identities, even when removing a complete pair.
        remap = {r["seq"]: i for i, r in enumerate(s.rows, 1)}
        for i, r in enumerate(s.rows, 1):
            r.update(seq=i, us=i)
            if type(r.get("request")) is int:
                r["request"] = remap[r["request"]]
            if type(r.get("diagnostic")) is int:
                r["diagnostic"] = remap[r["diagnostic"]]
        if s.rows[-1]["event"] == "end":
            s.rows[-1].update(first_error=next((r["seq"] for r in s.rows if r["event"] == "error"), None),
                              result=fingerprint(s.result))

    def prefix(self, s, *, conflict=False):
        if conflict:
            with self.assertRaises(Blocked) as first:
                s.check()
            with self.assertRaisesRegex(Blocked, first.exception.reason):
                read(s)
        else:
            capture = s.check()
            self.assertEqual(capture["checkpoints"], 0)
            self.assertEqual(capture["first_error"], s.row("error")["seq"])
            with self.assertRaisesRegex(Blocked, "unobserved-business-step"):
                read(s)

    def test_already_collected_rows_are_not_optional_on_a_cut(self):
        for n, event, key in ((4, "dom", "at_us"), (4, "action", "page_ms"), (4, "view", "tick"),
                              (11, "context", "touch"), (2, "attached", "path"),
                              (24, "principal", "role")):
            for remove in (False, True):
                with self.subTest(n=n, event=event, key=key, remove=remove):
                    s = Stream(n)
                    row = s.row(event)
                    if remove:
                        del row[key]
                    s.rows = s.rows[:row["seq"]]
                    s.interrupt("TimeoutError", inner=event not in ("principal", "context"))
                    self.prefix(s, conflict=remove)

    def test_document_registration_checks_both_the_query_and_its_permitted_names(self):
        for change in ("original", "allowed", "unknown", "unlisted", "duplicate"):
            with self.subTest(change=change):
                s = Stream(11)
                doc = next(r for r in s.rows if "document" in r)
                s.rows = s.rows[:doc["seq"]]
                if change != "original":
                    key = "other" if change == "unknown" else "view"
                    doc["document"] += "&"+key+"=x"
                    if change != "unlisted":
                        doc["query_keys"].append(key)
                        if change == "duplicate":
                            doc["query_keys"].append(key)
                        doc["query_keys"].sort()
                s.interrupt()
                self.prefix(s, conflict=change not in ("original", "allowed"))

    def test_redactor_input_and_exit_are_bound_even_if_execution_never_returns_a_vector(self):
        for change in ("original", "failed", "stale", "source", "path", "request", "boolean"):
            with self.subTest(change=change):
                s = Stream(2)
                row = s.row("redacted")
                if change in ("failed", "stale"):
                    row["status"] = 1
                    if change == "failed":
                        row["data"] = None
                elif change == "source":
                    row["data"]["source"] += 1
                elif change == "path":
                    row["data"]["location"] = "/elsewhere"
                elif change == "request":
                    row["data"]["requests"].pop()
                elif change == "boolean":
                    row["status"] = False
                s.rows = s.rows[:row["seq"]]
                s.interrupt(inner=False)
                self.prefix(s, conflict=change not in ("original", "failed"))

    def test_prefix_must_have_reached_each_logged_stage(self):
        for n, path, occurrence, stage, inner in (
                (1, probe.ME, 0, "database-request", False),
                (2, probe.READY, 0, "context", False),
                (24, probe.ME, 0, "navigate", True),
                (24, probe.NOTIFY, 0, "view", True),
                (24, probe.NOTIFY, 0, "location", True),
                (24, probe.NOTIFY, 0, "closed", False),
                (210, probe.NOTIFY, 0, "context", False),
                (210, probe.NOTIFY, 1, "location", True)):
            for omit in (False, True):
                with self.subTest(n=n, path=path, stage=stage, omit=omit):
                    s = Stream(n)
                    rid = self.call(s, path, occurrence)
                    last = s.row(stage)
                    s.rows = s.rows[:last["seq"]]
                    if omit:
                        count = 2 + (s.rows[rid+1]["event"] in ("error", "principal", "notification"))
                        del s.rows[rid-1:rid-1+count]
                        self.relink(s)
                    s.interrupt(inner=inner)
                    self.prefix(s, conflict=omit)
        for step in ("action", "view", "location", "closed"):
            s = Stream(24)
            s.rows = s.rows[:s.row(step)["seq"]]
            s.interrupt(inner=step == "closed")
            self.prefix(s, conflict=True)

    def test_each_permission_receipt_can_be_the_end_of_a_real_attempt(self):
        for i in range(5):
            for position in ("before", "pending", "parse", "returned"):
                with self.subTest(index=i, position=position):
                    s = Stream(24)
                    rid = [r["seq"] for r in s.rows if r.get("channel") == "api"][i+1]
                    if position == "parse":
                        s.rows[rid].update(probe.body_fact(urlsplit(s.rows[rid-1]["path"]).path, b""))
                    s.rows = s.rows[:rid+{"before": -1, "pending": 0, "parse": 2, "returned": 2}[position]]
                    s.interrupt("JSONDecodeError" if position == "parse" else "RuntimeError")
                    self.prefix(s)
                    s.result["vector"]["put"] = {"items": []}
                    s.rows[-1]["result"] = fingerprint(s.result)
                    self.prefix(s, conflict=True)
        for key, value in (("trace", [dict(method="GET", path=probe.CONFIGS, query={}, elapsed_ms=None)]),
                           ("vector", dict(put=None)), ("unused", [])):
            s = Stream(24)
            s.rows = s.rows[:self.call(s, probe.ME)+1]
            s.interrupt(inner=False)
            self.prefix(s)
            s.result[key] = value
            s.rows[-1]["result"] = fingerprint(s.result)
            self.prefix(s, conflict=True)

    def test_partial_put_is_reserved_before_dispatch_and_bound_afterwards(self):
        for end in ("intent", "click", "wait", "service", "state"):
            s = Stream(210)
            put = next(r for r in s.rows if r.get("method") == "PUT")
            payload = decode(put["body"].encode())
            targets = {"intent": s.row("intent"), "click": s.row("interaction"),
                       "wait": next(r for r in s.rows if r.get("point") == "save-source"),
                       "service": put, "state": next(r for r in s.rows if r.get("point") == "after-save")}
            s.rows = s.rows[:targets[end]["seq"]]
            s.interrupt(reserved=payload)
            self.prefix(s)
            for replacement in (None, {"items": []}):
                s.result["vector"]["put"] = replacement
                s.rows[-1]["result"] = fingerprint(s.result)
                self.prefix(s, conflict=end not in ("intent", "click") or replacement is not None)
        for change in ("early-body", "late-body", "inside", "late-receipt", "missing-db"):
            with self.subTest(change=change):
                s = Stream(210)
                s.rows = s.rows[:next(r["seq"] for r in s.rows if r.get("point") == "after-save")]
                response = s.row("put-response")
                body = next(r for r in s.rows if r["event"] == "body" and r["request"] == response["request"])
                if change in ("late-receipt", "late-body"):
                    move = response if change == "late-receipt" else body
                    s.rows.remove(move)
                    s.rows.insert(-1, move)
                elif change == "inside":
                    s.rows.remove(body)
                    s.rows.insert(s.rows.index(response)+1, body)
                elif change == "missing-db":
                    del s.rows[-3:-1]
                self.relink(s)
                s.interrupt()
                self.prefix(s, conflict=change not in ("early-body", "late-body"))

    def test_save_click_binds_the_source_get_even_before_waiting_for_it(self):
        for middle in (False, True):
            for waiting in (False, True):
                with self.subTest(middle=middle, waiting=waiting):
                    s = Stream(210)
                    click = s.row("interaction")
                    source = s.rows[click["seq"]]
                    asset = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    put = next(r for r in s.rows if r.get("method") == "PUT")
                    wait = next(r for r in s.rows if r.get("point") == "save-source")
                    s.rows = s.rows[:(wait if waiting else source)["seq"]]
                    for row in (reply, asset):
                        s.rows.remove(row)
                        s.rows.insert(s.rows.index(source if middle else click), row)
                    self.relink(s)
                    s.interrupt(reserved=decode(put["body"].encode()) if waiting else None)
                    self.prefix(s, conflict=middle)

    def test_save_route_distinguishes_initial_rejection_from_resumed_dispatch(self):
        for point in ("rejected", "during", "after", "sent"):
            with self.subTest(point=point):
                s = Stream(210)
                source = s.rows[s.row("interaction")["seq"]]
                resumed = next(r for r in s.rows if r.get("point") == "save-source" and r["event"] == "resume")
                put = next(r for r in s.rows if r.get("method") == "PUT")
                payload = decode(put["body"].encode())
                if point == "rejected":
                    s.rows = s.rows[:source["seq"]]
                    s.emit("error", reason="unattributed-write")
                    s.interrupt(blocked=["unattributed-write"], reserved=payload)
                else:
                    asset = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    s.rows = s.rows[:(put if point == "sent" else resumed)["seq"]]
                    for row in (reply, asset):
                        s.rows.remove(row)
                        s.rows.insert(s.rows.index(resumed) if point == "during" else len(s.rows), row)
                    self.relink(s)
                    s.interrupt(reserved=payload)
                self.prefix(s, conflict=point == "after")

    def test_save_source_wakeup_is_not_an_authorization_or_a_write(self):
        for mode in ("reserved", "absent", "pending", "callback-error", "redirect", "missing-reason"):
            with self.subTest(mode=mode):
                s = Stream(210)
                put = next(r for r in s.rows if r.get("method") == "PUT")
                payload = decode(put["body"].encode())
                if mode in ("reserved", "absent"):
                    s.rows = s.rows[:s.row("intent")["seq"]]
                    s.emit("error", reason="unattributed-write")
                    s.interrupt(blocked=["unattributed-write"], reserved=payload if mode == "reserved" else None)
                elif mode in ("pending", "callback-error"):
                    s.rows = s.rows[:put["seq"]-1]
                    rid = s.row("interaction")["seq"] + 1
                    body = next(r for r in s.rows if r["event"] == "body" and r["request"] == rid)
                    if mode == "pending":
                        s.rows.remove(body)
                    else:
                        body.clear()
                        body.update(event="error", seq=-1, request=rid, failure="ValueError")
                    self.relink(s)
                    s.emit("error", reason="changed-save-source")
                    s.interrupt(blocked=["changed-save-source"], reserved=payload)
                else:
                    upstream = s.row("write-upstream")
                    s.rows = s.rows[:upstream["seq"]]
                    upstream["status"] = 307
                    if mode == "redirect":
                        s.emit("error", request=put["seq"], reason="write-redirect")
                    s.interrupt()
                self.prefix(s, conflict=mode in ("absent", "pending", "missing-reason"))

    def test_ready_requires_this_diagnostic_without_ordering_wait_against_dispatch(self):
        for change in ("before", "after", "pending", "missing", "status", "invalid", "early", "wrong-id"):
            for resumed in (False, True):
                with self.subTest(change=change, resumed=resumed):
                    s = Stream(34)
                    rid = self.call(s, probe.CANDIDATES)
                    request, reply = s.rows[rid-1:rid+1]
                    wait, resume = [r for r in s.rows if r.get("point") == "ready" and r["index"] == 0]
                    if change == "wrong-id":
                        if not resumed:
                            continue
                        alter = s.row("alter")
                        s.rows = s.rows[:alter["seq"]]
                        alter["diagnostic"] = self.call(s, probe.CANDIDATES, 1)
                    else:
                        s.rows = s.rows[:(resume if resumed else wait)["seq"]]
                        if change == "status":
                            reply["status"] = 202
                        if change == "invalid":
                            reply.update(probe.body_fact(probe.CANDIDATES, b"0"))
                        if change == "before":
                            s.rows.remove(wait)
                            s.rows.insert(s.rows.index(request), wait)
                        if change == "early":
                            s.rows.remove(wait)
                            s.rows.insert(s.rows.index(reply), wait)
                        if change in ("pending", "missing"):
                            s.rows.remove(reply)
                        if change == "missing":
                            s.rows.remove(request)
                    self.relink(s)
                    s.interrupt()
                    self.prefix(s, conflict=change == "early" or resumed and change not in ("before", "after"))

    def test_callback_failure_order_and_block_labels_survive_drain(self):
        for n, path in ((11, probe.OPTIONS), (24, probe.LEGACY)):
            for change in ("before", "after", "reverse", "missing"):
                with self.subTest(n=n, change=change):
                    s = Stream(n)
                    s.rows, s.trace = s.rows[:s.row("wait")["seq"]], []
                    rid = s.exchange(path)
                    s.rows.pop()
                    if change in ("before", "reverse"):
                        s.emit("error", request=rid, failure="ValueError")
                    if change != "before":
                        s.emit("body", request=rid, **probe.body_fact(path, b"{"))
                    if change == "after":
                        s.emit("error", request=rid, failure="JSONDecodeError")
                    s.interrupt()
                    self.prefix(s, conflict=change in ("reverse", "missing"))
        for labels in (["non-local"], [], ["blocked-non-local"]):
            s = Stream(24)
            s.rows = s.rows[:s.row("wait")["seq"]]
            aborted = s.emit("error", reason="blocked-non-local")
            s.emit("error", request=aborted, failure="network")
            s.interrupt(blocked=labels)
            self.prefix(s, conflict=labels != ["non-local"])
        for change in ("before", "after", "missing"):
            s = Stream(24)
            s.rows = s.rows[:s.row("closed")["seq"]]
            js = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
            s.rows.remove(js)
            if change != "missing":
                s.rows.insert(len(s.rows) - (change == "before"), js)
            self.relink(s)
            s.interrupt(inner=False)
            self.prefix(s, conflict=change != "before")

    def test_delivery_or_attach_already_passed_its_own_callback(self):
        for n, missing, stage in ((2, "body", "attached"), (34, "delivery", "done"), (23, "delivery", "done")):
            for cut in ("waiting", "complete", "skipped"):
                with self.subTest(n=n, cut=cut):
                    s = Stream(n)
                    passed = (s.row("attached") if stage == "attached" else
                              next(r for r in s.rows if r["event"] == "resume" and r["point"] == "done"))
                    ending = s.row(missing) if cut == "waiting" else passed
                    s.rows = s.rows[:ending["seq"]]
                    if cut == "skipped":
                        s.rows.remove(s.row(missing))
                    self.relink(s)
                    s.interrupt()
                    self.prefix(s, conflict=cut == "skipped")

    def test_returned_status_and_success_body_have_different_consumers(self):
        for n, path in ((24, probe.LEGACY), (24, probe.OPTIONS), (24, probe.CANDIDATES),
                        (24, probe.CONFIGS), (24, probe.NOTIFY), (1, probe.OPTIONS), (12, probe.OPTIONS)):
            for status in (200, 202, 302, 403, 500):
                with self.subTest(number=n, path=path, status=status):
                    s = Stream(n)
                    rid = self.call(s, path)
                    reply = s.rows[rid]
                    payload = 0 if status == 200 else {"code": status}
                    reply.update(status=status, **probe.body_fact(path, canonical(payload)))
                    if n == 24:
                        if status < 400:
                            del s.rows[rid+1]
                        else:
                            s.rows[rid+1]["status"] = status
                    elif status >= 400:
                        s.rows.insert(rid+1, dict(seq=-1, event="error", request=rid, status=status))
                    if n == 1:
                        s.result["vector"]["direct"][0][1:] = [status, payload]
                    self.relink(s)
                    if status == 200 and (n != 24 or path in (probe.CONFIGS, probe.NOTIFY)):
                        with self.assertRaises(Blocked):
                            read(s)
                        continue
                    if n != 1:
                        s.reanchor()
                    proof = read(s)
                    key = "deny/"+business.ENDPOINTS[path] if n == 24 else (
                        "page/1.ordered-paths" if n == 1 else "view/9:lookup.switched-echo")
                    self.assertEqual(key in proof["incompatible"], status != 403 or n != 24)
                    if n != 24:
                        self.assertEqual(proof["values"]["api"][2][2], status)

    def test_interrupted_call_uses_its_own_handlers_and_drains_prior_callbacks(self):
        def cut(n, path, index, inner, *, change=None):
            s = Stream(n)
            rid = self.call(s, path, index)
            s.rows = s.rows[:rid]
            if change == "callback":
                # One response was observed before the permission loop. Its body can finish later.
                asset = s.row("asset")
                s.rows[asset["seq"]-1] = dict(event="error", failure="page-error", seq=asset["seq"], us=asset["us"])
            if change == "http":
                s.emit("error", request=rid, status=403)
            if change == "duplicate":
                s.rows[rid-1]["path"] = s.rows[self.call(s, probe.OPTIONS)-1]["path"]
            if change == "actor":
                s.row("principal")["role"] = "admin"
            if change in ("config", "version"):
                prior = probe.CONFIGS if change == "config" else probe.VERSION
                s.rows[self.call(s, prior)].update(probe.body_fact(prior, b"{}"))
            if change == "restore":
                s.database("restore")
            if inner:
                s.emit("error", failure="TimeoutError" if change == "different" else "RuntimeError")
            if change == "extra":
                s.emit("error", failure="RuntimeError")
            if change == "callback":
                s.emit("asset", **{k: v for k, v in asset.items() if k not in ("event", "seq", "us")})
            if change == "continued":
                s.direct(probe.CONFIGS)
            if change == "late-restore":
                s.database("restore")
            requests = [r for r in s.rows if r["event"] == "service" and r["channel"] == "browser"
                        and r["path"] in relay.TRACKED]
            put = next((decode(r["body"].encode()) for r in requests if r["method"] == "PUT"), None)
            s.result = dict(failure="RuntimeError", trace=s.trace[:len(requests)] if inner else [],
                            vector=dict(blocked=[], put=put) if inner else {})
            s.emit("error", failure="RuntimeError")
            s.emit("end", result=fingerprint(s.result), first_error=s.row("error")["seq"], at_ns=10**12)
            return s.check()

        for n, path, i, inner in ((1, probe.OPTIONS, 0, False), (2, probe.READY, 0, False),
                                  (24, probe.ME, 0, False), (24, probe.LEGACY, 0, True),
                                  (210, probe.ME, 1, True), (210, probe.NOTIFY, 1, True),
                                  (210, probe.CONFIGS, -1, False)):
            with self.subTest(n=n, path=path, i=i):
                counts = cut(n, path, i, inner)
                self.assertEqual((counts["checkpoints"], counts["unconfirmed"]), (0, 1))
                with self.assertRaises(Blocked):
                    cut(n, path, i, not inner)
        self.assertEqual(cut(24, probe.LEGACY, 0, True, change="callback")["error"], 4)
        self.assertEqual(cut(12, probe.OPTIONS, 0, True, change="restore")["checkpoints"], 0)
        with self.assertRaises(Blocked):
            cut(12, probe.OPTIONS, 0, True, change="late-restore")
        for change in ("continued", "different", "extra", "http", "duplicate", "actor"):
            with self.subTest(change=change), self.assertRaises(Blocked):
                cut(24, probe.LEGACY, 0, True, change=change)
        # Only the status of VERSION was used at this point. configs() must already have returned.
        self.assertEqual(cut(2, probe.READY, 0, False, change="version")["checkpoints"], 0)
        with self.assertRaises(Blocked):
            cut(2, probe.READY, 0, False, change="config")

    def test_denial_status_does_not_claim_a_success_payload(self):
        for path, key in ((probe.OPTIONS, "options"), (probe.LEGACY, "legacy"),
                          (probe.CANDIDATES, "candidates"), (probe.CONFIGS, "configs")):
            for status, body in ((403, b'{"code":403,"data":{}}'), (403, b'0'), (500, b'0')):
                with self.subTest(path=path, status=status, body=body):
                    s = Stream(24)
                    rid = self.call(s, path)
                    s.rows[rid].update(status=status, **probe.body_fact(path, body))
                    s.rows[rid+1].update(status=status)
                    s.reanchor()
                    proof = read(s)
                    self.assertEqual(proof["checks"]["deny/"+key], status)
                    self.assertEqual("deny/"+key in proof["incompatible"], status != 403)
                    self.assertEqual(site_effects.traffic(s.rows, 24, proof["values"])["permissions"], status == 403)

    def test_page_error_requires_its_body_event_but_no_json_parse(self):
        class Page(Stream):
            def perform(self, step):
                super().perform(step)
                rid = self.exchange(probe.LEGACY+"?source_id=10")
                self.rows.pop()
                self.rows[-1].update(status=status)
                if status >= 400:
                    self.emit("error", request=rid, status=status)
                if body is not None:
                    self.emit("body", request=rid, **probe.body_fact(probe.LEGACY, body))

        for status, body in ((500, b'{"code":500}'), (500, b''), (500, b'{'), (500, None),
                             (202, b''), (302, b'{'), (302, None)):
            with self.subTest(status=status, body=body):
                s = Page(24)
                if body is None:
                    with self.assertRaisesRegex(Blocked, "missing-browser-body"):
                        read(s)
                else:
                    proof = read(s)
                    self.assertEqual(proof["checks"]["deny.no-browser-data"], status >= 400)
                    self.assertEqual(proof["values"]["browser"][-1][5], status)

    def test_byte_consumers_and_project_capture_string_consumers(self):
        for n, path in ((2, probe.VERSION), (2, probe.READY), (1, probe.OPTIONS), (1, probe.CONFIGS),
                        (24, probe.LEGACY), (24, probe.OPTIONS), (2, probe.CONFIGS)):
            for encoding in ("utf-8-sig", "utf-16-le"):
                with self.subTest(n=n, path=path, encoding=encoding):
                    s = Stream(n)
                    proof = read(s)
                    reply = s.rows[self.call(s, path)]
                    reply.update(probe.body_fact(path, reply["body"].encode(encoding)))
                    if (n, path) in ((24, probe.OPTIONS), (2, probe.CONFIGS)):
                        with self.assertRaises(ValueError):
                            s.reanchor()
                        with self.assertRaises(Blocked):
                            read(s)
                        # call() can finish. Only the later string projection fails, outside the page handler.
                        s.rows.pop()
                        s.result = dict(failure="JSONDecodeError", trace=[], vector={})
                        s.emit("error", failure=s.result["failure"])
                        s.emit("end", result=fingerprint(s.result), first_error=s.row("error")["seq"], at_ns=10**12)
                        self.assertEqual(s.check()["checkpoints"], 0)
                    else:
                        self.assertEqual(read(s)["checks"], proof["checks"])
        for key in (b'"code":200,', b'"other":0.5,', b'"other":NaN,'):
            s = Stream(2)
            reply = s.rows[self.call(s, probe.VERSION)]
            reply.update(probe.body_fact(probe.VERSION, b'\xef\xbb\xbf{'+key+reply["body"][1:].encode()))
            with self.subTest(key=key), self.assertRaisesRegex(Blocked, "duplicate-json-key|invalid-json-number"):
                read(s)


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
        for i, stamp in ((1, 2), (2, 3), (4, 3), (5, 4), (6, 6), (7, 7)):
            log[i]["at_ns"] = stamp

        def receive(n, path):
            return n, dict(event="receive", at_ns=n, method="GET", target=relay.route(path))

        def complete(n, target):
            return n, dict(event="complete", at_ns=n, request=target, reply=response(size=256))

        lines = [receive(2, probe.ME), complete(3, 2), receive(4, "/script"),
                 receive(5, "/page"), complete(6, 5), complete(7, 4)]
        site_window.link(lines, log, 0, 30)
        for i, k, value in ((2, "at_ns", 26), (2, "method", "PUT"), (3, "target", relay.route("/script")),
                            (5, "at_ns", 31), (5, "reply", None)):
            mutated = deepcopy(lines)
            mutated[i][1][k] = value
            with self.subTest(i=i, k=k), self.assertRaises(Blocked):
                site_window.link(mutated, log, 0, 30)

    @staticmethod
    def intervals(page, arrivals, *, after=True):
        """Use independent clocks and real byte positions. Completion bookkeeping may lag even end."""
        events, lines = [], []

        def emit(kind, **data):
            events.append(dict(seq=len(events)+1, event=kind, **data))
            return len(events)

        def request(channel, target, at):
            extra = dict(query="", query_keys=[]) if channel == "browser" else {}
            return emit("service", method="GET", path=target, channel=channel, at_ns=at, **extra)

        def append(kind, at, **data):
            offset = lines[-1][0] + len(wire(lines[-1][1])) if lines else 0
            lines.append((offset, dict(event=kind, at_ns=at, **data)))
            return offset

        emit("begin", at_ns=1)
        emit("response", request=request("api", probe.ME, 2), status=200, at_ns=8)
        emit("context")
        emit("navigate")
        pending = []
        for channel, path, begin, finish in page:
            rid = request(channel, path, begin)
            if channel == "api":
                emit("response", request=rid, status=200, at_ns=finish)
            else:
                pending.append((finish, rid))
        emit("resume", point="complete")
        for finish, rid in sorted(pending):
            emit("response", request=rid, status=200, at_ns=finish)
            path = events[rid-1]["path"]
            if path == "/settings" or path.endswith(".js"):
                emit("asset", request=rid, path=path, size=31, sha=sha256(b"x"*31))
        emit("closed")
        traffic = [(4, probe.ME), *arrivals]
        if after:
            emit("response", request=request("api", probe.ME, 40), status=200, at_ns=44)
            traffic.append((41, probe.ME))
        emit("end", at_ns=45)
        offsets = [append("receive", at, method="GET", target=relay.route(path)) for at, path in traffic]
        for offset in reversed(offsets):
            append("complete", 46, request=offset, reply=response(size=256))
        return lines, events

    def test_setup_requires_room_for_each_login_and_its_own_identity(self):
        site = self.s["local"]["name"]
        guest = Guest(self, site)
        ledger = [frame(b) for b in (guest.path / "site-traffic").read_bytes().splitlines(keepends=True)]
        minimum = []
        for role in ("admin", "user"):
            minimum.extend([len(b'{"data":{"tokens":{"access_token":0}}}'),
                            len(canonical(dict(data=dict(role=role, email=relay.account(role, site)+"@example.com"))))])

        def check(index, size, **change):
            lines, offset, i = [], 0, -1  # The first exchange is a separate health poll.
            for event in deepcopy(ledger):
                if event["event"] == "complete":
                    event["request"] = lines[-1][0]
                    if i == index:
                        event["reply"].update(size=size, **change)
                    i += 1
                lines.append((offset, event))
                offset += len(wire(event))
            site_window.startup(lines, site, time.time_ns())

        for i, floor in enumerate(minimum):
            for n in (floor, floor+1, 4194304):
                check(i, n)
            for n in (0, 1, floor-1, 4194305):
                with self.subTest(i=i, n=n), self.assertRaises(Blocked):
                    check(i, n)
        with self.assertRaises(Blocked):
            check(0, 256, encoding="identity")

    def test_origin_can_be_identified_by_private_reply_bounds_in_either_order(self):
        site = self.s["local"]["name"]
        for number in (2, 24):
            s = Read(number, site, "a"*64, {})
            actor = s.row("principal")
            identity = fixture_reply(probe.ME, s.cat, s.db, denied=number == 24)
            minimum = len(canonical(dict(data=identity["data"])))
            path = probe.ME
            # A page call surrounds the synchronous read. The two receives are
            # indistinguishable on timing, target and status alone.
            lines, log = self.intervals([("browser", path, 10, 30), ("api", path, 15, 20)],
                                        [(16, path), (17, path)], after=False)
            log[0]["dataset"] = s.cat.key
            direct = next(e for e in log if e.get("channel") == "api" and e["at_ns"] == 15)
            log.insert(direct["seq"]+1, dict(actor))
            for i, event in enumerate(log, 1):
                event["seq"] = i

            def check():
                # All receive offsets precede all completes in this fixture.
                journal, cursor = [], 0
                for _, item in lines:
                    journal.append((cursor, item))
                    cursor += len(wire(item))
                site_window.link(journal, log, 0, 46)

            first, second = (r["reply"] for _, r in lines if r["event"] == "complete"
                             and r["request"] != lines[0][0])
            for a, b in ((first, second), (second, first)):
                for size in (minimum, minimum+1, 4194304):
                    a["size"] = size
                    for other in (0, 1, minimum-1, 4194305):
                        b["size"] = other
                        check()
                    b["size"] = minimum
                    with self.assertRaisesRegex(Blocked, "ambiguous-site-ingress"):
                        check()
                a["size"], b["size"] = minimum-1, 4194305
                with self.assertRaisesRegex(Blocked, "wrong-site-receive"):
                    check()

    def test_each_receipt_belongs_to_its_call_even_on_both_sides_of_a_page(self):
        # Moving the complete pair before /me returns preserves order, payloads and multiplicities.
        page = [("browser", probe.ME, 12, 25)]
        lines, log = self.intervals(page, [(5, probe.ME)], after=False)
        for _, complete in lines[2:]:
            complete["at_ns"] = 6
        with self.assertRaisesRegex(Blocked, "wrong-site-receive"):
            site_window.link(lines, log, 0, 46)
        for at in (12, 25):
            site_window.link(*self.intervals(page, [(at, probe.ME)]), 0, 46)
        lines, log = self.intervals(page, [(20, probe.ME)])
        for i, stamp in ((0, 1), (0, 9), (1, 11), (1, 26), (2, 39), (2, 45)):
            changed = deepcopy(lines)
            changed[i][1]["at_ns"] = stamp
            with self.subTest(i=i, stamp=stamp), self.assertRaisesRegex(Blocked, "wrong-site-receive"):
                site_window.link(changed, log, 0, 46)
        for stamp in (None, True, 7, 26):
            changed = deepcopy(log)
            call = next(r for r in changed if r.get("channel") == "browser")
            if stamp is None:
                del call["at_ns"]
            else:
                call["at_ns"] = stamp
            with self.subTest(stamp=stamp), self.assertRaisesRegex(Blocked, "wrong-site-clock"):
                site_window.link(lines, changed, 0, 46)

    def test_simultaneous_page_calls_need_one_matching_not_fifo_or_per_call_existence(self):
        page = [("browser", "/page", 10, 31), ("browser", "/page", 11, 17),
                ("browser", "/page", 11, 17)]
        site_window.link(*self.intervals(page, [(t, "/page") for t in (11, 11, 31)]), 0, 46)
        with self.assertRaisesRegex(Blocked, "wrong-site-receive"):
            site_window.link(*self.intervals(page, [(t, "/page") for t in (11, 18, 31)]), 0, 46)

    def test_inline_api_and_page_matching_share_one_order_including_ties(self):
        shared, other = probe.NOTIFY, probe.ME
        calls = [("browser", shared, 10, 32), ("api", other, 15, 19), ("api", shared, 19, 21)]
        # At the same instant only the last of two matching receipts can be the second direct call.
        for stamps in ((19, 19, 19), (11, 16, 21), (16, 19, 30)):
            paths = (shared, other, shared) if stamps[-1] <= 21 else (other, shared, shared)
            site_window.link(*self.intervals(calls, list(zip(stamps, paths))), 0, 46)
        for traffic in ([(12, shared), (19, other), (30, shared)],
                        [(19, shared), (19, other), (30, shared)]):
            with self.subTest(traffic=traffic), self.assertRaises(Blocked):
                site_window.link(*self.intervals(calls, traffic), 0, 46)

    def test_an_ambiguous_direct_origin_cannot_be_decided_by_greedy_pairing(self):
        path = probe.NOTIFY
        calls = [("browser", path, 10, 30), ("api", path, 15, 20)]
        lines, log = self.intervals(calls, [(16, path), (17, path)])
        with self.assertRaisesRegex(Blocked, "ambiguous-site-ingress"):
            site_window.link(lines, log, 0, 46)
        # The synchronous client reads raw bytes. Its size selects one of
        # the receipts even though both times fall inside both intervals.
        direct = next(r for r in log if r.get("channel") == "api" and r["path"] == path)
        log[direct["seq"]]["size"] = 7
        for i in (-2, -3):
            actual = deepcopy(lines)
            actual[i][1]["reply"]["size"] = 7
            site_window.link(actual, log, 0, 46)

    def test_serial_event_order_survives_identical_receive_times_and_delayed_end_records(self):
        same = probe.NOTIFY
        lines, log = self.intervals([("api", same, 19, 19), ("browser", same, 19, 19)],
                                    [(19, same), (19, same)])
        api, page = [e for e in log if e["event"] == "response"][1:3]
        direct, browser = lines[-2][1]["reply"], lines[-3][1]["reply"]
        api["status"] = page["status"] = direct["status"] = browser["status"] = 403
        site_window.link(lines, log, 0, 46)
        page["status"] = browser["status"] = 503
        site_window.link(lines, log, 0, 46)
        direct["status"], browser["status"] = browser["status"], direct["status"]
        with self.assertRaisesRegex(Blocked, "wrong-site-receive"):
            site_window.link(lines, log, 0, 46)

    def test_asset_must_have_wire_bytes_but_compression_can_change_length(self):
        for path in ("/settings", "/assets/page.js"):
            lines, log = self.intervals([("browser", path, 15, 19)], [(16, path)])
            reply = lines[-2][1]["reply"]
            reply["size"] = 23
            site_window.link(lines, log, 0, 46)
            reply["size"] = 0
            with self.subTest(path=path), self.assertRaisesRegex(Blocked, "empty-site-asset"):
                site_window.link(lines, log, 0, 46)

    def test_ingress_for_a_held_request_is_bounded_by_its_actual_upstream(self):
        for source in (False, True):
            path = probe.CONFIGS
            lines, log = self.intervals([("browser", path, 10, 30)], [(16, path)], after=False)
            req = next(r for r in log if r.get("channel") == "browser")["seq"]
            origin = dict(event="source-upstream" if source else "upstream", request=req, at_ns=20,
                          status=200, size=5, sha=sha256(b"input"))
            log[req:req] = ([dict(event="source-read", request=req, at_ns=14)] if source else []) + [origin]
            for seq, event in enumerate(log, 1):
                event["seq"] = seq
            lines[-2][1]["reply"] = response(200, 5, origin["sha"])
            # A later browser callback cannot extend the dispatch window.
            for stamp in ((14, 20) if source else (10, 20)):
                lines[1][1]["at_ns"] = stamp
                site_window.link(lines, log, 0, 46)
            for stamp in ((13, 21) if source else (9, 21)):
                lines[1][1]["at_ns"] = stamp
                with self.subTest(source=source, at=stamp), self.assertRaisesRegex(Blocked, "wrong-site-receive"):
                    site_window.link(lines, log, 0, 46)
            lines[1][1]["at_ns"] = 16
            other = deepcopy(lines)
            other[-2][1]["reply"]["sha"] = sha256(b"other")
            with self.assertRaisesRegex(Blocked, "unmatched-site-ingress"):
                site_window.link(other, log, 0, 46)
            if source:
                for omit in ("source-read", "source-upstream"):
                    partial = [row for row in log if row["event"] != omit]
                    with self.assertRaisesRegex(Blocked, "wrong-site-response"):
                        site_window.link(lines, partial, 0, 46)

    def test_page_get_may_span_the_serial_permission_calls(self):
        for middle in (False, True):
            s = Read(24, self.s["local"]["name"], "a"*64, {"notice": 503})
            q = next(r for r in s.rows if r.get("channel") == "browser" and r["path"] == probe.NOTIFY)
            reply, error = s.rows[q["seq"]:q["seq"]+2]
            calls = [r for r in s.rows if r.get("channel") == "api"][1:]
            times = [r["us"] for r in s.rows]
            s.rows.remove(q)
            s.rows.insert(s.rows.index(calls[0]), q)
            if middle:
                for row in (reply, error):
                    s.rows.remove(row)
                    s.rows.insert(s.rows.index(calls[-1]), row)
            refs = {r["seq"]: i for i, r in enumerate(s.rows, 1)}
            for i, (r, t) in enumerate(zip(s.rows, times), 1):
                r.update(seq=i, us=t)
                if "request" in r:
                    r["request"] = refs[r["request"]]
            s.rows[-1]["first_error"] = s.row("error")["seq"]
            s.reanchor()
            if middle:
                with self.assertRaisesRegex(Blocked, "unobserved-permissions"):
                    s.check()
            else:
                s.check()

    def test_promoted_receipt_uses_the_event_clock_and_preserves_the_raw_record(self):
        for slot in ("promoted", "candidate", "red"):
            with self.subTest(slot=slot), patch.dict(os.environ, AE_ISOLATED_SLOT=slot), \
                    patch.object(probe, "PREPARED", True), patch.object(os, "fsync"), \
                    patch.object(probe.time, "time_ns", side_effect=[9000, 9004]), \
                    patch.object(probe.time, "monotonic_ns", side_effect=[90, 100090, 101090]):
                out = BytesIO()
                out.fileno = lambda: 7
                capture = probe.Capture(out, "browser.entry")
                capture.record("service", channel="api", path=probe.ME, method="GET")
                capture.record("response", request=1, status=200)
                rows = list(map(decode, out.getvalue().splitlines()))
                self.assertEqual(rows, capture.entries)
                self.assertEqual([r["us"] for r in rows], [100, 101])
                self.assertEqual([r.get("at_ns") for r in rows], [9000, 9004] if slot == "promoted" else [None, None])

    def test_numbered_slot_requires_its_own_clock_format(self):
        s = Read(24, self.s["local"]["name"], "a"*64, {"notice": 403})

        def checked(promoted):
            return evidence.check_capture(raw(s.rows), s.key, s.probe, s.p, s.result, site=s.site, promoted=promoted)

        counts = checked(False)
        with self.assertRaisesRegex(Blocked, "wrong-site-clock"):
            checked(True)
        for row in s.rows:
            if row["event"] in ("service", "response"):
                row["at_ns"] = 20
        self.assertEqual(checked(True), counts)
        with self.assertRaisesRegex(Blocked, "wrong-site-clock"):
            checked(False)
        del s.row("response")["at_ns"]
        with self.assertRaisesRegex(Blocked, "wrong-site-clock"):
            checked(True)

    def test_notification_sizes_cover_only_the_direct_read_and_its_retained_projection(self):
        for number in (24, 210):
            s = Read(number, self.s["local"]["name"], "a"*64, {"notice": 500})
            replies = [s.rows[r["seq"]] for r in s.rows if r.get("channel") == "api" and r["path"] == probe.NOTIFY]
            body = b"0" if number == 24 else canonical(fixture_reply(probe.NOTIFY, s.cat, s.db))
            for n in (len(body), len(body)+1, 4194304, len(body)-1, 4194305):
                with self.subTest(number=number, size=n):
                    for reply in replies:
                        reply.update(probe.body_fact(probe.NOTIFY, body[:n].ljust(n)))
                    s.reanchor()
                    if len(body) <= n <= 4194304:
                        s.check()
                    else:
                        with self.assertRaises(Blocked):
                            s.check()
            for reply in replies:
                reply.update(size=1, sha=sha256(b""))
            with self.assertRaises(Blocked):
                s.check()

    def test_direct_json_is_parsed_after_the_inline_response_and_http_error(self):
        def sample(path, body, *, cut=False, continued=False, handler=False):
            s = Read(24, self.s["local"]["name"], "a"*64, {})
            call = next(r for r in s.rows if r.get("channel") == "api" and urlsplit(r["path"]).path == path)
            rid = call["seq"]
            s.rows[rid].update(probe.body_fact(path, body))
            if not cut:
                s.reanchor()
            else:
                # HTTP 403 and its error survive even when the final JSON parse fails.
                s.rows = s.rows[:rid+2+int(continued)]
                s.result = dict(failure="JSONDecodeError", trace=s.trace if handler else [],
                                vector=dict(blocked=[], put=None) if handler else {})
                if handler:
                    s.emit("error", failure=s.result["failure"])  # browser() before execute()
                s.emit("error", failure=s.result["failure"])
                s.emit("end", first_error=s.row("error")["seq"], result=fingerprint(s.result), at_ns=10**12)
            return s.check()

        for path in (probe.LEGACY, probe.NOTIFY):
            # Both calls run in permissions. An outer-only stop cannot explain an empty reply there.
            with self.assertRaisesRegex(Blocked, "wrong-probe-failure"):
                sample(path, b"", cut=True)
            self.assertEqual(sample(path, b"", cut=True, handler=True)["checkpoints"], 0)
            with self.assertRaises(Blocked):
                sample(path, b"0".ljust(4194305), cut=True, handler=True)
        for body in (b" \t0\n", b"\xef\xbb\xbf0", b"0".ljust(4194304)):
            sample(probe.LEGACY, body)
        for body in (b"", b"{", b"0".ljust(4194305)):
            with self.assertRaises(Blocked):
                sample(probe.LEGACY, body)
        with self.assertRaises(Blocked):
            sample(probe.LEGACY, b"{", cut=True, continued=True, handler=True)

    def test_a_partial_save_can_stop_at_the_notification_but_cannot_skip_its_projection(self):
        for continued in (False, True):
            s = Read(210, self.s["local"]["name"], "a"*64, {})
            rid = s.row("notification")["request"]
            context = s.row("context")
            s.rows = s.rows[:rid+1]
            s.rows[rid].update(probe.body_fact(probe.NOTIFY, b""))
            if continued:
                s.emit("context", viewport=context["viewport"], touch=context["touch"])
            s.result = dict(failure="JSONDecodeError", trace=[], vector={})
            first = s.emit("error", failure=s.result["failure"])
            s.emit("end", first_error=first, result=fingerprint(s.result), at_ns=10**12)
            if continued:
                with self.assertRaises(Blocked):
                    s.check()
            else:
                self.assertEqual(s.check()["checkpoints"], 0)

    def test_bodyless_direct_status_can_end_an_attempt_without_a_value(self):
        for status in (204, 304):
            s = Read(24, self.s["local"]["name"], "a"*64, {})
            rid = next(e["seq"] for e in s.rows if e.get("path") == probe.NOTIFY)
            s.rows = s.rows[:rid+1]
            s.result = dict(failure="JSONDecodeError", trace=s.trace, vector=dict(blocked=[], put=None))
            s.emit("error", failure=s.result["failure"])
            s.emit("error", failure=s.result["failure"])
            s.emit("end", first_error=s.row("error")["seq"], result=fingerprint(s.result), at_ns=10**12)
            s.rows[rid].update(status=status, **probe.body_fact(probe.NOTIFY, b""))
            self.assertEqual(s.check()["checkpoints"], 0)
            s.rows[rid].update(probe.body_fact(probe.NOTIFY, b"0"))
            with self.assertRaises(Blocked):
                s.check()

    def test_page_notification_facts_do_not_prove_or_replace_the_five_direct_denials(self):
        d = definition(24)
        packet = synthetic_packet(d)
        anchor = business.expectation(definition=d, predicates=packet)
        projections = {}
        for status, direct in ((403, 403), (500, 403), (200, 403), (403, 500)):
            s = Read(24, self.s["local"]["name"], "a"*64, {"notice": status})
            if direct != 403:
                q = next(r for r in s.rows if r.get("channel") == "api" and r["path"] == probe.NOTIFY)
                reply, error = s.rows[q["seq"]:q["seq"]+2]
                reply.update(status=direct, **probe.body_fact(probe.NOTIFY, canonical(dict(code=direct))))
                error.update(status=direct)
                s.reanchor()
            proof = business.judge(definition=d, predicates=packet, frozen=anchor, raw=raw(s.rows),
                                   key=s.key, result=s.result, site=s.site)
            self.assertEqual(proof["values"]["browser"][0][-2:], [status, None])
            self.assertEqual(proof["checks"]["deny.no-browser-data"], status >= 400)
            self.assertEqual(proof["checks"]["deny/notifications"], direct)
            self.assertEqual("deny/notifications" in proof["confirmed_differences"], direct != 403)
            self.assertEqual(site_effects.traffic(s.rows, 24, proof["values"])["permissions"],
                             status >= 400 and direct == 403)
            projections[status, direct] = proof["projection"]
        self.assertNotEqual(projections[403, 403], projections[500, 403])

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
