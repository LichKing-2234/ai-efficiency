"""New P1 execution checks only. No controller, process, Docker, browser or network access."""
import asyncio
import gzip
import io
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import test_delivery_isolated as unit
import test_delivery_isolated_field as ports
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.flow import wire
from delivery_support import sha
from isolated import actions, artifact, browser, evidence, formal, matrix, policy, probe, readback, resources, store
from isolated import colima, refs, relay

import delivery.public_baseline as public_baseline


def baseline_config(s, bindings):
    actors = {a: sha(a) for a in policy.ACTIONS}
    reproduce = dict(origin=policy.RED, storage="local-oci")
    config = dict(inputs=dict(previous=dict(reproduce=reproduce)), adapter=s["adapter"],
                  limits=s["limits"], helpers=s["helpers"], bindings=dict(red=bindings, candidate=list(bindings)))
    return actors, config


class Directory(unit.Offline):
    def test_synthetic_login_is_application_issued_and_redacted(self):
        site = self.s["local"]["name"]
        catalog, key = probe.Catalog(site), "a"*64
        accounts = {role + "-example@example.org": "test-password" for role in ("admin", "user")}
        responses = iter(item for name in accounts for item in (
            dict(tokens=dict(access_token="example-only")), dict(role=name.split("-")[0], email=name)))
        connection = Mock()
        connection.getresponse.side_effect = lambda: Mock(
            status=200, read=Mock(return_value=canonical(dict(data=next(responses)))))
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, AE_ISOLATED_SLOT="red"), \
                patch.object(probe.http.client, "HTTPConnection", return_value=connection), \
                patch.multiple(probe, CATALOG=catalog, ACTIVE=None, RECEIPTS=Path(root), enclosed=Mock(),
                               SESSIONS=Path(root)/"sessions", INPUTS=Path(root)/"inputs"):
            probe.INPUTS.write_bytes(canonical(accounts))
            measured = probe.execute("setup-login", key)
            raw = (Path(root) / key).read_bytes()
            self.assertEqual(probe.execute("setup-login", "b"*64)["failure"], "FileExistsError")
        self.assertEqual([c.args[:2] for c in connection.request.call_args_list],
                         [("POST", probe.BASE+"/auth/login"), ("GET", probe.ME)]*2)
        counts = evidence.check_capture(raw, key, "setup-login", {}, measured, site=site)
        self.assertEqual((counts["direct_confirmed"], counts["put"], counts["checkpoints"]), (4, 0, 0))
        for secret in (b"test-password", b"example-only", b"example.org", b"Authorization", b"access_token"):
            self.assertNotIn(secret, raw)
        with self.assertRaises(Blocked):
            evidence.check_capture(raw.replace(b'"status":200', b'"status":401', 1),
                                   key, "setup-login", {}, measured, site=site)

    def test_direct_probe_routes_through_the_local_application_and_retains_no_auth(self):
        site = self.s["local"]["name"]
        catalog, key = probe.Catalog(site), "f"*64
        source = dict(current_directory_source_id=4, items=[])
        result = dict(items=[], page=6, page_size=20, total=1000, selected=None)
        responses = iter([dict(role="admin"), source, result, source])
        connection = Mock()
        connection.getresponse.side_effect = lambda: Mock(
            status=200, read=Mock(return_value=canonical(dict(data=next(responses)))))
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, AE_ISOLATED_SLOT="candidate"), \
                patch.object(probe.http.client, "HTTPConnection", return_value=connection) as opened, \
                patch.multiple(probe, CATALOG=catalog, QUERIES=catalog.queries, ACTIVE=None,
                               SESSIONS=Mock(read_bytes=Mock(return_value=b'{"admin":"example-once"}')),
                               RECEIPTS=Path(root), enclosed=Mock()):
            measured = probe.execute("api.page", key)
            raw = (Path(root) / key).read_bytes()
            with self.assertRaises(FileExistsError):
                probe.execute("api.page", key)
        self.assertEqual(opened.call_count, 4)
        self.assertTrue(all(c.args == ("127.0.0.1", 8081) for c in opened.call_args_list))
        self.assertEqual([c.args[:2] for c in connection.request.call_args_list],
                         [("GET", path) for path in (probe.ME, probe.CONFIGS,
                           probe.OPTIONS+"?page=6&page_size=20", probe.CONFIGS)])
        counts = evidence.check_capture(raw, key, "api.page", {}, measured, site=site)
        self.assertEqual((counts["direct_confirmed"], counts["source_reads"], counts["option_queries"]), (4, 2, 1))
        self.assertNotIn(b"example-once", raw)

    def test_only_the_source_step_may_activate_and_restore_the_second_snapshot(self):
        with patch.object(probe, "ACTIVE", Mock(probe="browser.source")), \
                patch.object(probe.subprocess, "run", return_value=Mock(stdout=b"{}")) as sql:
            for slot in ("red", "promoted"):
                with patch.dict(os.environ, AE_ISOLATED_SLOT=slot), self.assertRaises(RuntimeError):
                    probe.database("switch")
            with patch.dict(os.environ, AE_ISOLATED_SLOT="candidate"):
                with patch.object(probe.ACTIVE, "probe", "browser.save"), self.assertRaises(RuntimeError):
                    probe.database("switch")
                sql.assert_not_called()
                probe.database("switch")
                probe.database("restore")
                probe.database("audit")
        switch, restore, audit = sql.call_args_list
        for call, target in ((switch, b"Synthetic Alternate"), (restore, b"Synthetic Directory")):
            self.assertIn(b"LOCK TABLE directory_sources", call.kwargs["input"])
            self.assertIn(b"CASE WHEN s.name = '" + target + b"'", call.kwargs["input"])
            self.assertIn(b"COMMIT;", call.kwargs["input"])
            self.assertEqual(call.args[0][-6:], ["-h", "127.0.0.1", "-U", "ae", "-d", "ae"])
        self.assertIn("default_transaction_read_only=on", audit.kwargs["env"]["PGOPTIONS"])
        self.assertIn(b"ae_isolated_writes", audit.kwargs["input"])

    def test_new_site_new_data_same_site_same_three_volumes(self):
        site = self.s["local"]["name"]
        catalog = probe.Catalog(site)
        sql = actions.fixture_sql(site)
        self.assertNotIn(b"__KEY__", sql)
        for name in (catalog.target, catalog.path(1), catalog.dept(1), "member-" + catalog.key + "a"):
            self.assertIn(name.encode(), sql)
        self.assertNotEqual(sql, actions.fixture_sql("ae-private-example2"))
        self.assertEqual(catalog.label(101), catalog.label(102))
        self.assertNotEqual(catalog.path(101), catalog.path(102))
        self.assertEqual(catalog.queries["api.restore"]["selected_id"], catalog.target)
        self.assertEqual(catalog.queries["api.external"]["q"], catalog.target)
        self.assertEqual(catalog.queries["api.name"]["q"], catalog.label(101))
        self.assertEqual(catalog.queries["api.path"]["q"], catalog.path(101))
        self.assertEqual(catalog.queries["api.page"]["page"], 6)
        volumes = set()
        for slot in ("previous", "candidate", "promoted"):
            s = dict(self.s, slot=slot)
            item = resources.resource(s, "probe")
            self.assertIn("AE_ISOLATED_SITE=" + site, item.environment)
            volumes.add(policy.volume_name(s, "postgres"))
        self.assertEqual(len(volumes), 3)
        for name in ("", "default", "ae-private-abcde';", "ae-private-example1\n"):
            with self.assertRaises(ValueError):
                actions.fixture_sql(name)

    def test_seed_and_single_put_belong_to_this_site(self):
        site = self.s["local"]["name"]
        data = probe.Catalog(site)
        rows = [data.row(1, 9)]
        db = dict(source=17, name="Synthetic Directory", rows=rows)
        seed = dict(site=site, script=actions.fixture(site), count=1000, roles=["admin", "user"], database=db)
        self.assertEqual(formal.seed({"seed": seed}), seed)
        for change in (dict(site="ae-private-example2"), dict(script=sha("another")),
                       dict(database=dict(db, source=True)), dict(database=dict(db, rows=[data.row(101, 9)]))):
            with self.assertRaises(Blocked):
                formal.seed({"seed": dict(seed, **change)})
        choice = data.row(101, 9)
        columns = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        body = dict(mode="replace_all", items=[dict(zip(columns, row)) for row in [*rows, choice]])
        self.assertTrue(browser.permit_put(body, rows, choice, data))
        self.assertFalse(browser.permit_put(body, rows, choice, probe.Catalog("ae-private-example2")))
        self.assertFalse(browser.permit_put(body, rows, choice, probe.CATALOG))
        self.assertFalse(browser.permit_put(body, rows, data.row(102, 9), data))

    def test_cross_site_direct_reads_are_not_interchangeable(self):
        sample = unit.Receipts()
        sample.key, sample.result = "d"*64, dict(trace=[], vector={})
        site = self.s["local"]["name"]
        catalog = probe.Catalog(site)
        events = sample.direct_read(catalog.name)
        raw = sample.packet("api.name", events, dataset=catalog.key)
        counts = evidence.check_capture(raw, sample.key, "api.name", {}, sample.result, site=site)
        self.assertEqual((counts["direct_confirmed"], counts["api_config_reads"], counts["put"]), (4, 2, 0))
        self.assertEqual((counts["checkpoints"], counts["groups"], counts["states"]), (1, 0, 0))
        for changed in ("ae-private-example2", None):
            with self.assertRaises(Blocked):
                evidence.check_capture(raw, sample.key, "api.name", {}, sample.result, site=changed)
        stale = sample.packet("api.name", sample.direct_read(), dataset=catalog.key)
        with self.assertRaisesRegex(Blocked, "wrong-api-query"):
            evidence.check_capture(stale, sample.key, "api.name", {}, sample.result, site=site)

    def test_incomplete_attempt_is_counted_but_never_credited(self):
        sample = unit.Receipts()
        sample.key, sample.result = "a"*64, dict(trace=[], vector={})
        site = self.s["local"]["name"]
        catalog = probe.Catalog(site)
        events = sample.direct_read(catalog.name)[:-1]
        events.append(dict(event="error", failure="timeout"))
        raw = sample.packet("api.name", events, dataset=catalog.key)
        with self.assertRaisesRegex(Blocked, "unconfirmed-service-request"):
            evidence.check_capture(raw, sample.key, "api.name", {}, sample.result, site=site)
        sample.result["failure"] = "timeout"
        raw = sample.packet("api.name", events, dataset=catalog.key)
        counts = evidence.check_capture(raw, sample.key, "api.name", {}, sample.result, site=site)
        self.assertEqual((counts["direct"], counts["unconfirmed"], counts["first_error"]), (4, 1, 9))
        self.assertEqual((counts["checkpoints"], counts["states"], counts["injections"]), (0, 0, 0))


class Original(unit.Offline):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.inputs = store.folder(self.root / "field-inputs", create=True)
        self.blobs = store.folder(store.folder(self.inputs / "blobs", create=True) / "sha256", create=True)
        self.s["limits"]["images"]["previous"] = dict(packed=32768, unpacked=32768)
        self.limits = self.s["limits"]["images"]["previous"]
        self.actors, self.config = baseline_config(self.s, [dict(case="cold", step="read", probe="browser.cold")])
        self.old = dict(version=1, target=dict(platform=self.s["platform"]), commit=policy.RED["commit"],
                        configuration=sha("original-settings"), revision="example", tag=policy.RED["version"])

    def prepare(self, *, diff=None, architecture="arm64", binary=None):
        self.elf = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(60)
        program = binary or sha256(self.elf)
        layer = artifact.pack({"app/ai-efficiency-server": self.elf})
        compressed = gzip.compress(layer, mtime=0)
        config = canonical(dict(os="linux", architecture=architecture, config={},
                                rootfs=dict(type="layers", diff_ids=[diff or sha256(layer)])))
        manifest = canonical(dict(schemaVersion=2, mediaType=artifact.MANIFEST,
                                  config=artifact.descriptor(artifact.CONFIG, config),
                                  layers=[artifact.descriptor(artifact.LAYER + "+gzip", compressed)]))
        item = dict(artifact.descriptor(artifact.MANIFEST, manifest), platform=dict(os="linux", architecture="arm64"))
        index = canonical(dict(schemaVersion=2, mediaType=artifact.INDEX, manifests=[item]))
        self.old.update(image=sha256(manifest))
        app = dict(config=sha256(config), binary=program,
                   artifact=dict(commit=self.old["commit"], images={"linux/arm64": self.old["image"]}))
        settings = resources.previous_configuration(self.config, self.s["local"], app)
        self.old["configuration"] = store.put(self.inputs / "previous.configuration", wire(settings))
        old = wire(self.old)
        store.put(self.root / "previous.json", old)
        prior = dict(commit=self.old["commit"], image=self.old["image"], target=self.old["target"], evidence=sha256(old))
        self.flow = dict(lane=policy.PUBLIC, release="v0.0.0-isolated", intent=dict(previous_release=prior), main="a"*40,
                         control=dict(field_actors=self.actors, local=self.s["local"],
                                      red=dict(case="cold", step="read", index=sha256(index))))
        pin = self.config["inputs"]["previous"]
        pin.update(index=sha256(index), child=sha256(manifest), config=sha256(config), binary=program)
        identity = dict(commit=prior["commit"], version=self.old["tag"], platform="linux/arm64",
                        **{k: pin[k] for k in ("index", "child", "config", "binary")})
        raw = wire(dict(origin=dict(previous=prior["evidence"], preview=policy.RED), identity=identity))
        pin["source"] = store.put(self.inputs / "previous.json", raw)
        store.put(self.inputs / "previous.index", index)
        store.put(self.inputs / "previous.manifest", manifest)
        for blob in (config, compressed):
            store.put(self.blobs / sha256(blob)[7:], blob)
        self.layer = self.blobs / sha256(compressed)[7:]
        return policy.originals(self.root, self.flow, self.config, "linux/arm64")["previous"]

    def test_exact_arm64_child_from_immutable_blobs_not_index_config_or_program(self):
        proof = self.prepare()
        observed, empty = artifact.local_original(self.root, proof, self.limits)
        self.assertIsNone(empty)
        recorded, raw = artifact.local_original(self.root, proof, self.limits, pack_for_load=True)
        self.assertEqual(observed, recorded)
        self.assertEqual(observed["image"], self.old["image"])
        files = artifact.unpack(raw, 6, self.limits["packed"])
        self.assertIsNone(decode(files["manifest.json"])[0]["RepoTags"])
        self.assertEqual(observed["binary"], sha256(self.elf))
        self.assertEqual(proof["media"]["transport"], sha256(files["index.json"]))
        self.assertEqual(files["blobs/sha256/" + self.old["image"][7:]], (self.inputs / "previous.manifest").read_bytes())
        self.assertNotIn(proof["binary"], (observed["image"], proof["config"], proof["artifact"]["index"]))
        self.layer.write_bytes(b"changed")
        with self.assertRaises(Blocked):
            artifact.local_original(self.root, proof, self.limits)

    def test_missing_replaced_or_wrong_arch_executable_stops_at_preflight(self):
        proof = self.prepare(binary=sha("unexpected-program"))
        with self.assertRaisesRegex(Blocked, "wrong-original-executable"):
            artifact.local_original(self.root, proof, self.limits)
        for path in (".wh.app", "app/.wh..wh..opq", "app/.wh.ai-efficiency-server"):
            layer = artifact.OriginalLayer(io.BytesIO(artifact.pack({path: b""})), self.limits["unpacked"])
            self.assertIsNone(layer.server(sha256(self.elf)))
        layer = artifact.OriginalLayer(io.BytesIO(artifact.pack({
            "app/ai-efficiency-server": self.elf.replace(b"\xb7\x00", b"\x3e\x00")})), self.limits["unpacked"])
        with self.assertRaisesRegex(Blocked, "wrong-isolated-elf"):
            layer.server(None)

    def test_deployed_program_is_read_back_by_container_id_not_inferred_from_an_image(self):
        previous = self.prepare()
        candidate = dict(config=sha("new-config"), binary=sha256(self.elf+b"candidate"),
                         artifact=dict(images={"linux/arm64": sha("new-child")}))
        for slot in ("previous", "candidate", "promoted"):
            original = slot == "previous"
            subject = dict(self.s, slot=slot, red=policy.RED["commit"])
            if original:
                subject["commit"] = subject["red"]
            proof = previous if original else candidate
            path = "/app/ai-efficiency-server" if original else "/ae"
            data = self.elf if original else self.elf+b"candidate"
            tar = artifact.pack({Path(path).name: data})
            machine = Mock(docker=Mock(return_value=tar))
            station = SimpleNamespace(s=subject, machine=machine)
            cid = sha(slot)[7:]
            self.assertEqual(actions.Station.executable(station, cid, proof), sha256(data))
            machine.docker.assert_called_once_with("container", "cp", cid + ":" + path, "-", timeout=90)
            with self.assertRaisesRegex(Blocked, "wrong-deployed-executable"):
                actions.Station.executable(station, cid, dict(proof, binary=proof["config"]))
            machine.docker.return_value = artifact.pack({Path(path).name: data + b"altered"})
            with self.assertRaisesRegex(Blocked, "wrong-deployed-executable"):
                actions.Station.executable(station, cid, proof)

    def test_transport_index_alone_never_becomes_a_running_image(self):
        proof = self.prepare()
        info = dict(Id=proof["config"], Os="linux", Architecture="arm64",
                    Descriptor=dict(mediaType=artifact.INDEX, digest=proof["media"]["transport"]))
        info["Config.Volumes"] = None
        current = colima.application_image(info, self.s, proof)
        self.assertEqual(current["image"], self.old["image"])
        self.assertNotEqual(current["image"], current["source"])
        with patch.dict(info["Descriptor"], digest=sha("unapproved-wrapper")), self.assertRaises(Blocked):
            colima.application_image(info, self.s, proof)

    def test_wrong_architecture_cannot_be_hidden_in_the_config(self):
        proof = self.prepare(architecture="amd64")
        with self.assertRaisesRegex(Blocked, "wrong-original-config"):
            artifact.local_original(self.root, proof, self.limits)

    def test_mismatched_diff_or_limit_stops_before_any_import(self):
        proof = self.prepare(diff=sha("other-layer"))
        with self.assertRaisesRegex(Blocked, "wrong-original-layer"):
            artifact.local_original(self.root, proof, self.limits)
        with self.assertRaisesRegex(Blocked, "unapproved-image-size"):
            artifact.local_original(self.root, proof, dict(self.limits, unpacked=8))

    def test_red_version_needs_exact_program_and_the_same_three_approved_read_phases(self):
        self.prepare()
        previous = self.config["inputs"]["previous"]
        for key in ("config", "index", "child", "source"):
            with patch.dict(previous, binary=previous[key]), self.assertRaisesRegex(Blocked, "ambiguous-original"):
                policy.originals(self.root, self.flow, self.config, "linux/arm64")
        with patch.dict(previous, binary=policy.RED["record"]), self.assertRaisesRegex(Blocked, "ambiguous-original"):
            policy.originals(self.root, self.flow, self.config, "linux/arm64")
        for phase in policy.BASELINE_ACTIONS:
            with patch.dict(self.actors, {phase: None}), self.assertRaises(Blocked):
                policy.baseline_plan(self.config, self.actors, self.old, "linux/arm64")
        del previous["reproduce"]
        with self.assertRaisesRegex(Blocked, "missing-baseline-authority"):
            policy.baseline_plan(self.config, self.actors, self.old, "linux/arm64")

    def test_no_baseline_substitution_duplicate_slot_or_implied_write(self):
        self.prepare()
        for values in (dict(commit="c"*40), dict(tag="v0.1.0-preview.229")):
            with self.assertRaises(Blocked):
                policy.baseline_plan(self.config, self.actors, dict(self.old, **values), "linux/arm64")
        with self.assertRaises(Blocked):
            policy.baseline_plan(self.config, self.actors, self.old, "linux/amd64")
        with patch.dict(self.config["inputs"], red={}), self.assertRaises(Blocked):
            policy.baseline_plan(self.config, self.actors, self.old, "linux/arm64")
        for name in ("browser.save", "browser.source", "browser.race", "browser.restore"):
            bad = [dict(case="red", step="read", probe=name)]
            with patch.dict(self.config["bindings"], red=bad), self.assertRaises(Blocked):
                policy.baseline_plan(self.config, self.actors, self.old, "linux/arm64")
        s = dict(self.s, slot="previous", commit=policy.RED["commit"], red=policy.RED["commit"])
        self.assertIn("AE_ISOLATED_SLOT=red", resources.resource(s, "probe").environment)


def examples():
    """Opaque offline rows, not the original matrix, an oracle or a substitute acceptance run."""
    choices = [("tap-next", "touch", 390), ("tap-open", "touch", 360), ("tab", "desktop", 1280),
               ("focus-next", "desktop", 1280), ("tab", "touch", 360), ("focus-click", "desktop", 1280)]
    return [dict(supplement=label, surface="approval", device=device, width=width, control=control)
            for label, (control, device, width) in zip(matrix.SUPPLEMENTS, choices)]


def rows():
    cases = [dict(case="name", step="query", probe="api.name"), dict(case="deny", step="read", probe="api.deny")]
    for i in range(28):
        cases.append(dict(case="read-" + str(i), step="read", probe="api.open"))
    for i in range(180):
        order = [1, 0] if i < 18 else [1, 0, 2]
        states = ["issued", *("release-" + str(n) for n in order)]
        params = dict(surface="users", width=390, race="search", order=order, abort=None,
                      group="example-" + str(i), states=states)
        cases.append(dict(case=params["group"], step="read", probe="browser.race", parameters=params))
    cases.extend(dict(case=p["supplement"], step="extra", probe="browser.focus", parameters=p) for p in examples())
    return cases


class Boundaries(unit.Offline):
    def test_order_config_and_socket_on_every_docker_invocation(self):
        info = dict(ID="example", Name="colima", OSType="linux", Architecture="aarch64",
                    DockerRootDir="/var/lib/docker")
        machine = object.__new__(colima.Colima)
        machine.s = dict(self.s, engine=fingerprint(info))
        machine.client_dir = Path("/example/order")
        endpoint = "unix:///example/colima.sock"
        machine.client = Mock(return_value=(endpoint, sha("example")))
        response = b"".join(wire(info[k]) for k in colima.INFO)
        with patch("isolated.colima.platform.machine", return_value="arm64"), \
                patch.object(colima, "_command", side_effect=[endpoint.encode(), response, b"result"]) as run:
            self.assertEqual(machine.docker("version"), b"result")
            with self.assertRaisesRegex(Blocked, "unexpected-client-environment"):
                machine._client("info", extra=dict(DOCKER_CONTEXT="default"))
        self.assertEqual(run.call_count, 3)
        for index, invocation in enumerate(run.call_args_list):
            self.assertEqual(invocation.args[0], "docker")
            self.assertEqual(invocation.args[1][:2], ("--config", "/example/order"))
            self.assertEqual(invocation.args[1][2:4], ("--host", endpoint) if index else ("--context", "colima"))
            self.assertEqual(invocation.kwargs["extra"], dict(HOME="/example/order", DOCKER_CONFIG="/example/order"))
        with patch.object(colima, "_command", return_value=b"unix:///other") as run, self.assertRaisesRegex(
                Blocked, "wrong-colima-context"):
            machine.docker("version")
        self.assertEqual(run.call_count, 1)

    def test_live_configuration_projection_never_exports_temporary_values(self):
        cid = "a"*64
        machine = object.__new__(colima.Colima)
        rows = b"".join(wire(cid if name == "Id" else None) for name in colima.CONTAINER)
        machine.docker = Mock(return_value=rows + b"env,1,2,0,\n")
        values = ("AE_SERVER_PORT=8082", "AE_AUTH_JWT_SECRET", "AE_ENCRYPTION_KEY")
        self.assertEqual(machine.inspect(cid, environment=values)["Id"], cid)
        template = machine.docker.call_args.args[-2]
        self.assertIn('eq . "AE_SERVER_PORT=8082"', template)
        self.assertIn('eq $name "AE_AUTH_JWT_SECRET"', template)
        self.assertNotIn("json .Config.Env", template)
        self.assertNotIn("{{.}}", template)
        self.assertNotIn("{{print", template)
        for reply in (b"env,0,1,", b"env,0,invalid,2,", b"env,0,0,1,2,", b"env,0,1,1,"):
            machine.docker.return_value = rows + reply + b"\n"
            with self.assertRaisesRegex(Blocked, "wrong-isolated-environment"):
                machine.inspect(cid, environment=values)
        with self.assertRaisesRegex(Blocked, "unknown-ephemeral-key"):
            colima.environment_projection(("ANOTHER",))

    def test_candidate_business_audit_reconciles_the_only_request_and_transaction(self):
        site, key = self.s["local"]["name"], "f"*64
        data = probe.Catalog(site)
        rows = [[1, *data.row(1, 2)], [1, *data.row(101, 2)]]
        header = dict(event="open", at_ns=8, slot="candidate", site=site)
        before = dict(ingress=[header], database=dict(active=True, rows=rows[:1], writes=[]))
        body = canonical(dict(mode="replace_all", items=[]))
        raw = wire(dict(event="service", method="PUT", body=body.decode()))
        attempt = dict(event="attempt", method="PUT", target="approvers", at_ns=12)
        dispatch = dict(event="dispatch", at_ns=13, payload=sha256(body), key=key)
        writes = [[1, 4, "DELETE"], [2, 4, "INSERT"]]
        after = dict(ingress=[header, attempt, dispatch], database=dict(active=True, rows=rows, writes=writes))
        result = dict(vector=dict(db_before=dict(source=1, rows=[rows[0][1:]]),
                                  db_after=dict(source=1, rows=[r[1:] for r in rows])))

        def verify(value, probe="browser.save", result=result):
            return readback.check_candidate_write(before, value, site, probe, key, raw, result)

        observed = verify(after)["after"]
        self.assertEqual((observed["committed"], observed["attempts"]), (1, 1))
        self.assertEqual(verify(after, result=dict(failure="unknown"))["after"], observed)
        for changed in (dict(payload=sha("other")), dict(key="d"*64)):
            with patch.dict(dispatch, changed), self.assertRaisesRegex(Blocked, "wrong-deployed-payload"):
                verify(after)
        for events in ([header], [header, attempt], [header, attempt, attempt, dispatch]):
            with self.assertRaises(Blocked):
                verify(dict(after, ingress=events))
        for change in (dict(rows=rows[:1]), dict(active=False), dict(writes=[*writes, [3, 5, "INSERT"]])):
            with patch.dict(after["database"], change), self.assertRaises(Blocked):
                verify(after)
        with self.assertRaises(Blocked):
            verify(after, "browser.source")
        same = result["vector"]["db_before"]
        checked = verify(before, "browser.source", dict(vector=dict(db_before=same, db_after=same)))
        self.assertEqual(checked["before"], checked["after"])

    def test_named_supplements_and_faults_never_replace_ordinary_points(self):
        cases = rows()
        totals = matrix.directory_contract(cases)
        self.assertEqual((totals["groups"], totals["states"], totals["checkpoints"]), (180, 702, 210))
        self.assertEqual(totals["focus"], list(matrix.SUPPLEMENTS))
        fault = dict(case="fault", step="one", probe="browser.race",
                     parameters=dict(cases[30]["parameters"], group="fault", abort=0))
        self.assertEqual(matrix.directory_contract([*cases, fault])["injections"], 1)
        for bad in (cases[:-1], [*cases, cases[-1]], [*cases[1:], fault], [*cases[:30], *cases[31:], fault]):
            with self.assertRaises(Blocked):
                matrix.directory_contract(bad)
        for change in (dict(width=360), dict(device="desktop"), dict(supplement="extra"), dict(control="script")):
            with self.assertRaises(Blocked):
                matrix.parameters("browser.focus", dict(examples()[0], **change))

    def test_default_seed_and_two_disjoint_rehearsal_refs(self):
        prefix = "ae-rehearsal/only-an-example1"
        c = dict(version=2, repository_id=1205014340, owner_id=9, protection="public-exclusive",
                 default=dict(ref="main", commit="a"*40), branch=prefix + "/candidate", integration=prefix + "/integration")
        flow = dict(lane=policy.PUBLIC, main="b"*40, control=c, scm="LichKing-2234/ai-efficiency",
                    intent=dict(base="b"*40), source=dict(commit="a"*40))
        result = refs.planned(flow)
        self.assertEqual((result["main"], result["default_head"]), ("b"*40, "a"*40))
        for change in (dict(branch="main"), dict(integration="main"), dict(integration=c["branch"]),
                       dict(protection="private-policy"), dict(default=dict(ref="main", commit="b"*40))):
            with patch.dict(c, change), self.assertRaises(Blocked):
                refs.planned(flow)
        with patch.dict(flow, main="a"*40), self.assertRaises(Blocked):
            refs.planned(flow)

    def test_order_owned_context_no_implicit_client_or_plugin_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            root = parent / "client"
            endpoint = "unix:///example.invalid/colima.sock"
            with patch("isolated.colima.prefix", return_value=parent):
                pin = colima.client_layout(root, endpoint, create=True)
                self.assertEqual(pin, colima.client_layout(root, endpoint))
                with self.assertRaises(Blocked):
                    colima.client_layout(root, "unix:///other.sock")
                store.put(root / "unexpected", b"drift")
                with self.assertRaises(Blocked):
                    colima.client_layout(root, endpoint)
                folder = parent / "lib/docker/cli-plugins"
                folder.mkdir(parents=True)
                pins = {}
                profile = []
                for name in colima.PLUGINS:
                    path = folder / ("docker-" + name)
                    pins[name] = store.put(path, b"not executable software")
                    path.chmod(0o700)
                    profile.append(dict(Name=name, Version="offline", Path=str(path)))
                paths = colima.plugin_files(pins)
                self.assertEqual(set(colima.plugin_resolution(profile, paths)), set(colima.PLUGINS))
                for changed in (profile[:1], [*profile, profile[0]],
                                [dict(profile[0], Path="/other"), profile[1]]):
                    with self.assertRaises(Blocked):
                        colima.plugin_resolution(changed, paths)
                with self.assertRaises(Blocked):
                    colima.plugin_files(dict(pins, compose=sha("changed")))

    def test_audit_catches_commit_then_undo_and_loss_of_instrumentation(self):
        site = self.s["local"]["name"]
        data = dict(ingress=[dict(event="open", site=site, slot="red", at_ns=10)],
                    database=dict(active=True, rows=[], writes=[]))
        before = readback.audit_counts(data, site, "red")
        data["database"]["writes"] = [[1, 7, "INSERT"], [2, 8, "DELETE"]]
        data["ingress"].append(dict(event="attempt", method="PUT", at_ns=11))
        after = readback.audit_counts(data, site, "red")
        self.assertEqual(before["rows"], after["rows"])
        self.assertEqual((after["attempts"], after["committed"]), (1, 2))
        data["database"]["active"] = False
        with self.assertRaises(Blocked):
            readback.audit_counts(data, site, "red")

    def test_loopback_ingress_rejects_red_and_duplicate_save(self):
        for slot in ("candidate", "red", "promoted"):
            with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "AE_ISOLATED_SITE": self.s["local"]["name"], "AE_ISOLATED_SLOT": slot
            }), patch.object(relay, "RECEIPTS", Path(directory)), patch.object(probe, "RECEIPTS", Path(directory)):
                ledger = relay.Audit()
                try:
                    self.assertTrue(ledger.allows("GET", relay.SAVE, b""))
                    self.assertFalse(ledger.allows("PUT", relay.SAVE, b"no attribution"))
                    self.assertFalse(ledger.allows("POST", "/test", b""))
                    body = canonical(dict(mode="replace_all", items=[]))
                    with (Path(directory) / ("a"*64)).open("xb") as capture, patch.object(
                            probe, "ACTIVE", probe.Capture(capture, "browser.save")):
                        if slot == "candidate":
                            probe.authorize_put(body)
                            with self.assertRaises(FileExistsError):
                                probe.authorize_put(body)
                        else:
                            with self.assertRaises(RuntimeError):
                                probe.authorize_put(body)
                    self.assertFalse(ledger.allows("PUT", relay.SAVE, b"changed"))
                    self.assertEqual(ledger.allows("PUT", relay.SAVE, body), slot == "candidate")
                    self.assertFalse(ledger.allows("PUT", relay.SAVE, body))
                finally:
                    ledger.tail.close()


async def race_sample(catalog, key, params, *, early=False):
    """Exercise the real race, route, capture and acknowledgement code on test-owned replies."""
    row = catalog.row(1, 1)
    keys = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
    config = dict(current_directory_source_id=1, items=[dict(zip(keys, row))])
    record = dict(source=1, rows=[row])
    database = dict(record, name="Synthetic Directory")
    traffic = browser.Traffic(probe, "browser.race", record, params)
    flights = []

    def direct(path):
        rid = probe.event("service", channel="api", method="GET", path=path)
        fact = probe.body_fact(path, canonical(dict(data=config))) if path != probe.ME else {}
        probe.event("response", request=rid, status=200, **fact)

    def readback():
        direct(probe.CONFIGS)
        probe.event("database-request", operation="read")
        probe.event("database-response", operation="read", raw=canonical(database).decode())

    async def request(dept):
        kind = params["race"]
        if kind == "candidate":
            query = "?source_id=1&department_external_id=" + dept
            data = dict(items=[], unmatched_representatives=[])
        elif kind == "source":
            query, data = "", config
        else:
            query = {"cold": "?selected_id=" + dept, "page": "?page=2&page_size=20"}.get(
                kind if not flights else None, "?q=" + dept)
            data = dict(items=[dict(external_id=dept)], page=1, page_size=20, total=1)
        req = Mock(method="GET", url=probe.ORIGIN + browser.race_path(kind) + query)
        reply = Mock(status=200, request=req, url=req.url, body=AsyncMock(return_value=canonical(dict(data=data))))
        route = Mock(request=req, fetch=AsyncMock(return_value=reply),
                     abort=AsyncMock(side_effect=lambda: traffic.failed(req)),
                     fulfill=AsyncMock(side_effect=lambda response: traffic.response(response)))
        flights.append(asyncio.create_task(traffic.route(route)))
        if early:
            # The real action can cause a request and finish its upstream fetch before ready.wait().
            await asyncio.sleep(0)

    with tempfile.TemporaryFile() as file, patch.multiple(probe, ACTIVE=probe.Capture(file, "browser.race"),
                                                        TARGET=catalog.target, OTHER=catalog.other):
        probe.event("begin", probe="browser.race", key=key, dataset=catalog.key, at_ns=500*10**9 + 5)
        # Same Relay handler and inline probe.call path, with only the transport replaced.
        handler = object.__new__(relay.Relay)
        handler.path, handler.wfile = "/health", io.BytesIO()
        handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
        handler.do_GET()
        handler.send_response.assert_called_once_with(200)
        with patch.object(probe.http.client, "HTTPConnection") as conn:
            conn.return_value.getresponse.return_value = Mock(status=200, read=Mock(return_value=handler.wfile.getvalue()))
            probe.call("/health", port=8181)
        direct(probe.ME)
        readback()
        cold = params["race"] == "cold"
        entry = "/admin/users?department_id=" + catalog.target if cold else "/settings?section=organization-login"
        probe.event("navigate", path=entry)
        probe.event("wait", point="navigate")
        for path in (entry, "/assets/example.js"):
            req = Mock(method="GET", url=probe.ORIGIN + path)
            route = Mock(request=req, continue_=AsyncMock())
            await traffic.route(route)
            route.continue_.assert_awaited_once()
            traffic.response(Mock(request=req, status=200, url=req.url, body=AsyncMock(return_value=b"asset")))
        await traffic.finish_bodies()
        if cold:
            await request(catalog.target)
        probe.event("resume", point="navigate")
        page = AsyncMock()
        page.evaluate.side_effect = lambda _: dict(width=params["width"], label=str(probe.ACTIVE.seq))
        next_button = Mock(click=lambda: request(catalog.other))
        vector = await browser.race(page, traffic, AsyncMock(), request, Mock(fill=request), next_button, AsyncMock())
        await asyncio.gather(*flights)
        await browser.wait_for(probe, "complete", page.wait_for_load_state("networkidle"))
        vector.update(responses=await traffic.results(), blocked=traffic.blocked, db_before=database,
                      db_after=database, before=record, after=record, put=traffic.put)
        readback()
        result = dict(trace=traffic.seen, vector=vector)
        probe.event("end", result=fingerprint(result), first_error=probe.ACTIVE.first_error, at_ns=500*10**9 + 8)
        file.seek(0)
        return file.read(), result


def resequence(records):
    """Reorder causal facts only. Keep request links, time, numbering and the original observation intact."""
    positions = {e["seq"]: i for i, e in enumerate(records, 1)}
    for i, row in enumerate(records, 1):
        row.update(seq=i, us=i)
        if type(row.get("request")) is int:
            row["request"] = positions[row["request"]]
    records[-1]["first_error"] = next((e["seq"] for e in records if e["event"] == "error"), None)
    return b"".join(map(wire, records))


def delay_fetch(raw, point, *, both, index=1):
    records = list(map(decode, raw.splitlines()))
    upstream, = [e for e in records if e["event"] == "upstream" and e["index"] == index]
    moved = [records[upstream["request"] - 1], upstream] if both else [upstream]
    for row in moved:
        records.remove(row)
    offset = next(i for i, row in enumerate(records, 1) if row.get("point") == point)
    records[offset:offset] = moved
    return resequence(records)


def failed_get(raw, point):
    """A single extra requestfailed callback on an otherwise successful round trip."""
    rows = list(map(decode, raw.splitlines()))
    release = next(row for row in rows if row["event"] == "release")
    rid = release["request"]
    i = next(i for i, row in enumerate(rows) if row["event"] == point and row.get("request") == rid)
    rows.insert(i + int(point != "upstream"), dict(seq=-1, event="error", request=rid, failure="network"))
    return resequence(rows)


def move_callback(raw, kind="asset", path=None, *, before_end=0):
    rows = list(map(decode, raw.splitlines()))
    callback = next(e for e in rows if e["event"] == kind and (not path or e["path"] == path))
    rows.remove(callback)
    rows.insert(-1 - before_end, callback)
    return resequence(rows)


def split_receipt(raw, kind):
    rows = list(map(decode, raw.splitlines()))
    receipt = next(e for e in rows if e["event"] == "delivery")
    early = next(e for e in rows if e["event"] == kind and (kind != "resume" or e["point"] == "done"))
    rows.remove(early)
    rows.insert(rows.index(receipt), early)
    return resequence(rows)


def race_parameters(order, *, abort=None, cold=False):
    return dict(group="example-0", surface="users" if cold else "approval", width=390,
                race="cold" if cold else "search", order=order, abort=abort,
                states=["issued", *("release-" + str(i) for i in order)])


class SupplementalDriver(unit.Offline, unittest.IsolatedAsyncioTestCase):
    @patch.object(probe, "event")
    async def test_finish_bodies_waits_for_the_batch_it_took(self, event):
        traffic = browser.Traffic(probe, "browser.deny", {}, {})
        url = probe.ORIGIN + "/assets/example.js"
        one, two = Mock(url=url), Mock(url=url)
        traffic.ids = {one: 1, two: 2}
        resume = asyncio.Event()

        async def second():
            await asyncio.wait_for(resume.wait(), 1)
            return b"later"

        async def first():
            traffic.response(Mock(request=two, status=200, url=url, body=second))
            return b"earlier"

        traffic.response(Mock(request=one, status=200, url=url, body=first))
        try:
            await traffic.finish_bodies()
            self.assertEqual(len(traffic.body_tasks), 1)
            self.assertFalse(traffic.body_tasks[0].done())
        finally:
            resume.set()
            await traffic.finish_bodies()
        self.assertEqual([(c.args[0], c.kwargs["request"]) for c in event.call_args_list],
                         [("response", 1), ("response", 2), ("asset", 1), ("asset", 2)])

    async def test_pointer_reads_the_exact_box_before_yielding_to_the_mouse(self):
        from isolated import interaction
        from test_delivery_isolated_observations import Stream

        for n in (4, 216):
            for width in (2, 3, 2.25):
                with self.subTest(n=n, width=width):
                    s = Stream(n)
                    box = dict(x=1, y=1, width=width, height=2)
                    driver = interaction.Session.__new__(interaction.Session)
                    driver.api, driver.cat = probe, s.cat
                    driver.next = Mock(bounding_box=AsyncMock(return_value=box))
                    driver.page = Mock(mouse=Mock(click=AsyncMock(side_effect=TimeoutError)))
                    with tempfile.TemporaryFile() as file, patch.object(probe, "ACTIVE", probe.Capture(file, s.probe)):
                        with self.assertRaises(TimeoutError):
                            await asyncio.wait_for(driver.perform("pointer"), 6)
                        file.seek(0)
                        line = file.read()
                    value = evidence.event_row(line)
                    self.assertEqual(wire(value), line)
                    driver.page.mouse.click.assert_awaited_once_with(value["x"], value["y"])
                    self.assertIs(type(value["x"]), float)
                    logged = s.row("pointer")
                    logged.update({k: value[k] for k in ("box", "x", "y")})
                    s.check()
                    s.rows = s.rows[:logged["seq"]]
                    s.interrupt("TimeoutError")
                    self.assertEqual(s.check()["checkpoints"], 0)

    async def test_supplemental_wait_can_be_cut_but_not_split_before_the_handler(self):
        site, key = self.s["local"]["name"], "b"*64
        for order in ([1, 0], [2, 0, 1]):
            cold = len(order) == 3
            params = race_parameters(order, cold=cold)
            raw, original = await race_sample(probe.Catalog(site), key, params)
            points = ["navigate", "done", "render", "settle", "complete"] + (["ready"] if cold else [])
            for point in points:
                for when in ("inside", "waiting", "cleanup"):
                    with self.subTest(order=order, point=point, when=when):
                        rows = list(map(decode, raw.splitlines()))
                        wait = next(e for e in rows if e["event"] == "wait" and e["point"] == point)
                        prefix = rows[:wait["seq"] - int(when != "waiting")]
                        count = sum(r["event"] == "service" and r["channel"] == "browser"
                                    and r["path"] == probe.OPTIONS for r in prefix)
                        partial = dict(failure="TimeoutError", trace=original["trace"][:count],
                                       vector=dict(blocked=[], put=None))
                        handler = dict(seq=-1, event="error", failure="TimeoutError")
                        callback = dict(seq=-2, event="error", failure="page-error")
                        tail = [handler, callback] if when == "cleanup" else [callback, handler]
                        data = resequence([*prefix, *tail, dict(handler, seq=-3),
                                           dict(rows[-1], result=fingerprint(partial))])
                        if when == "inside":
                            with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                                evidence.check_capture(data, key, "browser.race", params, partial, site=site)
                        else:
                            counts = evidence.check_capture(data, key, "browser.race", params, partial, site=site)
                            self.assertEqual((counts["first_error"], counts["checkpoints"]), (len(prefix)+1, 0))

    async def test_supplemental_source_cannot_yield_between_switch_and_inline_readback(self):
        site, key = self.s["local"]["name"], "b"*64
        raw, _ = await race_sample(probe.Catalog(site), key, race_parameters([1, 0]))
        rows = list(map(decode, raw.splitlines()))
        opened = next(r for r in rows if r["event"] == "resume" and r["point"] == "navigate")
        before = rows[1:opened["seq"]]
        sample = unit.Receipts()
        sample.key = key
        sample.result = dict(failure="TimeoutError", trace=[], vector=dict(blocked=[], put=None))
        handler = dict(event="error", failure="TimeoutError")
        callback = dict(event="error", failure="page-error")
        first = len(before)+5
        pair = [dict(event="state", point="draft", state={}),
                dict(event="database-request", operation="switch"),
                dict(event="database-response", operation="switch", raw='{"source":2}'),
                dict(event="service", method="GET", path=probe.ME, channel="api"),
                dict(event="response", request=first, status=200),
                dict(event="service", method="GET", path=probe.CONFIGS, channel="api"),
                dict(event="response", request=first+2, status=200, **probe.body_fact(probe.CONFIGS,
                     b'{"data":{"current_directory_source_id":2,"items":[]}}'))]
        for cut in (1, 2, 3, 5, len(pair)):
            for cleanup in (False, True):
                with self.subTest(cut=cut, cleanup=cleanup):
                    tail = [handler, callback] if cleanup else [callback, handler]
                    value = sample.packet("browser.source", [*before, *pair[:cut], *tail, handler],
                                          dataset=probe.Catalog(site).key)
                    if cleanup or cut == len(pair):
                        evidence.check_capture(value, key, "browser.source", {}, sample.result, site=site)
                    else:
                        reason = "wrong-database-read" if cut in (1, 2) else "interrupted-browser-step"
                        with self.assertRaisesRegex(Blocked, reason):
                            evidence.check_capture(value, key, "browser.source", {}, sample.result, site=site)

    async def test_prefix_cannot_split_receipt_or_resume_before_it(self):
        site, key = self.s["local"]["name"], "b"*64
        params = race_parameters([1, 0])
        raw, original = await race_sample(probe.Catalog(site), key, params)
        partial = dict(failure="TimeoutError", trace=original["trace"], vector=dict(blocked=[], put=None))
        for stop in ("response", "body", "delivery", "resume"):
            with self.subTest(stop=stop):
                rows = list(map(decode, raw.splitlines()))
                reply = next(e for e in rows if e["event"] == "response" and e.get("channel") == "controlled")
                last = next(e for e in rows[reply["seq"]-1:] if e["event"] == stop)
                prefix = rows[:last["seq"]]
                if stop == "resume":
                    prefix.remove(next(e for e in prefix if e["event"] == "delivery"))
                data = resequence([*prefix, dict(seq=-1, event="error", failure="TimeoutError"),
                                   dict(seq=-2, event="error", failure="TimeoutError"),
                                   dict(rows[-1], result=fingerprint(partial))])
                if stop in ("body", "resume"):
                    with self.assertRaisesRegex(Blocked, "wrong-client-delivery"):
                        evidence.check_capture(data, key, "browser.race", params, partial, site=site)
                else:
                    counts = evidence.check_capture(data, key, "browser.race", params, partial, site=site)
                    self.assertEqual(counts["checkpoints"], 0)

    async def test_render_wait_follows_done_before_the_next_callback_can_run(self):
        site, key = self.s["local"]["name"], "a"*64
        params = race_parameters([0, 1])
        raw, result = await race_sample(probe.Catalog(site), key, params)
        for before in (True, False):
            rows = list(map(decode, raw.splitlines()))
            asset = next(e for e in rows if e["event"] == "asset")
            render = next(e for e in rows if e.get("point") == "render")
            rows.remove(asset)
            rows.insert(rows.index(render) + int(not before), asset)
            if before:
                with self.assertRaisesRegex(Blocked, "wrong-race-timeline"):
                    evidence.check_capture(resequence(rows), key, "browser.race", params, result, site=site)
            else:
                evidence.check_capture(resequence(rows), key, "browser.race", params, result, site=site)

    async def test_ordinary_held_route_can_finish_in_cleanup_without_a_window_receipt(self):
        site, key = self.s["local"]["name"], "a"*64
        cat = probe.Catalog(site)
        raw, _ = await race_sample(cat, key, race_parameters([0, 1]))
        rows = list(map(decode, raw.splitlines()))
        opened = next(e for e in rows if e.get("point") == "open")
        source = next(e for e in rows if e["event"] == "upstream")
        rid = source["request"]
        get = dict(rows[rid-1], query="q="+cat.other)
        trace = [dict(path=probe.OPTIONS, method="GET", query=dict(q=[cat.other]), elapsed_ms=None)]
        result = dict(failure="TimeoutError", trace=trace, vector=dict(blocked=[], put=None))
        prefix = rows[:opened["seq"]]
        prefix[0]["probe"] = "browser.reorder"
        prefix[-1]["point"] = "opened"
        wait = dict(seq=-1, event="wait", point="before-delivery", request=rid)
        error = dict(seq=-2, event="error", failure=result["failure"])
        resume = dict(wait, seq=-3, event="resume")
        sent = dict(seq=-4, event="release", request=rid, index=0, sha=source["sha"])
        end = [dict(error, seq=-5), dict(rows[-1], result=fingerprint(result))]
        for valid, tail in ((True, [wait, error]), (True, [wait, error, resume, sent]),
                            (False, [error]), (False, [wait, error, resume])):
            data = resequence([dict(row) for row in [*prefix, get, source, *tail, *end]])
            if not valid:
                with self.assertRaisesRegex(Blocked, "wrong-delayed-request"):
                    evidence.check_capture(data, key, "browser.reorder", {}, result, site=site)
            else:
                counts = evidence.check_capture(data, key, "browser.reorder", {}, result, site=site)
                self.assertEqual(counts["checkpoints"], 0)

    async def test_network_failure_is_exclusive_and_belongs_to_the_injected_exchange(self):
        site, key = self.s["local"]["name"], "f"*64
        for abort in (None, 0):
            params = race_parameters([1, 0], abort=abort)
            raw, result = await race_sample(probe.Catalog(site), key, params)

            def check(data):
                return evidence.check_capture(data, key, "browser.race", params, result, site=site)

            counts = check(raw)
            self.assertEqual([counts[k] for k in ("groups", "injections", "error")],
                             [1, 0, 0] if abort is None else [0, 1, 1])
            for point in ("upstream", "release", "response", "body", "delivery"):
                with self.subTest(point=point, abort=abort), self.assertRaises(Blocked):
                    check(failed_get(raw, point))
            drained = check(move_callback(raw, before_end=4))
            self.assertEqual(drained, dict(counts, first_error=None if abort is None else counts["first_error"]-1))
            with self.assertRaisesRegex(Blocked, "wrong-browser-close"):
                check(move_callback(raw))
            if abort is None:
                continue
            for change in ("missing", "early", "duplicate", "late", "unrelated", "gap", "status", "not-failed"):
                rows = list(map(decode, raw.splitlines()))
                err = next(e for e in rows if e.get("failure") == "network")
                offset = rows.index(err)
                if change == "missing":
                    rows.remove(err)
                elif change in ("early", "late"):
                    rows.remove(err)
                    rows.insert(offset + (-1 if change == "early" else 1), err)
                elif change == "duplicate":
                    rows.insert(offset, dict(err, seq=-1))
                elif change == "unrelated":
                    err["request"] = next(e["request"] for e in rows if e["event"] == "release")
                elif change == "gap":
                    rows.insert(offset + 1, dict(event="error", seq=-1, failure="page-error"))
                elif change == "status":
                    err["status"] = 500
                else:
                    rows[offset + 1]["failed"] = False
                with self.subTest(change=change), self.assertRaises(Blocked):
                    check(resequence(rows))

    async def test_formal_cold_legacy_and_paged_controls_do_not_save(self):
        catalog = probe.Catalog(self.s["local"]["name"])
        for command, legacy in (("browser.cold", False), ("browser.search", True), ("browser.page", False),
                                ("browser.restore", False), ("browser.deny", False)):
            controls = {}

            def control(selector):
                if selector not in controls:
                    node = Mock(click=AsyncMock(), fill=AsyncMock(), wait_for=AsyncMock(), press=AsyncMock(),
                                inner_text=AsyncMock(return_value=catalog.path(101)), is_enabled=AsyncMock(),
                                all_text_contents=AsyncMock(return_value=[]), count=AsyncMock(return_value=1),
                                get_by_test_id=Mock(side_effect=control), locator=Mock(side_effect=control))
                    node.first = node
                    controls[selector] = node
                return controls[selector]

            @asynccontextmanager
            async def reply(match):
                url = (probe.LEGACY if legacy else probe.CANDIDATES + "?department_external_id=" + catalog.target)
                response = Mock(url=probe.ORIGIN+url, request=Mock(method="GET"), finished=AsyncMock(),
                                json=AsyncMock(return_value=dict(data=dict(items=[dict(user_id=3)]))))
                self.assertTrue(match(response))
                future = asyncio.get_running_loop().create_future()
                future.set_result(response)
                yield SimpleNamespace(value=future)

            page = Mock(url=probe.ORIGIN + "/settings", goto=AsyncMock(), wait_for_load_state=AsyncMock(),
                        wait_for_timeout=AsyncMock(),
                        get_by_test_id=Mock(side_effect=control), evaluate_handle=AsyncMock(),
                        evaluate=AsyncMock(return_value={}), expect_response=reply)
            trigger = control("admin-department-picker-trigger")
            trigger.count.return_value = int(not legacy)
            recorder = Mock()
            with patch.multiple(probe, CATALOG=catalog, TARGET=catalog.target, NAME=catalog.name, event=recorder):
                traffic = browser.Traffic(probe, command, {}, {})
                if command == "browser.cold":
                    async def read_dom(script):
                        if page.evaluate.await_count == 1:
                            return dict(label=catalog.target)
                        url = probe.ORIGIN + probe.OPTIONS + "?selected_id=" + catalog.target + "&q="
                        await traffic.route(Mock(request=Mock(method="GET", url=url), continue_=AsyncMock()))
                        return dict(label=catalog.path(101))

                    page.evaluate.side_effect = read_dom
                actual = await browser.exercise(page, traffic)
            destination = ("/admin/users?department_id=" + catalog.target if command == "browser.cold"
                           else "/settings?section=organization-login")
            page.goto.assert_awaited_once_with(probe.ORIGIN + destination, wait_until="domcontentloaded")
            control("quota-reset-save-approvers").click.assert_not_awaited()
            if command == "browser.deny":
                self.assertEqual(actual, dict(path="/settings", approval=1))
                recorder.assert_called_with("state", point="permission", state=actual)
                trigger.click.assert_not_awaited()
            elif legacy:
                self.assertTrue(actual["legacy"])
                old = next(node for selector, node in controls.items() if "quota-reset-department-select" in selector
                           and ":enabled" in selector)
                old.click.assert_awaited_once()
                self.assertEqual([c.args[0] for c in old.fill.await_args_list], [catalog.name, catalog.target])
            elif command == "browser.cold":
                self.assertEqual(actual, dict(cold=dict(label=catalog.path(101)),
                                              lookups=[dict(selected_id=[catalog.target], q=[""])]))
                self.assertEqual([(c.args[0], c.kwargs["point"]) for c in recorder.call_args_list
                                  if c.kwargs.get("point", "").startswith("cold-")],
                                 [("state", "cold-entry"), ("wait", "cold-readback"),
                                  ("resume", "cold-readback"), ("state", "cold-resolved")])
                self.assertIn("admin-users-filter-grid", controls)
                trigger.click.assert_not_awaited()
            else:
                self.assertEqual(control(".btn-next").click.await_count, 5)
                control("admin-department-picker-option-"+catalog.target).click.assert_awaited_once()
                control("quota-reset-approver-option-3").click.assert_awaited_once()
                self.assertEqual(actual["label"], catalog.path(101))
                if command == "browser.restore":
                    recorder.assert_called_with("state", point="restored",
                                                state=dict(off_page=False, restored=catalog.path(101)))

    async def test_save_interlock_requires_a_new_post_click_read_and_dispatches_identical_bytes_once(self):
        site = self.s["local"]["name"]
        catalog = probe.Catalog(site)
        before, choice = catalog.row(1, 7), catalog.row(101, 7)
        keys = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        items = [dict(zip(keys, row)) for row in (before, choice)]
        payload = dict(mode="replace_all", items=items)
        raw = canonical(payload)
        for source in (None, 9, 1):
            with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, AE_ISOLATED_SITE=site,
                    AE_ISOLATED_SLOT="candidate"), patch.object(relay, "RECEIPTS", Path(root)), \
                    patch.multiple(probe, RECEIPTS=Path(root), CATALOG=catalog, ACTIVE=None):
                ledger = relay.Audit()
                self.addCleanup(ledger.tail.close)
                with (Path(root) / ("d"*64)).open("xb") as events:
                    probe.ACTIVE = probe.Capture(events, "browser.save")
                    traffic = browser.Traffic(probe, "browser.save", dict(source=1, rows=[before]), {})
                    traffic.choice = choice
                    traffic.clicks = AsyncMock()
                    traffic.clicks.evaluate.return_value = 1
                    url = probe.ORIGIN + probe.CONFIGS
                    traffic.saving = True
                    if source is not None:
                        request = Mock(method="GET", url=url)
                        read = Mock(request=request, continue_=AsyncMock())
                        await traffic.route(read)
                        read.continue_.assert_awaited_once()
                        data = dict(items=items[:1], current_directory_source_id=source)
                        response = Mock(status=200, url=url, request=request,
                                        body=AsyncMock(return_value=canonical(dict(data=data))))
                        traffic.response(response)
                        await traffic.finish_bodies()
                    put = Mock(method="PUT", url=url, post_data_buffer=raw, post_data=raw.decode(), post_data_json=payload)

                    async def dispatch(**options):
                        self.assertEqual(options, dict(max_redirects=0, max_retries=0, timeout=8000))
                        self.assertTrue(ledger.allows(put.method, probe.CONFIGS, put.post_data_buffer))
                        return Mock(status=200, url=url, body=AsyncMock(return_value=b"{}"))

                    route = Mock(request=put, fetch=AsyncMock(side_effect=dispatch), fulfill=AsyncMock(), abort=AsyncMock())
                    await traffic.route(route)
                    await traffic.route(route)
                    count = int(source == 1)
                    self.assertEqual(route.fetch.await_count, count)
                    self.assertEqual(route.fulfill.await_count, count)
                    self.assertEqual(route.abort.await_count, 2 - count)
                    markers = list(map(decode, (Path(root) / "ingress").read_bytes().splitlines()))
                    self.assertEqual([e["event"] for e in markers],
                                     ["open", "attempt", "dispatch"] if count else ["open"])
                    if count:
                        self.assertEqual(markers[-1]["payload"], sha256(raw))
                        self.assertEqual(markers[-1]["key"], "d"*64)
                    else:
                        self.assertFalse((Path(root) / "put-authorization").exists())

    async def test_response_release_needs_a_browser_receipt_and_faults_are_separate(self):
        site = self.s["local"]["name"]
        catalog, key = probe.Catalog(site), "a"*64
        for abort in (None, 0):
            params = race_parameters([1, 0], abort=abort)
            raw, result = await race_sample(catalog, key, params)
            vector = result["vector"]
            counts = evidence.check_capture(raw, key, "browser.race", params, result, site=site)
            self.assertEqual((counts["upstream"], counts["confirmed"], counts["unconfirmed"]), (2, 8, 0))
            self.assertEqual((counts["relay"], counts["ae_confirmed"]), (1, 7))
            self.assertEqual(counts["controlled"], 2 - int(abort is not None))
            self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states", "injections", "injected_states")],
                             [1, 1, 3, 0, 0] if abort is None else [0, 0, 0, 1, 3])
            records = list(map(decode, raw.splitlines()))
            held = next(e for e in records if e.get("channel") == "controlled")
            release = next(e for e in records if e["event"] == "release")
            page = next(e for e in records if e["event"] == "response" and e.get("path") == "/settings")
            for event, change in ((held, dict(path=probe.CONFIGS)), (held, dict(channel="browser")),
                                  (page, dict(channel="controlled")), (release, dict(request=page["request"])),
                                  (release, dict(event="wait"))):
                with self.subTest(change=change), patch.dict(event, change), self.assertRaises(Blocked):
                    evidence.check_capture(b"".join(map(wire, records)), key, "browser.race", params, result, site=site)
            changed = raw.replace(b'"event":"delivery"', b'"event":"sent"', 1)
            with self.assertRaisesRegex(Blocked, "missing-client-delivery"):
                evidence.check_capture(changed, key, "browser.race", params, result, site=site)
            vector["responses"][0]["ids"] = ["unobserved"]
            records = list(map(decode, raw.splitlines()))
            records[-1].update(result=fingerprint(result))
            with self.assertRaisesRegex(Blocked, "changed-browser-replies"):
                evidence.check_capture(b"".join(map(wire, records)), key, "browser.race", params, result, site=site)

    async def test_race_requires_the_whole_window_to_be_ready_before_issuing(self):
        site, key = self.s["local"]["name"], "a"*64
        for order, cold in (([0, 1], False), ([1, 0], False), ([2, 0, 1], True), ([0, 2, 1], False)):
            params = race_parameters(order, cold=cold)
            raw, result = await race_sample(probe.Catalog(site), key, params, early=cold or len(order) == 3)

            def check(data):
                return evidence.check_capture(data, key, "browser.race", params, result, site=site)

            counts = check(raw)
            self.assertEqual((counts["checkpoints"], counts["groups"], counts["states"]), (1, 1, 1 + len(order)))
            rows = list(map(decode, raw.splitlines()))
            if cold:
                self.assertLess(next(e["seq"] for e in rows if e["event"] == "upstream"),
                                next(e["seq"] for e in rows if e.get("point") == "open"))
            # Move the last pair, keeping service order and the trace identical even with three flights.
            last = len(order) - 1
            for both in (False, True):
                for point in ["pending-" + str(last), "issued"] + (["release-0"] if order[0] == 0 else []):
                    with self.subTest(order=order, both=both, point=point), self.assertRaisesRegex(
                            Blocked, "wrong-race-ready"):
                        check(delay_fetch(raw, point, both=both, index=last))
            # Ready and done identify their own index. Even a correctly linked reply cannot replace either.
            for marker in ("ready", "done", "render", "settle", "complete"):
                for kind in ("wait", "resume"):
                    row = next(e for e in rows if e.get("point") == marker and e["event"] == kind)
                    with self.subTest(order=order, marker=marker, kind=kind), patch.dict(
                            row, point="unrelated"), self.assertRaises(Blocked):
                        check(b"".join(map(wire, rows)))
                    if "index" in row:
                        for value in ((row["index"] + 1) % len(order), bool(row["index"])):
                            with patch.dict(row, index=value), self.assertRaises(Blocked):
                                check(b"".join(map(wire, rows)))
            for index in order:
                for kind, phase in (("release", "done"), ("resume", "delivery"), ("state", "render")):
                    records = list(map(decode, raw.splitlines()))
                    window = next(i for i, e in enumerate(records) if e.get("point") == "done" and e["index"] == index)
                    early = next(e for e in records[window:] if e["event"] == kind)
                    boundary = next(e for e in records[window:] if e.get("point") == phase or e["event"] == phase)
                    records.remove(early)
                    records.insert(records.index(boundary), early)
                    with self.subTest(index=index, kind=kind, phase=phase), self.assertRaisesRegex(
                            Blocked, "wrong-race-timeline"):
                        check(resequence(records))

    async def test_supplemental_wait_and_results_share_the_original_callback_order(self):
        site, key = self.s["local"]["name"], "a"*64
        params = race_parameters([2, 0, 1], cold=True)
        raw, result = await race_sample(probe.Catalog(site), key, params, early=True)
        for point, expected in (("open", False), ("ready", True), ("issued", False), ("done", True),
                                ("settled", False), ("complete", True), ("inputs", False), ("split", False)):
            with self.subTest(point=point):
                rows = list(map(decode, raw.splitlines()))
                asset = next(e for e in rows if e["event"] == "asset" and e["path"].endswith(".js"))
                response = next(e for e in rows if e["event"] == "response" and e["request"] == asset["request"])
                rows.remove(response)
                rows.remove(asset)
                if point in ("complete", "inputs", "split"):
                    kind = "wait" if point == "inputs" else "resume"
                    pos = next(i for i, e in enumerate(rows, 1) if e.get("point") == "complete" and e["event"] == kind)
                    press = dict(event="dom", input_type="keydown", key="Tab", trusted=True, pointer=None, next=False,
                                 target="admin-department-picker-search", at_us=5)
                    first, second = (dict(press, seq=len(rows)+i) for i in (3, 4))
                    rows[pos:pos] = ([first, response, asset, second] if point == "split"
                                     else [response, asset, first, second])
                else:
                    pos = next(i for i, e in enumerate(rows, 1) if e.get("point") == point)
                    rows[pos:pos] = [response, asset]
                args = resequence(rows), key, "browser.race", params, result
                if expected:
                    evidence.check_capture(*args, site=site)
                else:
                    reason = {"inputs": "unexpected-control-read", "split": "split-control-read"}
                    with self.assertRaisesRegex(Blocked, reason.get(point, "interrupted-browser-step")):
                        evidence.check_capture(*args, site=site)

    async def test_window_binds_the_expected_endpoint_even_for_three_requests(self):
        site, key = self.s["local"]["name"], "a"*64
        for kind in ("page", "candidate", "source"):
            params = dict(race_parameters([1, 2, 0]), race=kind)
            raw, result = await race_sample(probe.Catalog(site), key, params)
            counts = evidence.check_capture(raw, key, "browser.race", params, result, site=site)
            self.assertEqual((counts["upstream"], counts["controlled"], counts["groups"]), (3, 3, 1))
            other = "candidate" if kind == "source" else "source"
            with self.assertRaisesRegex(Blocked, "wrong-controlled-request"):
                evidence.check_capture(raw, key, "browser.race", dict(params, race=other), result, site=site)

    async def test_boundaries_and_original_request_identity_survive_ordered_delivery(self):
        site, key = self.s["local"]["name"], "a"*64
        params = race_parameters([0, 1], abort=1)
        raw, result = await race_sample(probe.Catalog(site), key, params)

        def check(data):
            return evidence.check_capture(data, key, "browser.race", params, result, site=site)

        self.assertEqual(check(raw)["injected_states"], 3)
        rows = list(map(decode, raw.splitlines()))
        for kind, field, value in (("error", "failure", "other"), ("injection", "fault", "timeout"),
                                   ("delivery", "failed", True), ("upstream", "status", 99),
                                   ("response", "status", 403), ("response", "status", 601),
                                   ("database-request", "operation", "switch")):
            row = next(e for e in rows if e["event"] == kind)
            with self.subTest(kind=kind, field=field, value=value), patch.dict(row, {field: value}), self.assertRaises(
                    Blocked):
                check(b"".join(map(wire, rows)))
        request = next(e for e in rows if e["event"] == "service" and e["path"] == probe.OPTIONS)
        with patch.dict(request, query="q=unrelated"), self.assertRaisesRegex(Blocked, "wrong-browser-trace"):
            check(b"".join(map(wire, rows)))
        rows.insert(5, rows.pop(2))
        with self.assertRaisesRegex(Blocked, "wrong-direct-response"):
            check(resequence(rows))

    async def test_browser_receipts_require_the_routed_local_request_before_reading_bytes(self):
        target = probe.ORIGIN + "/admin/users?department_id=synthetic"
        for url in ("https://example.invalid/admin/users?department_id=synthetic",
                    probe.ORIGIN + "/settings", probe.ORIGIN + "/admin/users", None):
            request = Mock(method="GET", url=target)
            route = Mock(request=request, continue_=AsyncMock())
            response = Mock(request=request if url else Mock(url=target), url=url or target,
                            status=200, body=AsyncMock(return_value=b"unattributed"))
            traffic = browser.Traffic(probe, "browser.cold", {}, {})
            with tempfile.TemporaryFile() as file, patch.object(probe, "ACTIVE", probe.Capture(file, "browser.cold")):
                await traffic.route(route)
                traffic.response(response)
                await traffic.finish_bodies()
                file.seek(0)
                self.assertEqual([decode(line)["event"] for line in file], ["service", "error"])
            self.assertEqual(traffic.blocked, ["unattributed-response"])
            response.body.assert_not_awaited()
            route.continue_.assert_awaited_once()
        for path in ("/api/v1/auth/dev-login", "/src/example.js", "/__test/page"):
            route = Mock(request=Mock(method="GET", url=probe.ORIGIN + path), abort=AsyncMock())
            with tempfile.TemporaryFile() as file, patch.object(probe, "ACTIVE", probe.Capture(file, "browser.cold")):
                await traffic.route(route)
                traffic.failed(route.request)
                file.seek(0)
                block, failed = map(decode, file)
                self.assertEqual((block["reason"], failed["request"], failed["failure"]),
                                 ("blocked-non-application", block["seq"], "network"))
            route.abort.assert_awaited_once()
            route.continue_.assert_not_called()
        for path in (probe.ME, "/api/v1/auth/options"):
            route = Mock(request=Mock(method="GET", url=probe.ORIGIN + path), continue_=AsyncMock())
            await traffic.route(route)
            route.continue_.assert_awaited_once()

    async def test_browser_captures_the_original_reply_without_forwarding_telemetry(self):
        path = probe.OPTIONS
        data = dict(items=[dict(external_id="a")], page=1, page_size=20, total=1000)
        req = Mock(method="GET", url=probe.ORIGIN + path + "?page=1&page_size=20")
        route = Mock(request=req, continue_=AsyncMock(), fetch=AsyncMock(), abort=AsyncMock())
        response = Mock(status=200, url=req.url, request=req, body=AsyncMock(return_value=canonical(dict(data=data))))
        with tempfile.TemporaryFile() as file, patch.object(probe, "ACTIVE", probe.Capture(file, "browser.open")):
            traffic = browser.Traffic(probe, "browser.open", {}, {})
            await traffic.route(route)
            traffic.response(response)
            observed = await traffic.results()
            route.request = Mock(method="POST", url=probe.ORIGIN + "/api/v1/telemetry/web-vitals")
            await traffic.route(route)
            traffic.failed(route.request)
            file.seek(0)
            original = list(map(decode, file.readlines()))
        self.assertEqual([e["event"] for e in original], ["service", "response", "body", "filtered", "error"])
        self.assertEqual((original[-1]["request"], original[-1]["failure"]), (original[-2]["seq"], "network"))
        self.assertEqual(observed, [probe.browser_reply(path, "GET", 200, original[2]["body"])])
        self.assertEqual(observed[0]["ids"], ["a"])
        self.assertEqual(original[0]["query"], "page=1&page_size=20")
        self.assertEqual(original[2]["sha"], sha256(canonical(dict(data=data))))
        route.fetch.assert_not_awaited()
        route.continue_.assert_awaited_once()
        route.abort.assert_awaited_once()

    async def test_touch_tab_and_focus_execute_the_frozen_actions(self):
        for p in examples():
            page, trigger, search, button, options = [AsyncMock() for _ in range(5)]
            traffic = SimpleNamespace(api=probe, params=p)
            with patch.object(browser, "snapshot", new=AsyncMock(return_value={"width": p["width"]})):
                value = await browser.focus(page, traffic, trigger, search, button, options)
            self.assertEqual(value["supplement"], p["supplement"])
            self.assertEqual(trigger.tap.await_count, int(p["device"] == "touch"))
            self.assertEqual(trigger.click.await_count, int(p["device"] == "desktop"))
            self.assertEqual(button.tap.await_count, int(p["control"] == "tap-next"))
            self.assertEqual(button.focus.await_count, int(p["control"].startswith("focus")))
            self.assertEqual(button.click.await_count, int(p["control"] == "focus-click"))
            if p["control"] == "tab":
                search.press.assert_awaited_once_with("Tab")

    async def test_raw_focus_observation_requires_the_approved_device_and_trusted_event(self):
        p = examples()[2]
        state = dict(width=p["width"])
        vector = dict(blocked=[], db_before={}, db_after={}, before={}, after={}, control="tab", responses=[],
                      supplement=p["supplement"], device="desktop", before_focus=state, immediate=state, settled=state)
        catalog = probe.Catalog(self.s["local"]["name"])
        events = [dict(event="navigate", path="/settings?section=organization-login"),
                  dict(event="supplement", parameters=p),
                  dict(event="dom", trusted=True, key="Tab", input_type="keydown")]
        events.extend(dict(event="state", point=name, state=state) for name in ("focus-open", "immediate", "settled"))
        events.extend(dict(event="database-response", operation="read", raw="{}") for _ in range(2))
        paths = ["/settings", "/assets/example.js"]
        requests = [dict(path=path, seq=i) for i, path in enumerate(paths, 1)]
        responses = {i: dict(seq=i+10, status=200) for i in (1, 2)}
        for i, path in enumerate(paths, 1):
            events.append(dict(event="asset", path=path, request=i, seq=i+11, size=5, sha=sha(path)))
        for i in (3, 4):
            events.append(dict(event="service", channel="api", path=probe.CONFIGS, seq=i))
            responses[i] = dict(body='{"data":{"current_directory_source_id":1,"items":[]}}')
        vector["before"] = vector["after"] = dict(source=1, rows=[])
        args = events, requests, responses, "/settings", "browser.focus", p, catalog, vector
        evidence._page(*args)
        # A second value cannot hide a conflicting original, and a wait is not a DOM observation.
        with self.assertRaisesRegex(Blocked, "ambiguous-browser-state"):
            evidence._page([dict(events[3], state=dict(width=1)), *events], *args[1:])
        with patch.dict(events[3], event="wait"), self.assertRaisesRegex(Blocked, "missing-browser-state"):
            evidence._page(*args)
        with patch.dict(events[2], trusted=False), self.assertRaises(Blocked):
            evidence._page(*args)
        with patch.dict(vector, device="touch"), self.assertRaises(Blocked):
            evidence._page(*args)
        with patch.dict(events[0], path="/test"), self.assertRaises(Blocked):
            evidence._page(*args)


class PublicJobs(ports.Lineage):
    """Historical daemon fixture for downstream observations. Prepared ingress is tested in prepare.Port."""

    def setUp(self):
        super().setUp()
        self.replace("isolated.promotion.check_resource", side_effect=self.checked)
        self.replace("isolated.refs.checkout", return_value=self.repo)
        self.replace("isolated.refs.revision", return_value=("d"*40, ["a"*40]))

        def profile(machine, **kwargs):
            machine.plugins = {k: sha("loaded-" + k) for k in colima.PLUGINS}
            return "unix:///example.invalid/socket", sha("order-client")

        self.replace("isolated.colima.Colima.client", autospec=True, side_effect=profile)

    def preflight(self):
        return Mock(return_value=dict(inventory={k: sha(k) for k in ("containers", "volumes", "networks")}))

    def pins(self):
        # This frozen historical setup cannot represent a new blank profile. Never use it as intake evidence.
        self.legacy = policy.check_lane
        self.replace("isolated.policy.check_lane", return_value=None)
        self.config["clients"].update({name: sha(name) for name in colima.PLUGINS})
        self.config["bindings"]["candidate"] = rows()
        self.config["bindings"]["red"] = rows()[:1]
        self.config["inputs"].pop("red")
        image = self.config["inputs"]["previous"]
        image["reproduce"] = dict(storage="local-daemon", origin=policy.RED)
        self.old.update(commit=policy.RED["commit"], tag=policy.RED["version"])
        base = store.folder(self.root / "field-inputs", create=True)
        manifest = wire(dict(schemaVersion=2, mediaType=artifact.MANIFEST,
                             layers=[dict(digest=sha("layer"), size=43)], config=dict(digest=image["config"])))
        member = dict(artifact.descriptor(artifact.MANIFEST, manifest), platform=dict(os="linux", architecture="arm64"))
        index = wire(dict(schemaVersion=2, mediaType=artifact.INDEX, manifests=[member]))
        image["child"] = self.old["image"] = store.put(base / "previous.manifest", manifest)
        image["index"] = store.put(base / "previous.index", index)
        identity = dict(version=self.old["tag"], commit=self.old["commit"], platform=self.s["platform"],
                        **{k: image[k] for k in ("index", "child", "config", "binary")})
        original = dict(image, artifact=dict(commit=self.old["commit"], images={"linux/arm64": image["child"]}))
        settings = resources.previous_configuration(self.config, self.local, original)
        self.old["configuration"] = store.put(base / "previous.configuration", wire(settings))
        origin = dict(previous=sha256(wire(self.old)), preview=policy.RED)
        image["source"] = store.put(base / "previous.json", wire(dict(origin=origin, identity=identity)))
        prefix = "ae-rehearsal/example-public-branch"
        self.control.update(version=2, default=dict(ref="main", commit="8"*40), protection="public-exclusive",
            branch=prefix + "/candidate", integration=prefix + "/integration",
            red=dict(case="name", step="query", index=image["index"], defect=sha("independent-example")),
            budget=dict(workflow=sha("workflow"), workflow_id=12, runner="ubuntu-latest", additional_microusd=0))

    def prepare(self):
        super().prepare()
        raw = self.root / "flow.json"
        order = decode(raw.read_bytes())
        order["lane"] = self.scope["lane"] = policy.PUBLIC
        order["intent"]["base"] = self.scope["base"] = order["main"]
        if "prepare" in self.config:
            from isolated import intake, preparation
            freeze = self.config["prepare"]["freeze"]
            freeze["binding"] = intake.binding(order, freeze["retention"])
            self.old["configuration"] = sha256(preparation.recovery(self.config, self.local))
            previous = order["intent"]["previous_release"]
            previous["evidence"] = sha256(wire(self.old))
            self.early["previous_release"] = previous
            self.control["field"] = self.site["field"] = sha256(wire(self.config))
            self.scope["control"] = fingerprint(self.control)
            order["control"] = self.control
            (self.root / "field.json").write_bytes(wire(self.config))
            (self.root / "previous.json").write_bytes(wire(self.old))
        raw.write_bytes(wire(order))
        self.scope["anchor"] = sha256(raw.read_bytes())
        path = self.root / "grant.json"
        grant = dict(decode(path.read_bytes()), mode=policy.PUBLIC, version=2, order=self.scope["anchor"])
        path.write_bytes(wire(grant))
        self.scope["grant"] = sha256(path.read_bytes())
        oracle = dict(executor=policy.executor(self.config["adapter"], "candidate", self.config["bindings"]["candidate"]),
                      cases=[dict(id="name", steps=[dict(id="query", mode="read", expect=sha("other-example"))])])
        meta = SimpleNamespace(config=self.control, order=order, requirement=dict(oracle=oracle))
        self.subject, _ = public_baseline.subject(meta, self.old)
        self.early["baseline"] = self.subject

    def query(self, holder, script, command, *args):
        phase = next(reversed(self.jobs))
        green = phase in ("inspect-promotion", "measure")
        slot = {"inspect-promotion": "promoted", "measure": "candidate"}.get(phase, "red")
        audit = dict(ingress=[dict(event="open", site=self.local["name"], slot=slot,
                                  at_ns=490*10**9)],
                     database=dict(active=True, rows=[[1, *self.catalog.row(1, 1)]], writes=[]))
        if command == "read-audit":
            return audit
        if command == "witness":
            key, point = args
            self.assertNotIn((holder, key), self.originals)
            at = 500*10**9 + {"before": 1, "runtime": 3, "after": 9}[point]
            if point == "runtime":
                commit = self.scope["candidate"] if green else self.old["commit"]
                version = "p1-" + self.scope["anchor"][7:] + "-" + commit if green else self.old["tag"]
                health = self.health(SimpleNamespace(s=dict(commit=commit)), holder, dict(version=version))
                audit = dict(health=health, network=dict(interfaces=["lo"], socket=False, outbound="no-route", relay=200))
            raw = wire(dict(point=point, key=key, started_ns=at, at_ns=at+1, data=audit))
            self.originals[holder, key] = raw
            return sha256(raw)
        result = super().query(holder, script, command, *args)
        if command == "api.name":
            key = args[0]
            records = list(map(decode, self.originals[holder, key].splitlines()))
            # Deliberately distinct wire samples only. Neither value is a business verdict.
            if not green:
                result["vector"]["result"]["total"] = 0
                records[6].update(probe.body_fact(probe.OPTIONS, canonical(dict(data=result["vector"]["result"]))))
                records[-1]["result"] = fingerprint(result)
            records[0]["at_ns"] = 500*10**9 + 5
            records[-1]["at_ns"] = 500*10**9 + 8
            self.originals[holder, key] = b"".join(map(wire, records))
        return result


class RacePort(PublicJobs, unittest.IsolatedAsyncioTestCase):
    """FieldJob reductions get exactly one isolated probe observation, including on reopen."""

    def pins(self):
        super().pins()
        item = next(x for x in self.config["bindings"]["candidate"] if x["case"] == "example-0")
        self.params = item["parameters"] = race_parameters([0, 1])

    async def claim(self):
        self.verified()
        item = dict(case=self.params["group"], step="read", mode="read")
        assignment = self.step("assign", item)["instance"]
        args = dict(item, instance=assignment["id"], token=sha("test-only-claim"),
                    executor=self.executor, assignment=self.anchor("assign"))
        job = self.jobs["measure"] = self.job("measure", args)
        self.raw, self.observation = await race_sample(self.catalog, job.accepted["request"][7:], self.params)
        self.probes.reset_mock()
        return job

    def query(self, holder, script, command, *args):
        if command != "browser.race":
            return super().query(holder, script, command, *args)
        key, params = args
        self.assertEqual(decode(params.encode()), self.params)
        self.assertNotIn((holder, key), self.originals)
        self.originals[holder, key] = self.raw
        return self.observation

    def assert_single_probe(self):
        self.assertEqual(sum(c.args[2] == "browser.race" for c in self.probes.call_args_list), 1)

    async def reject_first(self, mutate, reason="wrong-race-ready"):
        job = await self.claim()
        self.raw = mutate(self.raw)
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason=reason))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("events"), self.raw)
        self.assertEqual(facts.get("failure"), result["data"])
        self.assertFalse({"measurement-proof", "counts"} & facts.index.keys())
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.assert_single_probe()

    async def test_not_ready_when_issued(self):
        await self.reject_first(lambda raw: delay_fetch(raw, "issued", both=False))

    async def test_second_request_not_sent_when_issued(self):
        await self.reject_first(lambda raw: delay_fetch(raw, "issued", both=True))

    async def test_second_upstream_after_first_delivery(self):
        await self.reject_first(lambda raw: delay_fetch(raw, "release-0", both=False))

    async def test_serial_pair_after_first_delivery(self):
        await self.reject_first(lambda raw: delay_fetch(raw, "release-0", both=True))

    async def test_failed_network_exchange_is_never_observed_or_replayed(self):
        await self.reject_first(lambda raw: failed_get(raw, "release"), "wrong-network-failure")

    async def test_early_resume_keeps_the_timeline_diagnostic_at_first_read(self):
        await self.reject_first(lambda raw: split_receipt(raw, "resume"), "wrong-race-timeline")

    async def test_real_failed_prefix_is_preserved_separately_and_never_reissued(self):
        job = await self.claim()
        rows = list(map(decode, self.raw.splitlines()))
        sent = next(e for e in rows if e["event"] == "release")
        self.observation = dict(failure="TimeoutError", trace=self.observation["trace"],
                                vector=dict(blocked=[], put=None))
        # failed() acknowledges the failed GET, then done times out. Both browser() and
        # probe.execute() retain the exception without exposing Playwright error text.
        self.raw = resequence([*rows[:sent["seq"]],
            dict(seq=-1, event="error", request=sent["request"], failure="network"),
            dict(seq=-2, event="delivery", request=sent["request"], index=sent["index"], failed=True),
            dict(seq=-3, event="error", failure="TimeoutError"),
            dict(seq=-4, event="error", failure="TimeoutError"),
            dict(rows[-1], result=fingerprint(self.observation))])
        result = self.run_job(job)["data"]
        self.assertEqual((result["outcome"], result["actual"]), ("unknown", None))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("events"), self.raw)
        counts = facts.get("counts")
        self.assertEqual((counts["error"], counts["first_error"]), (3, sent["seq"]+1))
        self.assertEqual([counts[k] for k in ("checkpoints", "groups", "states", "injections")], [0]*4)
        self.assertNotIn("measurement-proof", facts.index)
        self.assertEqual(result["evidence"], facts.index["measurement-incomplete"])
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.assert_single_probe()

    async def test_reopen_rejects_late_upstreams_and_serial_pairs_without_replaying(self):
        job = await self.claim()
        self.assertEqual(self.run_job(job)["data"]["outcome"], "observed")
        facts = store.Facts(self.root, job.accepted["request"]).load()
        counts = facts.get("counts")
        self.assertEqual((counts["checkpoints"], counts["groups"], counts["states"]), (1, 1, 3))
        source, = [k for k, raw in self.originals.items() if raw == self.raw]
        changes = [(delay_fetch(self.raw, p, both=both), "wrong-race-ready")
                   for p in ("issued", "release-0") for both in (False, True)]
        changes += [(failed_get(self.raw, p), "wrong-network-failure") for p in ("upstream", "release")]
        changes.append((move_callback(self.raw), "wrong-browser-close"))
        changes.append((split_receipt(self.raw, "resume"), "wrong-race-timeline"))
        changes.append((split_receipt(self.raw, "asset"), "wrong-client-delivery"))
        for raw, _ in changes:
            with patch.dict(self.originals, {source: raw}), self.assertRaisesRegex(Blocked, "changed-isolated-measurement"):
                self.api.verify(job)
        # Re-index synthetic bytes to check semantic replay independently of the holder byte check.
        proof = facts.get("measurement-proof")
        for raw, reason in changes:
            proof["events"] = facts.index["events"] = sha256(raw)
            facts.index["measurement-proof"] = sha256(wire(proof))
            (facts.path / "events").write_bytes(raw)
            (facts.path / "measurement-proof").write_bytes(wire(proof))
            (facts.path / "original").write_bytes(wire(facts.seal))
            self.assertIsNone(self.api.wait(job, 1))
            for reopen in (self.api.original, self.api.verify):
                with self.assertRaisesRegex(Blocked, reason):
                    reopen(job)
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.assert_single_probe()


class PublicPort(PublicJobs):
    def test_legacy_daemon_is_not_an_intake_or_reopen_route(self):
        job = self.job()
        with patch.object(policy, "check_lane", self.legacy):
            for call in (lambda: self.api.validate(self.config, self.site, self.control["field_actors"]),
                         lambda: self.api.perform(job), lambda: self.api.original(job),
                         lambda: self.api.verify(job), lambda: self.api.wait(job, 0)):
                with self.assertRaisesRegex(Blocked, "dedicated-profile-required"):
                    call()
        self.assertFalse((self.root / "field").exists())

    def test_approved_preflight_and_first_comparison_use_raw_originals(self):
        self.assertTrue(self.api.validate(self.config, self.site, self.control["field_actors"]))
        self.provision()
        preflight = self.jobs["preflight"]
        checked = store.Facts(self.root, preflight.accepted["request"]).load()
        self.assertEqual(checked.index["previous-index.oci"], self.subject["index"])
        self.assertEqual(checked.index["previous-manifest.oci"], self.subject["image"])
        self.assertEqual(checked.index["previous-configuration"], self.subject["configuration"])
        self.assertEqual(self.results["preflight"]["data"]["baseline"], self.subject)
        job = self.jobs["provision"]
        facts = store.Facts(self.root, job.accepted["request"]).load()
        proof = self.results["provision"]["data"]["comparison"]
        self.assertEqual(proof, formal.comparison(facts))
        self.assertNotIn("defect", proof)
        self.assertEqual(facts.get("saves.json")["committed"], 0)
        self.assertEqual(facts.get("login-counts")["direct_confirmed"], 4)
        self.assertEqual(facts.get("login-counts")["checkpoints"], 0)
        self.assertEqual(facts.get("fixture-intent")["site"], self.local["name"])
        self.assertIn("probe", facts.get("login-intent"))
        self.assertEqual(facts.get("runtime.json")["image"], self.subject["image"])
        self.assertEqual(facts.get("probe.json")["executor"], self.subject["executor"])
        self.probes.reset_mock()
        self.api.original(job)
        self.probes.assert_not_called()
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.api.perform(job)
        self.probes.assert_not_called()
        raw = facts.path / "saves.json"
        raw.write_bytes(wire(dict(facts.get("saves.json"), attempts=1)))
        with self.assertRaises(Blocked):
            self.api.original(job)
        self.probes.assert_not_called()

    def test_changed_claim_cannot_start_preflight(self):
        for key, value in (("executor", sha("other")), ("configuration", sha("other")), ("case", "deny"),
                           ("image", self.config["inputs"]["previous"]["config"]), ("platform", "linux/amd64")):
            args = dict(self.early, baseline=dict(self.subject, **{key: value}))
            with self.assertRaisesRegex(Blocked, "wrong-red-comparison"):
                self.api.perform(self.job("preflight", args))
        self.assertFalse((self.root / "field").exists())
        self.docker.assert_not_called()
        self.probes.assert_not_called()

    def test_lost_red_reply_preserves_capture_without_second_provision_or_read(self):
        before = self.step("preflight", self.early)
        job = self.jobs["provision"] = self.job(
            "provision", dict(self.early, preflight=self.anchor("preflight")), until=before["observed_at"]+300)

        def disconnect(holder, code, operation, *params):
            observed = self.query(holder, code, operation, *params)
            if operation == "api.name":
                raise Blocked("lost-first-reply")
            return observed

        self.probes.side_effect = disconnect
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason="lost-first-reply"))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        saved, = [name for name in facts.index if name.endswith("-partial-events")]
        holder = facts.get("instance")["resources"]["probe"]["id"]
        self.assertEqual(facts.raw(saved), self.originals[holder, saved.split("-")[0]])
        self.assertNotIn("probe.json", facts.index)
        self.assertEqual(sum(row.args[2] == "api.name" for row in self.probes.call_args_list), 1)
        self.probes.reset_mock()
        self.docker.reset_mock()
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(self.job("provision", job.request["arguments"], nonce=sha("other"), until=800))
        self.probes.assert_not_called()
        self.docker.assert_not_called()

    def test_verifier_reopens_original_and_real_audit_and_cannot_retest(self):
        self.provision()
        job = self.jobs["provision"]

        def drift(holder, code, operation, *params):
            value = self.query(holder, code, operation, *params)
            if operation == "read-audit":
                value["database"]["writes"] = [[1, 7, "INSERT"], [2, 8, "DELETE"]]
            return value

        self.probes.reset_mock()
        self.probes.side_effect = drift
        with self.assertRaisesRegex(Blocked, "changed-business-audit"):
            self.api.verify(job)
        seen = [row.args[2] for row in self.probes.call_args_list]
        self.assertEqual(seen, ["original"]*5 + ["read-audit"])
        self.probes.reset_mock()
        self.api.original(job)
        self.probes.assert_not_called()
        first = next(iter(self.originals))
        self.originals[first] += b" "
        with self.assertRaisesRegex(Blocked, "changed-comparison-witness"):
            self.api.verify(job)
        self.assertEqual([row.args[2] for row in self.probes.call_args_list], ["original"])

    def test_three_distinct_comparison_files_and_original_id_restore(self):
        self.verified()
        item = dict(case="name", step="query", mode="read")
        assignment = self.step("assign", item)["instance"]
        measured = self.step("measure", dict(item, instance=assignment["id"], token=sha("test-only-claim"),
                                              executor=self.executor, assignment=self.anchor("assign")))
        sample = store.Facts(self.root, self.jobs["measure"].accepted["request"]).load()
        self.assertEqual(measured["outcome"], "observed")
        self.assertEqual(sample.get("counts")["checkpoints"], 1)
        self.assertEqual(sample.get("write-audit")["before"], sample.get("write-audit")["after"])
        self.assertEqual(sample.get("measurement-proof")["write-audit"], sample.index["write-audit"])
        self.scope.update(number=17, integrated="2"*40, **{key: sha(key) for key in
                          ("seed", "push", "application", "pr", "pr_ci", "merge", "main_receipt", "main_ci")})
        subject = ports.promotion.subject(self.scope)
        self.step("prepare-promotion", dict(subject=subject, previous_release=self.early["previous_release"]))
        self.step("promote", dict(subject=subject, prepared=self.anchor("prepare-promotion")), until=800)
        self.step("inspect-promotion", dict(subject=subject, promotion=self.anchor("promote"), baseline=self.subject))
        self.step("restore", dict(subject=subject, previous_release=self.early["previous_release"],
                                 validation=sha("external-test-only"), baseline=self.subject))
        self.step("inspect-restore", dict(subject=subject, restoration=self.anchor("restore"), baseline=self.subject))
        comparisons = []
        for phase in policy.BASELINE_ACTIONS:
            job = self.jobs[phase]
            facts = store.Facts(self.root, job.accepted["request"]).load()
            record = self.results[phase]["data"]["comparison"]
            self.assertEqual(formal.comparison(facts), record)
            comparisons.append(record)
            self.assertEqual(facts.get("saves.json")["attempts"], 0)
            self.assertEqual(facts.get("probe.json")["case"], self.subject["case"])
            self.assertEqual(facts.get("runtime.json")["image"], self.scope["image"]
                             if phase == "inspect-promotion" else self.old["image"])
            self.assertEqual(facts.get("runtime.json")["fixture"], self.scope["fixture"])
        red, green, restored = comparisons
        self.assertEqual(measured["actual"], green["actual"])
        self.assertEqual(red["actual"], restored["actual"])
        self.assertNotEqual(red["actual"], green["actual"])
        self.assertEqual(len({row[k] for row in comparisons for k in ("probe", "runtime", "saves")}), 9)
        old, current = [store.Facts(self.root, self.jobs[a].accepted["request"]).load().get("instance")
                        for a in ("provision", "restore")]
        for key in resources.ROLES:
            self.assertEqual(old["resources"][key]["id"], current["resources"][key]["id"])
        self.assertNotEqual(old["resources"]["app"]["started"], current["resources"]["app"]["started"])
        self.assertEqual(sum(call.args[:2] == ("image", "load") for call in self.docker.call_args_list), 1)
        self.step("close", dict(subject=subject, restored=self.anchor("inspect-restore")))
        self.step("inspect-close", dict(subject=subject, closure=self.anchor("close")))
        self.probes.reset_mock()
        self.api.original(self.jobs["inspect-restore"])
        self.probes.assert_not_called()
