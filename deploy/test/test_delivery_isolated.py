"""Only offline values. Any attempt to use Docker, Colima, sockets or Git is a test error."""
import copy
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

from delivery_support import sha
from delivery.common import Blocked, canonical, decode, fingerprint, sha256
from isolated import actions, artifact, capacity, colima, evidence, matrix, policy, probe, resources, store
from isolated.browser import Traffic, permit_put


def subject(slot="candidate"):
    images = {k: dict(packed=100, unpacked=1000) for k in capacity.IMAGES}
    helpers = {k: dict(source=sha("local-" + k), config=sha(k)) for k in policy.HELPERS}
    name = "ae-private-example1"
    return dict(anchor=sha("order"), start=sha("start"), slot=slot, red="b"*40,
                commit=("b" if slot == "red" else "c")*40, tree="d"*40, repo=sha("checkout"), workspace=sha("root"),
                refs=dict(repository=sha("project"), default=sha("default"), default_head="2"*40, work=sha("work"),
                          integration=sha("integration"), base="e"*40, main="a"*40, protection="private-policy"),
                local=dict(runtime="colima", name=name, volume=name+"-data", network=name+"-net", data="synthetic"),
                platform="linux/arm64", clients=dict(docker=sha("docker"), colima=sha("colima")),
                helpers=helpers, limits=dict(capacity.FLOORS, images=images), engine=sha("engine"),
                backing=sha("backing"), adapter=policy.software(),
                executors={k: sha(k) for k in ("red", "candidate", "promoted")})


class Offline(unittest.TestCase):
    def setUp(self):
        for name in ("subprocess.Popen", "socket.socket", "isolated.colima._command"):
            block = patch(name, side_effect=AssertionError("offline only"))
            block.start()
            self.addCleanup(block.stop)
        self.s = subject()


class Budget(Offline):
    def setUp(self):
        super().setUp()
        self.limits = self.s["limits"]
        self.disks = {name: dict(device=device, free=100 * capacity.GIB) for device, name in enumerate(
            ["host", "root_backing", "data_backing", "root", "data", "containerd"])}
        self.disks["containerd"]["device"] = self.disks["data"]["device"]

    def test_each_actual_disk_stops_at_one_byte_short(self):
        result = capacity.evaluate(self.limits, self.disks)
        for name, extra in result["headroom"].items():
            disks = copy.deepcopy(self.disks)
            disks[name]["free"] -= extra
            self.assertEqual(capacity.evaluate(self.limits, disks)["headroom"][name], 0)
            disks[name]["free"] -= 1
            with self.assertRaisesRegex(Blocked, "insufficient-isolated-space") as error:
                capacity.evaluate(self.limits, disks)
            self.assertEqual(error.exception.details["capacity"]["headroom"][name], -1)

    def test_documented_peak_counts_every_slot_bulk_import_and_all_retained_data(self):
        mib = capacity.MIB
        sizes = ((2048, 6144), (120, 400), (48, 128), (900, 2400), (180, 180), (180, 180), (180, 180))
        images = {name: dict(packed=p*mib, unpacked=u*mib) for name, (p, u) in zip(capacity.IMAGES, sizes)}
        inputs = dict(source=128, build=4096, database=512, cache=128, browser=1024, evidence=512,
                      scratch=512, reserve=2048)
        limits = dict(images=images, **{k: v*mib for k, v in inputs.items()})
        result = capacity.evaluate(limits, self.disks)
        peak = result["peak"]
        self.assertEqual([peak[k] // mib for k in ("host", "root", "data")], [3231, 4711, 44607])
        self.assertEqual((result["host_including_vm"] + peak["reserve"]) // mib, 54597)
        self.disks["containerd"]["device"] = 9
        split = capacity.evaluate(limits, self.disks)
        self.assertEqual((split["host_including_vm"] - result["host_including_vm"]), peak["data"])

    def test_shared_guest_volume_and_host_backing_are_not_double_allocated(self):
        estimate = capacity.peak(self.limits)
        for disk in self.disks.values():
            disk["device"] = 1
        result = capacity.evaluate(self.limits, self.disks)
        self.assertEqual(result["host_including_vm"], sum(estimate[x] for x in ("host", "root", "data")))
        self.disks["data"]["free"] = estimate["data"] + estimate["reserve"]
        with self.assertRaisesRegex(Blocked, "space"):
            capacity.evaluate(self.limits, self.disks)

    def test_no_discount_for_cache_hit_or_missing_image(self):
        baseline = capacity.peak(self.limits)
        for name in capacity.IMAGES:
            sample = copy.deepcopy(self.limits)
            sample["images"][name]["unpacked"] += 11
            self.assertGreaterEqual(capacity.peak(sample)["data"] - baseline["data"], 22)
            del sample["images"][name]
            with self.assertRaises(Blocked):
                capacity.peak(sample)
        for value in (True, 0, -1, "1", None):
            with self.assertRaises(Blocked):
                capacity.peak(dict(self.limits, reserve=value))

    def test_guest_disk_records_are_mandatory(self):
        with patch("isolated.capacity.local_disk", return_value=self.disks["host"]), \
                patch("isolated.capacity.backing_identity", return_value=self.s["backing"]):
            paths = dict(root="root", data="data")
            disks = capacity.available(Path("."), b"1 50\n2 55\n2 55\n", paths, self.s["backing"])
            self.assertEqual(disks["data"], dict(device=2, free=55*1024))
            for raw in (b"", b"1 5\n2 4\n", b"1 1\n1 2\n3 ?\n", b"1 -5\n2 3\n2 3"):
                with self.assertRaises(Blocked):
                    capacity.available(Path("."), raw, paths, self.s["backing"])

    def test_disk_files_bind_real_volumes_and_do_not_follow_swaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            paths = dict(root=root / "root", data=root / "data")
            for path in paths.values():
                path.write_bytes(b"offline")
            pin = capacity.backing_identity(paths)
            disks = capacity.available(root, b"1 50\n2 55\n2 55\n", paths, pin)
            self.assertEqual(disks["data_backing"]["device"], paths["data"].stat().st_dev)
            with self.assertRaisesRegex(Blocked, "wrong-colima-backing"):
                capacity.available(root, b"1 50\n2 55\n2 55\n", dict(paths, root=paths["data"]), pin)
            alias = root / "alias"
            alias.symlink_to(paths["root"])
            with self.assertRaisesRegex(Blocked, "wrong-colima-backing"):
                capacity.backing_identity(dict(paths, root=alias))
            with self.assertRaises(Blocked):
                capacity.backing_identity(dict(root=root))


class Authority(Offline):
    def test_target_needs_no_candidate_no_created_branch_and_no_existing_project(self):
        target = policy.target(self.s)
        policy.check_target(target)
        for key in ("commit", "tree", "refs", "repo", "start", "slot"):
            self.assertNotIn(key, target)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            target["workspace"] = sha256(os.fsencode(root))
            with patch.object(colima.Colima, "preflight", return_value=dict(sample=1)), \
                    patch.object(colima.Colima, "docker", return_value=b"") as query:
                machine = colima.Colima(target, root)
                machine.vacant_projects(policy.SLOTS)
                for slot in policy.SLOTS:
                    self.assertIn(policy.project(dict(target, slot=slot)), query.call_args_list[0].args[-1])
                self.assertIn(target["local"]["volume"], query.call_args_list[1].args[-1])
                self.assertIn(target["local"]["network"], query.call_args_list[2].args[-1])
                query.return_value = b"occupied"
                with self.assertRaisesRegex(Blocked, "name-conflict"):
                    machine.vacant_projects(policy.SLOTS)
        self.assertEqual(len({policy.project(subject(k)) for k in policy.SLOTS}), 4)

    def test_native_colima_only(self):
        info = dict(ID="offline-only", Name="colima", OSType="linux", Architecture="aarch64",
                    DockerRootDir="/var/lib/docker")
        self.assertEqual(colima.engine_identity(info, "arm64"), (fingerprint(info), "linux/arm64"))
        for key, wrong in (("Name", "old"), ("Architecture", "amd64"), ("DockerRootDir", "/shared")):
            with self.assertRaisesRegex(Blocked, "colima"):
                colima.engine_identity(dict(info, **{key: wrong}), "arm64")

    def test_helpers_are_preapproved_single_platform_digests(self):
        pin = self.s["helpers"]["probe"]
        info = dict(Id=pin["config"], Descriptor=dict(digest=pin["source"], mediaType=artifact.MANIFEST), Os="linux",
                    Architecture="arm64", Size=450)
        info["Config.Volumes"] = {}
        colima.helper_image("probe", info, self.s)
        for key, wrong in (("Id", "latest"), ("Descriptor", {"digest": sha("unapproved")}),
                           ("Descriptor", dict(digest=pin["source"], mediaType=artifact.INDEX)),
                           ("Architecture", "amd64"), ("Config.Volumes", {"/shared": {}}), ("Size", 1001)):
            with self.assertRaises(Blocked):
                colima.helper_image("probe", dict(info, **{key: wrong}), self.s)


class OCI(Offline):
    def setUp(self):
        super().setUp()
        self.spec = policy.build_spec(self.s)
        self.elf = b"\x7fELF\x02\x01" + b"a"*12 + b"\xb7\x00" + b"b"*80
        self.raw = artifact.package(self.spec, self.elf)

    def test_one_immutable_artifact_through_promotion(self):
        self.assertEqual(policy.build_spec(subject("promoted")), self.spec)
        with self.assertRaisesRegex(Blocked, "no-build"):
            policy.build_spec(subject("red"))
        inspected = artifact.inspect_archive(self.spec, self.raw, self.elf)
        result = inspected["artifact"]
        self.assertEqual(result["commit"], self.s["commit"])
        self.assertEqual(result["tree"], self.s["tree"])
        self.assertEqual(inspected["archive"], sha256(self.raw))
        files = artifact.unpack(self.raw, 6, capacity.MIB)
        self.assertIsNone(decode(files["manifest.json"])[0]["RepoTags"])
        self.assertEqual(sha256(files["index.json"]), result["index"])
        child, = decode(files["index.json"])["manifests"]
        self.assertEqual(child["digest"], result["images"]["linux/arm64"])
        image = decode(files[artifact.blob_name(child)])
        self.assertEqual(image["config"]["digest"], inspected["config"])
        self.assertEqual(len({result["build"], result["index"], child["digest"], inspected["config"],
                              inspected["archive"], inspected["binary"]}), 6)
        for row in (child, image["config"], *image["layers"]):
            raw = files[artifact.blob_name(row)]
            self.assertEqual((len(raw), sha256(raw)), (row["size"], row["digest"]))

    def test_refuse_wrong_archive_child_version_and_extra_files(self):
        self.assertEqual(artifact.binary(artifact.pack({"ae": self.elf}), self.spec), self.elf)
        for key, value in (("tree", "e"*40), ("version", "other"), ("platform", "linux/amd64")):
            with self.assertRaises(Blocked):
                artifact.inspect_archive(dict(self.spec, **{key: value}), self.raw, self.elf)
        for wrong in (self.raw[:-1], self.raw + b"x", self.raw.replace(b"/ae", b"/zz")):
            with self.assertRaises(Blocked):
                artifact.inspect_archive(self.spec, wrong, self.elf)
        for files in ({"ae": self.elf, "extra": b"1"}, {"../ae": self.elf}, {"ae": b"text"}):
            with self.assertRaises(Blocked):
                artifact.binary(artifact.pack(files), self.spec)

    def test_runtime_health_is_not_just_http_200(self):
        version = dict(commit=self.spec["commit"], version=self.spec["version"])
        health = dict(live=dict(http=200, version=version, status="live"),
                      ready=dict(http=200, version=version, status="ready",
                                 checks=[dict(name=x, status="up") for x in ("database", "redis", "relay")]))
        actions.validate_health(health, self.spec)
        for key, value in (("status", "degraded"), ("http", 204), ("checks", []),
                           ("version", dict(version, commit="a"*40))):
            with self.assertRaises(Blocked):
                actions.validate_health(dict(health, ready=dict(health["ready"], **{key: value})), self.spec)

    def test_local_store_must_read_back_the_exact_index_or_the_verified_child(self):
        proof = artifact.inspect_archive(self.spec, self.raw, self.elf)
        index = proof["artifact"]["index"]
        child = proof["artifact"]["images"][self.s["platform"]]
        info = {"Id": proof["config"], "Os": "linux", "Architecture": "arm64", "Config.Volumes": None}
        for media, anchor in ((artifact.INDEX, index), (artifact.MANIFEST, child)):
            info["Descriptor"] = dict(mediaType=media, digest=anchor)
            self.assertEqual(colima.application_image(info, self.s, proof)["image"], child)
        for change in (dict(Id=child), dict(Architecture="amd64"), {"Config.Volumes": {"/data": {}}},
                       dict(Descriptor=dict(mediaType=artifact.MANIFEST, digest=index)),
                       dict(Descriptor=dict(mediaType=artifact.INDEX, digest=sha("old")))):
            with self.assertRaisesRegex(Blocked, "local-image"):
                colima.application_image(dict(info, **change), self.s, proof)


def observed_container(s, item, origin):
    cfg = dict(NetworkMode=item.network, Privileged=False, ReadonlyRootfs=item.role != "builder",
               PidsLimit=512, NanoCpus=2_000_000_000, Memory=item.memory(s), MemorySwap=item.memory(s),
               IpcMode="private", PidMode="", UTSMode="", CapDrop=["ALL"], RestartPolicy=dict(Name="no"),
               LogConfig=dict(Type="none"), SecurityOpt=["no-new-privileges"], Tmpfs={"/tmp": "rw"})
    mounts = []
    if item.role in resources.VOLUMES:
        cfg["Mounts"] = [dict(Type="volume", Source=policy.volume_name(s, item.role),
                              Target=resources.VOLUMES[item.role])]
        mounts.append(dict(Type="volume", Destination=resources.VOLUMES[item.role], Name=policy.volume_name(s, item.role),
                           Driver="local", RW=True))
    if item.role == "probe":
        cfg["Tmpfs"]["/run/receipts"] = "rw"
    elif item.role == "postgres":
        cfg["Tmpfs"]["/var/run/postgresql"] = "rw"
    return {
        "Id": "f"*64, "Name": "/" + policy.container_name(s, item.role), "Image": item.config,
        "ImageManifestDescriptor": dict(digest=item.manifest, mediaType=artifact.MANIFEST),
        "Config.Labels": resources.stamp(s, item.role, origin),
        "Config.User": resources.USERS[item.role], "Config.Entrypoint": [item.command[0]],
        "Config.Cmd": list(item.command[1:]), "Config.Healthcheck": {"Test": ["NONE"]},
        "HostConfig": cfg, "Mounts": mounts, "NetworkSettings.Networks": {}, "NetworkSettings.Ports": {},
        "State.Status": "running", "RestartCount": 0, "State.StartedAt": "example", "State.ExitCode": 0,
    }


class Isolation(Offline):
    def setUp(self):
        super().setUp()
        self.origin = sha("provision")
        self.proof = dict(config=sha("config"), artifact=dict(images={"linux/arm64": sha("child")}))
        self.item = resources.resource(self.s, "app", holder="b"*64, verified=self.proof)
        self.info = observed_container(self.s, self.item, self.origin)

    def test_prestart_and_running_ids_for_every_role(self):
        for role in (*resources.ROLES, "builder"):
            holder = None if role in ("probe", "builder") else "b"*64
            item = resources.resource(self.s, role, holder=holder, verified=self.proof)
            args = item.create_args(self.s, self.origin)
            self.assertIn("--pull=never", args)
            self.assertEqual(args[args.index("--network")+1], "container:" + holder if holder else "none")
            for forbidden in ("--privileged", "--volume", "--publish", "--env-file",
                              "--restart=always", "--network=host", "--rm", "--pid=host"):
                self.assertNotIn(forbidden, args)
            self.assertEqual(args[args.index("--entrypoint")+2], item.config)
            for status in ("created", "running"):
                info = observed_container(self.s, item, self.origin)
                info["State.Status"] = status
                volume = item.check(self.s, self.origin, info, status)
                self.assertEqual(volume, policy.volume_name(self.s, role) if role in resources.VOLUMES else None)
                self.assertEqual("--mount" in args, role in resources.VOLUMES)

    def reject(self, info):
        with self.assertRaises(Blocked):
            self.item.check(self.s, self.origin, info, "running")

    def test_private_namespace_is_not_just_a_project_or_internal_bridge(self):
        for k, v in dict(NetworkMode="bridge", Privileged=True, IpcMode="host", PidMode="host",
                         UTSMode="host", CapAdd=["NET_ADMIN"], Binds=["host:/tmp"], Devices=["device"],
                         Mounts=[{"Type": "bind"}], SecurityOpt=[], ExtraHosts=["host"], Tmpfs={},
                         RestartPolicy=dict(Name="always"), VolumesFrom=["old"], ReadonlyRootfs=False,
                         PortBindings={"8081": [{}]}, PublishAllPorts=True).items():
            self.reject(dict(self.info, HostConfig=dict(self.info["HostConfig"], **{k: v})))
        for mode in ("container:" + "a"*64, "internal", "host"):
            self.reject(dict(self.info, HostConfig=dict(self.info["HostConfig"], NetworkMode=mode)))
        for key, val in (("ImageManifestDescriptor", {"digest": sha("earlier")}),
                         ("ImageManifestDescriptor", dict(digest=self.item.manifest, mediaType=artifact.INDEX)),
                         ("Image", sha("copied-labels")), ("Name", "/old"), ("Mounts", [{"Type": "bind"}]),
                         ("Config.Labels", resources.stamp(self.s, "app", sha("different-request"))),
                         ("NetworkSettings.Networks", {"old": {}}), ("NetworkSettings.Ports", {"80": [{}]}),
                         ("RestartCount", 1), ("Config.Cmd", ["arbitrary"]), ("Config.User", "root")):
            self.reject(dict(self.info, **{key: val}))

    def test_cache_namespace_fits_the_server_and_is_distinct_per_order_and_slot(self):
        names = {resources.cache_namespace(subject(slot)) for slot in policy.SLOTS}
        names.add(resources.cache_namespace(dict(self.s, anchor=self.s["anchor"][:-1] + "0")))
        names.add(resources.cache_namespace(dict(self.s, anchor=self.s["anchor"][:-1] + "1")))
        self.assertGreaterEqual(len(names), 4)
        for name in names:
            self.assertRegex(name, r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
        self.assertIn("AE_REDIS_NAMESPACE=" + resources.cache_namespace(self.s), self.item.environment)

    def test_named_volume_must_be_local_and_exclusively_owned(self):
        with tempfile.TemporaryDirectory() as path:
            self.s["workspace"] = sha256(os.fsencode(Path(path).resolve()))
            machine = colima.Colima(self.s, Path(path).resolve())
            name, cid = policy.volume_name(self.s, "postgres"), "a"*64
            labels = resources.stamp(self.s, "postgres", self.origin)
            values = [name, "local", "local", None, labels]
            fmt = lambda row: b"\n".join(canonical(item) for item in row)
            with patch.object(machine, "docker", side_effect=[fmt(values), cid.encode()]):
                self.assertEqual(machine.volume(name, labels, cid), name)
            for records, owners in ((values, cid + "\n" + "c"*64), (values, ""), (values[:3]+[{}, {}], cid),
                                    ([name, "external", *values[2:]], cid), (values[:3]+[{"bind":"old"}, {}], cid)):
                with patch.object(machine, "docker", side_effect=[fmt(records), owners.encode()]):
                    with self.assertRaises(Blocked):
                        machine.volume(name, labels, cid)

    def test_collisions_do_not_reuse_existing_instances(self):
        with tempfile.TemporaryDirectory() as path:
            self.s["workspace"] = sha256(os.fsencode(Path(path).resolve()))
            machine = colima.Colima(self.s, Path(path).resolve())
            with patch.object(machine, "docker", return_value=b"existing\n") as listing:
                with self.assertRaisesRegex(Blocked, "name-conflict"):
                    machine.vacant(policy.project(self.s) + "-app")
                self.assertEqual(listing.call_count, 1)
                self.assertEqual(listing.call_args.args[:2], ("container", "ls"))


def claim(s, name="api.name", mode="read", **options):
    bindings = [dict(case="check", step="sample", probe=name, **options)]
    token = sha("claim")
    task = dict(case="check", step="sample", mode=mode, token=token, instance=policy.project(s),
                assignment=sha("assignment"), executor=fingerprint(dict(adapter=s["adapter"], slot=s["slot"], bindings=bindings)))
    s["executors"][s["slot"]] = task["executor"]
    return task, bindings


class Execution(Offline):
    def test_hard_red_and_promoted_write_ban(self):
        for slot in ("red", "promoted"):
            for probe in ("browser.save", "browser.source"):
                s = subject(slot)
                with self.assertRaisesRegex(Blocked, "read-only-isolated-slot"):
                    actions.select_probe(s, *claim(s, probe, "write"))
        for probe in ("browser.save", "browser.source", "arbitrary script"):
            with self.assertRaises(Blocked):
                actions.select_probe(self.s, *claim(self.s, probe))

    def test_no_oracle_or_arbitrary_endpoint(self):
        task, bindings = claim(self.s)
        self.assertEqual(actions.select_probe(self.s, task, bindings), ("api.name", {}))
        forged = [dict(bindings[0], probe="api.external")]
        rewrite = dict(task, executor=fingerprint(dict(adapter=self.s["adapter"], bindings=forged)))
        with self.assertRaisesRegex(Blocked, "claim"):
            actions.select_probe(self.s, rewrite, forged)
        for wrong in (dict(task, expect=200), dict(task, actual=200), dict(task, executor=sha("substitute")),
                      dict(task, command="other"), dict(task, mode="write"), dict(task, instance="other")):
            with self.assertRaises(Blocked):
                actions.select_probe(self.s, wrong, bindings)
        with self.assertRaises(Blocked):
            actions.select_probe(self.s, *claim(self.s, parameters=dict(url="example.invalid")))

    def test_only_explicit_replace_all_preserving_the_prior_row(self):
        before = [["dept-0001", "Area 1 / Department 0001", 1, True]]
        choice = ["dept-0101", "Area 1 / Department 0101", 1, True]
        keys = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        payload = dict(mode="replace_all", items=[dict(zip(keys, row)) for row in [*before, choice]])
        self.assertTrue(permit_put(payload, before, choice))
        for bad in (dict(payload, mode="replace"), dict(payload, items=payload["items"][:1]),
                    dict(payload, extra=True), dict(payload, items=[*payload["items"], payload["items"][1]]),
                    dict(payload, items=[payload["items"][0], dict(payload["items"][1], approver_user_id=True)])):
            self.assertFalse(permit_put(bad, before, choice))


class FrozenProbes(Offline):
    def params(self):
        return dict(surface="approval", race="search", width=390, group="example", order=[1, 0],
                    abort=None, states=["issued", "release-1", "release-0", "settled"])

    def test_mapping_scales_without_running_or_claiming_coverage(self):
        # Synthetic cardinalities only. No reuse of a business oracle or prior measurements.
        plan = []
        for n in range(180):
            args = self.params()
            args["group"] = "example-" + str(n)
            if n < 18:
                args["states"].pop()
            plan.append(dict(case=args["group"], step="observe", probe="browser.race", parameters=args))
        for n in range(30):
            plan.append(dict(case="check", step=str(n), probe="api.name"))
        for name in matrix.FOCUS:
            plan.append(dict(case="focus", step=name, probe="browser.focus",
                             parameters=dict(control=name, width=390, surface="users")))
        data = matrix.inventory(plan)
        self.assertEqual((data["groups"], data["states"], data["injections"]), (180, 702, 0))
        self.assertEqual((data["checkpoints"], data["steps"]), (210, 216))
        plan.append(dict(case="fault", step="one", probe="browser.race",
                         parameters=dict(self.params(), abort=0)))
        extra = matrix.inventory(plan)
        self.assertEqual((extra["groups"], extra["states"], extra["checkpoints"]), (180, 702, 210))
        self.assertEqual((extra["injections"], extra["injected_states"], extra["steps"]), (1, 4, 217))
        self.assertEqual(len(set(data["focus"])), 6)
        self.assertNotIn("passed", data)
        self.assertNotIn("verdict", data)

    def test_response_release_is_a_permutation_of_real_requests(self):
        params = self.params()
        for k, bad in (("order", [0, 0]), ("order", [0, True]), ("order", [3, 0]), ("order", [1]),
                       ("states", ["issued", "issued"]), ("states", ["release-7"]), ("abort", True),
                       ("abort", 3), ("width", 50), ("surface", "url"), ("race", "cold"),
                       ("command", "anything"), ("answer", "yes")):
            with self.assertRaises(Blocked):
                matrix.parameters("browser.race", dict(params, **{k: bad}))
        for name in matrix.RACES:
            surface = "users" if name == "cold" else "approval"
            valid = dict(params, surface=surface, race=name, abort=2, order=[1, 2, 0])
            self.assertEqual(matrix.parameters("browser.race", valid), valid)

    def test_no_duplicate_frozen_writes_or_group_identifiers(self):
        for name, opts in (("browser.save", {}), ("browser.source", {}), ("browser.race", self.params())):
            with self.assertRaises(Blocked):
                matrix.program([dict(case=k, step="one", probe=name, parameters=opts) for k in ("a", "b")])

    def test_no_forged_state_or_arbitrary_html_is_accepted_as_a_claim(self):
        args = self.params()
        task, bindings = claim(self.s, name="browser.race", parameters=args)
        self.assertEqual(actions.select_probe(self.s, task, bindings), ("browser.race", args))
        bindings[0]["parameters"]["abort"] = 0
        with self.assertRaisesRegex(Blocked, "wrong-isolated-claim"):
            actions.select_probe(self.s, task, bindings)
        for name in ("browser.html", "browser.run", "api.login", "api.put", "browser.file"):
            with self.assertRaises(Blocked):
                actions.select_probe(self.s, *claim(self.s, name))


class BrowserTraffic(Offline, unittest.IsolatedAsyncioTestCase):
    """Drive the fixed routing policy alone. No Playwright, network or browser."""
    def setUp(self):
        super().setUp()
        before = [["dept-0001", "Area 1 / Department 0001", 1, True]]
        choice = [probe.TARGET, "Area 1 / Department 0101", 1, True]
        keys = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        payload = dict(mode="replace_all", items=[dict(zip(keys, row)) for row in [*before, choice]])
        self.request = Mock(url=probe.ORIGIN + probe.CONFIGS, method="PUT",
                            post_data_json=payload, post_data=canonical(payload).decode())
        self.response = Mock(status=200, url=self.request.url, body=AsyncMock(return_value=b"{}"))
        self.route = Mock(request=self.request, fetch=AsyncMock(return_value=self.response),
                          abort=AsyncMock(), fulfill=AsyncMock(), continue_=AsyncMock())
        self.traffic = Traffic(probe, "browser.save", dict(source=1, rows=before), {})
        self.traffic.pre_save = 1
        self.traffic.replies[1] = dict(status=200, source=1, rows=before)
        self.traffic.source_ready.set()
        self.traffic.saving = True
        self.traffic.choice = choice
        self.traffic.clicks = Mock(evaluate=AsyncMock(return_value=1))
        authorization = patch("isolated.probe.authorize_put")
        authorization.start()
        self.addCleanup(authorization.stop)
        guard = patch.dict(os.environ, {"AE_ISOLATED_SLOT": "candidate"})
        guard.start()
        self.addCleanup(guard.stop)

    async def test_only_one_real_unchanged_write_without_redirect_or_retry(self):
        await self.traffic.route(self.route)
        await self.traffic.route(self.route)
        self.route.fetch.assert_awaited_once_with(max_redirects=0, max_retries=0, timeout=8000)
        self.route.fulfill.assert_awaited_once_with(response=self.response)
        self.route.continue_.assert_not_awaited()
        self.route.abort.assert_awaited_once()

    async def test_red_and_every_other_probe_deny_the_write_even_if_click_state_is_set(self):
        for slot, name in (("red", "browser.save"), ("promoted", "browser.save"),
                           ("candidate", "browser.source"), ("candidate", "browser.page")):
            self.traffic.command = name
            with patch.dict(os.environ, {"AE_ISOLATED_SLOT": slot}):
                await self.traffic.route(self.route)
        self.route.fetch.assert_not_awaited()
        self.route.continue_.assert_not_awaited()
        self.assertEqual(self.route.abort.await_count, 4)

    async def test_untrusted_click_or_nonlocal_url_causes_no_write(self):
        self.request.url = "http://example.invalid" + probe.CONFIGS
        await self.traffic.route(self.route)
        self.request.url = probe.ORIGIN + probe.CONFIGS
        self.traffic.clicks.evaluate.return_value = 0
        await self.traffic.route(self.route)
        self.assertEqual(self.traffic.blocked, ["non-local", "unattributed-write"])
        self.route.fetch.assert_not_awaited()
        self.route.continue_.assert_not_awaited()

    async def test_timeout_consumes_the_only_send(self):
        self.route.fetch.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            await self.traffic.route(self.route)
        await self.traffic.route(self.route)
        self.route.fetch.assert_awaited_once()
        self.route.abort.assert_awaited_once()
        self.route.fulfill.assert_not_awaited()

    async def test_redirect_body_is_never_given_to_the_browser(self):
        self.response.status = 307
        await self.traffic.route(self.route)
        self.route.fetch.assert_awaited_once()
        self.route.abort.assert_awaited_once()
        self.route.fulfill.assert_not_awaited()

    async def test_changed_write_target_is_never_read_released_or_retried(self):
        self.response.url = probe.ORIGIN + probe.OPTIONS
        with self.assertRaisesRegex(RuntimeError, "unattributed-upstream"):
            await self.traffic.route(self.route)
        self.route.fetch.assert_awaited_once()
        self.route.abort.assert_awaited_once()
        self.response.body.assert_not_awaited()
        self.route.fulfill.assert_not_awaited()


class Receipts(Offline):
    def setUp(self):
        super().setUp()
        self.key = "d"*64
        self.result = dict(vector=dict(blocked=[], responses=[]), trace=[])

    def packet(self, name, events, *, dataset=""):
        rows = [dict(event="begin", key=self.key, probe=name, dataset=dataset), *events]
        rows.append(dict(event="end", result=fingerprint(self.result),
                         first_error=next((n for n, e in enumerate(rows, 1) if e["event"] == "error"), None)))
        return b"".join(canonical(dict(row, seq=i, us=i)) + b"\n" for i, row in enumerate(rows, 1))

    def api(self, *, browser=False):
        events = []
        if browser:
            events += [dict(event="service", method="GET", channel="relay", path="/health"),
                       dict(event="response", request=2, status=200,
                            **probe.body_fact("/health", b'{"code": 0, "data": null}'))]
        for path in (probe.ME, probe.OPTIONS):
            events += [dict(event="service", method="GET", channel="api", path=path),
                       dict(event="response", request=len(events)+2, status=200,
                            **({} if path == probe.ME else probe.body_fact(path, b"{}")))]
        return events

    def opening(self):
        events = self.api(browser=True) + [dict(event="navigate", path="/settings?section=organization-login")]
        for path in ("/settings", "/assets/example.js"):
            rid = len(events) + 2
            events.extend([dict(event="service", method="GET", channel="browser", path=path, query=""),
                           dict(event="response", request=rid, status=200, channel="browser", path=path),
                           dict(event="asset", request=rid, path=path, size=5, sha=sha(path))])
        return events

    def direct_read(self, label=probe.NAME):
        events = self.api()[:2]
        params = dict(page=1, page_size=20, q=label)
        value = dict(total=2, items=[], selected=None, page=1, page_size=20)
        source = dict(current_directory_source_id=1, items=[])
        query = probe.OPTIONS + "?" + probe.urlencode(params)
        for path, data in ((probe.CONFIGS, source), (query, value), (probe.CONFIGS, source)):
            rid = len(events) + 2
            events.append(dict(event="service", method="GET", channel="api", path=path))
            events.append(dict(event="response", request=rid, status=200,
                               **probe.body_fact(path, canonical(dict(data=data)))))
        self.result["vector"] = dict(params=params, status=200, result=value, unchanged=True)
        return events

    def test_missing_or_truncated_trace_does_not_prove_a_real_read(self):
        name = "api.name"
        events = self.direct_read()
        raw = self.packet(name, events)
        self.assertEqual(evidence.check_capture(raw, self.key, name, {}, self.result)["direct"], 4)
        for bad in (b"", raw[:-1], self.packet(name, []), self.packet(name, events[:-1]),
                    raw.replace(b'"size":', b'"size":1'), raw.replace(b'"seq":4', b'"seq":2'),
                    raw.replace(b'"request":4', b'"request":8')):
            with self.assertRaises(Blocked):
                evidence.check_capture(bad, self.key, name, {}, self.result)
        with self.assertRaises(Blocked):
            evidence.check_capture(raw, self.key, name, {}, dict(self.result, vector=dict(passed=True)))
        # Even an internally consistent end hash cannot replace a measurement.
        for vector in (dict(passed=True), dict(self.result["vector"], status=204),
                       dict(self.result["vector"], result={"items": []})):
            self.result["vector"] = vector
            with self.assertRaisesRegex(Blocked, "unverified-api-observation"):
                evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)

    def test_api_boundaries_include_failures_and_reject_tail_data(self):
        name = "api.name"
        events = self.direct_read()
        valid = self.packet(name, events)
        header, *_, trailer = map(decode, valid.splitlines())
        for bad in (valid[:-3], valid + b"{", valid + valid, valid + canonical(trailer) + b"\n",
                    self.packet(name, [*events, header]), self.packet(name, [*events, trailer]),
                    self.packet(name, [*events, dict(event="wait", point="complete")]),
                    self.packet(name, [*events, dict(event="identity", role="admin")])):
            with self.assertRaises(Blocked):
                evidence.check_capture(bad, self.key, name, {}, self.result)
        self.result = dict(trace=[], vector={}, failure="timeout")
        partial = [*events[:-1], dict(event="error", failure="timeout")]
        counts = evidence.check_capture(self.packet(name, partial), self.key, name, {}, self.result)
        self.assertEqual((counts["checkpoints"], counts["unconfirmed"]), (0, 1))
        for marker in (header, dict(header, key="e"*64), trailer):
            with self.assertRaisesRegex(Blocked, "wrong-isolated-frame"):
                evidence.check_capture(self.packet(name, [*partial, marker]), self.key, name, {}, self.result)

    def test_login_failure_cannot_carry_another_request(self):
        self.result = dict(trace=[], vector={}, failure="unavailable")
        name = "setup-login"
        rows = [dict(event="login-intent", role="admin"), dict(event="error", failure="unavailable")]
        counts = evidence.check_capture(self.packet(name, rows), self.key, name, {}, self.result)
        self.assertEqual((counts["checkpoints"], counts["first_error"]), (0, 3))
        for event in (dict(event="begin", key=self.key, probe=name),
                      dict(event="end", first_error=3, result=fingerprint(self.result)),
                      dict(event="navigate", path="/admin/users")):
            with self.assertRaisesRegex(Blocked, "wrong-isolated-frame"):
                evidence.check_capture(self.packet(name, [*rows, event]), self.key, name, {}, self.result)

    def test_permission_status_and_first_error_belong_to_the_synchronous_read(self):
        name = "api.deny"
        self.result["vector"] = {}
        events = self.api()[:2]
        for path, status in ((probe.OPTIONS, 403), (probe.CONFIGS, 403), (probe.CANDIDATES, 200)):
            rid = len(events) + 2
            events.extend([dict(event="service", channel="api", path=path, method="GET"),
                           dict(event="response", request=rid, status=status, **probe.body_fact(path, b"{}"))])
            if status >= 400:
                events.append(dict(event="error", request=rid, status=status))
            self.result["vector"][path] = status

        def check():
            return evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)

        # An unexpected permission grant is still evidence for the independent oracle.
        self.assertEqual(check()["error"], 2)
        for row, change in ((events[1], dict(status=204)), (events[4], dict(request=7)),
                            (events[4], dict(status=500)), (events[4], dict(event="response")),
                            (events[3], dict(status=700)), (events[3], dict(channel="controlled"))):
            with patch.dict(row, change), self.assertRaises(Blocked):
                check()
        events[3], events[4] = events[4], events[3]
        with self.assertRaisesRegex(Blocked, "wrong-direct-response"):
            check()

    def test_real_requests_cannot_be_conflated_with_delayed_or_injected_replies(self):
        name = "browser.race"
        params = dict(order=[1, 0], abort=0, group="group", race="search", states=["issued"],
                      surface="approval", width=390)
        self.result["vector"].update(group="group", fault=0, states={"issued": {"count": 0}})
        payload = probe.body_fact(probe.OPTIONS, b"{}")
        events = self.opening()
        events.append(dict(event="state", point="open", state={}))
        held = []
        for index in (0, 1):
            held.append(len(events) + 2)
            events.extend([dict(event="service", method="GET", channel="browser", path=probe.OPTIONS),
                           dict(event="wait", point="ready", index=index),
                           dict(event="upstream", request=held[index], index=index, status=200, **payload),
                           dict(event="resume", point="ready", index=index),
                           dict(event="state", point="pending-" + str(index), state={})])
        first, second = held
        events += [
            dict(event="state", point="issued", state={"count": 0}),
            dict(event="wait", point="done", index=1),
            dict(event="release", index=1, request=second, sha=payload["sha"]),
            dict(event="response", request=second, status=200, channel="controlled", path=probe.OPTIONS),
            dict(event="body", request=second, **payload),
            dict(event="delivery", index=1, request=second, failed=False),
            dict(event="resume", point="done", index=1),
            dict(event="wait", point="render"), dict(event="resume", point="render"),
            dict(event="state", point="release-1", state={}),
            dict(event="wait", point="done", index=0),
            dict(event="injection", index=0, request=first, fault="abort-after-read"),
            dict(event="error", request=first, failure="network"),
            dict(event="delivery", index=0, request=first, failed=True),
            dict(event="resume", point="done", index=0),
            dict(event="wait", point="render"), dict(event="resume", point="render"),
            dict(event="state", point="release-0", state={}),
            dict(event="wait", point="settle"), dict(event="resume", point="settle"),
            dict(event="state", point="settled", state={}),
        ]
        raw = self.packet(name, events)
        counts = evidence.check_capture(raw, self.key, name, params, self.result)
        self.assertEqual([counts[k] for k in ("browser", "direct", "release", "injection", "error")],
                         [4, 2, 1, 1, 1])
        for wrong in (dict(params, order=[0, 1]), dict(params, abort=None), dict(params, group="other")):
            with self.assertRaises(Blocked):
                evidence.check_capture(raw, self.key, name, wrong, self.result)
        swapped = copy.deepcopy(events)
        for row in swapped:
            if row.get("request") in (first, second):
                row["request"] = second if row["request"] == first else first
        with self.assertRaisesRegex(Blocked, "orphan-probe-response"):
            evidence.check_capture(self.packet(name, swapped), self.key, name, params, self.result)
        swapped = [dict(e, index=1-e["index"]) if "index" in e else e for e in events]
        with self.assertRaisesRegex(Blocked, "incomplete-isolated-race"):
            evidence.check_capture(self.packet(name, swapped), self.key, name, params, self.result)
        next(row for row in events if row["event"] == "body").update(probe.body_fact(probe.OPTIONS, b"changed"))
        with self.assertRaises(Blocked):
            evidence.check_capture(self.packet(name, events), self.key, name, params, self.result)

    def test_delayed_response_is_real_and_must_follow_another_completed_request(self):
        name = "browser.reorder"
        payload = probe.body_fact(probe.OPTIONS, b"{}")
        events = self.opening()
        held, later = len(events) + 2, len(events) + 4
        events += [
            dict(event="service", method="GET", channel="browser", path=probe.OPTIONS),
            dict(event="upstream", request=held, index=0, status=200, **payload),
            dict(event="service", method="GET", channel="browser", path=probe.OPTIONS),
            dict(event="response", request=later, status=200, channel="browser", path=probe.OPTIONS),
            dict(event="body", request=later, **payload),
            dict(event="release", index=0, request=held, sha=payload["sha"]),
            dict(event="response", request=held, status=200, channel="controlled", path=probe.OPTIONS),
            dict(event="body", request=held, **payload),
        ]
        counts = evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)
        self.assertEqual((counts["release"], counts["upstream"], counts["injection"]), (1, 1, 0))
        overlap = copy.deepcopy(events)
        offset = len(self.opening())
        overlap.insert(offset + 4, overlap.pop(offset + 1))
        overlap[offset + 2]["request"] = overlap[offset + 3]["request"] = later - 1
        with self.assertRaisesRegex(Blocked, "missing-later-requests"):
            evidence.check_capture(self.packet(name, overlap), self.key, name, {}, self.result)
        with patch.dict(events[len(self.opening())-1], event="wait"), self.assertRaisesRegex(
                Blocked, "missing-deployed-asset"):
            evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)
        # A valid held GET does not authorize a different response to claim its channel.
        with patch.dict(events[len(self.opening())+3], channel="controlled"), self.assertRaisesRegex(
                Blocked, "wrong-browser-response"):
            evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)
        events[len(self.opening())+2]["path"] = probe.CONFIGS
        events[len(self.opening())+3]["path"] = probe.CONFIGS
        with self.assertRaisesRegex(Blocked, "missing-later-requests"):
            evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)

    def test_save_needs_click_original_independent_read_database_and_reload(self):
        name = "browser.save"
        choice = [probe.TARGET, "Area 1 / Department 0101", 1, True]
        before = [["dept-0001", "Area 1 / Department 0001", 1, True]]
        keys = ("department_external_id", "department_display_path", "approver_user_id", "enabled")
        payload = dict(mode="replace_all", items=[dict(zip(keys, row)) for row in [*before, choice]])
        self.result["vector"].update(before=dict(rows=before), put=payload, database=dict(rows=[*before, choice]))
        content = probe.body_fact(probe.CONFIGS, b"{}")
        events = self.opening()
        held, put, api_get, reload_get = (len(events) + i for i in (2, 4, 9, 13))
        events += [
            dict(event="intent", target="quota-reset-save-approvers", choice=choice),
            dict(event="interaction", action="click", target="quota-reset-save-approvers", trusted=True),
            dict(event="service", method="PUT", channel="browser", path=probe.CONFIGS, query="",
                 body=canonical(payload).decode()),
            dict(event="write-upstream", request=put, status=200, **content),
            dict(event="response", request=put, status=200, channel="browser", path=probe.CONFIGS),
            dict(event="body", request=put, **content),
            dict(event="put-response", request=put, status=200, **content),
            dict(event="service", method="GET", channel="api", path=probe.CONFIGS),
            dict(event="response", request=api_get, status=200, **content),
            dict(event="database-response", operation="read", raw=canonical(self.result["vector"]["database"]).decode()),
            dict(event="refresh"),
            dict(event="service", method="GET", channel="browser", path=probe.CONFIGS),
            dict(event="response", request=reload_get, status=200, channel="browser", path=probe.CONFIGS),
            dict(event="body", request=reload_get, **content),
        ]
        raw = self.packet(name, events)
        counts = evidence.check_capture(raw, self.key, name, {}, self.result)
        self.assertEqual((counts["put"], counts["source_reads"]), (1, 2))
        redirect = copy.deepcopy(events)
        for e in redirect:
            if e.get("request") == put and "status" in e:
                e["status"] = 307
        with self.assertRaisesRegex(Blocked, "missing-write-upstream"):
            evidence.check_capture(self.packet(name, redirect), self.key, name, {}, self.result)
        for i in (0, 1, 3, 5, 6, 7, 9, 10, 11, 13):
            bad = copy.deepcopy(events)
            bad[len(self.opening())+i] = dict(event="wait")
            with self.assertRaises(Blocked):
                evidence.check_capture(self.packet(name, bad), self.key, name, {}, self.result)
        for index, change in ((1, dict(trusted=False)), (2, dict(body="{}")),
                              (3, probe.body_fact(probe.CONFIGS, b"changed"))):
            bad = copy.deepcopy(events)
            bad[len(self.opening()) + index].update(change)
            with self.assertRaises(Blocked):
                evidence.check_capture(self.packet(name, bad), self.key, name, {}, self.result)
        with self.assertRaises(Blocked):
            evidence.check_capture(self.packet("browser.open", events), self.key, "browser.open", {}, self.result)

        # One held, real source GET straddles the same single save. No second write.
        params = matrix.parameters(name, {"sequence": "late-source"})
        with self.assertRaises(Blocked):
            matrix.parameters(name, {"sequence": "retry"})
        late = copy.deepcopy(events)
        for row in late:
            if row.get("request", 0) >= held:
                row["request"] += 8 if row["request"] >= reload_get else 3
        rows = {"rows": [probe.TARGET]}
        self.result["vector"].update(before_late=rows, after_late=rows)
        late[len(self.opening()):len(self.opening())] = [
            dict(event="service", method="GET", channel="browser", path=probe.CONFIGS),
            dict(event="upstream", request=held, index=0, status=200, **content),
            dict(event="state", point="held-source", state={}),
        ]
        late[-4:-4] = [
            dict(event="state", point="before-late-source", state=rows),
            dict(event="release", index=0, request=held, sha=content["sha"]),
            dict(event="response", request=held, status=200, channel="controlled", path=probe.CONFIGS),
            dict(event="body", request=held, **content),
            dict(event="state", point="after-late-source", state=rows),
        ]
        counts = evidence.check_capture(self.packet(name, late), self.key, name, params, self.result)
        self.assertEqual((counts["put"], counts["upstream"], counts["release"]), (1, 1, 1))
        with self.assertRaises(Blocked):
            evidence.check_capture(self.packet(name, late), self.key, name, {}, self.result)
        late[-5]["state"] = dict(rows=[])
        with self.assertRaisesRegex(Blocked, "wrong-save-release-order"):
            evidence.check_capture(self.packet(name, late), self.key, name, params, self.result)

    def test_only_selected_business_bodies_and_first_error_are_retained(self):
        for path in (probe.ME, "/auth/login", "/admin/settings"):
            self.assertNotIn("body", probe.body_fact(path, b"example"))
        with tempfile.TemporaryFile() as file:
            capture = probe.Capture(file, "api.deny")
            capture.record("begin")
            capture.record("error", status=403)
            capture.record("error", status=500)
            self.assertEqual(capture.first_error, 2)
            file.seek(0)
            self.assertEqual([decode(row)["seq"] for row in file], [1, 2, 3])

    def test_direct_api_cannot_borrow_a_browser_health_check_or_failure(self):
        events = self.direct_read()
        def check(rows):
            return evidence.check_capture(self.packet("api.name", rows), self.key, "api.name", {}, self.result)

        counts = check(events)
        self.assertEqual((counts["relay"], counts["direct"], counts["ae_confirmed"]), (0, 4, 4))
        health, reply = self.api(browser=True)[:2]
        for extra in ([health, dict(reply, request=10)], [dict(event="error", failure="network", request=2)],
                      [dict(event="error", failure="page-error")], [dict(event="error", request=2, status=200)]):
            with self.subTest(extra=extra), self.assertRaises(Blocked):
                check(events + extra)
        with patch.dict(events[1], size=reply["size"], sha=reply["sha"]), self.assertRaises(Blocked):
            check(events)

    def test_source_adjustment_has_a_distinct_recovery_receipt(self):
        before = dict(source=1, name="Synthetic Directory", rows=[])
        alternate = dict(source=2, name="Synthetic Alternate", rows=[])
        self.result["vector"].update(db_before=before, db_after=before, alternate=alternate, restored=before)
        events = self.opening()
        for operation, data, reads in (("switch", alternate, ("api", "browser")),
                                       ("restore", before, ("browser", "api"))):
            events.append(dict(event="database-response", operation=operation, raw=canonical(data).decode()))
            for channel in reads:
                rid = len(events) + 2
                content = probe.body_fact(probe.CONFIGS, canonical(dict(data=data)))
                events.append(dict(event="service", method="GET", channel=channel, path=probe.CONFIGS))
                events.append(dict(event="response", request=rid, status=200,
                                   **(content if channel == "api" else dict(channel=channel, path=probe.CONFIGS))))
                if channel == "browser":
                    events.append(dict(event="body", request=rid, **content))
        name = "browser.source"
        evidence.check_capture(self.packet(name, events), self.key, name, {}, self.result)
        same = copy.deepcopy(events)
        same[len(self.opening())]["raw"] = canonical(before).decode()
        for bad in (events[:-2], list(reversed(events[-4:])), same, events[:-6]):
            with self.assertRaises(Blocked):
                evidence.check_capture(self.packet(name, bad), self.key, name, {}, self.result)


class Provenance(Offline):
    inspect_context = ("--context", "colima", "context", "inspect", "colima",
                       "--format", "{{.Endpoints.docker.Host}}")

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.s["workspace"] = sha256(os.fsencode(self.root))
        env = patch.dict(os.environ, HOME=str(self.root), DOCKER_HOST="unix:///ambient.sock", DOCKER_CONTEXT="ambient")
        env.start()
        self.addCleanup(env.stop)

    def test_preflight_is_bound_to_this_real_private_directory(self):
        with self.assertRaisesRegex(Blocked, "private-root"):
            colima.Colima(dict(self.s, workspace=sha("copied")), self.root)
        self.root.chmod(0o755)
        with self.assertRaisesRegex(Blocked, "private-root"):
            colima.Colima(self.s, self.root)

    @contextmanager
    def legacy_socket(self):
        # Only simulate the file type. The real path and owner checks run inside the test HOME.
        sock = self.root / ".colima/default/docker.sock"
        sock.parent.mkdir(parents=True)
        sock.touch()
        with patch.object(Path, "is_socket", lambda path: path == sock and path.is_file()):
            yield "unix://" + str(sock)

    def test_invalid_socket_stops_before_context_inspection(self):
        machine = colima.Colima(self.s, self.root)

        def rejected(kind):
            with self.subTest(kind=kind), patch.object(colima, "_command") as command:
                with self.assertRaisesRegex(Blocked, "wrong-colima-context"):
                    machine.docker("info")
                command.assert_not_called()

        rejected("missing")
        with self.legacy_socket(), patch.object(os, "getuid", return_value=os.getuid() + 1):
            rejected("foreign-owner")
        rejected("regular-file")

    def test_unexpected_context_cannot_fall_back_to_ambient_docker(self):
        machine = colima.Colima(self.s, self.root)
        with self.legacy_socket(), patch.object(colima, "_command", return_value=b"unix:///unowned.sock") as command:
            with self.assertRaisesRegex(Blocked, "wrong-colima-context"):
                machine.docker("info")
            command.assert_called_once_with("docker", self.inspect_context, self.s["clients"]["docker"])

    def test_matching_context_pins_engine_check_and_command_to_the_owned_socket(self):
        info = dict(ID="example", Name="colima", OSType="linux", Architecture="aarch64",
                    DockerRootDir="/var/lib/docker")
        machine = colima.Colima(dict(self.s, engine=fingerprint(info)), self.root)
        reply = b"".join(canonical(info[key]) + b"\n" for key in colima.INFO)
        with self.legacy_socket() as endpoint, patch.object(colima.platform, "machine", return_value="arm64"), \
                patch.object(colima, "_command", side_effect=[endpoint.encode(), reply, b"result"]) as command:
            self.assertEqual(machine.docker("version"), b"result")
        pin = self.s["clients"]["docker"]
        bound = ("--config", "/var/empty", "--host", endpoint)
        self.assertEqual(command.call_args_list, [
            call("docker", self.inspect_context, pin),
            call("docker", (*bound, "info", "--format", colima._projection(colima.INFO)), pin),
            call("docker", (*bound, "version"), pin),
        ])

    def test_descriptor_and_archive_cannot_supply_a_mutable_tag(self):
        spec = policy.build_spec(self.s)
        data = b"\x7fELF\x02\x01" + b"a"*12 + b"\xb7\x00" + b"b"*80
        raw = artifact.package(spec, data)
        files = artifact.unpack(raw, 6, capacity.MIB)
        legacy = decode(files["manifest.json"])
        legacy[0]["RepoTags"] = ["example.invalid/test:latest"]
        files["manifest.json"] = canonical(legacy)
        with self.assertRaisesRegex(Blocked, "tagged"):
            artifact.inspect_archive(spec, artifact.pack(files), data)
        listing = decode(files["index.json"])
        listing["manifests"][0]["size"] += 1
        files["index.json"] = canonical(listing)
        with self.assertRaisesRegex(Blocked, "descriptor"):
            artifact.inspect_archive(spec, artifact.pack(files), data)

    def test_only_pinned_code_is_attached_to_the_container(self):
        script = resources.script("probe.py") + "\n" + resources.script("browser.py")
        compile(script, "<isolated-probe>", "exec")
        self.assertLess(len(script.encode()), 128 * 1024)
        self.assertNotIn("test_delivery", script)
        self.assertNotIn("dev-login", script)
        self.assertNotIn("connect_over_cdp", script)
        self.assertNotIn("launch_persistent_context", script)
        self.assertNotIn("shell=True", script)


class BranchesAndStore(Offline):
    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name).resolve()

    def test_local_readback_uses_the_same_untagged_archive_and_never_replaces(self):
        spec = policy.build_spec(self.s)
        raw = artifact.package(spec, b"one build")
        anchor = store.publish_once(self.private, raw)
        self.assertEqual(anchor, sha256(raw))
        self.assertEqual(store.fetch(self.private, anchor, len(raw)), raw)
        blob = self.private / "isolated-oci" / anchor[7:]
        self.assertEqual(blob.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(Blocked, "blob-exists"):
            store.publish_once(self.private, raw)
        with self.assertRaisesRegex(Blocked, "unsealed"):
            store.fetch(self.private, anchor, len(raw)-1)
        with self.assertRaises(FileNotFoundError):
            store.fetch(self.private, sha("another"), len(raw))
        self.assertEqual(blob.read_bytes(), raw)

    def test_partial_or_changed_object_is_neither_adopted_nor_repaired(self):
        raw = b"expected"
        anchor = sha256(raw)
        folder = self.private / "isolated-oci"
        folder.mkdir(mode=0o700)
        blob = folder / anchor[7:]
        blob.write_bytes(b"partial")
        blob.chmod(0o600)
        with self.assertRaises(FileNotFoundError):
            store.fetch(self.private, anchor, 20)
        store.put(blob.with_suffix(".json"), canonical(dict(archive=anchor, size=len(raw))) + b"\n")
        with self.assertRaisesRegex(Blocked, "changed"):
            store.fetch(self.private, anchor, 20)
        with self.assertRaisesRegex(Blocked, "blob-exists"):
            store.publish_once(self.private, raw)
        self.assertEqual(blob.read_bytes(), b"partial")

    def test_store_does_not_follow_symlinks_or_accept_shared_files(self):
        raw = b"private"
        anchor = store.publish_once(self.private, raw)
        folder = self.private / "isolated-oci"
        blob = folder / anchor[7:]
        link = folder / sha("alias")[7:]
        link.symlink_to(blob)
        with self.assertRaises(OSError):
            store.fetch(self.private, sha("alias"), 20)
        os.link(blob, self.private / "shared")
        with self.assertRaisesRegex(Blocked, "unsealed"):
            store.fetch(self.private, anchor, 20)
        folder.chmod(0o755)
        with self.assertRaisesRegex(Blocked, "unsafe"):
            store.fetch(self.private, anchor, 20)
