"""In-memory examples only. No receiver, grant, socket, browser, engine or downstream work."""
import os
import ssl
import time
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import test_delivery_controller as controller
import test_delivery_isolated as unit
from test_delivery_isolated_business import synthetic_packet
import test_delivery_isolated_directory as directory
import test_delivery_isolated_field as ports
import test_delivery_isolated_prepare as prep
import test_delivery_public as public
from delivery import native_process, private_field, private_order
from delivery.assurance import CRITERIA
from delivery.common import Blocked, decode, fingerprint, sha256, tool_version
from delivery.flow import wire
from delivery_support import sha
from isolated import business, capacity, egress, intake, materials, matrix, policy, public_inputs


def route(actor):
    return dict(kind="docker-hub-connect", actor=actor, port=43123, pid=32123, uid=987,
                endpoint=sha256(b"http://127.0.0.1:43123"), executable=sha("example-listener"),
                origins=sorted([egress.REGISTRY, egress.AUTH, "production.cloudflare.docker.com"]))


def sample(source, seed, *, proxy=False, retain=False):
    """Exact outer call shape. Synthetic observations and metadata cannot be used to authorize a run."""
    control = public.configuration(controller.config())
    for name in intake.DERIVED:
        del control[name]
    raw, _, _, _ = prep.ReleaseCompatibility.metadata()
    toy = prep.Public()
    plan = dict(version=1, source=source, seed=seed, control=control,
                order=dict(id="local-example-order", node="example-node", release="v0.0.0-example",
                           authority=sha("example-issuer")),
                clients={k: sha(k) for k in ("docker", "colima", "limactl", "compose", "buildx")},
                limits=dict(capacity.FLOORS, images={k: dict(packed=capacity.MIB, unpacked=2*capacity.MIB)
                                                     for k in capacity.IMAGES}),
                bounds=toy.bounds(), vm=dict(cpu=2, memory=5, root=12, data=24))
    plan["limits"]["images"]["candidate"]["packed"] = 3*capacity.MIB
    if proxy:
        plan["egress"] = route(control["field_actors"]["preflight"])
    candidate, bundle, plan["operations"] = directory.sample()
    inputs = dict(originals={k: v.encode() for k, v in bundle["originals"].items()},
                  references_by_name=bundle["references"])
    packets = [synthetic_packet(d) for d in directory.plan.read_actions(**inputs)["definitions"]]
    inspector = sha("example-oracle-custodian")
    if retain:
        entry = packets[1]
        entry["record_only"] = dict(inspector=inspector, binding=entry["binding"], basis=sha("example-basis"),
                                    relations=["entry.expanded"])
        del entry["checks"]["entry.expanded"]
    red = dict(packets[1], checks={**packets[1]["checks"], "entry.clicked": "legacy"})
    if retain:
        red["record_only"] = dict(red["record_only"], basis=sha("red-example-basis"), relations=["entry.single"])
        del red["checks"]["entry.single"]
        red["checks"]["entry.expanded"] = False
    compiled = business.compile_predicates(**inputs, candidate=packets, red=red)
    cases = [dict(id=r["case"], steps=[dict(id=r["step"], expect=s["expect"],
                  mode="write" if r["probe"] in matrix.WRITES else "read")])
             for r, s in zip(candidate, compiled["steps"])]
    promoted = directory.promoted(candidate)
    coverage = dict(expect="synthetic directory example", positive=[r["id"] for r in cases if r["id"] != "deny"],
                    negative=["deny"])
    oracle = dict(version=1, source=source, inspector=inspector, selection=compiled["selection"],
                  description="Offline example only", cases=cases, requirements=dict(example=coverage),
                  bindings=dict(candidate=candidate, promoted=promoted), directory=bundle,
                  red=dict(case="name", step="query", defect=compiled["defect"]))
    previous = dict(version=1, source=source, origin=policy.RED, platform="linux/arm64",
                    revision="example-revision", index=sha256(toy.index), child=toy.images["previous"])
    raw.update({"plan.json": wire(plan), "oracle.json": wire(oracle), "previous-source.json": wire(previous)})
    return dict(source=source, originals=raw, references={k: sha256(v) for k, v in raw.items()})


class Intake(unit.Offline):
    """Toy upstream pins and Git. The historical check below exercises the actual checkouts."""

    def setUp(self):
        super().setUp()
        self.root, self.repo = prep.temporary(self), prep.temporary(self)
        self.source = dict(commit="a"*40, tree="b"*40, tool=tool_version(), criteria=sha256(CRITERIA.read_bytes()))
        self.seed = "c"*40
        self.kw = sample(self.source, self.seed, proxy=True)
        pins = patch.dict(public_inputs.IMAGE_PINS, prep.Public().pins)
        pins.start()
        self.addCleanup(pins.stop)
        self.git = {("--show-toplevel",): os.fsencode(self.repo) + b"\n",
                    ("--symbolic-full-name", "HEAD"): b"HEAD\n", ("HEAD",): self.seed.encode() + b"\n",
                    ("--porcelain=v1", "--ignored", "--untracked-files=all"): b"", ("-vz",): b"H file\0"}
        for obj, name, kw in (
                (private_field, "check_source", {}), (intake.workflow, "check_source", {}),
                (intake.workflow, "checkout_gitdir", dict(side_effect=lambda repo: repo)),
                (private_field, "git", dict(side_effect=lambda repo, action, *args:
                     self.source["tree"].encode() if action == "rev-parse" else ports.inventory())),
                (intake, "git", dict(side_effect=lambda repo, action, *args: self.git[args])),
                (intake.public_order, "validate_baseline", {})):
            mock = patch.object(obj, name, **kw)
            mock.start()
            self.addCleanup(mock.stop)

    def compile(self, kw=None):
        return private_field.read_intake(root=self.root, repo=self.repo, **(kw or self.kw))

    def test_exact_suite_is_frozen_without_effect_or_approval(self):
        for proxy in (False, True):
            args = sample(self.source, self.seed, proxy=proxy)
            result = self.compile(args)
            self.assertEqual(result, self.compile(args))
            self.assertFalse(result["deployment_authorized"])
            files = result["files"]
            self.assertEqual(set(files), {"flow.json", "previous.json", "field.json", "requirement.json"})
            self.assertEqual(result["anchors"], {k: sha256(v) for k, v in files.items()})
            flow, field = decode(files["flow.json"]), decode(files["field.json"])
            self.assertEqual(flow["intent"]["base"], flow["main"])
            self.assertEqual(flow["main"], self.seed)
            self.assertEqual(flow["control"]["field"], result["anchors"]["field.json"])
            self.assertEqual(flow["control"]["requirement"], result["anchors"]["requirement.json"])
            self.assertEqual(decode(files["previous.json"])["configuration"], sha256(result["recovery"]))
            self.assertEqual(field["prepare"]["freeze"]["references"], args["references"])
            self.assertEqual("egress" in field["prepare"], proxy)
            self.assertNotIn("proxy", flow["control"])
            self.assertNotIn(decode(args["originals"]["oracle.json"])["red"]["defect"].encode(), files["field.json"])
            self.assertEqual(result["matrix"], dict(steps=216, checkpoints=210, groups=180, states=702,
                focus=list(matrix.SUPPLEMENTS), injections=0, injected_states=0))
            self.assertGreater(result["budget"]["host"], result["budget"]["remaining"])
            with self.assertRaisesRegex(Blocked, "wrong-intake-binding"):
                intake.verify_freeze(field["prepare"], dict(flow, id="other-order"))
        self.assertFalse(list(self.root.iterdir()))

    def test_selection_is_fixed_before_measurement_and_cannot_move_on_reopen(self):
        args = sample(self.source, self.seed, retain=True)
        files = self.compile(args)["files"]
        prepare = decode(files["field.json"])["prepare"]
        flow = decode(files["flow.json"])
        oracle = decode(args["originals"]["oracle.json"])
        step = oracle["selection"]["steps"][1]
        scopes = prepare["freeze"]["retention"]
        old = oracle["selection"]["red"]
        pair = dict(candidate=step["record_only"], red=old["record_only"])
        self.assertEqual(scopes, [None, pair] + [None] * 214)
        for row in (old, step):
            for commitment in row["checks"].values():
                self.assertNotIn(commitment.encode(), files["field.json"])
        intake.verify_freeze(prepare, flow)
        for side in ("candidate", "red"):
            with patch.dict(scopes[1], {side: None}), self.assertRaisesRegex(Blocked, "wrong-intake-binding"):
                intake.verify_freeze(prepare, flow)
        for change in ("missing", "stale", "other", "swap", "program", "short", "empty", "foreign",
                       "red-absent", "red-reused", "red-field", "red-basis", "red-actor", "red-scope", "red-random"):
            obj = decode(args["originals"]["oracle.json"])
            selected = obj["selection"]
            first = selected["steps"][1]
            if change == "missing":
                del obj["selection"]
            elif change == "stale":
                first["record_only"] = None
            elif change == "program":
                selected["program"] = sha("other")
            elif change == "short":
                selected["steps"].pop()
            elif change == "swap":
                selected["steps"][1], selected["steps"][2] = selected["steps"][2], first
            elif change.startswith("red-"):
                baseline = selected["red"]
                if change == "red-absent":
                    del baseline["record_only"]
                elif change == "red-reused":
                    baseline["checks"]["entry.clicked"] = first["checks"]["entry.clicked"]
                elif change == "red-field":
                    del baseline["checks"]["entry.after"]
                elif change == "red-random":
                    baseline["checks"]["entry.clicked"] = sha("not-a-domain-value")
                elif change == "red-actor":
                    baseline["record_only"]["inspector"] = sha("another-person")
                elif change == "red-scope":
                    baseline["record_only"]["relations"] = ["entry.clicked"]
                else:
                    baseline["record_only"]["basis"] = sha("late")
                if change != "red-basis":
                    obj["red"]["defect"] = fingerprint(baseline)
            else:
                first["record_only"].update({"other": dict(inspector=sha("unapproved")),
                                             "empty": dict(basis=sha256(b"")),
                                             "foreign": dict(relations=["entry.clicked"])}[change])
                obj["cases"][1]["steps"][0]["expect"] = fingerprint(first)
            raw = wire(obj)
            with self.subTest(change=change), patch.dict(args["originals"], {"oracle.json": raw}), \
                    patch.dict(args["references"], {"oracle.json": sha256(raw)}), self.assertRaises(Blocked):
                self.compile(args)
        self.assertFalse(list(self.root.iterdir()))

    def test_frozen_bytes_reopen_at_the_real_port_without_any_approval(self):
        result = self.compile()
        for name, data in result["files"].items():
            path = self.root / name
            path.touch(mode=0o600, exist_ok=False)
            path.write_bytes(data)
        flow, field = (decode(result["files"][k]) for k in ("flow.json", "field.json"))
        c = flow["control"]
        site = {k: c[k] for k in ("local", "field", "capacity")}
        self.assertTrue(ports.field_adapter().validate(field, site, c["field_actors"]))
        self.assertEqual(set(p.name for p in self.root.iterdir()), set(result["files"]))
        self.assertNotIn("grant.json", result["files"])
        # Changing the order without changing its independently frozen P1 inputs is not a continuation.
        (self.root / "flow.json").write_bytes(wire(dict(flow, id="another-example-order")))
        with self.assertRaisesRegex(Blocked, "wrong-intake-binding"):
            ports.field_adapter().validate(field, site, c["field_actors"])

    def test_direct_and_connect_both_require_complete_freeze_before_any_effect(self):
        from isolated import preparation
        for proxy in (False, True):
            for change in ("missing", "references", "inspector", "directory"):
                with self.subTest(proxy=proxy, change=change):
                    files = self.compile(sample(self.source, self.seed, proxy=proxy))["files"]
                    cfg, flow, old = (decode(files[k+".json"]) for k in ("field", "flow", "previous"))
                    prepare, c = cfg["prepare"], flow["control"]
                    if change == "missing":
                        del prepare["freeze"]
                    elif change == "references":
                        del prepare["freeze"]["references"]["plan.json"]
                    elif change == "directory":
                        prepare["freeze"]["directory"]["mapping"].reverse()
                    else:
                        prepare["freeze"]["inspector"] = c["field_actors"]["measure"]
                    # Keep unrelated anchors consistent. The freeze itself must cause the refusal.
                    old["configuration"] = sha256(preparation.recovery(cfg, c["local"]))
                    files["previous.json"], files["field.json"] = wire(old), wire(cfg)
                    flow["intent"]["previous_release"]["evidence"] = sha256(files["previous.json"])
                    c["field"] = sha256(files["field.json"])
                    files["flow.json"] = wire(flow)
                    for name, raw in files.items():
                        path = self.root / name
                        path.touch(mode=0o600)
                        path.write_bytes(raw)
                    site = {k: c[k] for k in ("local", "field", "capacity")}
                    with self.assertRaises(Blocked):
                        ports.field_adapter().validate(cfg, site, c["field_actors"])
                    self.assertFalse((self.root / "field").exists())

    def test_intake_refuses_equal_counts_without_matching_frozen_inputs(self):
        for change in ("missing", "swap", "move-generation", "group", "status", "red-status"):
            args = sample(self.source, self.seed)
            oracle = decode(args["originals"]["oracle.json"])
            row = oracle["bindings"]["candidate"][30]["parameters"]
            if change == "missing":
                del oracle["directory"]
            elif change == "swap":
                rows = oracle["directory"]["mapping"]
                rows[0], rows[1] = rows[1], rows[0]
            elif change == "move-generation":
                row["order"].reverse()
            elif change == "status":
                oracle["cases"][1]["steps"][0]["expect"] = 200
            elif change == "red-status":
                oracle["red"]["defect"] = 200
            else:
                row["group"] = "foreign-example"
            args["originals"]["oracle.json"] = wire(oracle)
            args["references"]["oracle.json"] = sha256(wire(oracle))
            with self.subTest(change=change), self.assertRaises(Blocked):
                self.compile(args)
        self.assertFalse(list(self.root.iterdir()))

    def test_anchored_metadata_and_itemized_caps_cannot_be_replaced_by_claimed_totals(self):
        for change in ("red", "tiny", "candidate", "mixed", "lost-parent", "overlay", "ceiling",
                       "missing-proof", "unknown", "guest", "wheel", "ambiguous", "absent"):
            data = sample(self.source, self.seed)
            plan = decode(data["originals"]["plan.json"])
            slots = plan["limits"]["images"]
            evidence, caps = plan["bounds"], plan["bounds"]["ceilings"]
            if change == "red":
                slots["red"]["packed"] -= 1
            elif change == "tiny":
                for slot in slots.values():
                    slot.update(packed=1, unpacked=1)
            elif change == "candidate":
                slots["candidate"]["packed"] -= 1
            elif change == "mixed":
                evidence["manifests"]["builder"] = evidence["manifests"]["redis"]
            elif change == "lost-parent":
                evidence["previous_index"] += " "
            elif change == "overlay":
                caps["probe_overlay"]["bytes"] = slots["probe"]["packed"]
            elif change == "ceiling":
                plan["limits"]["evidence"] += 1
            elif change == "missing-proof":
                del caps["database"]["origin"]
            elif change == "unknown":
                caps["build"]["bytes"] = None
            elif change == "guest":
                caps["data_used"]["bytes"] = plan["vm"]["data"]*capacity.GIB
            elif change == "wheel":
                caps["packages"]["bytes"] = 1
            elif change == "ambiguous":
                caps["previous"]["origin"] = sha256(evidence["previous_index"].encode())
            else:
                del plan["bounds"]
            data["originals"]["plan.json"] = wire(plan)
            data["references"]["plan.json"] = sha256(wire(plan))
            with self.subTest(change=change), self.assertRaises(Blocked):
                self.compile(data)
        self.assertFalse(list(self.root.iterdir()))

    def test_raw_anchors_cannot_move_and_seed_must_be_clean_detached(self):
        rows = self.kw["originals"]
        for changed in ({"oracle.json": rows["oracle.json"] + b"\n"}, {"extra": b"unexpected"}):
            with patch.dict(rows, changed), self.assertRaisesRegex(Blocked, "unanchored-intake-original"):
                self.compile()
        with patch.dict(self.kw["references"], {}, clear=True), self.assertRaisesRegex(Blocked, "references"):
            self.compile()
        with patch.dict(self.source, tree="d"*40), self.assertRaisesRegex(Blocked, "mixed-intake-version"):
            self.compile()
        for key, value in ((("HEAD",), policy.RED["commit"].encode() + b"\n"),
                           (("--symbolic-full-name", "HEAD"), b"refs/heads/main\n"),
                           (("--porcelain=v1", "--ignored", "--untracked-files=all"), b"?? local.py\n"),
                           (("-vz",), b"S missing\0")):
            with patch.dict(self.git, {key: value}), self.assertRaisesRegex(Blocked, "unclean-intake-seed"):
                self.compile()

    def test_artifact_inspector_cannot_measure_even_after_reanchoring_the_plan(self):
        flow = decode(self.compile()["files"]["flow.json"])
        control = flow["control"]
        private_order.validate_control(control, flow["scm"], public=True)
        for left, right in (("inspect-artifact", "measure"), ("build", "inspect-artifact"),
                            ("assign", "measure"), ("measure", "resume-read")):
            with self.subTest(left=left, right=right):
                plan = decode(self.kw["originals"]["plan.json"])
                actors = plan["control"]["field_actors"]
                actors[right] = actors[left]
                raw = wire(plan)
                with patch.dict(self.kw["originals"], {"plan.json": raw}), \
                        patch.dict(self.kw["references"], {"plan.json": sha256(raw)}), \
                        self.assertRaisesRegex(Blocked, "non-independent-actor"):
                    self.compile()
                with self.assertRaisesRegex(Blocked, "non-independent-actor"):
                    private_order.validate_control(dict(control, field_actors=actors), flow["scm"], public=True)
        self.assertFalse(list(self.root.iterdir()))

    def test_independently_reanchored_but_incompatible_fields(self):
        for key, change, reason in (
                ("previous-source", lambda d: d.update(child=d["index"]), "wrong-red-predecessor"),
                ("previous-source", lambda d: d["origin"].update(commit="1"*40), "wrong-red-predecessor"),
                ("plan", lambda d: d["control"].update(field=sha("caller")), "derived-intake-field"),
                ("plan", lambda d: d["vm"].update(data=1), "insufficient-planned"),
                ("plan", lambda d: d["control"].update(proxy=sha("other")), "conflicting-public-egress"),
                ("plan", lambda d: d["egress"].update(actor=sha("other")), "unapproved-public-egress"),
                ("oracle", lambda d: d["bindings"]["candidate"].pop(), "incomplete-directory-matrix"),
                ("oracle", lambda d: d["cases"][0]["steps"][0].update(mode="write"), "wrong-application-suite"),
                ("oracle", lambda d: d["bindings"]["promoted"].pop(), "incomplete-site-coverage"),
                ("plan", lambda d: d["operations"].update(restore=0), "wrong-directory-permissions"),
                ("oracle", lambda d: d["bindings"]["candidate"][2].update(probe="api.open"), "wrong-directory-action"),
                ("oracle", lambda d: d["red"].update(defect=d["cases"][1]["steps"][0]["expect"]), "invalid-red"),
                ("oracle", lambda d: d["red"].update(case="read-1", step="read"), "read-only-isolated-slot")):
            name = key + ".json"
            obj = decode(self.kw["originals"][name])
            change(obj)
            raw = wire(obj)
            with self.subTest(reason=reason), patch.dict(self.kw["originals"], {name: raw}), \
                    patch.dict(self.kw["references"], {name: sha256(raw)}), self.assertRaisesRegex(Blocked, reason):
                self.compile()
        self.assertFalse(list(self.root.iterdir()))


class Connect(unit.Offline):
    def setUp(self):
        super().setUp()
        self.actor, self.until = sha("example-reader"), int(time.time()) + 60
        self.route = route(self.actor)
        self.ref = public_inputs.IMAGE_PINS["postgres"][0]
        self.path = "/v2/library/postgres/manifests/" + self.ref
        self.url = "https://" + egress.REGISTRY + self.path
        self.env = {"https_proxy": "http://example.invalid", "HTTP_PROXY": "http://example.invalid",
                    "ALL_PROXY": "http://example.invalid", "NO_PROXY": "*"}
        for p in (patch.object(os, "environ", self.env), patch.object(ssl.SSLContext, "set_default_verify_paths")):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def server(host, redirect=None):
        conn = Mock()
        conn.sock.server_hostname = host
        conn.sock.getpeercert.return_value = {"subject": "synthetic"}
        reply = conn.getresponse.return_value
        reply.status = 307 if redirect else 200
        reply.getheader.return_value = redirect or "identity"
        return conn

    def test_default_is_direct_and_github_cli_requires_its_own_pin(self):
        client = SimpleNamespace(config={})
        self.env["AE_DELIVERY_HTTPS_PROXY"] = "http://127.0.0.1:43123"
        self.assertEqual(native_process.transport_environment(client), {})
        client.config["proxy"] = self.route["endpoint"]
        self.assertEqual(native_process.transport_environment(client),
                         {k: self.env["AE_DELIVERY_HTTPS_PROXY"] for k in ("https_proxy", "HTTPS_PROXY")})
        conn = self.server(egress.REGISTRY)
        with patch.object(public_inputs.http.client, "HTTPSConnection", return_value=conn) as factory:
            with public_inputs.response(self.url, {}, self.until):
                pass
        self.assertEqual(factory.call_args.args, (egress.REGISTRY,))
        self.assertEqual(factory.call_args.kwargs["port"], 443)
        conn.set_tunnel.assert_not_called()
        self.env["AE_DELIVERY_HTTPS_PROXY"] = "http://127.0.0.1:43124"
        with self.assertRaisesRegex(Blocked, "unapproved-transport"):
            native_process.transport_environment(client)

    def test_reader_connects_to_exact_origins_and_never_forwards_anonymous_header(self):
        host = "production.cloudflare.docker.com"
        token = self.server(egress.AUTH)
        token.getresponse.return_value.read.return_value = wire({"token": sha("synthetic")[7:]})
        registry, cdn = self.server(egress.REGISTRY, "https://" + host + "/file"), self.server(host)
        with patch.object(egress, "owner") as owner, \
                patch.object(public_inputs.http.client, "HTTPSConnection", side_effect=[token, registry, cdn]) as factory:
            headers = public_inputs.pull_header("postgres", self.until, route=self.route)
            with public_inputs.response(self.url, headers, self.until, route=self.route):
                pass
        self.assertEqual(factory.call_count, 3)
        self.assertEqual(owner.call_count, 6)
        for i, (conn, target) in enumerate(((token, egress.AUTH), (registry, egress.REGISTRY), (cdn, host))):
            call = factory.call_args_list[i]
            self.assertEqual(call.args, (egress.LOOPBACK,))
            self.assertEqual(call.kwargs["port"], self.route["port"])
            self.assertTrue(call.kwargs["context"].check_hostname)
            self.assertEqual(call.kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
            conn.set_tunnel.assert_called_once_with(target, 443)
            conn.connect.assert_called_once_with()
            self.assertFalse(conn.auto_open)
            self.assertEqual(owner.call_args_list[i*2+1].args, (self.route, conn.sock))
            conn.close.assert_called_once_with()
        token.request.assert_called_once_with("GET", "/token?service=registry.docker.io&scope=repository%3Alibrary"
                                              "%2Fpostgres%3Apull", headers={})
        self.assertEqual(set(headers), {"Authorization"})
        registry.request.assert_called_once_with("GET", self.path, headers=headers)
        cdn.request.assert_called_once_with("GET", "/file", headers={})

    def test_destination_identity_timeout_and_tls_never_fall_back(self):
        for change in (dict(port=True), dict(port=43124), dict(pid=0), dict(uid=-1), dict(actor=sha("other")),
                       dict(origins=[egress.AUTH, egress.REGISTRY, "z.example.org"]), dict(user="guest")):
            with self.assertRaises(Blocked):
                egress.validate(dict(self.route, **change), self.actor)
        for url in (self.url.replace("postgres", "other"), self.url.replace(self.ref, "latest"),
                    self.url.replace(self.ref, sha("other")), "https://auth.docker.io/token?scope=push",
                    "https://127.0.0.1/"):
            with self.assertRaises(Blocked), public_inputs.response(url, {}, self.until, route=self.route):
                self.fail("unapproved destination")
        for error in ("timeout", "tls", "peer", "denied", "expired", "redirect"):
            other = "https://docker-images-prod.example.r2.cloudflarestorage.com/file"
            server = self.server(egress.REGISTRY, other if error == "redirect" else None)
            if error == "timeout":
                server.connect.side_effect = TimeoutError("sensitive example")
            if error == "tls":
                server.sock.server_hostname = "other.invalid"
            if error == "denied":
                server.getresponse.return_value.status = 401
            with patch.object(public_inputs.http.client, "HTTPSConnection", return_value=server) as factory, \
                    patch.object(egress, "owner", side_effect=[None, Blocked("peer") if error == "peer" else None]), \
                    self.assertRaises(Blocked) as exc, public_inputs.response(
                        self.url, {}, 0 if error == "expired" else self.until, route=self.route):
                self.fail("unverified transport")
            self.assertNotIn("sensitive example", str(exc.exception))
            self.assertEqual(factory.call_count, int(error != "expired"))
            if error not in ("denied", "redirect"):
                server.request.assert_not_called()
        for env in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE"):
            with patch.dict(self.env, {env: "/example"}), self.assertRaisesRegex(Blocked, "ambient-tls"):
                egress.tls()

    def test_prefetch_verifies_the_child_and_reopen_uses_no_proxy_or_token(self):
        root = prep.temporary(self)
        path = root / "child"
        manifest = wire({"example": "offline"})
        ref = sha256(manifest)
        token, registry = self.server(egress.AUTH), self.server(egress.REGISTRY)
        token.getresponse.return_value.read.return_value = wire(dict(token=sha("synthetic")[7:]))
        reply = registry.getresponse.return_value
        reply.getheader.side_effect = lambda key, default=None: str(len(manifest)) if key == "Content-Length" else default
        reply.read.side_effect = [manifest, b""]
        with patch.dict(public_inputs.IMAGE_PINS, postgres=(ref, sha("example-config"))), \
                patch.object(egress, "owner") as owner, \
                patch.object(public_inputs.http.client, "HTTPSConnection", side_effect=[token, registry]) as factory:
            reader = public_inputs.Reader(root, 512, self.until, route=self.route)
            raw = reader.oci("postgres", path, ref)
            self.assertEqual(path.read_bytes(), manifest)
            self.assertEqual(list(root.iterdir()), [path])
            self.assertNotIn(sha("synthetic")[7:].encode(), wire(reader.records))
            replay = public_inputs.Reader(root, 512, 0, route=self.route, verify=True)
            self.assertIsNone(replay.route)
            self.assertEqual(replay.oci("postgres", path, ref), raw)
            self.assertEqual(replay.records, reader.records)
            self.assertEqual((factory.call_count, owner.call_count), (2, 4))

    def test_preflight_binds_the_approved_reader_before_any_public_read(self):
        facts = Mock()
        bounds = prep.Public().bounds()
        ctx = SimpleNamespace(plan=dict(egress=self.route, sources={}, bounds=bounds), refs=dict(public=True),
                              action="preflight", scope=dict(anchor=sha("example-order")), baseline={},
                              job=SimpleNamespace(accepted=dict(actor=self.actor)))
        with patch.object(materials, "collect") as fetch, \
             patch.object(egress, "owner", side_effect=Blocked("wrong-public-egress-owner")) as owner:
            with self.assertRaisesRegex(Blocked, "wrong-public-egress-owner"):
                materials.capture(ctx, facts, 512)
            facts.reserve.assert_called_once_with(["public-inputs"])
            facts.save.assert_called_once_with("read-intent", materials.intent(ctx, 512))
            ctx.job.accepted["actor"] = sha("other")
            with self.assertRaisesRegex(Blocked, "unapproved-public-egress"):
                materials.capture(ctx, Mock(), 512)
            owner.assert_called_once_with(self.route)
            fetch.assert_not_called()
        ctx.job.accepted["actor"] = self.actor
        timeline = Mock()
        with patch.object(materials, "collect", return_value={"synthetic": True}) as fetch, \
                patch.object(egress, "owner") as owner:
            timeline.attach_mock(fetch, "fetch")
            timeline.attach_mock(owner, "owner")
            materials.capture(ctx, timeline, 512)
            intent = materials.intent(ctx, 512)
            self.assertEqual(intent["bounds"], fingerprint(bounds))
            self.assertEqual(intent["egress"], fingerprint(self.route))
            self.assertEqual(timeline.mock_calls, [
                call.save("read-intent", intent), call.reserve(["public-inputs"]),
                call.owner(self.route), call.fetch(ctx, 512, verify=False), call.save("materials", fetch.return_value)])

    def test_process_and_reverse_socket_belong_to_this_connection(self):
        sock = Mock()
        sock.getsockname.return_value = (egress.LOOPBACK, 45123)
        sock.getpeername.return_value = (egress.LOOPBACK, self.route["port"])
        before = b"p32123\nu987\nn127.0.0.1:43123\n"
        connected = before[:-1] + b"->127.0.0.1:45123\n"
        with patch.object(egress.sys, "platform", "darwin"), \
                patch.object(egress, "executable", return_value=self.route["executable"]) as image, \
                patch.object(egress.subprocess, "run") as run:
            run.return_value.stdout = before
            egress.owner(self.route)
            self.assertEqual(run.call_args.args[0][0], "/usr/sbin/lsof")
            self.assertFalse(set(run.call_args.kwargs["env"]) & set(self.env))
            run.return_value.stdout = connected
            egress.owner(self.route, sock)
            for bad in (before, connected.replace(b"45123", b"45124"), connected.replace(b"987", b"123")):
                run.return_value.stdout = bad
                with self.assertRaisesRegex(Blocked, "wrong-public-egress-owner"):
                    egress.owner(self.route, sock)
            run.return_value.stdout = connected
            image.return_value = sha("other")
            with self.assertRaisesRegex(Blocked, "wrong-public-egress-owner"):
                egress.owner(self.route, sock)
            sock.getpeername.return_value = ("192.0.2.1", self.route["port"])
            with self.assertRaisesRegex(Blocked, "wrong-public-egress-peer"):
                egress.owner(self.route, sock)
