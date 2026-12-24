"""Single-platform, untagged OCI archive for the local rehearsal only."""
import hashlib
import io
import tarfile

from delivery.assurance import git
from delivery.common import canonical, decode, digest, fields, fingerprint, require, sha256

from .capacity import MIB
from .refs import checkout

OCI = "application/vnd.oci.image."
INDEX = OCI + "index.v1+json"
MANIFEST = OCI + "manifest.v1+json"
CONFIG = OCI + "config.v1+json"
LAYER = OCI + "layer.v1.tar"
LAYOUT = canonical({"imageLayoutVersion": "1.0.0"})


def sources(repo, subject):
    """Use exactly the checked-in application blobs, never the working directory."""
    repo = checkout(repo, subject)
    oid = subject["commit"]
    names = ("backend", "frontend")
    listing = git(repo, "ls-tree", "-rz", "-l", oid, "--", *names)
    expected = {}
    locks = {}
    if "managed" in subject:
        from .public_inputs import LOCKS
        locks = fields(dict(subject["managed"]["locks"]), " ".join(LOCKS))
    limit = subject["limits"]["source"]
    for row in listing.rstrip(b"\0").split(b"\0"):
        meta, path = row.split(b"\t", 1)
        mode, kind, blob, length = meta.split()
        require(kind == b"blob" and mode in (b"100644", b"100755"), "unsupported-build-input")
        name = path.decode()
        require(all(not part.startswith(".env") and part not in (".netrc", ".npmrc", "config.yaml")
                    for part in name.split("/")), "unexpected-build-config")
        expected[name] = (blob, int(length))
    require(sum(length for _, length in expected.values()) <= limit, "build-input-too-large")
    archive = git(repo, "archive", "--format=tar", oid, "--", *names)
    require(len(archive) <= limit, "build-input-too-large")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        for item in tar:
            parts = item.name.split("/")
            require(parts[0] in names and all(p not in ("", ".", "..") for p in parts),
                    "unexpected-source-path")
            if item.isdir():
                continue
            require(item.isreg() and item.name in expected, "unsupported-build-input")
            blob, length = expected.pop(item.name)
            require(length == item.size, "wrong-build-input")
            data = tar.extractfile(item).read()
            if item.name in locks:
                require(sha256(data) == digest(locks.pop(item.name)), "changed-offline-dependency")
            content = hashlib.sha1(b"blob %d\0" % length + data, usedforsecurity=False)
            require(content.hexdigest().encode() == blob, "wrong-build-input")
    require(not expected and not locks, "incomplete-source-archive")
    return archive


def pack(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(data)
            item.mode = 0o555 if name == "ae" else 0o444
            tar.addfile(item, io.BytesIO(data))
    return output.getvalue()


def unpack(raw, count, maximum):
    require(len(raw) <= maximum, "isolated-archive-too-large")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
        for item in tar:
            require(item.isreg() and not item.sparse and len(files) < count
                    and item.name not in files and 0 < item.size <= len(raw), "invalid-isolated-tar")
            files[item.name] = tar.extractfile(item).read()
    require(len(files) == count, "invalid-isolated-tar")
    return files


def platform(spec):
    os_name, arch = spec["platform"].split("/")
    return dict(os=os_name, architecture=arch)


def descriptor(media, raw):
    return dict(mediaType=media, digest=sha256(raw), size=len(raw))


def blob_name(desc):
    return "blobs/sha256/" + desc["digest"][7:]


def binary(raw, spec, name="ae"):
    # The archive from docker cp is never extracted to the host.
    files = unpack(raw, 1, spec["maximum"] + MIB)
    require(name in ("ae", "ai-efficiency-server") and files.keys() == {name}, "wrong-build-output")
    data = files[name]
    machine = {"arm64": 183, "amd64": 62}[platform(spec)["architecture"]]
    require(64 <= len(data) <= spec["maximum"] and data.startswith(b"\x7fELF\x02\x01")
            and int.from_bytes(data[18:20], "little") == machine, "wrong-isolated-elf")
    return data


def package(spec, executable):
    """No tags, entrypoint scripts, credentials, host mounts or ambient base image."""
    layer = pack({"ae": executable})
    layer_ref = descriptor(LAYER, layer)
    labels = {"org.opencontainers.image.revision": spec["commit"],
              "org.opencontainers.image.version": spec["version"],
              "ae.isolated.tree": spec["tree"], "ae.isolated.build": fingerprint(spec)}
    config = canonical({**platform(spec), "config": dict(User="65532:65532", Entrypoint=["/ae"],
                                                        Labels=labels, WorkingDir="/"),
                        "rootfs": dict(type="layers", diff_ids=[layer_ref["digest"]])})
    config_ref = descriptor(CONFIG, config)
    manifest = canonical(dict(schemaVersion=2, mediaType=MANIFEST, config=config_ref, layers=[layer_ref]))
    image = dict(descriptor(MANIFEST, manifest), platform=platform(spec))
    index = canonical(dict(schemaVersion=2, mediaType=INDEX, manifests=[image]))
    legacy = canonical([dict(Config=blob_name(config_ref), RepoTags=None, Layers=[blob_name(layer_ref)])])
    return pack({"oci-layout": LAYOUT, "index.json": index, "manifest.json": legacy,
                 blob_name(image): manifest, blob_name(config_ref): config, blob_name(layer_ref): layer})


def inspect_archive(spec, raw, original):
    """Independent inspector re-reads the completed builder and *all* original archive bytes."""
    files = unpack(raw, 6, spec["maximum"] + MIB)
    require(files.get("oci-layout") == LAYOUT and set(files) >= {"index.json", "manifest.json"}
            and pack(files) == raw, "invalid-isolated-layout")

    def content(desc, media):
        fields(desc, "digest mediaType size", "platform" if media == MANIFEST else "")
        digest(desc["digest"])
        data = files.get(blob_name(desc))
        require(data and desc["mediaType"] == media and sha256(data) == desc["digest"]
                and type(desc["size"]) is int and len(data) == desc["size"], "wrong-isolated-descriptor")
        return data

    index = files["index.json"]
    listing = fields(decode(index), "schemaVersion mediaType manifests")
    require(listing["schemaVersion"] == 2 and listing["mediaType"] == INDEX
            and type(listing["manifests"]) is list and len(listing["manifests"]) == 1, "wrong-isolated-index")
    image = listing["manifests"][0]
    manifest = fields(decode(content(image, MANIFEST)), "schemaVersion mediaType config layers")
    require(image.get("platform") == platform(spec) and manifest["schemaVersion"] == 2
            and manifest["mediaType"] == MANIFEST and type(manifest["layers"]) is list
            and len(manifest["layers"]) == 1, "wrong-isolated-manifest")
    layer_ref = manifest["layers"][0]
    config_ref = manifest["config"]
    layer = content(layer_ref, LAYER)
    require(layer == pack({"ae": original}), "wrong-isolated-binary")
    config = fields(decode(content(config_ref, CONFIG)), "architecture os config rootfs")
    runtime = fields(config["config"], "User Entrypoint Labels WorkingDir")
    require(config["os"] + "/" + config["architecture"] == spec["platform"]
            and config["rootfs"] == dict(type="layers", diff_ids=[sha256(layer)])
            and runtime["User"] == "65532:65532" and runtime["WorkingDir"] == "/"
            and runtime["Entrypoint"] == ["/ae"] and runtime["Labels"] == {
                "ae.isolated.build": fingerprint(spec), "ae.isolated.tree": spec["tree"],
                "org.opencontainers.image.revision": spec["commit"],
                "org.opencontainers.image.version": spec["version"]}, "wrong-isolated-config")
    require(decode(files["manifest.json"]) == [dict(Config=blob_name(config_ref), RepoTags=None,
                                                     Layers=[blob_name(layer_ref)])], "tagged-isolated-image")
    # Child manifest, config ID, archive, build and index have different meanings.
    artifact = dict(repository=spec["repository"], commit=spec["commit"], tree=spec["tree"],
                    build=fingerprint(spec), index=sha256(index), images={spec["platform"]: image["digest"]})
    return dict(artifact=artifact, archive=sha256(raw), config=manifest["config"]["digest"],
                binary=sha256(original), version=spec["version"])


def pinned_original(root, slot, proof, platform_name, maximum):
    """Re-read approved local descriptor bytes. A build report alone cannot satisfy this."""
    from .store import folder, read
    require(slot in ("previous", "red"), "wrong-original-image")
    base = folder(root / "field-inputs")
    index = read(base / (slot + ".index"), 4 * MIB)
    child = read(base / (slot + ".manifest"), 4 * MIB)
    identity = dict(commit=proof["artifact"]["commit"], version=proof["version"], platform=platform_name,
                    index=sha256(index), child=sha256(child), config=proof["config"], binary=proof["binary"])
    source = read(base / (slot + ".json"))
    require(identity["index"] == proof["artifact"]["index"]
            and identity["child"] == proof["artifact"]["images"][platform_name]
            and sha256(source) == proof["source"], "unanchored-original-image")
    record = fields(decode(source), "identity origin")
    require(record["identity"] == identity and record["origin"] == proof["origin"], "wrong-original-source")
    listing, manifest = decode(index), decode(child)
    require(listing["schemaVersion"] == manifest["schemaVersion"] == 2 and listing["mediaType"] in (
            INDEX, "application/vnd.docker.distribution.manifest.list.v2+json"), "wrong-original-index")
    members = [row for row in listing["manifests"] if
               (row.get("platform", {}).get("os"), row.get("platform", {}).get("architecture"))
               == tuple(platform_name.split("/"))]
    require(len(members) == 1 and members[0]["digest"] == identity["child"] and members[0]["size"] == len(child)
            and members[0]["mediaType"] == manifest["mediaType"]
            and manifest["mediaType"] in (MANIFEST, "application/vnd.docker.distribution.manifest.v2+json")
            and manifest["config"]["digest"] == identity["config"] and manifest["layers"]
            and all(digest(layer["digest"]) and type(layer["size"]) is int and layer["size"] > 0
                    for layer in manifest["layers"])
            and sum(layer["size"] for layer in manifest["layers"]) <= maximum, "wrong-original-manifest")
    # Preserve the actual descriptor types along with the pinned bytes. A
    # daemon-side conversion is not evidence for the original child digest.
    media = dict(index=listing["mediaType"], child=manifest["mediaType"])
    if proof.get("reproduce", {}).get("storage") == "local-oci":
        media["transport"] = sha256(import_index(manifest["mediaType"], child)[1])
    return media


def import_index(media, child):
    entry = dict(descriptor(media, child), platform=dict(os="linux", architecture="arm64"))
    return entry, canonical(dict(schemaVersion=2, mediaType=INDEX, manifests=[entry]))


class OriginalLayer:
    """Read only the published server file, while hashing all tar bytes including padding."""

    def __init__(self, stream, maximum):
        self.stream, self.remaining = stream, maximum
        self.size, self.digest = 0, hashlib.sha256()

    def read(self, length):
        chunk = self.stream.read(min(length, self.remaining + 1))
        self.remaining -= len(chunk)
        require(self.remaining >= 0, "unapproved-image-size")
        self.size += len(chunk)
        self.digest.update(chunk)
        return chunk

    def server(self, previous):
        # No extraction or link following on the host. Apply deletions in layer order.
        target = "app/ai-efficiency-server"
        removed, current = False, None
        with tarfile.open(fileobj=self, mode="r|") as layer:
            for item in layer:
                path = item.name.removeprefix("./")
                if path in (".wh..wh..opq", ".wh.app", "app/.wh..wh..opq", "app/.wh.ai-efficiency-server"):
                    removed = True
                elif path == "app":
                    require(item.isdir(), "wrong-original-path")
                elif path == target:
                    require(item.isreg() and not item.sparse and current is None, "wrong-original-path")
                    with layer.extractfile(item) as body:
                        header = body.read(64)
                        require(len(header) == 64 and header.startswith(b"\x7fELF\x02\x01")
                                and int.from_bytes(header[18:20], "little") == 183, "wrong-isolated-elf")
                        h = hashlib.sha256(header)
                        while chunk := body.read(MIB):
                            h.update(chunk)
                    current = "sha256:" + h.hexdigest()
        while self.read(MIB):
            pass
        return current if current is not None or removed else previous


def local_original(root, proof, limits, *, pack_for_load=False):
    """Read a pre-authorized platform from private content storage. Never resolve tags or URLs."""
    import gzip
    from .store import folder, read

    platform_name = "linux/arm64"
    require(proof["reproduce"]["storage"] == "local-oci", "unapproved-original-import")
    media = pinned_original(root, "previous", proof, platform_name, limits["packed"])
    base = folder(root / "field-inputs")
    blobs = folder(folder(base / "blobs") / "sha256")
    manifest = read(base / "previous.manifest", 4 * MIB)
    child = proof["artifact"]["images"][platform_name]
    require(sha256(manifest) == child and proof["media"] == media, "changed-original-manifest")
    refs = decode(manifest)
    descriptor_for_load, listing = import_index(media["child"], manifest)
    files = {"oci-layout": LAYOUT, "index.json": listing, blob_name(descriptor_for_load): manifest}
    size = len(manifest)

    def content(ref):
        nonlocal size
        fields(ref, "mediaType digest size")
        length = ref["size"]
        require(type(length) is int and 0 < length <= limits["packed"] - size, "unapproved-image-size")
        raw = read(blobs / digest(ref["digest"])[7:], length)
        require(len(raw) == length and sha256(raw) == ref["digest"], "changed-original-blob")
        size += length
        if pack_for_load:
            files[blob_name(ref)] = raw
        return raw

    cfg = refs["config"]
    require(cfg["mediaType"] in (CONFIG, "application/vnd.docker.container.image.v1+json")
            and cfg["digest"] == proof["config"], "wrong-original-config")
    metadata = decode(content(cfg))
    diff_ids = metadata["rootfs"]["diff_ids"]
    require(metadata["os"] == "linux" and metadata["architecture"] == "arm64"
            and not metadata["config"].get("Volumes") and metadata["rootfs"]["type"] == "layers"
            and len(diff_ids) == len(refs["layers"]), "wrong-original-config")
    unpacked = 0
    executable = None
    for ref, expected in zip(refs["layers"], diff_ids):
        require(ref["mediaType"] in (LAYER, LAYER + "+gzip", "application/vnd.docker.image.rootfs.diff.tar.gzip")
                and proof["binary"] not in (ref["digest"], expected), "wrong-original-layer")
        raw = io.BytesIO(content(ref))
        with (raw if ref["mediaType"] == LAYER else gzip.GzipFile(fileobj=raw)) as stream:
            layer = OriginalLayer(stream, limits["unpacked"] - unpacked)
            executable = layer.server(executable)
            unpacked += layer.size
        require("sha256:" + layer.digest.hexdigest() == digest(expected), "wrong-original-layer")
    require(executable == proof["binary"], "wrong-original-executable")
    observed = dict(image=child, config=cfg["digest"], source=child, storage="local-oci",
                    packed=size, unpacked=unpacked, layers=len(diff_ids), binary=executable)
    if not pack_for_load:
        return observed, None
    # Only re-envelope the authorized child. Its descriptor and bytes are unchanged.
    # This transport index is neither the published index nor a runtime observation.
    files["manifest.json"] = canonical([dict(Config=blob_name(cfg), RepoTags=None,
                                              Layers=[blob_name(x) for x in refs["layers"]])])
    archive = pack(files)
    require(len(archive) <= limits["packed"], "unapproved-image-size")
    return observed, archive
