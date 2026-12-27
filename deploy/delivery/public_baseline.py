"""Read-only red/green/red comparisons within one public order and one private site."""
import re

from .common import canonical, decode, digest, fields, identifier, observation, require, sha256
from .flow import raw_file
from . import public_order, site_window

RUN = 50019814678
JOB = 154194865117
TAG = "v0.1.0-preview.225"
PHASES = frozenset({"provision", "inspect-promotion", "inspect-restore"})
ACTIONS = PHASES | {"preflight", "restore"}


def validate(red):
    fields(red, "index case step defect")
    digest(red["index"])
    identifier(red["case"])
    identifier(red["step"])
    observation(red["defect"])


def subject(ctx, previous):
    """Pass identifiers and the approved immutable release to the field, never the expected observations."""
    red, oracle = ctx.config["red"], ctx.requirement["oracle"]
    old = ctx.order["intent"]["previous_release"]
    target = old["target"]
    require(previous["tag"] == TAG and previous["commit"] == old["commit"] == public_order.RED
            and previous["target"] == target and previous["image"] == old["image"] != red["index"],
            "wrong-rollback-release")
    matching = [s for case in oracle["cases"] if case["id"] == red["case"]
                for s in case["steps"] if s["id"] == red["step"]]
    require(len(matching) == 1 and matching[0]["mode"] == "read"
            and observation(matching[0]["expect"]) != red["defect"], "invalid-red-comparison")
    return (dict(run=RUN, job=JOB, tag=TAG, commit=public_order.RED, index=red["index"],
                 image=old["image"], platform=target["platform"], configuration=digest(previous["configuration"]),
                 executor=oracle["executor"], case=red["case"], step=red["step"]), matching[0]["expect"])


def build_index(raw):
    # Only consume the fixed public build job's exact action digest group.
    # Never send a job log to a terminal, a journal or the field adapter.
    stamp = rb"[0-9TZ.: -]+"
    pattern = (rb"(?m)^" + stamp + rb"##\[group\]Digest\r?\n" + stamp
               + rb"(sha256:[a-f0-9]{64})\r?\n" + stamp + rb"##\[endgroup\]\r?$")
    require(0 < len(raw) <= 4 * 1024 * 1024, "missing-red-build")
    found = re.findall(pattern, raw)
    require(len(found) == 1, "missing-red-build")
    return digest(found[0].decode())


def verify_manifest(path, baseline):
    """Check the actual index and target manifest bytes independently of a tag or success flag."""
    with site_window.part():
        index = raw_file(path / "previous-index.oci")
    with site_window.part():
        child = raw_file(path / "previous-manifest.oci")
    verify_manifest_bytes(index, child, baseline)


def verify_manifest_bytes(index, child, baseline):
    """Also usable by an independent intake reader with no writable staging directory."""
    require(sha256(index) == baseline["index"] and sha256(child) == baseline["image"], "wrong-red-digest")
    root, manifest = decode(index), decode(child)
    os_name, arch = baseline["platform"].split("/")
    require(root["schemaVersion"] == manifest["schemaVersion"] == 2 and type(root["manifests"]) is list
            and digest(manifest["config"]["digest"]) and type(manifest["layers"]) is list,
            "wrong-red-manifest")
    matches = [item for item in root["manifests"] if item.get("platform", {}).get("os") == os_name
               and item["platform"].get("architecture") == arch]
    require(len(matches) == 1 and matches[0]["digest"] == baseline["image"]
            and matches[0]["size"] == len(child), "wrong-red-platform")


def verify_field(job, result, path):
    """Validate privately retained source projections on execution and again on independent lookup."""
    request, data = job.request, result["data"]
    action, scope = request["action"], request["scope"]
    if action not in ACTIONS or result["outcome"] != "done":
        return
    baseline = request["arguments"]["baseline"]
    if action == "preflight":
        verify_manifest(path, baseline)
        require(canonical(data["baseline"]) == canonical(baseline), "wrong-red-digest")
        return
    if action == "restore":
        require(data["active"] == {key: baseline[key] for key in ("commit", "image")}, "wrong-red-digest")
        return
    comparison = fields(data["comparison"], "runtime probe saves actual")
    site = data if action == "provision" else scope
    common = dict(request=job.accepted["request"], operation=job.accepted["operation"],
                  environment=site["environment"], fixture=site["fixture"])

    def read(name, source, keys):
        with site_window.part():
            raw = raw_file(path / (name + ".json"))
        require(sha256(raw) == digest(comparison[name]), "wrong-comparison-source")
        record = fields(decode(raw), "request operation environment fixture source at instance " + keys)
        require(record["source"] == source and all(record[k] == v for k, v in common.items())
                and digest(record["instance"]) and type(record["at"]) is int
                and result["started_at"] <= record["at"] <= data["observed_at"] <= result["at"],
                "wrong-comparison-source")
        return record

    green = action == "inspect-promotion"
    runtime = read("runtime", "colima-inspect", "platform commit index image" + ("" if green else " configuration"))
    probe = read("probe", "read-only-probe", "executor case step actual")
    saves = read("saves", "business-save-audit", "since attempts committed before after")
    active = (dict(commit=scope["candidate"], index=scope["index"], image=scope["image"]) if green else
              {k: baseline[k] for k in ("commit", "index", "image", "configuration")})
    require(all(runtime[k] == v for k, v in active.items()) and runtime["platform"] == baseline["platform"]
            and runtime["instance"] == probe["instance"] == saves["instance"], "wrong-comparison-runtime")
    require(all(probe[k] == baseline[k] for k in ("executor", "case", "step"))
            and observation(probe["actual"]) == observation(comparison["actual"]), "wrong-comparison-probe")
    require(type(saves["since"]) is int and result["started_at"] <= saves["since"] <= runtime["at"]
            <= probe["at"] <= saves["at"] and type(saves["attempts"]) is type(saves["committed"]) is int
            and saves["attempts"] == saves["committed"] == 0 and digest(saves["before"]) == saves["after"],
            "business-save-detected")


def compare(run, data, *, green=False):
    comparison = fields(data["comparison"], "actual runtime probe saves")
    expected = run.native.green if green else run.native.config["red"]["defect"]
    require(observation(comparison["actual"]) == expected, "wrong-rehearsal-observation")
    run.bind(comparison, origin=run.application_facts)
    for key in ("runtime", "probe", "saves"):
        run.original(digest(comparison[key]))
