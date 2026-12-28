"""Exercise the real P0 FieldJob API. Only the OS and isolated workload are replaced."""
import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import test_delivery_isolated as unit
from delivery import common, private_field
from delivery.common import Blocked, fingerprint, sha256, tool_version
from delivery.flow import directory, wire
from delivery_support import sha
from isolated import actions, artifact, capacity, colima, field, policy, probe, resources, settlement, store

from delivery.field_port import FIELD_ACTIONS, FieldJob, field_adapter, field_result
from delivery import local_acceptance, operations, private_order, promotion


def inventory():
    rows = []
    for path in sorted(policy.ROOT.iterdir()):
        if path.suffix not in (".sql", ".py"):
            continue
        raw = path.read_bytes()
        oid = hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()
        rows.append(f"100644 blob {oid}\tdeploy/isolated/{path.name}\0".encode())
    return b"".join(rows)


def inputs(s):
    """All identities and measurements in these tests are synthetic, never a field configuration."""
    original = {k: {key: sha([k, key]) for key in ("index", "child", "config", "binary", "source")}
                for k in ("previous", "red")}
    original["red"]["origin"] = dict(policy.RED)
    reads = [dict(case="name", step="query", probe="api.name"), dict(case="deny", step="read", probe="api.deny")]
    promoted = [dict(case="directory", step=kind, probe=name) for kind, name in (
        ("positive", "api.name"), ("negative", "api.deny"), ("side_effects", "api.open"))]
    probes = dict(candidate=reads, promoted=promoted, red=copy.deepcopy(reads[:1]))
    return dict(version=2, adapter=s["adapter"], clients=s["clients"], engine=s["engine"],
                backing=dict(identity=s["backing"], root="/unavailable/root", data="/unavailable/data"),
                limits=s["limits"], inputs=original, helpers=s["helpers"], bindings=probes, custody={})


def packet(request, actor, now):
    key = fingerprint(request)
    approval = dict(request=key, actor=actor, issuer=sha("issuer"), method="policy", decision="authorize",
                    issued_at=now-1, expires_at=now+200, evidence=sha([key, "policy"]))
    accepted = dict(request=key, approval=sha256(wire(approval)), actor=actor, operation=sha([key, "op"]), at=now)
    return approval, accepted


def terminal(job, result):
    return sha256(wire(dict(result, **{k: job.accepted[k] for k in ("request", "approval", "actor")})))


def disks():
    return {name: dict(device=device, free=100 * capacity.GIB) for device, name in enumerate(
        ("host", "root_backing", "data_backing", "root", "data", "containerd"))}


class JobCase(unit.Offline):
    def replace(self, target, **kw):
        handle = patch(target, **kw)
        self.addCleanup(handle.stop)
        return handle.start()

    def setUp(self):
        super().setUp()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()
        self.root = store.folder(self.path / "order", create=True)
        self.repo = store.folder(self.path / "app", create=True)
        self.order_ctx = SimpleNamespace(root=self.root, repo=self.repo, home=self.root / "native")
        self.now = self.replace("time.time", return_value=500)
        self.rows = inventory()
        self.source = self.replace("delivery.private_field.git", side_effect=lambda repo, command, *args:
                                   b"7"*40 if command == "rev-parse" else self.rows)
        self.api = field_adapter()
        self.config = inputs(self.s)
        self.local = self.s["local"]
        self.target = dict(context=self.local["name"], namespace=self.local["name"], workload="ae", container="app",
                           repository="ae-p1.invalid/" + self.local["name"], platform=self.s["platform"])
        self.old = dict(version=1, target=self.target, commit="f"*40, tag="v0.1.0-preview.229-approval-picker.1",
                        revision="previous", image=self.config["inputs"]["previous"]["child"],
                        configuration=sha("original-configuration"))
        self.control = dict(repository_id=1205014340, owner_id=14, github_actor=15,
                            budget=dict(workflow=sha("workflow")),
                            capacity=dict(cpu_millis=1000, memory_bytes=capacity.GIB, disk_bytes=capacity.GIB),
                            default=dict(ref="main", commit="a"*40), repairs=0, protection="private-policy",
                            branch="ae-private/example1/candidate", integration="ae-private/example1/integration",
                            field_actors={k: sha([k, "actor"]) for k in policy.ACTIONS}, local=self.local)
        paths = {name: str(self.path / name) for name in ("root", "data")}
        for path in paths.values():
            store.put(Path(path), b"test-only")
        self.config["backing"] = dict(paths, identity=capacity.backing_identity(paths))
        self.pins()
        self.prepare()

    def pins(self):
        base = store.folder(self.root / "field-inputs", create=True)
        for slot, image in self.config["inputs"].items():
            layer = dict(digest=sha([slot, "layer"]), size=43)
            manifest = wire(dict(schemaVersion=2, mediaType=artifact.MANIFEST, layers=[layer],
                                 config=dict(digest=image["config"])))
            member = dict(artifact.descriptor(artifact.MANIFEST, manifest),
                          platform=dict(os="linux", architecture="arm64"))
            index = wire(dict(schemaVersion=2, mediaType=artifact.INDEX, manifests=[member]))
            image.update(index=sha256(index), child=sha256(manifest))
            if slot == "previous":
                self.old["image"] = image["child"]
                version, commit, origin = self.old["tag"], self.old["commit"], sha256(wire(self.old))
            else:
                version, commit, origin = policy.RED["version"], policy.RED["commit"], policy.RED
            identity = dict(version=version, commit=commit, platform=self.s["platform"],
                            **{k: image[k] for k in ("index", "child", "config", "binary")})
            record = wire(dict(identity=identity, origin=origin))
            image["source"] = sha256(record)
            for ext, raw in (("json", record), ("manifest", manifest), ("index", index)):
                store.put(base / (slot + "." + ext), raw)

    def prepare(self):
        self.config["custody"] = dict(root=str(self.root), location=directory(self.root),
                                      actors=fingerprint(self.control["field_actors"]))
        self.control["field"] = sha256(wire(self.config))
        previous = dict(target=self.target, commit=self.old["commit"], image=self.old["image"],
                        evidence=sha256(wire(self.old)))
        self.site = {k: self.control[k] for k in ("local", "capacity", "field")}
        self.early = dict(target=self.target, previous_release=previous, local=self.local,
                          required=self.control["capacity"])
        source = dict(commit="8"*40, tree="7"*40, tool=tool_version(), criteria=sha("criteria"))
        intent = dict(version=1, tool=source["tool"], target=self.target, base="e"*40, previous_release=previous)
        common = dict(version=1, lane="private", source=source, id="example", authority=sha("issuer"),
                      release="v0.0.0-isolated", node="colima", scm="LichKing-2234/ai-efficiency", main="a"*40)
        order = dict(common, before=None, control=self.control, intent=intent, workspace=sha256(os.fsencode(self.root)))
        anchor = sha256(wire(order))
        grant = dict(version=1, order=anchor, mode="private-rehearsal", method="policy", issuer=common["authority"],
                     decision="authorize", issued_at=450, expires_at=3500, post_merge=policy.POST_GRANT,
                     actions=sorted(private_order.ACTIONS),
                     target=self.target, rounds=[sha("round")], source=source, scm=common["scm"], main=common["main"],
                     isolation=sha("isolation"), **{k: self.control[k] for k in (
                         "repository_id", "owner_id", "github_actor", "branch", "integration",
                         "default", "protection", "local", "budget")})
        self.scope = dict(common, control=fingerprint(self.control), target=self.target, base=intent["base"],
                          anchor=anchor, grant=sha256(wire(grant)), attempt=0, repo=sha("checkout"))
        for name, value in (("flow", order), ("grant", grant), ("previous", self.old), ("field", self.config)):
            path = self.root / (name + ".json")
            path.write_bytes(wire(value))
            path.chmod(0o600)

    def job(self, action="preflight", args=None, **changes):
        r = dict(scope=copy.deepcopy(self.scope), action=action, manual=False, nonce=sha([action, "nonce"]),
                 arguments=copy.deepcopy(args if args is not None else self.early), previous=sha("last"),
                 v1=None if action in policy.EARLY else sha([action, "v1"]), until=None)
        r.update(changes)
        a, ack = packet(r, self.control["field_actors"][action], 500)
        # Only a unit-owned TemporaryDirectory can receive these test bytes.
        jobs = store.folder(store.folder(self.order_ctx.home, create=True) / "jobs", create=True)
        path = store.folder(jobs / ack["request"][7:], create=True)
        obj = SimpleNamespace(ctx=self.order_ctx, path=path, key=ack["request"],
                              operation=ack["operation"], permit=ack["approval"], action=action)
        if not (path / "issued.json").exists():
            store.put(path / "issued.json", operations.Operation.fence(obj))
        return FieldJob(self.root, self.repo, r, a, ack, copy.deepcopy(self.config))

    def preflight(self):
        images = {}
        for slot, original in self.config["inputs"].items():
            images[slot] = dict(config=original["config"], source=original["index"], image=original["child"])
        report = self.report()
        baseline = {name: sha(name) for name in ("containers", "volumes", "networks")}
        return self.replace("isolated.actions.Station.preflight",
                            return_value=dict(capacity=report, images=images, inventory=baseline))

    def report(self):
        return dict(capacity.evaluate(self.config["limits"], disks()),
                    host_sample=dict(cpu_millis=3000, memory_bytes=4*capacity.GIB),
                    guest_sample=dict(cpu_millis=2000, memory_bytes=3*capacity.GIB))

    def run_job(self, job, outcome="done"):
        raw = self.api.perform(job)
        self.assertEqual(raw["operation"], job.accepted["operation"])
        result = field_result(job, raw)
        self.assertEqual(result["outcome"], outcome, result)
        self.assertEqual(field_result(job, self.api.original(job)), result)
        self.assertIsNone(self.api.wait(job, 1))
        self.assertEqual(field_result(job, self.api.verify(job)), result)
        if outcome == "done":
            facts = store.Facts(self.root, job.accepted["request"]).load()
            self.assertEqual(terminal(job, result), facts.terminal(result["data"]))
        return result


class FactWait(JobCase):
    def setUp(self):
        super().setUp()
        self.pending = self.job()
        self.writer = store.Facts(self.root, self.pending.accepted["request"])
        self.writer.begin(self.pending, ["preflight"], 500)
        self.probe = self.preflight()
        self.writer.save("preflight", field.sample(self.writer, **self.probe.return_value))

        # Like CPython's kqueue, this queue has close but no context manager methods.
        self.queue = Mock(spec_set=["control", "close"])
        self.events = self.replace("isolated.store.select", new=SimpleNamespace(
            kqueue=Mock(return_value=self.queue), kevent=Mock(), KQ_FILTER_VNODE=-4,
            KQ_EV_ADD=1, KQ_NOTE_WRITE=2, KQ_NOTE_RENAME=4, KQ_NOTE_DELETE=8))

    def check_closed(self, seconds=None):
        self.events.kqueue.assert_called_once_with()
        fd = self.events.kevent.call_args.args[0]
        self.events.kevent.assert_called_once_with(fd, filter=-4, flags=1, fflags=2 | 4 | 8)
        calls = [call([self.events.kevent.return_value], 0, 0)]
        if seconds is not None:
            calls.append(call([], 1, seconds))
        self.assertEqual(self.queue.control.call_args_list, calls)
        self.queue.close.assert_called_once_with()
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_timeout_leaves_the_original_pending(self):
        def timeout(changes, count, seconds):
            if not changes:
                self.assertEqual((count, seconds), (1, 1))
                self.assertFalse(Event().wait(seconds))
            return []

        self.queue.control.side_effect = timeout
        self.assertIsNone(self.api.wait(self.pending, 1))
        self.check_closed(1)
        self.assertIsNone(self.api.original(self.pending))
        self.assertIsNone(self.api.verify(self.pending))
        self.probe.assert_not_called()

    def check_arrival(self, during_registration):
        def publish(changes, count, seconds):
            if bool(changes) == during_registration:
                self.writer.finish()
            return [] if changes else [self.events.kevent.return_value]

        self.queue.control.side_effect = publish
        self.assertIsNone(self.api.wait(self.pending, 300))
        self.check_closed(None if during_registration else 300)
        result = self.api.original(self.pending)
        self.assertEqual(field_result(self.pending, result)["outcome"], "done")
        self.probe.assert_not_called()
        self.assertEqual(self.api.verify(self.pending), result)
        self.probe.assert_called_once_with()

    def test_registration_reread_finds_the_seal_without_blocking(self):
        self.check_arrival(True)

    def test_event_wakes_the_reader_for_the_same_seal(self):
        self.check_arrival(False)

    def test_registration_and_wait_errors_release_both_descriptors(self):
        for seconds in (None, 1):
            with self.subTest(seconds=seconds):
                self.events.kqueue.reset_mock()
                self.events.kevent.reset_mock()
                error = OSError("watch failed")
                self.queue.control.side_effect = [error] if seconds is None else [[], error]
                with self.assertRaises(OSError) as caught:
                    self.api.wait(self.pending, 1)
                self.assertIs(caught.exception, error)
                self.check_closed(seconds)
                self.assertIsNone(self.api.original(self.pending))
        self.probe.assert_not_called()

    def test_unrelated_directory_event_cannot_complete_the_request(self):
        self.queue.control.side_effect = [[], [self.events.kevent.return_value]]
        self.assertIsNone(self.api.wait(self.pending, 1))
        self.check_closed(1)
        self.assertIsNone(self.api.original(self.pending))
        self.assertIsNone(self.api.verify(self.pending))
        self.probe.assert_not_called()

    def test_without_a_watch_only_an_existing_original_can_return_immediately(self):
        with patch.object(store, "select", object()):
            with self.assertRaisesRegex(Blocked, "unconfirmed-field-effect"):
                self.api.wait(self.pending, 1)
            self.writer.finish()
            self.assertIsNone(self.api.wait(self.pending, 1))
        self.probe.assert_not_called()


class V2Port(JobCase):
    def test_controlled_import_and_exact_prestart_shape(self):
        self.assertIs(self.api, private_field)
        self.assertEqual(FIELD_ACTIONS, set(policy.ACTIONS))
        self.assertEqual(self.api.PROTOCOL, "ae-private-field-v2")
        self.assertIs(self.api.validate(self.config, self.site, self.control["field_actors"]), True)
        job = self.job()
        probe = self.preflight()
        self.assertIsNone(self.api.original(job))
        self.assertIsNone(self.api.verify(job))
        self.assertFalse((self.root / "field").exists())
        result = self.run_job(job)
        available = capacity.resources(self.config["limits"], self.report(), self.site["capacity"])
        self.assertEqual(result["data"], dict(target=self.target, local=self.local, observed_at=500,
                                              available=available, isolated=True, vacant=True))
        self.assertEqual(probe.call_count, 2)
        self.assertEqual(self.source.call_args.args[1:],
                         ("ls-tree", "-rz", self.scope["source"]["tree"], "--", "deploy/isolated"))
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(job)
        self.assertEqual(probe.call_count, 2)

    def test_changed_tool_bytes_or_executor_before_provider_import(self):
        job = self.job()
        real = self.rows
        self.rows = real.replace(b"100644", b"100755", 1)
        with self.assertRaisesRegex(Blocked, "wrong-field-source"):
            self.api.perform(job)
        self.rows = real
        changed = dict(job.config, adapter=sha("not-the-pinned-source"))
        with self.assertRaisesRegex(Blocked, "wrong-field-source"):
            self.api.perform(job._replace(config=changed))
        self.assertFalse((self.root / "field").exists())

    def test_exact_approval_and_first_effect_window(self):
        job = self.job()
        reject = [self.job(manual=True), self.job(v1=sha("future")), self.job(until=501),
                  self.job(args=dict(self.early, command="never")),
                  self.job(scope=dict(self.scope, lane="test")),
                  self.job(scope=dict(self.scope, start=sha("premature"))),
                  self.job(scope=dict(self.scope, base="1"*40))]
        for data in (dict(actor=sha("other")), dict(issuer=sha("other")), dict(decision="deny"),
                     dict(method="fixture"), dict(method="human"), dict(expires_at=500),
                     dict(expires_at=800), dict(issued_at=True)):
            approval = dict(job.approval, **data)
            reject.append(job._replace(approval=approval, accepted=dict(job.accepted, approval=sha256(wire(approval)))))
        for data in (dict(actor=sha("other")), dict(at=True), dict(approval=sha("old")), dict(request=sha("other"))):
            reject.append(job._replace(accepted=dict(job.accepted, **data)))
        for bad in reject:
            with self.assertRaises(Blocked):
                self.api.perform(bad)
        self.now.return_value = job.approval["expires_at"]
        with self.assertRaisesRegex(Blocked, "expired"):
            self.api.perform(job)
        self.assertFalse((self.root / "field").exists())

    def test_recovery_never_reissues_or_renews_completion(self):
        job = self.job()
        query = self.preflight()
        result = self.api.perform(job)
        self.now.return_value = job.approval["expires_at"] + 2
        self.assertEqual(self.api.original(job), result)
        self.assertEqual(query.call_count, 1)
        changed = job._replace(accepted=dict(job.accepted, operation=sha("different-operation")))
        with self.assertRaisesRegex(Blocked, "unissued-field-operation"):
            self.api.original(changed)
        for seconds in (0, -1, True, 301, 0.1):
            with self.assertRaisesRegex(Blocked, "window"):
                self.api.wait(job, seconds)
        self.assertEqual(result["at"], 500)

    def test_space_shortfall_preserved_and_no_second_attempt(self):
        job = self.job()
        probe = self.preflight()
        probe.side_effect = Blocked("insufficient-isolated-space", capacity=dict(shortfall=123))
        self.run_job(job, outcome="failed")
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.get("shortfall"), dict(shortfall=123))
        with self.assertRaises(Blocked):
            self.api.perform(self.job(nonce=sha("new-request")))
        self.assertEqual(probe.call_count, 1)

    def test_interruption_after_reservation_only_allows_original(self):
        job = self.job()
        probe = self.preflight()
        probe.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.api.perform(job)
        self.assertIsNone(self.api.original(job))
        self.assertIsNone(self.api.verify(job))
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(job)
        self.assertEqual(probe.call_count, 1)

    def test_unanchored_config_and_independence(self):
        self.control["field_actors"]["preflight"] = self.control["field_actors"]["provision"]
        self.prepare()
        with self.assertRaisesRegex(Blocked, "role-conflict"):
            self.api.perform(self.job())
        self.control["field_actors"]["preflight"] = sha("new")
        self.prepare()
        for forged in (dict(self.config, url="example.invalid"), dict(self.config, command="ignored")):
            with self.assertRaisesRegex(Blocked, "invalid-fields"):
                self.api.perform(self.job()._replace(config=forged))
        (self.root / "field.json").write_bytes(wire(dict(self.config, replacement=True)))
        with self.assertRaisesRegex(Blocked, "unanchored"):
            self.api.perform(self.job())

    def test_reanchored_inspector_conflict_blocks_every_v2_entry_before_effect(self):
        actors = self.control["field_actors"]
        self.assertTrue(self.api.validate(self.config, self.site, actors))
        actors["measure"] = actors["inspect-artifact"]
        self.prepare()  # Recompute custody, field, flow and grant, then the job and its acceptance.
        job = self.job()
        preflight = self.preflight()
        for entry, args in (("validate", (self.config, self.site, actors)), ("perform", (job,)),
                            ("original", (job,)), ("wait", (job, 1)), ("verify", (job,))):
            with self.subTest(entry=entry), self.assertRaisesRegex(Blocked, "isolated-role-conflict"):
                getattr(self.api, entry)(*args)
        preflight.assert_not_called()
        self.assertFalse((self.root / "field").exists())

    def test_verify_rereads_the_actual_image_and_distrusts_changed_receipts(self):
        job = self.job()
        probe = self.preflight()
        self.api.perform(job)
        probe.return_value["images"]["previous"]["config"] = sha("swapped")
        with self.assertRaisesRegex(Blocked, "changed-isolated-images"):
            self.api.verify(job)
        raw = self.root / "field" / job.accepted["request"][7:] / "preflight"
        raw.write_bytes(wire(dict(capacity=True)))
        for fn in (self.api.original, self.api.verify):
            with self.assertRaisesRegex(Blocked, "changed-field-fact"):
                fn(job)

    def test_local_input_is_a_pinned_platform_manifest_not_a_build_report(self):
        raw = self.root / "field-inputs" / "red.manifest"
        raw.write_bytes(wire(policy.RED))
        for fn in (lambda: self.api.validate(self.config, self.site, self.control["field_actors"]),
                   lambda: self.api.perform(self.job())):
            with self.assertRaisesRegex(Blocked, "unanchored-original-image"):
                fn()
        self.assertFalse((self.root / "field").exists())

    def test_public_project_scope_is_not_inferred_from_old_or_default_branches(self):
        for key, value in (("branch", "main"), ("integration", self.control["branch"]),
                           ("repository_id", 42), ("default", dict(ref="main", commit="8"*40))):
            with patch.dict(self.control, {key: value}):
                self.prepare()
                with self.assertRaisesRegex(Blocked, "wrong-isolated-branches"):
                    self.api.validate(self.config, self.site, self.control["field_actors"])
        self.assertFalse((self.root / "field").exists())

    def test_missing_post_grant_does_not_defer_approval_until_the_first_write(self):
        path = self.root / "grant.json"
        grant = field.frame(path.read_bytes())
        for update in (dict(post_merge="by-hand"), dict(actions=sorted(policy.ACTIONS)),
                       dict(actions=[a for a in grant["actions"] if a != "inspect-restore"])):
            raw = wire(dict(grant, **update))
            path.write_bytes(raw)
            job = self.job(scope=dict(self.scope, grant=sha256(raw)))
            with self.assertRaisesRegex(Blocked, "wrong-isolated-approval"):
                self.api.perform(job)
        self.assertFalse((self.root / "field").exists())

    def test_original_wire_and_operation_are_not_interchangeable(self):
        job = self.job()
        self.preflight()
        result = self.api.perform(job)
        for key in ("operation", "evidence", "request", "actor", "approval"):
            with self.assertRaises(Blocked):
                field_result(job, dict(result, **{key: sha("some-other-action")}))
        self.assertEqual(result, self.api.original(job))

    def test_current_native_issuance_is_mandatory_before_any_work(self):
        job = self.job()
        path = self.root / "native" / "jobs" / job.accepted["request"][7:] / "issued.json"
        marker = field.frame(path.read_bytes())
        check = self.preflight()
        for key in ("request", "approval", "operation", "location", "effect"):
            path.write_bytes(wire(dict(marker, **{key: sha("different")})))
            with self.assertRaisesRegex(Blocked, "unissued-field-operation"):
                self.api.perform(job)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.api.perform(job)
        check.assert_not_called()
        self.assertFalse((self.root / "field").exists())

    def test_required_capacity_rechecks_each_physical_limit_and_rejects_booleans(self):
        required = self.site["capacity"]
        for sample in ("host_sample", "guest_sample"):
            for key in ("cpu_millis", "memory_bytes"):
                report = self.report()
                report[sample][key] = required[key] - 1
                with self.assertRaisesRegex(Blocked, "insufficient-local-capacity"):
                    capacity.resources(self.config["limits"], report, required)
        for key in required:
            with self.assertRaises(Blocked):
                capacity.resources(self.config["limits"], self.report(), dict(required, **{key: True}))


class Lineage(JobCase):
    """Synthetic OS observations only. Use real FieldJob, field_result, v1 observations and private CAS."""

    def setUp(self):
        super().setUp()
        site = self.local["name"]
        self.catalog = probe.Catalog(site)
        self.seed = dict(site=site, script=actions.fixture(site), count=1000, roles=["admin", "user"],
                         database=dict(source=1, name="Synthetic Directory",
                                       rows=[self.catalog.row(1, 1)]))
        self.baseline = self.preflight().return_value["inventory"]
        self.replace("isolated.colima.Colima.preflight", return_value=self.report())
        self.replace("isolated.colima.Colima.vacant")
        self.vacancy = self.replace("isolated.colima.Colima.vacant_projects")
        self.inventory = self.replace("isolated.colima.Colima.inventory", return_value=self.baseline)
        self.docker = self.replace("isolated.colima.Colima.docker", side_effect=self.output)
        self.replace("isolated.actions.sources", return_value=b"offline-only")
        self.elf = b"\x7fELF\x02\x01" + b"a"*12 + b"\xb7\x00" + b"b"*80
        self.executable = self.replace("isolated.actions.Station.completed_binary", return_value=self.elf)
        self.deployed = self.replace("isolated.actions.Station.executable", side_effect=lambda cid, p: p["binary"])
        self.replace("isolated.actions.Station.create", autospec=True, side_effect=self.new_id)
        self.replace("isolated.actions.Station.start", autospec=True, side_effect=self.started)
        self.replace("isolated.colima.Colima.read_image", side_effect=lambda p: dict(
            image=p["artifact"]["images"][self.target["platform"]], source=p["artifact"]["index"],
            config=p["config"]))
        self.replace("isolated.actions.Station.health", autospec=True, side_effect=self.health)
        self.replace("isolated.actions.Station.network", return_value=dict(
            interfaces=["lo"], outbound="no-route", relay=200, socket=False))
        self.originals = {}
        self.authentications = {}
        self.probes = self.replace("isolated.colima.Colima.run_probe", side_effect=self.query)
        self.states = {}
        self.replace("isolated.actions.check_resource", side_effect=self.checked)
        self.replace("isolated.colima.Colima.volume")
        self.jobs = {}
        self.results = {}
        self.plan = dict(action="plan", at=499)

    def new_id(self, station, item):
        cid = sha([station.id, item.role])[7:]
        station.facts.save("created-" + item.role, dict(id=cid, role=item.role, request=station.id))
        self.states[cid] = dict(id=cid, status="created", started=None, exit=0, image=item.manifest,
                                config=item.config, volume=policy.volume_name(station.s, item.role)
                                if item.role in resources.VOLUMES else None)
        return cid

    def started(self, station, item, cid):
        if item.role == "app":
            self.states[policy.project(station.s)] = dict(app=cid)
        self.states[cid].update(status="running", started="first")
        return dict(self.states[cid])

    def checked(self, machine, item, origin, cid, status):
        self.assertEqual(sha([origin, item.role])[7:], cid)
        state = self.states[cid]
        self.assertEqual((state["status"], state["image"]), (status, item.manifest))
        return dict(state)

    def output(self, *args, **kwargs):
        if args[:2] == ("container", "ls"):
            # Extract the sole app ID from the current synthetic creation record.
            group = args[5].split("=")[-1]
            return (self.states[group]["app"] + "\n").encode()
        if args[:2] == ("container", "wait"):
            self.states[args[-1]].update(status="exited")
            return b"0"
        if args[:2] == ("container", "stop"):
            self.states[args[-1]].update(status="exited")
        elif args[:2] == ("container", "start"):
            self.states[args[-1]].update(status="running", started="next")
        elif args[:2] == ("container", "rm"):
            del self.states[args[-1]]
        elif args[:2] not in (("volume", "rm"), ("container", "cp"), ("image", "load")):
            self.assertEqual(args[:2], ("exec", "-i"))
            self.assertEqual(kwargs["data"], actions.fixture_sql(self.local["name"]))
            return b"1000"
        return args[-1].encode()

    def health(self, station, holder, proof):
        version = dict(version=proof["version"], commit=station.s["commit"])
        health = {k: dict(http=200, status=k, version=version) for k in ("live", "ready")}
        health["ready"]["checks"] = [dict(name=k, status="up") for k in ("database", "redis", "relay")]
        return health

    def query(self, holder, script, command, *args):
        if command in ("database", "read-fixture"):
            return {"database": 5432, "read-fixture": self.seed["database"]}[command]
        key = args[0]
        if command == "setup-login":
            sample = unit.Receipts()
            sample.key, sample.result = key, dict(trace=[], vector=dict(roles=self.seed["roles"]))
            events = []
            for role in self.seed["roles"]:
                events.append(dict(event="login-intent", role=role))
                for method, path in (("POST", probe.BASE + "/auth/login"), ("GET", probe.ME)):
                    request = len(events) + 2
                    events.extend([dict(event="service", channel="api", method=method, path=path),
                                   dict(event="response", request=request, status=200)])
                events.append(dict(event="identity", role=role))
            self.assertNotIn((holder, key), self.authentications)
            self.authentications[holder, key] = sample.packet(command, events, dataset=self.catalog.key)
            return sample.result
        if command == "original":
            raw = self.authentications.get((holder, key)) or self.originals[holder, key]
            return dict(raw=raw.decode(), sha=sha256(raw))
        self.assertNotIn((holder, key), self.originals)
        sample = unit.Receipts()
        sample.key, sample.result = key, dict(trace=[], vector={})
        events = sample.direct_read(self.catalog.name)
        if command == "api.open":
            events[4]["path"] = events[4]["path"].split("&q=")[0]
            del sample.result["vector"]["params"]["q"]
        elif command == "api.deny":
            events = events[:2]
            sample.result["vector"] = {}
            for path in (probe.OPTIONS, probe.CONFIGS, probe.CANDIDATES):
                request = len(events) + 2
                events += [dict(event="service", channel="api", method="GET", path=path),
                           dict(event="response", request=request, status=403, **probe.body_fact(path, b"{}")),
                           dict(event="error", request=request, status=403)]
                sample.result["vector"][path] = 403
        else:
            self.assertEqual(command, "api.name")
        self.originals[holder, key] = sample.packet(command, events, dataset=self.catalog.key)
        return sample.result

    def step(self, action, args, **changes):
        job = self.job(action, args, **changes)
        self.jobs[action] = job
        result = self.results[action] = self.run_job(job)
        return result["data"]

    def anchor(self, action):
        return terminal(self.jobs[action], self.results[action])

    def provision(self):
        before = self.step("preflight", self.early)
        new = self.step("provision", dict(self.early, preflight=self.anchor("preflight")),
                        until=before["observed_at"] + 300)
        self.assertEqual(new["before"]["managed"], dict(commit=self.old["commit"], image=self.old["image"]))
        self.scope.update(provision=self.anchor("provision"), site=self.site, environment=new["environment"],
                          fixture=new["fixture"], start=sha("start"), round=sha("round"),
                          candidate="c"*40, tree="d"*40)
        self.executor = policy.executor(self.config["adapter"], "candidate", self.config["bindings"]["candidate"])
        cases = []
        for c in self.config["bindings"]["candidate"]:
            mode = "read" if c["probe"] in field.READS else "write"
            cases.append(dict(id=c["case"], steps=[dict(id=c["step"], mode=mode, expect=sha(c["case"]))]))
        self.suite = dict(version=1, start=self.scope["start"], commit=self.scope["candidate"],
                          tree=self.scope["tree"], executor=self.executor, cases=cases,
                          requirements=dict(directory=dict(expect="synthetic", negative=["deny"],
                              positive=[c["id"] for c in cases if c["id"] != "deny"])))
        review = store.folder(self.root / ("reviews-" + self.scope["round"][7:]), create=True)
        self.scope["suite"] = store.put(review / "suite.json", wire(self.suite))

    def built(self):
        self.provision()
        return self.step("build", dict(implementation=sha("reviewed"), repository=self.target["repository"]))

    def inspected(self):
        built = self.built()
        data = self.step("inspect-artifact", dict(build=self.anchor("build")))
        self.assertEqual(data["artifact"], built)
        order = data["order"]
        self.scope.update(build=self.anchor("build"), index=built["index"], build_id=built["build"],
                          order=fingerprint(order), image=order["image"], artifact=self.anchor("inspect-artifact"))
        return order

    def verified(self):
        order = self.inspected()
        observed = self.step("observe", dict(challenge=order["start"]))
        local_acceptance.assessment(order, observed["export"])
        local = self.step("verify-local", dict(plan=fingerprint(self.plan), after=499, site=fingerprint(self.site)))
        self.scope["local_verification"] = self.anchor("verify-local")
        progress = local_acceptance.LocalProgress(order, SimpleNamespace(events=[], head=sha("root")), planning=True)
        progress.plan, progress.admission_after = self.plan, self.plan["at"]
        progress.apply(dict(action="colima-ready", data=local, at=500))
        self.assertEqual(progress.admission["review"], "private-colima-only")
        return progress


class V2Lineage(Lineage):
    def test_foreign_container_between_assignment_and_read_blocks_the_measurement(self):
        self.verified()
        item = dict(case="name", step="query", mode="read")
        assigned = self.step("assign", item)["instance"]
        self.inventory.return_value = dict(self.baseline, containers=sha("other-container"))
        job = self.job("measure", dict(item, instance=assigned["id"], token=sha("token"),
                                       executor=self.executor, assignment=self.anchor("assign")))
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason="changed-local-inventory"))
        self.assertFalse(self.originals)

    def test_lost_save_reply_preserves_partial_events_and_never_sends_another_request(self):
        self.config["bindings"]["candidate"][0]["probe"] = "browser.save"
        self.prepare()
        self.verified()
        item = dict(case="name", step="query", mode="write")
        instance = self.step("assign", item)["instance"]
        args = dict(item, instance=instance["id"], token=sha("claim"), executor=self.executor,
                    assignment=self.anchor("assign"))
        job = self.job("measure", args)
        raw = wire(dict(seq=1, event="begin", probe="browser.save", key=job.accepted["request"][7:]))

        def lost(holder, code, command, *values):
            if command == "witness":
                key, point = values
                self.assertEqual(point, "before")
                data = dict(ingress=[dict(event="open", site=self.local["name"], slot="candidate", at_ns=1)],
                            database=dict(active=True, rows=[[1, *self.catalog.row(1, 1)]], writes=[]))
                raw_sample = wire(dict(key=key, point=point, started_ns=2, at_ns=3, data=data))
                self.originals[holder, key] = raw_sample
                return sha256(raw_sample)
            if command == "browser.save":
                self.assertNotIn((holder, values[0]), self.originals)
                self.originals[holder, values[0]] = raw
                raise Blocked("isolated-command-unknown")
            return self.query(holder, code, command, *values)

        self.probes.side_effect = lost
        result = self.run_job(job, "unknown")
        self.assertEqual(result["data"], dict(reason="isolated-command-unknown"))
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(facts.raw("partial-events"), raw)
        self.assertEqual(facts.get("probe-error"), result["data"])
        self.assertEqual(facts.owner(self.scope["anchor"], ["write", "browser.save"]), facts.key)
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(self.job("measure", dict(args, token=sha("other-token")), nonce=sha("renewed")))
        self.assertEqual(sum(c.args[2] == "browser.save" for c in self.probes.call_args_list), 1)

    def test_lost_raw_events_do_not_replace_the_first_error(self):
        self.verified()
        item = dict(case="name", step="query", mode="read")
        instance = self.step("assign", item)["instance"]
        job = self.job("measure", dict(item, instance=instance["id"], token=sha("claim"),
                                       executor=self.executor, assignment=self.anchor("assign")))
        self.probes.side_effect = [Blocked("first-command-unknown"), Blocked("unavailable-capture")]
        result = self.run_job(job, "unknown")
        facts = store.Facts(self.root, job.accepted["request"]).load()
        self.assertEqual(result["data"], dict(reason="first-command-unknown"))
        self.assertEqual(facts.get("capture-error"), dict(reason="unavailable-capture"))
        self.assertEqual([c.args[2] for c in self.probes.call_args_list[-2:]], ["api.name", "original"])

    def test_healthy_version_cannot_substitute_for_the_running_executable(self):
        self.verified()
        job = self.jobs["verify-local"]
        self.deployed.side_effect = lambda cid, proof: sha("changed-binary")
        with self.assertRaisesRegex(Blocked, "wrong-deployed-executable"):
            self.api.verify(job)
        self.assertEqual(field_result(job, self.api.original(job)), self.results["verify-local"])

    def test_single_build_inspect_observe_and_colima_admission(self):
        progress = self.verified()
        order = progress.order
        self.assertEqual(order["image"], self.results["build"]["data"]["images"]["linux/arm64"])
        self.assertEqual(self.results["observe"]["data"]["live"]["managed"]["image"], self.old["image"])
        self.assertEqual(order["colima"], self.site)
        with self.assertRaises(Blocked):
            common.validate_order(order)
        self.assertEqual(sum(c.args[:2] == ("image", "load") for c in self.docker.call_args_list), 1)
        self.assertEqual(sum(c.args[:2] == ("container", "wait") for c in self.docker.call_args_list), 1)
        self.assertEqual(self.vacancy.call_args.kwargs["builder"],
                         sha([self.jobs["build"].accepted["request"], "builder"])[7:])

    def test_unconfirmed_build_never_reissued_and_no_replacement_bytes(self):
        self.provision()
        job = self.job("build", dict(implementation=sha("reviewed"), repository=self.target["repository"]))
        self.executable.side_effect = Blocked("isolated-command-unknown")
        result = self.run_job(job, outcome="unknown")
        self.assertEqual(result["data"]["reason"], "isolated-command-unknown")
        before = sorted((self.root / "field").iterdir())
        with self.assertRaises(Blocked):
            self.api.perform(self.job("build", job.request["arguments"], nonce=sha("renewed")))
        self.assertEqual(before, sorted((self.root / "field").iterdir()))
        self.assertEqual(sum(c.args[:2] == ("container", "wait") for c in self.docker.call_args_list), 1)
        self.assertFalse((self.root / "field" / "isolated-oci").exists())

    def test_interrupted_builder_queries_this_origin_only_and_cannot_be_adopted(self):
        self.provision()
        job = self.job("build", dict(implementation=sha("reviewed"), repository=self.target["repository"]))
        self.executable.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.api.perform(job)
        origin = job.accepted["request"]
        cid = sha([origin, "builder"])[7:]
        read = self.replace("isolated.colima.Colima.owned", return_value={
            "Id": cid, "State.Status": "exited", "State.ExitCode": 0})
        before = len(self.docker.call_args_list)
        self.assertIsNone(self.api.original(job))
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args[0], "builder")
        self.assertEqual(read.call_args.args[1][resources.PREFIX+"request"], origin)
        read.return_value["Id"] = "a"*64
        with self.assertRaisesRegex(Blocked, "changed-interrupted-resource"):
            self.api.verify(job)
        self.assertEqual(len(self.docker.call_args_list), before)
        self.assertFalse((self.root / "field" / origin[7:] / "original").exists())

    def test_torn_inspection_link_cannot_publish_a_complete_original(self):
        self.built()
        job = self.job("inspect-artifact", dict(build=self.anchor("build")))
        write = store.put

        def interrupt(path, raw):
            if path.name.startswith("inspection-"):
                raise KeyboardInterrupt()
            return write(path, raw)

        with patch.object(store, "put", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.api.perform(job)
        self.assertIsNone(self.api.original(job))
        self.assertIsNone(self.api.verify(job))
        with self.assertRaisesRegex(Blocked, "original-required"):
            self.api.perform(job)
        self.assertEqual(sum(c.args[:2] == ("container", "wait") for c in self.docker.call_args_list), 1)

    def test_independent_inspection_reopens_builder_bytes_and_sealed_archive(self):
        self.inspected()
        job = self.jobs["inspect-artifact"]
        self.executable.return_value = self.elf + b"changed"
        with self.assertRaisesRegex(Blocked, "wrong-isolated-binary"):
            self.api.verify(job)
        self.executable.return_value = self.elf
        key = self.jobs["build"].accepted["request"]
        original = store.Facts(self.root, key).load().get("archive-intent")
        path = self.root / "field" / "isolated-oci" / original["archive"][7:]
        path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(Blocked, "changed-isolated-blob"):
            self.api.verify(job)
        self.assertEqual(field_result(job, self.api.original(job)), self.results["inspect-artifact"])
        self.assertEqual(sum(c.args[:2] == ("image", "load") for c in self.docker.call_args_list), 0)

    def first_read(self):
        progress = self.verified()
        item = dict(case="name", step="query", mode="read")
        instance = self.step("assign", item)["instance"]
        token = sha("claim-1")
        progress.claim(dict(case="name", step="query", write=False, instance=instance, token=token))
        data = self.step("measure", dict(item, instance=instance["id"], token=token, executor=self.executor,
                                         assignment=self.anchor("assign")))
        progress.finish(data)
        self.assertEqual(progress.stop["outcome"], "failed")
        return progress, item, instance

    def test_independent_reader_reopens_the_original_inspection_and_suite(self):
        progress, _, instance = self.first_read()
        job = self.jobs["measure"]
        ctx, facts = field.Scope(job), store.Facts(self.root, job.accepted["request"]).load()
        review = self.root / ("reviews-" + self.scope["round"][7:]) / "suite.json"
        with patch.object(settlement.assurance, "check_source") as checkout, \
                patch.object(settlement.assurance, "CRITERIA") as criteria:
            criteria.read_bytes.return_value = b"criteria"
            self.assertEqual(settlement._frozen(ctx, facts), (progress.order, instance))
            checkout.assert_called_once_with(self.scope["source"])
            with patch.object(settlement.assurance, "tool_version", return_value=sha("another tool")), \
                    self.assertRaisesRegex(Blocked, "wrong-assurance-tool"):
                settlement._frozen(ctx, facts)
            criteria.read_bytes.return_value = b"mixed"
            with self.assertRaisesRegex(Blocked, "wrong-assurance-criteria"):
                settlement._frozen(ctx, facts)
            criteria.read_bytes.return_value = b"criteria"
            other = copy.deepcopy(self.suite)
            other["cases"][0]["steps"][0]["expect"] = sha("another choice")
            review.write_bytes(wire(other))
            with self.assertRaisesRegex(Blocked, "wrong-application-suite"):
                settlement._frozen(ctx, facts)
            # Measurement still has no access to the independent party's choice.
            self.assertEqual(field_result(job, self.api.original(job)), self.results["measure"])
            self.assertEqual(len(self.originals), 1)

    def test_failed_direct_read_requires_independent_review_and_distinct_claim(self):
        progress, item, instance = self.first_read()
        original_job, original = self.jobs["measure"], self.results["measure"]
        resume = self.step("resume-read", dict(item, stopped=progress.stop))
        self.assertEqual(resume["instance"], instance)
        progress.resume(resume)
        self.assertIsNone(progress.stop)
        self.assertEqual(len(self.originals), 1)
        self.assertEqual(field_result(original_job, self.api.original(original_job)), original)
        token = sha("claim-2")
        progress.claim(dict(case="name", step="query", write=False, instance=instance, token=token))
        data = self.step("measure", dict(item, instance=instance["id"], token=token, executor=self.executor,
                                         assignment=self.anchor("resume-read")))
        progress.finish(data)
        self.assertEqual(len(self.originals), 2)
        self.assertNotEqual(original["data"]["evidence"], data["evidence"])
        self.assertEqual(field_result(original_job, self.api.original(original_job)), original)
        self.assertEqual(progress.failures, 2)
        with self.assertRaises(Blocked):
            self.api.perform(self.job("resume-read", dict(item, stopped=progress.stop), nonce=sha("again")))

    def test_unknown_is_not_a_failed_read_and_missing_evidence_never_becomes_a_new_send(self):
        progress, item, _ = self.first_read()
        job = self.job("resume-read", dict(item, stopped=dict(progress.stop, outcome="unknown")))
        self.assertEqual(self.run_job(job, "failed")["data"], dict(reason="non-replayable"))
        self.assertEqual(len(self.originals), 1)
        self.originals[next(iter(self.originals))] = b"truncated"
        with self.assertRaisesRegex(Blocked, "changed-isolated-measurement"):
            self.api.verify(self.jobs["measure"])
        self.assertEqual(len(self.originals), 1)


class V2Post(Lineage):
    """Contract tests after P0 authorization. No CI, branch, native actor, browser or field execution."""

    def setUp(self):
        super().setUp()
        self.checked_resource = self.replace("isolated.promotion.check_resource", side_effect=self.checked)
        self.replace("isolated.refs.checkout", return_value=self.repo)
        self.revision = self.replace("isolated.refs.revision", return_value=("d"*40, ["a"*40]))

    def after_merge(self):
        self.verified()
        self.scope.update(number=17, integrated="2"*40, **{key: sha(key) for key in
                          ("seed", "push", "application", "pr", "pr_ci", "merge", "main_receipt", "main_ci")})
        self.wanted = promotion.subject(self.scope)
        self.prior = dict(commit=self.old["commit"], image=self.old["image"])
        self.candidate = dict(commit=self.scope["candidate"], image=self.scope["image"])
        return dict(subject=self.wanted, previous_release=self.early["previous_release"])

    def prepared(self):
        ready = self.step("prepare-promotion", self.after_merge())
        self.assertEqual(ready["active"], self.prior)
        self.assertEqual(ready["candidate"], self.candidate)
        self.assertEqual(ready["subject"], self.wanted)
        return dict(subject=self.wanted, prepared=self.anchor("prepare-promotion"))

    def promoted(self):
        promoted = self.step("promote", self.prepared(), until=800)
        self.assertEqual(promoted["active"], self.candidate)
        old = self.local["name"]
        self.assertEqual(self.states[self.states[old]["app"]]["status"], "exited")
        return dict(subject=self.wanted, promotion=self.anchor("promote"))

    def inspected_site(self):
        inspected = self.step("inspect-promotion", self.promoted())
        self.assertTrue(inspected["ready"] and inspected["isolated"])
        self.assertEqual(inspected["active"], self.candidate)
        self.assertEqual(inspected["checks"].keys(), {"directory"})
        checks = inspected["checks"]["directory"]
        self.assertEqual(set(checks), {"positive", "negative", "side_effects"})
        self.assertEqual(len(set(checks.values())), 3)
        self.assertEqual(len(self.originals), 3)
        self.assertEqual(self.states[self.states[self.local["name"]]["app"]]["status"], "exited")
        # An opaque parameter supplied by P0. It does not originate in the field port.
        return dict(subject=self.wanted, previous_release=self.early["previous_release"],
                    validation=sha("external-validation-test-only"))

    def restored(self):
        restored = self.step("restore", self.inspected_site())
        self.assertEqual(restored["active"], self.prior)
        self.assertEqual(self.states[self.states[self.local["name"]]["app"]]["started"], "next")
        confirmed = self.step("inspect-restore", dict(subject=self.wanted, restoration=self.anchor("restore")))
        self.assertEqual(confirmed["active"], self.prior)
        self.assertTrue(confirmed["ready"] and confirmed["isolated"])
        return dict(subject=self.wanted, restored=self.anchor("inspect-restore"))

    def test_promote_same_child_restore_original_ids_and_close_only_owned_resources(self):
        closed = self.step("close", self.restored())
        self.assertEqual(closed, dict(subject=self.wanted, closed=True, observed_at=500))
        data = self.step("inspect-close", dict(subject=self.wanted, closure=self.anchor("close")))
        self.assertEqual(data, dict(subject=self.wanted, observed_at=500, environment_absent=True,
                                    volume_absent=True, network_absent=True, others_unchanged=True))
        self.assertEqual(len(self.states), 3)  # Only project-to-id lookups remain in the unit test.
        self.assertEqual(len(self.originals), 3)
        calls = [c.args for c in self.docker.call_args_list]
        by_type = lambda kind, op: [args[-1] for args in calls if args[:2] == (kind, op)]
        self.assertEqual(len(by_type("image", "load")), 1)
        self.assertEqual(len(by_type("container", "wait")), 1)
        self.assertEqual(len(set(by_type("container", "rm"))), 13)
        self.assertEqual(len(set(by_type("volume", "rm"))), 6)
        self.assertFalse(any("--force" in call or "prune" in call or call[:2] == ("image", "rm") for call in calls))
        before = len(calls)
        for action, job in self.jobs.items():
            with self.subTest(action=action):
                self.assertEqual(field_result(job, self.api.original(job)), self.results[action])
        self.assertEqual(len(self.docker.call_args_list), before)
        self.assertEqual(len(self.originals), 3)

    def test_wrong_squash_parent_is_stopped_before_promotion(self):
        args = self.prepared()
        self.revision.return_value = self.scope["tree"], [self.scope["candidate"]]
        result = self.run_job(self.job("promote", args, until=800), "unknown")
        self.assertEqual(result["data"]["reason"], "wrong-isolated-parents")
        self.assertFalse(any(c.args[:2] == ("container", "stop") for c in self.docker.call_args_list))

    def test_subject_and_expiry_bind_exact_build_and_observation(self):
        args = self.prepared()
        for key in ("integrated", "image", "index", "build", "artifact", "main_ci", "grant", "environment"):
            wrong = "9"*40 if key == "integrated" else sha("foreign")
            job = self.job("promote", dict(args, subject=dict(self.wanted, **{key: wrong})), until=800)
            with self.assertRaisesRegex(Blocked, "wrong-promotion-subject"):
                self.api.perform(job)
        result = self.run_job(self.job("promote", args, until=801), "unknown")
        self.assertEqual(result["data"]["reason"], "wrong-promotion-expiry")
        self.assertFalse(any(c.args[:2] == ("container", "stop") for c in self.docker.call_args_list))

    def test_changed_unrelated_inventory_stops_before_closing(self):
        args = self.restored()
        self.inventory.return_value = dict(self.baseline, containers=sha("changed"))
        result = self.run_job(self.job("close", args), "unknown")
        self.assertEqual(result["data"]["reason"], "changed-local-inventory")
        self.assertFalse(any(c.args[1] == "rm" for c in self.docker.call_args_list))

    def test_site_read_is_not_its_own_independent_validation(self):
        args = self.inspected_site()
        args["validation"] = self.anchor("inspect-promotion")
        count = len(self.docker.call_args_list)
        result = self.run_job(self.job("restore", args), "unknown")
        self.assertEqual(result["data"]["reason"], "missing-site-validation")
        self.assertEqual(len(self.docker.call_args_list), count)

    def test_p0_checks_prior_terminals_and_requires_its_own_independent_actor_receipt(self):
        args = self.inspected_site()
        jobs = {}
        for name in ("provision", "build", "inspect-artifact", "inspect-promotion"):
            job, result = self.jobs[name], self.results[name]
            terminal_data = dict(result, **{k: job.accepted[k] for k in ("request", "approval", "actor")})
            jobs[name] = SimpleNamespace(action=name, args=job.request["arguments"],
                                         scope=job.request["scope"], terminal=terminal_data)
        check = SimpleNamespace(scope=self.scope, action="restore", args=args, queue=SimpleNamespace(jobs=jobs))
        check.prior = lambda key, names: operations.Operation.prior(check, key, names)
        with self.assertRaisesRegex(Blocked, "missing-native-dependency"):
            promotion.check_handoff(check)
        # The field's own site report is never an independent-site-check.
        check.args["validation"] = self.anchor("inspect-promotion")
        with self.assertRaisesRegex(Blocked, "missing-native-dependency"):
            promotion.check_handoff(check)
        check.action = "inspect-promotion"
        promoted = self.jobs["promote"]
        terminal_data = dict(self.results["promote"], **{k: promoted.accepted[k]
                                                      for k in ("request", "approval", "actor")})
        jobs["promote"] = SimpleNamespace(action="promote", scope=promoted.request["scope"], terminal=terminal_data)
        check.args = self.jobs["inspect-promotion"].request["arguments"]
        promotion.check_handoff(check)
        check.scope = dict(self.scope, image=self.old["image"])
        with self.assertRaisesRegex(Blocked, "wrong-promotion-source"):
            promotion.check_handoff(check)


class V2Host(unit.Offline):
    def test_real_guest_counter_format_and_rejected_missing_memory(self):
        raw = b"1 40000000\n2 40000000\n2 40000000\n4194304\n4\n1000 200\n1200 250\n"
        paths = dict(root="root", data="data")
        with patch.object(capacity, "backing_identity", return_value=self.s["backing"]), \
                patch.object(capacity, "local_disk", return_value=disks()["host"]), \
                patch.object(capacity, "host_sample", return_value=dict(cpu_millis=3000, memory_bytes=capacity.GIB)):
            sample = capacity.sample(Path("."), raw, paths, self.s["backing"], self.s["limits"])
            required = dict(cpu_millis=1000, memory_bytes=capacity.GIB, disk_bytes=capacity.GIB)
            result = capacity.resources(self.s["limits"], sample, required)
            self.assertEqual((result["cpu_millis"], result["memory_bytes"]), (1000, capacity.GIB))
            with self.assertRaisesRegex(Blocked, "unknown-guest-capacity"):
                capacity.sample(Path("."), raw.replace(b"4194304\n", b""), paths, self.s["backing"], self.s["limits"])

    def test_only_the_already_verified_stopped_builder_is_exempt_from_the_vacancy_check(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            machine = colima.Colima(dict(self.s, workspace=sha256(os.fsencode(root))), root)
            builder = "3"*64
            outputs = [builder.encode(), b"", b"", b"", b"", builder.encode(), b"", b""]
            with patch.object(machine, "docker", side_effect=outputs) as listing:
                machine.vacant_projects(["candidate"], builder=builder)
                self.assertEqual(listing.call_count, len(outputs))
                self.assertIn("-candidate-builder", listing.call_args_list[0].args[-1])
                self.assertNotIn("-candidate-builder", listing.call_args_list[1].args[-1])
            with patch.object(machine, "docker", return_value=b"4"*64):
                with self.assertRaisesRegex(Blocked, "changed-isolated-builder"):
                    machine.vacant_projects(["candidate"], builder=builder)
            with patch.object(machine, "docker", side_effect=[*outputs[:5], (builder + "\n" + "4"*64).encode()]):
                with self.assertRaisesRegex(Blocked, "isolated-name-conflict"):
                    machine.vacant_projects(["candidate"], builder=builder)

    def test_inventory_ignores_only_exact_owned_ids_and_compares_unrelated_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            machine = colima.Colima(dict(self.s, workspace=sha256(os.fsencode(root))), root)
            owned, other = "a"*64, "a"*63+"b"
            baseline = [(other + " running\n").encode(), b"oldnet\n", b"oldvolume\n"]
            live = [(other + " running\n" + owned + " exited\n").encode(), b"oldnet\n", b"oldvolume\nmine\n"]
            with patch.object(machine, "docker", side_effect=[*baseline, *live]):
                self.assertEqual(machine.inventory(), machine.inventory(exclude=[owned, "mine"]))
            with patch.object(machine, "docker", side_effect=[*live]):
                with self.assertRaisesRegex(Blocked, "missing-owned-resource"):
                    machine.inventory(exclude=[owned[:32]])
            changed = [live[0].replace(b"running", b"exited"), *live[1:]]
            with patch.object(machine, "docker", side_effect=[*baseline, *changed]):
                self.assertNotEqual(machine.inventory(), machine.inventory(exclude=[owned, "mine"]))
