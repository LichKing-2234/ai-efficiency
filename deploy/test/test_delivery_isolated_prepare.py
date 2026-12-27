"""Offline-only preparation tests. No Docker, CLI launch, network, browser or business action."""
import base64
import gzip
import hashlib
import io
import os
import tarfile
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_delivery_isolated as unit
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from delivery.flow import wire
from delivery_support import sha
from isolated import (artifact, capacity, colima, field, formal, materials, policy, preparation,
                      profile, public_inputs, resources, store)


def zipped(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as out:
        for name, data in files.items():
            out.writestr(name, data)
    return stream.getvalue()


def h1(path, raw):
    row = sha256(raw)[7:] + "  " + path + "\n"
    return "h1:" + base64.b64encode(hashlib.sha256(row.encode()).digest()).decode()


class Public:
    """Only tiny in-memory public-response inputs. No executed dependencies or stored credentials."""
    def __init__(self):
        self.files, self.seen = {}, []
        self.disk = b"QFI\xfb\x00\x00\x00\x03" + bytes(16) + capacity.GIB.to_bytes(8, "big") + bytes(72)
        self.files[public_inputs.DISK] = self.disk
        self.program = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00" + bytes(44)
        self.pins = {}
        self.images = {k: self.image(k) for k in (*materials.HELPERS, "previous")}
        url = "https://go.dev/dl/go1.24.3.linux-arm64.tar.gz"
        self.files[url] = b"example tool"
        self.sources = dict(images={k: self.images[k] for k in materials.HELPERS}, probe_index=self.probe_index,
                            go=dict(version="1.24.3", digest=sha256(self.files[url])), wheels={})
        for name, version in public_inputs.WHEELS.items():
            tag = "cp312-cp312-manylinux_2_17_aarch64" if name in ("greenlet", "psycopg_binary") else "py3-none-any"
            if name == "playwright":
                tag = "py3-none-manylinux_2_17_aarch64.manylinux2014_aarch64"
            path = "aa/bb/" + "c"*60 + "/" + name + "-" + version + "-" + tag + ".whl"
            items = {name + "/__init__.py": b"example",
                     name + "-" + version + ".dist-info/METADATA": f"Name: {name}\nVersion: {version}\n".encode()}
            if name == "playwright":
                items.update({"playwright/driver/node": b"example", "playwright/async_api/__init__.py": b"example"})
            raw = zipped(items)
            self.files["https://files.pythonhosted.org/packages/" + path] = raw
            self.sources["wheels"][name] = dict(path=path, digest=sha256(raw), size=len(raw))
        npm = b"example package"
        self.files["https://registry.npmjs.org/sample/-/sample-1.0.0.tgz"] = npm
        spec = dict(resolved="https://registry.npmmirror.com/sample/-/sample-1.0.0.tgz",
                    integrity="sha512-" + base64.b64encode(hashlib.sha512(npm).digest()).decode())
        name = "example.org/Module"
        mod = b"module example.org/Module\n"
        member = name + "@v1.0.0/a.go"
        self.files["https://proxy.golang.org/example.org/!module/@v/v1.0.0.mod"] = mod
        self.files["https://proxy.golang.org/example.org/!module/@v/v1.0.0.zip"] = zipped({member: b"example"})
        sums = f"{name} v1.0.0 {h1(member, b'example')}\n{name} v1.0.0/go.mod {h1('go.mod', mod)}\n"
        self.locks = {"backend/go.mod": f"module example.org/example\nrequire (\n\t{name} v1.0.0\n)\n".encode(),
                      "backend/go.sum": sums.encode(), "frontend/package.json": b"{}",
                      "frontend/package-lock.json": canonical(dict(packages={"": {}, "node_modules/sample": spec}))}

    def bounds(self):
        """Independent toy manifests and ceilings. No original points to any deployed engine."""
        from isolated import bounds
        sizes = dict(capacity.FLOORS, **{k: capacity.MIB for k in bounds.BASES}, root_used=capacity.GIB,
                     data_used=capacity.GIB, candidate=2*capacity.MIB, packages=capacity.MIB//4,
                     probe_overlay=capacity.MIB//2, builder_overlay=capacity.MIB//2)
        manifests = {k: next(raw.decode() for url, raw in self.files.items()
                             if url.endswith("/manifests/" + self.images[k])) for k in bounds.BASES}
        return dict(version=1, previous_index=self.index.decode(), manifests=manifests,
                    ceilings={k: dict(origin=sha(["example-ceiling", k]), bytes=n) for k, n in sizes.items()})

    def image(self, role):
        host, name = public_inputs.REGISTRY[role]
        base = "https://" + host + "/v2/" + name + "/"
        raw = artifact.pack({"app/ai-efficiency-server" if role == "previous" else role:
                             self.program if role == "previous" else role.encode()})
        layer = gzip.compress(raw, mtime=0)
        volumes = {resources.VOLUMES[role]: {}} if role in resources.VOLUMES else {}
        env = ["PLAYWRIGHT_BROWSERS_PATH=/ms-playwright"] if role == "probe" else []
        config = wire(dict(architecture="arm64", os="linux", config=dict(Volumes=volumes, Env=env),
                           rootfs=dict(type="layers", diff_ids=[sha256(raw)])))
        manifest = wire(dict(mediaType=artifact.MANIFEST, schemaVersion=2,
                             config=artifact.descriptor(artifact.CONFIG, config),
                             layers=[artifact.descriptor(artifact.LAYER + "+gzip", layer)]))
        self.files[base + "blobs/" + sha256(layer)] = layer
        self.files[base + "blobs/" + sha256(config)] = config
        self.files[base + "manifests/" + sha256(manifest)] = manifest
        if role == "probe":
            self.probe_index = artifact.import_index(artifact.MANIFEST, manifest)[1].decode()
        if role in public_inputs.IMAGE_PINS:
            self.pins[role] = (sha256(manifest), sha256(config))
        if role == "previous":
            _, self.index = artifact.import_index(artifact.MANIFEST, manifest)
            self.files[base + "manifests/" + sha256(self.index)] = self.index
        return sha256(manifest)

    @contextmanager
    def response(self, url, headers, expires, *, route=None):
        assert route is None
        public_inputs.checked_url(url)
        if "/token?" in url:
            raw = wire(dict(token=sha("example")[7:]))
        else:
            self.seen.append(url)
            raw = self.files[url]
        body = io.BytesIO(raw)
        body.getheader = lambda name: str(len(raw))
        yield body


def temporary(test):
    temp = tempfile.TemporaryDirectory(dir=Path("/tmp").resolve())
    test.addCleanup(temp.cleanup)
    return Path(temp.name).resolve()


class Base(unit.Offline):
    def setUp(self):
        super().setUp()
        import test_delivery_isolated_directory as demo
        from isolated import directory, intake
        self.root = temporary(self)
        self.public = Public()
        clients = {k: sha(k) for k in ("docker", "colima", "limactl", "compose", "buildx")}
        sizes = {k: dict(packed=capacity.MIB, unpacked=2*capacity.MIB) for k in capacity.IMAGES}
        sizes["candidate"]["packed"] = 3*capacity.MIB
        self.limits = dict(capacity.FLOORS, images=sizes)
        old = dict(index=sha256(self.public.index), child=self.public.images["previous"],
                   reproduce=dict(storage="local-oci", origin=policy.RED))
        candidate, bundle, operations = demo.sample()
        freeze = dict(references={k: sha(k) for k in intake.INPUTS}, inspector=sha("example-inspector"),
                      retention=[None, dict(red=None, candidate=None)] + [None] * (len(candidate)-2),
                      binding=sha("synthetic-control"), directory=directory.bind(bundle, candidate), operations=operations)
        freeze["references"][public_inputs.PROBE_INDEX] = sha256(self.public.probe_index.encode())
        freeze["bounds"] = fingerprint(self.public.bounds())
        self.plan = dict(version=1, authority=preparation.AUTHORITY, sources=self.public.sources, freeze=freeze,
                         bounds=self.public.bounds(), vm=dict(cpu=2, memory=5, root=12, data=24))
        self.config = dict(prepare=self.plan, clients=clients, limits=self.limits, inputs=dict(previous=old),
                           adapter=self.s["adapter"], bindings=dict(candidate=candidate))
        self.required = dict(cpu_millis=1000, memory_bytes=capacity.GIB, disk_bytes=capacity.GIB)
        self.base = {k: self.s[k] for k in ("anchor", "local", "executors", "platform", "adapter")}
        self.base.update(limits=self.limits, clients=clients, workspace=sha256(os.fsencode(self.root)))
        self.order = self.base["anchor"]
        self.vm = profile.Profile(self.root, self.order, clients)
        recovery = preparation.recovery(self.config, self.base["local"])
        proof = dict(artifact=dict(index=old["index"], images={"linux/arm64": old["child"]},
                                   commit=policy.RED["commit"]), version=policy.RED["version"],
                     reproduce=old["reproduce"], configuration=sha256(recovery),
                     origin=dict(previous=sha("record"), preview=policy.RED))
        self.ctx = SimpleNamespace(action="preflight", base=self.base, scope=dict(anchor=self.order, target={}),
            plan=self.plan, policy=dict(expires_at=int(time.time())+1000), refs=dict(public=True),
            originals=dict(previous=proof), recovery=recovery, site=dict(capacity=self.required), flow={},
            baseline=dict(image=old["child"], index=old["index"], configuration=sha256(recovery)),
            intake=self.root / "field" / ("public-" + self.order[7:]))
        self.ctx.subject = lambda s: dict(self.ctx.base, refs=self.ctx.refs, slot=s)
        self.facts = self.begin("preflight")

    def begin(self, action):
        ctx = self.ctx
        ctx.action = action
        ctx.job = SimpleNamespace(root=self.root, repo=self.root, request=dict(scope=ctx.scope, action=action,
            arguments={}), accepted=dict(approval=sha("approval"), actor=sha(action), operation=sha(["op", action])))
        facts = store.Facts(self.root, sha(["key", action]))
        facts.begin(ctx.job, [action], int(time.time()))
        return facts

    @contextmanager
    def offline(self):
        with patch.object(public_inputs, "response", self.public.response), \
             patch.object(public_inputs, "DISK_SIZE", len(self.public.disk)), \
             patch.object(public_inputs, "DISK_SHA256", sha256(self.public.disk)), \
             patch.object(public_inputs, "DISK_SHA512", hashlib.sha512(self.public.disk).hexdigest()), \
             patch.dict(public_inputs.IMAGE_PINS, self.public.pins), \
             patch.dict(public_inputs.GO, self.public.sources["go"]), \
             patch.object(materials, "git_locks", return_value=self.public.locks), \
             patch.object(profile, "checked_clients", side_effect=fingerprint), \
             patch.object(capacity, "local_disk", return_value=dict(device=1, free=200*capacity.GIB)), \
             patch.object(capacity, "host_sample", return_value=dict(cpu_millis=5000, memory_bytes=10*capacity.GIB)), \
             patch.object(policy, "permit"):
            yield

    def intake(self):
        field.execute(self.ctx, self.facts)
        self.facts.finish()
        return self.facts


class Intake(Base):
    def test_peak_boundary_same_free_bytes_and_retained_originals(self):
        with self.offline():
            report = preparation.host(self.ctx)
            plan = preparation.validate_plan(self.config, self.required)
            self.assertEqual(plan, report["budget"])
            for prepared, name in ((False, "host"), (True, "remaining")):
                report["disk"]["free"] = plan[name]
                preparation.available(self.ctx, report, prepared=prepared)
                report["disk"]["free"] -= 1
                with self.assertRaisesRegex(Blocked, "insufficient-preparation-capacity"):
                    preparation.available(self.ctx, report, prepared=prepared)
            for name in ("root", "data"):
                row = self.plan["bounds"]["ceilings"][name + "_used"]
                limit = self.plan["vm"][name] * capacity.GIB - plan["guest"][name]
                with patch.dict(row, bytes=limit):
                    preparation.planned(self.ctx)
                    row["bytes"] += 1
                    with self.assertRaisesRegex(Blocked, "insufficient-planned-disk"):
                        preparation.planned(self.ctx)
            self.assertFalse(self.public.seen)
            first = self.facts.volume(capacity.MIB)
            self.assertEqual(self.facts.volume(first), first)
            self.facts.save("example", b"retained")
            with self.assertRaisesRegex(Blocked, "insufficient-evidence-space"):
                self.facts.volume(first)
            self.assertEqual(self.facts.raw("example"), b"retained")

    def test_individual_caps_are_enforced_on_real_toy_bytes(self):
        with self.offline():
            row = self.plan["bounds"]["ceilings"]["previous"]
            row["bytes"] = 64
            with self.assertRaises(Blocked):
                self.intake()
            self.assertNotIn("materials", self.facts.index)
            self.assertFalse(self.vm.root.exists())
            self.assertFalse((self.ctx.intake / "packages").exists())
            with self.assertRaisesRegex(Blocked, "isolated-original-required"):
                self.begin("preflight")

    def test_probe_parent_identity_and_descriptor_hold_through_reopen(self):
        sources = self.plan["sources"]
        index = decode(sources["probe_index"].encode())
        entry = index["manifests"][0]
        with self.offline():
            facts = self.intake()
            count = len(self.public.seen)
            for change, error in ((dict(size=entry["size"]+1), "wrong-public-blob"),
                                  (dict(mediaType=materials.DOCKER), "wrong-probe-media")):
                altered = wire(dict(index, manifests=[dict(entry, **change)])).decode()
                with self.subTest(change=change), patch.dict(sources, probe_index=altered):
                    with self.assertRaisesRegex(Blocked, "wrong-probe-index"):
                        preparation.validate_plan(self.config, self.required)
                    with self.assertRaisesRegex(Blocked, "wrong-input-owner"):
                        materials.reopen(self.ctx, facts, verify=True)
                    with self.assertRaisesRegex(Blocked, error):
                        materials.collect(self.ctx, facts.get("host-before")["budget"]["transfer"], verify=True)
            with patch.dict(sources["images"], probe=sha("other-child")), \
                    self.assertRaisesRegex(Blocked, "wrong-probe-platform"):
                preparation.validate_plan(self.config, self.required)
            self.assertEqual(count, len(self.public.seen))

    def test_probe_index_size_is_enforced_on_first_read(self):
        index = decode(self.public.probe_index.encode())
        index["manifests"][0]["size"] += 1
        self.plan["sources"]["probe_index"] = wire(index).decode()
        self.plan["freeze"]["references"][public_inputs.PROBE_INDEX] = sha256(wire(index))
        with self.offline(), self.assertRaisesRegex(Blocked, "wrong-volume-descriptor"):
            self.intake()
        self.assertFalse(self.public.seen)
        self.assertNotIn("materials", self.facts.index)
        self.assertFalse(self.vm.root.exists())

    def test_blank_preflight_records_real_bytes_and_offline_rederivation(self):
        with self.offline():
            peak = preparation.validate_plan(self.config, self.required)
            self.assertGreater(peak["host"], (24 + 2*12)*capacity.GIB)
            facts = self.intake()
            self.assertFalse(self.vm.root.exists())
            self.assertEqual(sorted(self.public.seen), sorted(self.public.files))
            self.assertEqual(facts.raw("previous-index.oci"), self.public.index)
            self.assertEqual(facts.raw("previous-configuration"), self.ctx.recovery)
            proof = facts.get("materials")["previous"]
            self.assertEqual(proof["binary"], sha256(self.public.program))
            self.assertNotEqual(proof["config"], proof["binary"])
            self.assertEqual(formal.preflight(self.ctx, facts)["baseline"], self.ctx.baseline)
            with patch.object(public_inputs, "response", side_effect=AssertionError("no reacquisition")), \
                 patch.object(public_inputs, "create", side_effect=AssertionError("read only")):
                preparation.resume(self.ctx, facts, verify=True)
            with self.assertRaises(Blocked):
                self.begin("preflight")
            for role, result in facts.get("materials")["helpers"].items():
                self.assertEqual(result["base"]["source"], self.public.images[role])
                self.assertEqual(result["source"] == result["base"]["source"], role in ("postgres", "redis"))
                path = self.ctx.intake / role / "helper.oci"
                with tarfile.open(path) as bundle:
                    self.assertIsNone(decode(bundle.extractfile("manifest.json").read())[0]["RepoTags"])
                    self.assertEqual(sha256(bundle.extractfile("index.json").read()), result["transport"])

    def test_tampered_overlay_or_boot_bytes_stop_before_vm_creation(self):
        with self.offline():
            facts = self.intake()
            path = self.ctx.intake / "builder" / "helper.oci"
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(Blocked, "changed-helper-archive"):
                preparation.resume(self.ctx, facts, verify=True)
            (self.ctx.intake / public_inputs.DISK_NAME).write_bytes(bytes(len(self.public.disk)))
            with self.assertRaisesRegex(Blocked, "wrong-public-blob"):
                preparation.resume(self.ctx, facts, verify=True)
            self.assertFalse(self.vm.root.exists())

    def test_unverified_input_stops_without_adopting_partial_materials(self):
        url = next(u for u in self.public.files if "/sample/-/" in u)
        self.public.files[url] = b"bad"
        with self.offline(), self.assertRaisesRegex(Blocked, "wrong-npm-package"):
            self.intake()
        self.assertTrue(self.ctx.intake.exists())
        self.assertNotIn("materials", self.facts.index)
        self.assertFalse(self.facts.present())
        self.assertFalse(self.vm.root.exists())
        with self.assertRaises(Blocked):
            self.begin("preflight")

    def test_no_unsupported_parent_urls_references_or_arbitrary_wheel_paths(self):
        for value in ("file:///tmp/unknown", "https://example.org/blob", "http://github.com/path",
                      "https://ghcr.io:443/v2/x", "https://a@ghcr.io/x", "https://github.com/../x"):
            with self.assertRaises(Blocked):
                public_inputs.checked_url(value)
        with self.assertRaises(Blocked):
            public_inputs.checked_url("https://registry.npmjs.org/x", "ghcr.io")
        for value in ("latest", "v1.2", "ghcr.io/example@sha256:" + "a"*64):
            with patch.dict(self.plan["sources"]["images"], builder=value), self.assertRaises(Blocked):
                preparation.validate_plan(self.config, self.required)
        with patch.dict(self.plan["sources"]["wheels"]["playwright"], path="../other"), self.assertRaises(Blocked):
            preparation.validate_plan(self.config, self.required)

    def test_approval_does_not_substitute_for_vacancy_or_physical_space(self):
        with self.offline():
            report = preparation.host(self.ctx)
            for key in ("root", "data"):
                with patch.dict(self.plan["vm"], {key: 1}), self.assertRaises(Blocked):
                    preparation.validate_plan(self.config, self.required)
            report["disk"]["free"] = report["budget"]["host"] - 1
            with self.assertRaisesRegex(Blocked, "insufficient-preparation-capacity"):
                preparation.available(self.ctx, report)
            store.folder(self.vm.root, create=True)
            with self.assertRaisesRegex(Blocked, "isolated-profile-conflict"):
                self.intake()
            self.assertFalse(self.public.seen)

    def test_no_preseeded_measurements_and_no_ambient_public_engine(self):
        with patch.dict(self.config["inputs"]["previous"], binary=sha("guessed")), self.assertRaises(Blocked):
            preparation.validate_plan(self.config, self.required)
        legacy = colima.Colima(dict(self.base, refs={"public": True}), self.root)
        with self.assertRaisesRegex(Blocked, "dedicated-profile-required"):
            legacy.docker("info")
        prepared = resources.resource(dict(self.s, managed={"locks": {}}), "builder")
        script = prepared.command[2]
        self.assertIn("GOPROXY=file:///opt/ae-input/proxy", script)
        self.assertIn("npm ci --offline", script)
        self.assertEqual(script.count("go build "), 1)
        self.assertNotIn("https:", script)


class Inputs(Base):
    def test_only_frozen_tarballs_and_complete_locked_module_graph(self):
        locks = dict(self.public.locks)
        metadata = h1("go.mod", b"example")
        extra = f"example.org/indirect v1.0.0/go.mod {metadata}\nexample.org/indirect v1.0.0 {metadata}\n"
        locks["backend/go.sum"] += extra.encode()
        npm, go = public_inputs.lock_material(locks)
        self.assertEqual(len(npm), 1)
        self.assertEqual(go[-1], ("example.org/indirect", "v1.0.0", "mod", metadata))
        self.assertEqual(len(go), 3)
        with patch.dict(locks, {"backend/go.sum": extra.encode()}), self.assertRaisesRegex(
                Blocked, "unlocked-go-dependency"):
            public_inputs.lock_material(locks)

    def test_reject_changed_lock_before_creating_builder(self):
        locks = self.public.locks
        pins = {k: sha256(v) for k, v in locks.items()}
        subject = dict(self.base, managed=dict(locks=pins), commit="b"*40)
        listing = bytearray()
        for name, content in locks.items():
            oid = hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()
            listing.extend(f"100644 blob {oid} {len(content)}\t{name}\0".encode())
        archive = artifact.pack(locks)
        with patch.object(artifact, "checkout", return_value=self.root), \
             patch.object(artifact, "git", side_effect=[bytes(listing), archive]*2):
            self.assertEqual(artifact.sources(self.root, subject), archive)
            with patch.dict(pins, {"backend/go.mod": sha("modified")}), self.assertRaisesRegex(
                    Blocked, "changed-offline-dependency"):
                artifact.sources(self.root, subject)

    def test_redirect_strips_headers_and_vetoes_unapproved_targets(self):
        from unittest.mock import Mock
        first, next_server = Mock(), Mock()
        source = first.getresponse.return_value
        source.status = 307
        source.getheader.return_value = "https://pkg-containers.githubusercontent.com/example"
        result = next_server.getresponse.return_value
        result.status = 200
        result.getheader.return_value = "identity"
        with patch.object(public_inputs.http.client, "HTTPSConnection", side_effect=[first, next_server, first]):
            with public_inputs.response("https://ghcr.io/v2/example", {"Authorization": sha("example")},
                                        int(time.time())+30) as reply:
                self.assertIs(reply, result)
            next_server.request.assert_called_once_with("GET", "/example", headers={})
            source.getheader.return_value = "https://example.invalid/unapproved"
            with self.assertRaisesRegex(Blocked, "unapproved-public-source"):
                with public_inputs.response("https://ghcr.io/v2/example", {}, int(time.time())+30):
                    self.fail("unapproved redirect")
        self.assertEqual(first.close.call_count, 2)

    def test_known_platform_manifest_is_required_at_create_and_readback(self):
        with self.offline():
            facts = self.intake()
            proof = facts.get("materials")["previous"]
            subject = dict(self.s, slot="previous", managed={})
            app = resources.resource(subject, "app", holder="b"*64, verified=proof)
            command = app.create_args(subject, sha("actor"))
            self.assertIn(app.manifest, command)
            self.assertNotIn(app.config, command)
            info = {"Id": app.manifest, "Os": "linux", "Architecture": "arm64", "Config.Volumes": None,
                    "Descriptor": dict(mediaType=artifact.MANIFEST, digest=app.manifest)}
            observed = colima.application_image(info, subject, proof)
            self.assertEqual(observed["config"], proof["config"])
            for impostor in (proof["config"], proof["binary"], proof["media"]["transport"]):
                with self.assertRaisesRegex(Blocked, "wrong-isolated-local-image"):
                    colima.application_image(dict(info, Id=impostor), subject, proof)


class ProcessBoundary:
    def setUp(self):
        super().setUp()
        self.commands, self.loaded, self.fenced = [], [], False
        self.vm_state = None
        self.blocked = b"7 8\n"
        self.engine = None
        self.fail_on = None
        self.plugin_files = {}
        for name in colima.PLUGINS:
            path = self.root / name
            store.put(path, name.encode())
            self.plugin_files[name] = path

    @contextmanager
    def processes(self):
        actual = profile.file_id

        def file_id(path, **kwargs):
            if path == self.vm.socket and kwargs.get("socket") and path.is_file():
                return fingerprint([str(path), path.stat().st_ino])
            return actual(path, **kwargs)

        with self.offline(), patch.object(colima, "_command", side_effect=self.command), \
                patch.object(colima.platform, "machine", return_value="arm64"), \
                patch.object(colima, "plugin_files", return_value=self.plugin_files), \
                patch.object(Path, "is_socket", lambda p: p == self.vm.socket and p.is_file()), \
                patch.object(profile, "file_id", side_effect=file_id):
            yield

    def command(self, program, args, pin, **options):
        self.assertEqual(pin, self.base["clients"][program])
        args = list(args)
        self.commands.append((program, args))
        env = options["extra"]
        self.assertNotIn("default", args)
        self.assertTrue(Path(env["HOME"]).is_relative_to(self.root))
        if program == "colima":
            self.assertEqual(env["LIMA_HOME"], str(self.vm.root / "c/_lima"))
            self.assertEqual(env["COLIMA_HOME"], str(self.vm.root / "c"))
            self.assertEqual(env["DOCKER_CONFIG"], str(self.vm.root / "client"))
            self.assertEqual(env["DOCKER_HOST"], "unix://" + str(self.vm.socket))
            return self.colima(args)
        self.assertEqual(program, "docker")
        self.assertTrue(self.fenced)
        endpoint = "unix://" + str(self.vm.socket)
        self.assertEqual(args[:2], ["--config", env["DOCKER_CONFIG"]])
        if args[2] == "--context":
            self.assertEqual(args[3:7], [self.vm.context, "context", "inspect", self.vm.context])
            return endpoint.encode()
        self.assertEqual(args[2:4], ["--host", endpoint])
        cmd = args[4:]
        if cmd[0] == "info":
            if "Plugins" in cmd[-1]:
                return wire([dict(Name=k, Version="example", Path=str(v)) for k, v in self.plugin_files.items()])
            return b"".join(map(wire, ("example", self.engine or self.vm.context, "linux", "arm64", "/var/lib/docker",
                                      "28.4.0", [["driver-type", "io.containerd.snapshotter.v1"]])))
        if cmd[:2] in (["network", "ls"], ["volume", "ls"], ["container", "ls"]):
            if cmd[0] == "network" and "--filter" not in cmd:
                return b"bridge\nhost\nnone\n" if "--format" in cmd else b"1\n2\n3\n"
            return b""
        if cmd[:2] == ["image", "ls"]:
            return b"".join((key + " <none> <none>\n").encode() for key in self.loaded)
        if cmd == ["image", "load", "--quiet"]:
            raw = options["data"]
            with tarfile.open(fileobj=io.BytesIO(raw) if type(raw) is bytes else raw) as tar:
                child = decode(tar.extractfile("index.json").read())["manifests"][0]["digest"]
            self.loaded.append(child)
            if len(self.loaded) == self.fail_on:
                raise Blocked("isolated-command-unknown")
            return b""
        if cmd[:2] == ["image", "inspect"]:
            child = cmd[-1]
            self.assertIn(child, self.loaded)
            role = next((k for k, v in self.base["helpers"].items() if v["source"] == child), "app")
            volume = {resources.VOLUMES[role]: {}} if role in resources.VOLUMES else None
            return b"".join(map(wire, (child, "linux", "arm64", 500, volume,
                                      dict(digest=child, mediaType=artifact.MANIFEST))))
        self.fail("unapproved Docker invocation")

    def colima(self, args):
        action = args[0]
        if action == "list":
            if self.vm_state is None:
                return b""
            return wire(dict(name=self.vm.name, status=self.vm_state, runtime="docker", arch="aarch64",
                             cpus=2, memory=5*capacity.GIB, disk=24*capacity.GIB))
        self.assertEqual(args[1:3], ["--profile", self.vm.name])
        if action == "start":
            self.assertIsNone(self.vm_state)
            self.assertTrue({"--mount-inotify=false", "--port-forwarder=ssh", "--activate=false", "--ssh-config=false",
                             "--ssh-agent=false", "--vm-type=vz", "--binfmt=false", "--arch=aarch64",
                             "--disk-image=" + str(self.ctx.intake / public_inputs.DISK_NAME)} <= set(args))
            self.assertNotIn("--force-disk-image", args)
            for path in (self.vm.lima, self.vm.data):
                path.mkdir(mode=0o700, parents=True)
            (self.vm.data / "in_use_by").symlink_to(self.vm.lima)
            for path in (*map(Path, self.vm.paths.values()), self.vm.socket):
                store.put(path, b"example instance")
            self.vm_state = "Running"
        elif action == "ssh":
            self.assertEqual(args[3:8], ["--", "sudo", "-n", "sh", "-ec"])
            if args[-1] == profile.FENCE:
                self.assertFalse(self.fenced)
                self.fenced = True
            elif args[-1] == profile.NEGATIVE:
                self.assertTrue(self.fenced)
                return self.blocked
            elif args[-1] == profile.VERIFY:
                self.assertTrue(self.fenced)
                return self.blocked.split()[-1]
            else:
                self.assertEqual(args[-1], capacity.GUEST_SAMPLE)
                return b"1 10000000\n2 22000000\n2 22000000\n4000000\n2\n100 50\n200 135\n"
        elif action == "stop":
            self.assertEqual(self.vm_state, "Running")
            self.vm_state = "Stopped"
            self.vm.socket.unlink()
            (self.vm.data / "in_use_by").unlink()
        elif action == "delete":
            self.assertEqual(args[3:], ["--data", "--force"])
            self.assertEqual(self.vm_state, "Stopped")
            for path in map(Path, self.vm.paths.values()):
                path.unlink()
                path.parent.rmdir()
            self.vm_state = None
        else:
            self.fail("unapproved profile command")
        return b""

    def provision(self):
        self.initial = self.intake()
        self.created = self.begin("provision")
        preparation.provision(self.ctx, self.created, self.initial)
        from isolated.actions import Station
        report = Station(self.ctx, self.created, "previous").preflight()
        self.created.save("preflight", field.sample(self.created, **report))
        self.created.finish()
        preparation.resume(self.ctx, self.created, verify=True)
        return self.created

    def closing(self):
        self.ctx.base.pop("managed")
        self.ctx.base.pop("engine")
        self.ctx.base.pop("helpers")
        self.ctx.base.pop("backing")
        final = self.begin("close")
        preparation.resume(self.ctx, final)
        machine = colima.Colima(self.ctx.subject("candidate"), self.root, backing=self.ctx.paths)
        candidate = dict(config=sha("candidate-config"), artifact=dict(images={"linux/arm64": sha("candidate")}))
        self.ctx.scope["image"] = sha("candidate")
        self.loaded.extend((self.public.images["previous"], sha("candidate")))
        return final, machine, candidate


class Dedicated(ProcessBoundary, Base):
    def test_own_profile_imports_and_reopens_without_another_start_then_closes(self):
        with self.processes():
            owner = self.provision()
            self.assertEqual(len(self.loaded), 4)
            rows = owner.get("preflight")
            self.assertEqual(rows["images"]["previous"]["binary"], sha256(self.public.program))
            self.assertEqual(rows["capacity"]["disks"]["root"]["free"], 10000000*1024)
            self.assertEqual(rows["capacity"]["disks"]["data"]["free"], 22000000*1024)
            self.assertEqual(owner.get("negative-control")["blocked_after"], 8)
            client = self.root / "field" / ("docker-" + self.order[7:]) / "config.json"
            self.assertEqual(decode(store.read(client))["currentContext"], self.vm.context)
            close, machine, candidate = self.closing()
            preparation.retire(self.ctx, close, machine, rows["inventory"], candidate)
            close.finish()
            check = self.begin("inspect-close")
            self.assertEqual(preparation.closed(self.ctx, check, candidate), rows["inventory"])
            self.assertTrue((self.ctx.intake / "probe/helper.oci").exists())
            self.assertEqual(sum(cmd[-1] == profile.NEGATIVE for _, cmd in self.commands), 1)
            self.assertEqual([cmd[0] for program, cmd in self.commands
                              if program == "colima" and cmd[0] not in ("list", "ssh")], ["start", "stop", "delete"])

    def test_egress_failure_keeps_owned_machine_without_any_workloads(self):
        self.blocked = b"8 8\n"
        with self.processes(), self.assertRaisesRegex(Blocked, "unconfirmed-guest-egress"):
            self.provision()
        self.assertEqual(self.vm_state, "Running")
        self.assertFalse(self.loaded)
        self.assertFalse(any(program == "docker" for program, _ in self.commands))
        self.assertTrue((self.created.path / "fence-intent").exists())
        self.assertEqual(self.created.get("negative-control"),
                         dict(policy=sha256(profile.NEGATIVE.encode()), blocked_before=8, blocked_after=8))

    def test_engine_name_and_selected_endpoint_cannot_drift(self):
        self.engine = "colima"
        with self.processes(), self.assertRaisesRegex(Blocked, "wrong-colima-engine"):
            self.provision()
        self.assertFalse(self.loaded)
        self.assertNotIn("machine", self.created.index)

    def test_uncertain_load_is_never_replayed_or_cleaned(self):
        self.fail_on = 2
        with self.processes(), self.assertRaisesRegex(Blocked, "isolated-command-unknown"):
            self.provision()
        self.assertEqual(len(self.loaded), 2)
        self.assertIn("import-probe", self.created.index)
        self.assertNotIn("loaded-probe", self.created.index)
        self.assertFalse(self.created.present())
        with self.assertRaisesRegex(Blocked, "isolated-original-required"):
            self.begin("provision")
        self.assertEqual(self.vm_state, "Running")

    def test_foreign_image_or_mismatched_owner_prevents_teardown(self):
        with self.processes():
            self.provision()
            final, machine, candidate = self.closing()
            self.loaded.append(sha("foreign"))
            with self.assertRaisesRegex(Blocked, "foreign-private-image"):
                preparation.retire(self.ctx, final, machine, {}, candidate)
            self.loaded.pop()
            (self.vm.root / "owner").write_bytes(wire(dict(order=sha("other"))))
            with self.assertRaisesRegex(Blocked, "wrong-private-profile-owner"):
                preparation.retire(self.ctx, final, machine, {}, candidate)
            self.assertEqual(self.vm_state, "Running")
            self.assertNotIn("profile-stop-intent", final.index)


class Port(ProcessBoundary, Base):
    def test_public_preflight_through_authorized_field_port_and_original(self):
        # Reuse only the synthetic issuer/request fixture, never a legacy test or a prepared site.
        import test_delivery_isolated_execution as example
        import test_delivery_isolated_field as ports
        caller = example.PublicPort()
        self.addCleanup(caller.doCleanups)

        def pins():
            import test_delivery_isolated_directory as demo
            candidate = self.config["bindings"]["candidate"]
            caller.config = dict(self.config, version=2, bindings=dict(candidate=candidate,
                red=candidate[1:2], promoted=demo.promoted(candidate)))
            previous = self.config["inputs"]["previous"]
            caller.old.update(commit=policy.RED["commit"], image=previous["child"], tag=policy.RED["version"],
                              configuration=sha256(preparation.recovery(caller.config, caller.local)))
            prefix = "ae-rehearsal/example-public-branch"
            caller.control.update(version=2, default=dict(ref="main", commit="8"*40), protection="public-exclusive",
                run="run_example", generation=1, workers=dict(implementation=dict(agent="codex")),
                branch=prefix+"/candidate", integration=prefix+"/integration",
                red=dict(case="name", step="query", index=previous["index"], defect=sha("independent-example")),
                budget=dict(workflow=sha("workflow"), workflow_id=12, runner="ubuntu-latest", additional_microusd=0))

        caller.pins = pins
        permit = policy.permit
        with patch.object(tempfile, "tempdir", str(self.root)):
            ports.JobCase.setUp(caller)
        with self.processes(), patch.object(policy, "permit", permit):
            api = caller.api
            self.assertTrue(api.validate(caller.config, caller.site, caller.control["field_actors"]))
            self.assertFalse(self.public.seen)
            job = caller.job()
            with self.assertRaisesRegex(Blocked, "wrong-isolated-approval"):
                api.perform(job._replace(approval=dict(job.approval, actor=sha("other"))))
            self.assertFalse(self.public.seen)
            receipt = api.perform(job)
            self.assertEqual(receipt["outcome"], "done", receipt["data"])
            self.assertEqual(ports.field_result(job, receipt)["data"]["baseline"], caller.subject)
            with patch.object(public_inputs, "response", side_effect=AssertionError("no retry")):
                self.assertEqual(api.original(job), receipt)
                self.assertEqual(api.verify(job), receipt)
                self.assertIsNone(api.wait(job, 1))
                with self.assertRaisesRegex(Blocked, "isolated-original-required"):
                    api.perform(job)
            self.assertFalse((caller.root / "field" / "vm").exists())
            self.assertFalse((caller.root / "field-inputs").exists())
            anchor = store.Facts(caller.root, job.accepted["request"]).load()
            arguments = dict(caller.early, preflight=anchor.terminal(receipt["data"]))
            next_job = caller.job("provision", arguments, until=receipt["data"]["observed_at"]+300)
            self.ctx = policy.Scope(next_job)
            self.vm = preparation.instance(self.ctx)
            self.base["helpers"] = anchor.get("materials")["helpers"]
            # Lose the result of the previous release import, after the four tools.
            self.fail_on = 5
            with patch.object(public_inputs, "response", side_effect=AssertionError("no reacquisition")):
                unknown = api.perform(next_job)
                self.assertEqual(unknown["outcome"], "unknown", unknown["data"])
                self.assertEqual(unknown["data"], dict(reason="isolated-command-unknown"))
                self.assertEqual(self.loaded[-1], caller.subject["image"])
                calls = len(self.commands)
                self.assertEqual(api.original(next_job), unknown)
                self.assertEqual(api.verify(next_job), unknown)
                with self.assertRaisesRegex(Blocked, "isolated-original-required"):
                    api.perform(next_job)
                self.assertEqual(len(self.commands), calls)
                self.assertEqual(self.vm_state, "Running")


class ReleaseCompatibility(unit.Offline):
    def test_frozen_wheel_requires_exact_archive_and_internal_distribution(self):
        public = Public()
        spec = public.sources["wheels"]["playwright"]
        url = public_inputs.PACKAGES + spec["path"]
        raw = public.files[url]
        with patch.object(public_inputs, "response", public.response), \
             patch.dict(public_inputs.IMAGE_PINS, public.pins), patch.dict(public_inputs.GO, public.sources["go"]):
            for changed in (raw[:-1], b"!" + raw[1:]):
                reader = public_inputs.Reader(temporary(self), capacity.MIB, int(time.time()) + 60)
                with patch.dict(public.files, {url: changed}), self.assertRaisesRegex(Blocked, "wrong-public-blob"):
                    reader.packages(public.locks, public.sources)
            wrong = zipped({"playwright-1.55.0.dist-info/METADATA": b"Name: playwright\r\nVersion: 1.54.0\r\n"})
            root = temporary(self)
            reader = public_inputs.Reader(root, capacity.MIB, int(time.time()) + 60)
            with patch.dict(public.files, {url: wrong}), patch.dict(spec, digest=sha256(wrong), size=len(wrong)):
                files = reader.packages(public.locks, public.sources)
                with self.assertRaisesRegex(Blocked, "wrong-wheel-project"):
                    materials.overlay(root / "overlay", "probe", capacity.MIB, root / "packages", files, verify=False)

    def test_missing_or_malformed_release_metadata_is_not_a_source(self):
        rows = {url: b"{}" for url in (public_inputs.PROBE_INDEX, *public_inputs.PYPI.values())}
        for bad in ({}, rows, dict(rows, other=b"{}"), {**rows, public_inputs.PROBE_INDEX: b"invalid"}):
            with self.assertRaisesRegex(Blocked, "wrong-public-metadata"):
                public_inputs.release_sources(bad)

    def test_qcow2_exact_release_format_length_and_both_checksums(self):
        data = Public().disk
        disk = temporary(self) / public_inputs.DISK_NAME
        store.put(disk, data)
        source = public_inputs.DISK
        self.assertIn("/abiosoft/colima-core/releases/download/v0.9.0-2/", source)
        self.assertEqual(public_inputs.DISK_SIZE, 363724800)
        self.assertTrue(source.endswith("arm64-docker.qcow2"))
        with patch.object(public_inputs, "DISK_SIZE", len(data)), \
             patch.object(public_inputs, "DISK_SHA256", sha256(data)), \
             patch.object(public_inputs, "DISK_SHA512", hashlib.sha512(data).hexdigest()):
            self.assertEqual(public_inputs.disk_evidence(disk, source)["virtual"], capacity.GIB)
            for other in (source.replace("github.com", "example.org"), source.replace("0.9.0-2", "0.10.4")):
                with self.assertRaisesRegex(Blocked, "wrong-colima-source"):
                    public_inputs.disk_evidence(disk, other)
            for key in ("DISK_SHA256", "DISK_SHA512"):
                with patch.object(public_inputs, key, "wrong"), self.assertRaisesRegex(Blocked, "wrong-colima-disk"):
                    public_inputs.disk_evidence(disk, source)
            for bad in (b"\x1f\x8b"+data[2:], data[:8]+b"\x01"+data[9:], data[:79]+b"\x04"+data[80:]):
                disk.write_bytes(bad)
                with self.assertRaisesRegex(Blocked, "wrong-colima-format"):
                    public_inputs.disk_evidence(disk, source)
            disk.write_bytes(data[:-1])
            with self.assertRaisesRegex(Blocked, "wrong-colima-size"):
                public_inputs.disk_evidence(disk, source)

    def test_only_pinned_version_flags_and_containerd_guest(self):
        clients = {k: sha(k) for k in (*profile.CLIENTS, *colima.PLUGINS)}
        calls = []

        def version(name, args, pin, *, extra):
            calls.append(name)
            self.assertEqual((args, pin, extra["HOME"]), (["--version"], clients[name], "/var/empty"))
            return versions[name] + b"\n"

        versions = dict(profile.CLIENTS)
        with patch.object(profile.platform, "machine", return_value="arm64"), \
             patch.object(profile.platform, "system", return_value="Darwin"), \
             patch.object(colima, "plugin_files"), patch.object(colima, "_command", side_effect=version):
            self.assertEqual(profile.checked_clients(clients), fingerprint(clients))
            for name in profile.CLIENTS:
                with patch.dict(versions, {name: b"another version"}), self.assertRaisesRegex(
                        Blocked, "wrong-profile-client-version"):
                    profile.checked_clients(clients)
        self.assertEqual(set(calls), set(profile.CLIENTS))
        engine = dict(ID="example", Name="colima-p1-example", Architecture="aarch64", OSType="linux",
                      DockerRootDir="/var/lib/docker", ServerVersion="28.4.0",
                      DriverStatus=[["driver-type", "io.containerd.snapshotter.v1"]])
        self.assertEqual(colima.engine_identity(engine, "arm64", engine["Name"])[1], "linux/arm64")
        for change in (dict(DriverStatus=[]), dict(ServerVersion="29.2.1"), dict(Name="colima")):
            with self.assertRaises(Blocked):
                colima.engine_identity(dict(engine, **change), "arm64", engine["Name"])

    @staticmethod
    def metadata():
        raw = {}
        inputs = Public().sources
        raw[public_inputs.PROBE_INDEX] = inputs["probe_index"].encode()
        index = decode(raw[public_inputs.PROBE_INDEX])
        manifest = index["manifests"][0]
        for key, url in public_inputs.PYPI.items():
            item = inputs["wheels"][key]
            wheel = dict(packagetype="bdist_wheel", yanked=False, filename=item["path"].split("/")[-1],
                         digests=dict(sha256=item["digest"][7:]), size=item["size"],
                         url=public_inputs.PACKAGES + item["path"])
            raw[url] = wire(dict(info=dict(name=key.replace("_", "-"), version=public_inputs.WHEELS[key]),
                                 urls=[wheel, dict(wheel, yanked=True)]))
        return raw, inputs, index, manifest

    def test_raw_mcr_and_six_pypi_releases_to_frozen_sources(self):
        raw, inputs, index, manifest = self.metadata()
        result = public_inputs.release_sources(raw)
        self.assertEqual(result["wheels"], inputs["wheels"])
        self.assertEqual(result["images"]["probe"], manifest["digest"])
        self.assertEqual(result["go"]["version"], "1.24.3")
        duplicate = dict(manifest, platform=dict(os="linux", architecture="amd64"))
        with patch.dict(raw, {public_inputs.PROBE_INDEX: wire(dict(index, manifests=[manifest, duplicate]))}), \
             self.assertRaisesRegex(Blocked, "ambiguous-probe-platform"):
            public_inputs.release_sources(raw)
        for bad in ([], [manifest, manifest], [dict(manifest, platform={"os": "linux", "architecture": "amd64"})]):
            with patch.dict(raw, {public_inputs.PROBE_INDEX: wire(dict(index, manifests=bad))}), \
                 self.assertRaisesRegex(Blocked, "wrong-probe-platform"):
                public_inputs.release_sources(raw)
        url = public_inputs.PYPI["psycopg_binary"]
        other = decode(raw[url])
        other["urls"][0]["url"] = other["urls"][0]["url"].replace("files.pythonhosted.org", "example.org")
        with patch.dict(raw, {url: wire(other)}), self.assertRaisesRegex(Blocked, "missing-compatible-wheel"):
            public_inputs.release_sources(raw)
        for key, original, replacement in (("playwright", "1.55.0", "1.54.0"), ("greenlet", "312", "311"),
                ("psycopg_binary", "3.2.10", "3.2.9"), ("psycopg_binary", "manylinux_2_17", "musllinux_1_2"),
                ("playwright", "aarch64", "x86_64"), ("pyee", "py3-none-any", "cp312-cp312-win_amd64")):
            spec = result["wheels"][key]
            with patch.dict(spec, path=spec["path"].replace(original, replacement)), \
                 self.assertRaisesRegex(Blocked, "wrong-probe-wheel"):
                public_inputs.validate_sources(result)
        for field, changes in (("go", dict(version="1.24.2")), ("go", dict(digest=sha("other"))),
                               ("images", dict(builder=sha("node-alpine")))):
            with patch.dict(result[field], changes), self.assertRaises(Blocked):
                public_inputs.validate_sources(result)

    def test_bind_engine_id_to_unique_listing_and_child_before_creation(self):
        s = dict(self.s, managed={})
        item = resources.resource(s, "probe")
        machine = SimpleNamespace(profile=True, images={})
        machine.inspect_image = lambda *args: colima.Colima.inspect_image(machine, *args)
        listed = [item.config]
        desc = dict(mediaType=artifact.MANIFEST, digest=item.manifest)

        def docker(*args):
            if args[:2] == ("image", "ls"):
                return b"".join((k + " <none> <none>\n").encode() for k in listed)
            self.assertEqual((args[:2], args[-1]), (("image", "inspect"), item.config))
            return b"".join(map(wire, (item.config, "linux", "arm64", 500, None, desc)))

        machine.docker = docker
        args = item.create_args(s, sha("request"), machine=machine)
        self.assertIn(item.config, args)
        pairs = [(item.manifest, item.config)]
        record = preparation.check_images(machine, pairs)
        self.assertEqual(record, dict(rows=[item.config + " <none> <none>"], descriptors={item.config: desc}))
        with self.assertRaisesRegex(Blocked, "foreign-private-image"):
            preparation.verify_images(dict(record, rows=[item.manifest + " <none> <none>"]), pairs)
        with self.assertRaisesRegex(Blocked, "wrong-isolated-local-image"):
            preparation.verify_images(record, [(item.manifest, sha("unrelated"))])
        machine.images.clear()
        with patch.dict(desc, digest=item.config), self.assertRaisesRegex(Blocked, "wrong-isolated-local-image"):
            item.create_args(s, sha("request"), machine=machine)
        listed.append(item.manifest)
        with self.assertRaisesRegex(Blocked, "ambiguous-local-image"):
            item.create_args(s, sha("request"), machine=machine)


class NativeProfile(ProcessBoundary, Base):
    def test_vz_conversion_reserve_and_virtual_disk_before_dependencies(self):
        vm = self.plan["vm"]
        budget = preparation.budget(self.limits, vm)
        self.assertEqual(budget["virtual"], 2 * (vm["root"] + vm["data"]) * capacity.GIB)
        oversized = vm["root"] * capacity.GIB + 1
        disk = self.public.disk
        self.public.disk = self.public.files[public_inputs.DISK] = disk[:24] + oversized.to_bytes(8, "big") + disk[32:]
        with self.processes(), self.assertRaisesRegex(Blocked, "insufficient-planned-disk"):
            self.intake()
        self.assertEqual(self.public.seen[-1], public_inputs.DISK)
        self.assertFalse(self.commands or self.vm.root.exists() or (self.ctx.intake / "packages").exists())

    def test_initial_settings_are_required_through_close(self):
        with self.processes():
            owner = self.provision()
            count = len(self.commands)
            with patch.dict(profile.CLIENTS, colima=b"other"), \
                 self.assertRaisesRegex(Blocked, "changed-private-profile-settings"):
                preparation.resume(self.ctx, owner)
            self.assertEqual(len(self.commands), count)
            close, machine, candidate = self.closing()
            inventory = owner.get("preflight")["inventory"]
            preparation.retire(self.ctx, close, machine, inventory, candidate)
            close.finish()
            check = self.begin("inspect-close")
            self.assertEqual(preparation.closed(self.ctx, check, candidate), inventory)
            self.assertEqual(len(close.get("owned-images")["images"]["rows"]), 6)
            with patch.dict(self.ctx.scope, image=sha("another")), \
                 self.assertRaisesRegex(Blocked, "wrong-isolated-local-image"):
                preparation.closed(self.ctx, check, candidate)
            self.assertIn("profile-settings", owner.index)
            self.assertEqual([cmd[0] for program, cmd in self.commands
                              if program == "colima" and cmd[0] not in ("list", "ssh")], ["start", "stop", "delete"])

    def test_private_template_plain_override_and_changed_settings(self):
        with self.processes():
            owner = self.provision()
            args, = [cmd for program, cmd in self.commands if program == "colima" and cmd[0] == "start"]
            self.assertFalse({"--mount=none", "--port-forwarder=none", "--template=false"} & set(args))
            self.assertIn("--template=true", args)
            path = self.vm.lima_home / "_config/override.yaml"
            plain = decode(store.read(path))
            self.assertIs(plain["plain"], True)
            self.assertEqual(plain["portForwards"], [dict(guestSocket="/var/run/docker.sock",
                             hostSocket=str(self.vm.socket), proto="tcp", static=True)])
            template = decode(store.read(self.vm.root / "c/_templates/default.yaml"))
            self.assertEqual(template, {"docker": {"features": {"containerd-snapshotter": True}}})
            before = len(self.commands)
            path.write_bytes(wire(dict(plain, plain=False)))
            with self.assertRaisesRegex(Blocked, "changed-private-profile-settings"):
                self.vm.assert_owner(owner.get("profile-created"))
            self.assertEqual(len(self.commands), before)

    def test_original_disk_owner_required_before_stop(self):
        with self.processes():
            owner = self.provision()
            final, machine, candidate = self.closing()
            (self.vm.data / "in_use_by").unlink()
            with self.assertRaisesRegex(Blocked, "wrong-private-disk-owner"):
                preparation.retire(self.ctx, final, machine, owner.get("preflight")["inventory"], candidate)
            self.assertNotIn("profile-stop-intent", final.index)
            self.assertEqual(self.vm_state, "Running")
