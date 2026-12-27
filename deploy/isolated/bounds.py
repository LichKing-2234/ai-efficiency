"""Public capacity evidence. Parse immutable descriptors, never turn a transfer total into a disk bound."""
import tarfile

from delivery.common import decode, digest, fields, fingerprint, require, sha256

from . import artifact, capacity, materials, public_inputs
from .capacity import GIB, MIB, size

BASES = (*materials.HELPERS, "previous")
# The plan custodian must independently establish these ceilings (and retain their sources).
# They are neither measurements of a future build nor a replacement for live free-space checks.
ITEMS = (*capacity.FLOORS, *BASES, "builder_overlay", "probe_overlay", "packages",
         "candidate", "root_used", "data_used")


def original(value, pin):
    require(type(value) is str and 0 < len(value.encode()) <= 4*MIB
            and sha256(value.encode()) == digest(pin), "wrong-volume-origin")
    return decode(value.encode())


def manifest(name, raw, child, parent):
    data = original(raw, child)
    require(type(data["schemaVersion"]) is int and data["schemaVersion"] == 2
            and data["mediaType"] in (artifact.MANIFEST, materials.DOCKER)
            and type(data["layers"]) is list and data["layers"]
            and data["config"]["mediaType"] in materials.CONFIGS, "wrong-volume-manifest")
    if parent:
        entry = public_inputs.probe_descriptor(parent)
        require(entry["digest"] == child and entry["size"] == len(raw.encode())
                and entry["mediaType"] == data["mediaType"], "wrong-volume-descriptor")
    else:
        require(public_inputs.IMAGE_PINS[name] == (child, data["config"]["digest"]), "wrong-helper-config")
    total = len(raw.encode())
    for desc in [data["config"], *data["layers"]]:
        fields(desc, "size digest mediaType")
        digest(desc["digest"])
        total += size(desc["size"])
    require(data["config"]["size"] <= 4*MIB and all(
        layer["mediaType"] in (artifact.LAYER, *materials.COMPRESSED) for layer in data["layers"]),
        "wrong-volume-manifest")
    # Count repeated layers too, even if the physical reader reuses the verified blob.
    return dict(child=child, packed=total, plain=sum(
        row["size"] for row in data["layers"] if row["mediaType"] == artifact.LAYER))


def validate(plan, previous, limits):
    """Only an independently anchored plan may supply non-derivable bounds. No external I/O."""
    evidence = fields(plan["bounds"], "version previous_index manifests ceilings")
    require(type(evidence["version"]) is int and evidence["version"] == 1, "wrong-volume-version")
    sources = public_inputs.validate_sources(plan["sources"])
    original(evidence["previous_index"], previous["index"])
    parents = dict(probe=sources["probe_index"], previous=evidence["previous_index"])
    inputs = fields(evidence["manifests"], " ".join(BASES))
    pins = dict(sources["images"], previous=previous["child"])
    image = {k: manifest(k, inputs[k], pins[k], parents.get(k)) for k in BASES}
    upper = fields(evidence["ceilings"], " ".join(ITEMS))
    caps = {}
    for key, row in upper.items():
        fields(row, "origin bytes")
        require(digest(row["origin"]) not in {*pins.values(), previous["index"], public_inputs.DISK_SHA256},
                "wrong-capacity-origin")
        caps[key] = size(row["bytes"])
    require(all(caps[k] == limits[k] for k in capacity.FLOORS), "unbacked-runtime-limit")
    slots = limits["images"]
    require(slots["red"] == slots["previous"], "wrong-recovery-capacity")
    wheels = sum(row["size"] for row in sources["wheels"].values())
    require(caps["previous"] >= 64 and min(caps["builder_overlay"], caps["probe_overlay"]) >= tarfile.RECORDSIZE,
            "unbacked-image-limit")  # minimum ELF header and one tarfile record per generated layer
    require(wheels < caps["packages"] <= caps["builder_overlay"] + wheels
            and caps["packages"] <= slots["builder"]["unpacked"] + slots["probe"]["unpacked"],
            "unbacked-package-limit")
    for key, row in image.items():
        extra = caps.get(key + "_overlay", 0)
        require(caps[key] >= row["plain"] and slots[key]["packed"] >= row["packed"] + extra
                and slots[key]["unpacked"] >= caps[key] + extra, "unbacked-image-limit")
    require(64 <= caps["candidate"] == slots["candidate"]["unpacked"]
            and slots["candidate"]["packed"] >= caps["candidate"] + MIB, "unbacked-candidate-limit")
    return dict(images=image, ceilings=caps, evidence=fingerprint(evidence))


def guest(peak, vm, certified):
    used = {k: certified["ceilings"][k + "_used"] for k in ("root", "data")}
    result = dict(peak, certified=certified, occupied=used)
    require(all(vm[k]*GIB >= peak["guest"][k] + used[k] for k in used),
            "insufficient-planned-disk", capacity=result)
    return result
