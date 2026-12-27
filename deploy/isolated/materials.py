"""Materialize approved public inputs in the private preflight store, never in a daemon."""
import gzip
import hashlib
import io
import os
import stat
import tarfile
import zipfile
from contextlib import contextmanager
from pathlib import PurePosixPath

from delivery.common import canonical, decode, digest, fields, fingerprint, require, sha256
from delivery.flow import wire

from . import artifact, egress, store
from .capacity import GIB, MIB
from .public_inputs import IMAGE_PINS, WHEELS, Reader, create, git_locks, identity, private_file, probe_descriptor

DOCKER = "application/vnd.docker.distribution.manifest.v2+json"
CONFIGS = (artifact.CONFIG, "application/vnd.docker.container.image.v1+json")
COMPRESSED = (artifact.LAYER + "+gzip", "application/vnd.docker.image.rootfs.diff.tar.gzip")
HELPERS = ("builder", "probe", "postgres", "redis")


def media(root):
    return store.folder(store.folder(root / "blobs") / "sha256")


def image(reader, role, folder, child, limits, *, descriptor=None):
    """Verify every descriptor and unpacked layer, including base images used only for tools."""
    target = folder / (role + ".manifest")
    require((role == "probe") == (descriptor is not None)
            and (descriptor is None or descriptor["digest"] == child), "wrong-probe-platform")
    reader.oci(role, target, child, length=descriptor["size"] if descriptor else None,
               maximum=min(limits["packed"], 4*MIB))
    manifest = decode(store.read(target, 4*MIB))
    require(descriptor is None or descriptor["mediaType"] == manifest["mediaType"], "wrong-probe-media")
    require(type(manifest["schemaVersion"]) is int and manifest["schemaVersion"] == 2
            and manifest["mediaType"] in (DOCKER, artifact.MANIFEST)
            and manifest["config"]["mediaType"] in CONFIGS and manifest["layers"], "wrong-public-manifest")
    blobs = store.folder(store.folder(folder / "blobs", create=not reader.verify) / "sha256",
                         create=not reader.verify)
    packed = target.stat().st_size
    for ref in [manifest["config"], *manifest["layers"]]:
        fields(ref, "size digest mediaType")
        length = ref["size"]
        require(type(length) is int and 0 < length <= limits["packed"] - packed, "unapproved-image-size")
        path = blobs / digest(ref["digest"])[7:]
        if str(path.relative_to(reader.root)) in reader.records:
            require(identity(path, length) == dict(size=length, digest=ref["digest"]), "changed-public-blob")
        else:
            reader.oci(role, path, ref["digest"], blob=True, length=length, maximum=length)
        packed += length
    config = decode(store.read(blobs / manifest["config"]["digest"][7:], 4*MIB))
    volumes = {"postgres": {"/var/lib/postgresql/data"}, "redis": {"/data"}}
    settings = config["config"]
    if role in IMAGE_PINS:
        require((child, manifest["config"]["digest"]) == IMAGE_PINS[role], "wrong-helper-config")
    if role == "probe":
        require("PLAYWRIGHT_BROWSERS_PATH=/ms-playwright" in settings.get("Env", []), "wrong-browser-base")
    require(config["os"] == "linux" and config["architecture"] == "arm64"
            and set(settings.get("Volumes") or {}) == volumes.get(role, set())
            and not settings.get("OnBuild") and not any(e.startswith(("AE_", "DOCKER_HOST=", "DOCKER_CONFIG=",
                                                                     "DOCKER_CONTEXT="))
                                                        for e in settings.get("Env", []))
            and config["rootfs"]["type"] == "layers"
            and len(manifest["layers"]) == len(config["rootfs"]["diff_ids"]), "wrong-public-config")
    program, unpacked = None, 0
    for ref, diff in zip(manifest["layers"], config["rootfs"]["diff_ids"]):
        require(ref["mediaType"] in (artifact.LAYER, *COMPRESSED), "unsupported-public-layer")
        with private_file(blobs / ref["digest"][7:]) as raw:
            with (raw if ref["mediaType"] == artifact.LAYER else gzip.GzipFile(fileobj=raw)) as file:
                layer = artifact.OriginalLayer(file, limits["unpacked"] - unpacked)
                if role == "previous":
                    program = layer.server(program)
                else:
                    while layer.read(MIB):
                        pass
                unpacked += layer.size
        require("sha256:" + layer.digest.hexdigest() == digest(diff), "wrong-public-diff-id")
    return manifest, config, dict(source=child, config=manifest["config"]["digest"],
                                  packed=packed, unpacked=unpacked, program=program)


class Limited:
    def __init__(self, stream, maximum):
        self.stream, self.left = stream, maximum
        self.checksum = hashlib.sha256()

    def write(self, data):
        self.left -= len(data)
        require(self.left >= 0, "unapproved-image-size")
        self.checksum.update(data)
        return len(data) if self.stream is None else self.stream.write(data)


@contextmanager
def output(path, maximum, verify):
    """The independent path hashes the deterministic stream, never writing a second layer or archive."""
    if not verify:
        with create(path) as file:
            sink = Limited(file, maximum)
            yield sink
    else:
        sink = Limited(None, maximum)
        yield sink
    require(identity(path, maximum) == dict(size=maximum - sink.left, digest="sha256:" + sink.checksum.hexdigest()),
            "changed-helper-archive")


def add(archive, name, src, size, mode=0o444, *, directory=False):
    item = tarfile.TarInfo(name)
    item.size, item.mode = size, mode
    if directory:
        item.type, item.uid, item.gid = tarfile.DIRTYPE, 1000, 1000
    archive.addfile(item, src)


def probe_layer(archive, packages, maximum):
    """Place public wheel files in a read-only image layer. No install or code execution on the host."""
    seen = set()
    for package in WHEELS:
        with private_file(packages / (package + ".whl")) as raw, zipfile.ZipFile(raw) as wheel:
            metadata = package + "-" + WHEELS[package] + ".dist-info/METADATA"
            require(metadata in wheel.namelist() and wheel.getinfo(metadata).file_size <= MIB,
                    "wrong-wheel-project")
            headers = wheel.read(metadata).decode().replace("\r\n", "\n").split("\n\n", 1)[0].splitlines()
            require([v[6:].replace("-", "_") for v in headers if v.startswith("Name: ")] == [package]
                    and [v[9:] for v in headers if v.startswith("Version: ")] == [WHEELS[package]],
                    "wrong-wheel-project")
            for item in wheel.infolist():
                name = item.filename
                if item.is_dir():
                    continue
                # Some greenlet wheels also ship a development header outside site-packages.
                if package == "greenlet" and name.startswith("greenlet-") and name.endswith(".data/headers/greenlet.h"):
                    continue
                maximum -= item.file_size
                require(maximum >= 0 and name not in seen and not name.startswith("/")
                        and str(PurePosixPath(name)) == name and not set(name.split("/")) & {"", ".", ".."}
                        and "\\" not in name and "\0" not in name
                        and not name.endswith(".pth") and ".data/" not in name
                        and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                        and (name.startswith((package + "/", package + "-", package + ".libs/"))
                             or name == package + ".py"), "unsafe-public-wheel")
                seen.add(name)
                mode = 0o555 if name == "playwright/driver/node" or item.external_attr >> 16 & 0o111 else 0o444
                with wheel.open(item) as file:
                    add(archive, "opt/ae-python/" + name, file, item.file_size, mode)
    require({"playwright/driver/node", "playwright/async_api/__init__.py", "psycopg/__init__.py",
             "psycopg_binary/__init__.py"} <= seen, "incomplete-public-wheel")


def overlay(path, role, maximum, packages, files, *, verify):
    with output(path, maximum, verify) as sink, tarfile.open(fileobj=sink, mode="w|",
                                             format=tarfile.PAX_FORMAT) as layer:
        if role == "probe":
            probe_layer(layer, packages, maximum)
        else:
            require(role == "builder", "unexpected-helper-role")
            for name in ("src", "work"):
                add(layer, name, None, 0, 0o700, directory=True)
            for name, source in sorted(files.items()):
                require(not name.startswith("/") and ".." not in name.split("/"), "unsafe-offline-package")
                with private_file(source) as data:
                    add(layer, "opt/ae-input/" + name, data, os.fstat(data.fileno()).st_size)
    return identity(path, maximum)


def helper(reader, role, sources, limits, files, caps):
    """The database and cache stay byte-for-byte upstream. Add only offline tools to Node/Playwright."""
    folder = store.folder(reader.root / role, create=not reader.verify, exclusive=True)
    descriptor = probe_descriptor(sources["probe_index"]) if role == "probe" else None
    manifest, config, base = image(reader, role, folder, sources["images"][role],
                                   dict(limits, unpacked=caps[role]), descriptor=descriptor)
    components = {}
    for ref in [manifest["config"], *manifest["layers"]]:
        components[artifact.blob_name(ref)] = media(folder) / ref["digest"][7:]
    child = store.read(folder / (role + ".manifest"), 4*MIB)
    if role in ("probe", "builder"):
        raw = folder / "offline.layer"
        extra = overlay(raw, role, caps[role + "_overlay"], reader.root / "packages", files,
                        verify=reader.verify)
        layer = dict(extra, mediaType=artifact.LAYER)
        components[artifact.blob_name(layer)] = raw
        config["rootfs"]["diff_ids"].append(extra["digest"])
        if config.get("history"):
            config["history"].append(dict(created_by="isolated offline dependencies"))
        payload = canonical(config)
        del components[artifact.blob_name(manifest["config"])]
        manifest["config"] = artifact.descriptor(artifact.CONFIG, payload)
        components[artifact.blob_name(manifest["config"])] = payload
        # Docker v2 gzip descriptors and OCI layers can coexist only after projecting their media types.
        for ref in manifest["layers"]:
            if ref["mediaType"] in COMPRESSED:
                ref["mediaType"] = artifact.LAYER + "+gzip"
        manifest["mediaType"] = artifact.MANIFEST
        manifest["layers"].append(layer)
        child = canonical(manifest)
    entry, index = artifact.import_index(manifest["mediaType"], child)
    components.update({"oci-layout": artifact.LAYOUT, "index.json": index, artifact.blob_name(entry): child,
                       "manifest.json": canonical([dict(Config=artifact.blob_name(manifest["config"]), RepoTags=None,
                                                         Layers=[artifact.blob_name(r) for r in manifest["layers"]])])})
    path = folder / "helper.oci"
    with output(path, limits["packed"], reader.verify) as sink, tarfile.open(fileobj=sink, mode="w|",
                                           format=tarfile.USTAR_FORMAT) as tar:
        for name, value in components.items():
            if isinstance(value, bytes):
                add(tar, name, io.BytesIO(value), len(value))
            else:
                with private_file(value) as file:
                    add(tar, name, file, os.fstat(file.fileno()).st_size)
    return dict(base=base, transport=sha256(index), config=manifest["config"]["digest"],
                source=entry["digest"], archive=identity(path, limits["packed"]))


def previous(reader, ctx):
    proof = ctx.originals["previous"]
    previous = proof["artifact"]
    child = previous["images"]["linux/arm64"]
    folder = store.folder(reader.root / "field-inputs", create=not reader.verify, exclusive=True)
    reader.oci("previous", folder / "previous.index", previous["index"])
    listing = decode(store.read(folder / "previous.index", 4*MIB))
    matches = [m for m in listing["manifests"] if m.get("platform", {}).get("os") == "linux"
               and m["platform"].get("architecture") == "arm64"]
    require(len(matches) == 1 and matches[0]["digest"] == child, "wrong-original-platform")
    limits = ctx.base["limits"]["images"]["previous"]
    cap = ctx.plan["bounds"]["ceilings"]["previous"]["bytes"]
    _, _, base = image(reader, "previous", folder, child, dict(limits, unpacked=cap))
    require(len({digest(base["program"]), base["config"], child, previous["index"],
                 proof["origin"]["preview"]["record"]}) == 5, "ambiguous-original")
    record = dict(identity=dict(commit=previous["commit"], version=proof["version"], platform="linux/arm64",
                                index=previous["index"], child=child, config=base["config"], binary=base["program"]),
                  origin=proof["origin"])
    source = sha256(wire(record))
    if reader.verify:
        require(store.read(folder / "previous.json") == wire(record)
                and store.read(folder / "previous.configuration") == ctx.recovery, "wrong-original-source")
    else:
        store.put(folder / "previous.json", wire(record))
        store.put(folder / "previous.configuration", ctx.recovery)
    measured = dict(proof, config=base["config"], binary=base["program"], source=source)
    measured["media"] = artifact.pinned_original(reader.root, "previous", measured, "linux/arm64", limits["packed"])
    return measured


def collect(ctx, budget, *, verify):
    from .policy import RED
    root = store.folder(ctx.intake, create=not verify, exclusive=True)
    reader = Reader(root, budget, ctx.policy["expires_at"], verify=verify, route=ctx.plan.get("egress"))
    proof = previous(reader, ctx)
    boot = reader.boot()
    require(boot["virtual"] <= ctx.plan["vm"]["root"] * GIB, "insufficient-planned-disk")
    locks = git_locks(ctx.job.repo, RED["commit"])
    sources = ctx.plan["sources"]
    caps = {k: row["bytes"] for k, row in ctx.plan["bounds"]["ceilings"].items()}
    files = reader.packages(locks, sources, maximum=caps["packages"])
    helpers = {}
    for role in HELPERS:
        helpers[role] = helper(reader, role, sources, ctx.base["limits"]["images"][role], files, caps)
    return dict(boot=boot, previous=proof, helpers=helpers, records=reader.records,
                locks={name: sha256(raw) for name, raw in locks.items()})


def intent(ctx, budget):
    from .policy import RED
    record = dict(order=ctx.scope["anchor"], source=fingerprint(ctx.plan["sources"]),
                  bounds=fingerprint(ctx.plan["bounds"]),
                  previous=ctx.baseline, locks=RED["tree"], maximum=budget)
    if "egress" in ctx.plan:
        record["egress"] = fingerprint(ctx.plan["egress"])
    return record


def capture(ctx, facts, budget):
    facts.save("read-intent", intent(ctx, budget))
    facts.reserve(["public-inputs"])
    if "egress" in ctx.plan:
        require(ctx.action == "preflight" and ctx.refs["public"], "unapproved-public-egress")
        egress.validate(ctx.plan["egress"], ctx.job.accepted["actor"])
        egress.owner(ctx.plan["egress"])
    data = collect(ctx, budget, verify=False)
    facts.save("materials", data)
    return data


def reopen(ctx, facts, *, verify=False):
    """Lookup by the original preflight request. This path cannot reach the network."""
    require(facts.owner(ctx.scope["anchor"], ["public-inputs"]) == facts.key, "wrong-input-owner")
    data = fields(facts.get("materials"), "previous boot helpers locks records")
    proof = data["previous"]
    require(all(proof[k] == v for k, v in ctx.originals["previous"].items())
            and set(data["helpers"]) == set(HELPERS)
            and all(x["base"]["source"] == ctx.plan["sources"]["images"][role]
                    for role, x in data["helpers"].items()), "wrong-input-owner")
    maximum = facts.get("host-before")["budget"]["transfer"]
    require(facts.get("read-intent") == intent(ctx, maximum), "wrong-input-owner")
    if verify:
        require(collect(ctx, maximum, verify=True) == data, "changed-public-materials")
    ctx.originals["previous"] = proof
    return data
