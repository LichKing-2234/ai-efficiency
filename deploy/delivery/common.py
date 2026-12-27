"""Strict, non-echoing input and order validation shared by all gates."""
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAX_AGE = 300
PLATFORMS = ("linux/amd64", "linux/arm64")
PROJECTIONS = ("annotations", "scheduling", "security")
REVIEW_ROLES = ("implementation", "first", "second")
UNAVAILABLE = "invalid-input-or-unavailable"


class Blocked(Exception):
    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = details


def require(condition, reason, **details):
    if not condition:
        raise Blocked(reason, **details)


def invalid_fields(required):
    return {"reason": "invalid-fields", "required": required.split()}


def fields(value, required, optional=""):
    need = set(required.split())
    if type(value) is not dict or not need <= value.keys() <= need | set(optional.split()):
        raise Blocked(**invalid_fields(required))
    return value


def identifier(value):
    require(type(value) is str and 0 < len(value) <= 512 and value.strip()
            and value.isprintable(), "invalid-id")
    return value


def digest(value):
    require(type(value) is str and re.fullmatch(r"sha256:[a-f0-9]{64}", value)
            and value != "sha256:" + "0" * 64, "invalid-digest")
    return value


def observation(value):
    """An HTTP status or the digest of a suite-defined state vector."""
    if type(value) is str:
        return digest(value)
    require(type(value) is int and 100 <= value <= 599, "invalid-observation")
    return value


def commit(value):
    require(type(value) is str and re.fullmatch(r"[a-f0-9]{40}", value)
            and value != "0" * 40, "invalid-commit")
    return value


def label(value):
    require(type(value) is str and len(value) <= 63 and
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", value), "invalid-label")
    return value


def unique_object(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj), "duplicate-json-key")
    return obj


def invalid_number(_):
    raise Blocked("invalid-json-number")


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_float=invalid_number, parse_constant=invalid_number)


def read(path):
    return decode(Path(path).read_bytes())


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def version_result(tool):
    return {"version": 1, "tool": tool}


def response_bytes(result, ok):
    return canonical(dict(result, ok=ok, deployment_authorized=False)) + b"\n"


def sha256(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def fingerprint(value):
    return sha256(canonical(value))


def record_digests(body):
    """The canonical JSON bytes and the same complete record on the wire."""
    return sha256(body), sha256(body + b"\n")


def proof_rows(rows):
    """A declared record collection and its rows, never individual field values."""
    if type(rows) in (dict, list) and rows:
        yield rows
        for item in rows.values() if type(rows) is dict else rows:
            if type(item) is dict and item:
                yield item


def isolated_files(root, *, tests=False):
    """Only an explicit, reviewed, same-tree inventory can add field dependencies."""
    index, runtime = root / "isolated-v1.json", root.parent / "isolated"
    test_root = root.parent / "test"
    test_files = set(test_root.glob("test_delivery_isolated*.py")) if tests else set()
    if not os.path.lexists(index):
        require(not os.path.lexists(runtime) and not test_files, "missing-isolated-inventory")
        return []

    def content(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o111
                and path.resolve() == path, "unsafe-isolated-file")
        raw = path.read_bytes()
        require(b"\0" not in raw, "unsafe-isolated-file")
        raw.decode("utf-8")
        return raw

    inventory = fields(decode(content(index)), "version runtime tests")
    require(type(inventory["version"]) is int and inventory["version"] == 1
            and runtime.is_dir() and not runtime.is_symlink(), "missing-isolated-inventory")
    result = [index]
    for group, directory, pattern in (
            ("runtime", runtime, r"(?:__init__\.py|[a-z][a-z0-9_]*\.(?:py|sql))"),
            ("tests", test_root, r"test_delivery_isolated[a-z0-9_]*\.py")):
        entries = inventory[group]
        require(type(entries) is dict and entries and (group != "runtime" or any(p.endswith(".py") for p in entries))
                and all(re.fullmatch(pattern, name) and digest(anchor) for name, anchor in entries.items()),
                "invalid-isolated-inventory")
        if group == "tests" and not tests:
            continue  # runtime-only mutation copies deliberately carry no tests
        actual = test_files if group == "tests" else set(directory.iterdir())
        require(actual == {directory / name for name in entries}, "wrong-isolated-inventory")
        for path in sorted(actual):
            require(sha256(content(path)) == entries[path.name],
                    "changed-assurance-source" if group == "tests" else "changed-isolated-file")
            if group == "runtime":
                result.append(path)
    return result


def verify_intake(root=ROOT, *, application=False):
    """Only an inert inventory travels in the public overlay. Run the outer program only on C."""
    deploy = root.parent
    index = root / "intake-v1.json"
    package = deploy / "intake"
    tests = package / "tests"
    launchers = {"ae-intake", "ae-intake-peer"}
    failure = "wrong-intake-inventory"

    def read_file(path):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and path.resolve() == path
                and (info.st_mode & 0o100 if path.name in launchers else not info.st_mode & 0o111), failure)
        return path.read_bytes()

    inventory = fields(decode(read_file(index)), "version runtime tests")
    runtime, checks = inventory["runtime"], inventory["tests"]
    require(type(inventory["version"]) is int and inventory["version"] == 1
            and type(runtime) is dict and type(checks) is dict and checks
            and launchers | {"intake/__init__.py", "intake/entry.py", "intake/peer.py"} <= runtime.keys()
            and all(name in launchers or re.fullmatch(r"intake/(?:__init__|[a-z][a-z0-9_]*)\.py", name)
                    for name in runtime)
            and all(re.fullmatch(r"intake/tests/[a-z][a-z0-9_]*\.py", name) for name in checks)
            and all(digest(v) for v in (*runtime.values(), *checks.values())), failure)
    if application:
        require(not any(os.path.lexists(deploy / name) for name in (*launchers, "intake", "ae-intake.md")),
                "intake-in-application")
        return
    require(all(p.is_dir() and not p.is_symlink() for p in (package, tests))
            and set(package.iterdir()) == {tests} | {deploy / k for k in runtime.keys() - launchers}
            and set(tests.iterdir()) == {deploy / k for k in checks}, failure)
    for name, anchor in {**runtime, **checks}.items():
        require(sha256(read_file(deploy / name)) == anchor, failure)
    return fingerprint({"deploy/" + name: anchor for name, anchor in runtime.items()})


def tool_files(root=ROOT, *, tests=False):
    if any(os.path.lexists(root.parent / name) for name in ("ae-intake", "ae-intake-peer")):
        verify_intake(root)
    return [root.parent / "ae-delivery", *sorted(root.glob("*.py")),
            *sorted(root.glob("assurance-v*.json")), *sorted(root.glob("intake-v1.json")),
            *isolated_files(root, tests=tests)]


def tool_version(root=ROOT):
    # Pin the code that executes, independent of either Git checkout's HEAD.
    files = tool_files(root)
    # Keep legacy keys and distinguish e.g. delivery/__init__.py from isolated/__init__.py.
    return fingerprint({(p.name if p.parent in (root, root.parent) else str(p.relative_to(root.parent))):
                        hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def acceptance_artifact(order):
    """Single-platform orders retain the original image-only instance shape."""
    if "distribution" not in order:
        return {"image": order["image"]}
    distribution = fields(order["distribution"], "acceptance_platform mapping")
    mapping = fields(distribution["mapping"], "repository commit build index images evidence")
    platform = distribution["acceptance_platform"]
    target = order["target"]
    require(platform in PLATFORMS and platform != target["platform"], "invalid-platform-pair")
    require(mapping["commit"] == order["candidate"] and mapping["repository"] == target["repository"],
            "wrong-mapping-source")
    images = fields(mapping["images"], " ".join(PLATFORMS))
    require(images[target["platform"]] == order["image"], "wrong-target-image")
    references = [mapping["build"], mapping["index"], *images.values()]
    require(len({digest(value) for value in references}) == len(references), "ambiguous-distribution")
    return {"platform": platform, "image": images[platform], "commit": mapping["commit"],
            "index": mapping["index"], "build": mapping["build"]}


def validate_order(order, starting=False, *, colima=False):
    if starting:
        fields(order, "version tool target base", "previous_release")
        commit(order["base"])
    elif colima:
        # This grammar is never admitted by a normal v1 command or its
        # merge/gate. In particular there is no synthetic Pod or admission.
        fields(order, "version tool target candidate image suite environment fixture cases start "
                      "previous_release colima")
        digest(order["start"])
        from .local_acceptance import validate_site
        validate_site(order)
    else:
        fields(order, "version tool target candidate image suite environment fixture cases probe reserve",
               "start distribution admission previous_release")
        if "start" in order:
            digest(order["start"])
    require(type(order["version"]) is int and order["version"] == 1, "order-version")
    require(order["tool"] == tool_version(), "tool-mismatch")
    target = fields(order["target"], "context namespace workload container repository platform")
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:@/-]*", identifier(target["context"])),
            "invalid-context")
    for key in ("namespace", "workload", "container"):
        label(target[key])
    require(target["platform"] in PLATFORMS, "invalid-platform")
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)+",
                         identifier(target["repository"])), "invalid-repository")
    if "previous_release" in order:
        source = fields(order["previous_release"], "target commit image evidence")
        require(source["target"] == target, "wrong-release-target")
        commit(source["commit"])
        digest(source["image"])
    if starting:
        reserved(order)
        return order
    commit(order["candidate"])
    for key in ("image", "suite", "environment", "fixture"):
        digest(order[key])
    acceptance_artifact(order)
    if "admission" in order:
        expected = fields(order["admission"], " ".join(PROJECTIONS))
        require(len({digest(value) for value in expected.values()}) == len(PROJECTIONS),
                "ambiguous-projections")
    validate_cases(order["cases"])
    reserved(order)  # Validate the probe and sources on standalone diagnostics too.
    return order


def validate_cases(records):
    """The frozen suite and the formal order share the same case/step grammar."""
    require(type(records) is list and records, "empty-suite")
    cases = set()
    for case in records:
        fields(case, "id steps")
        require(identifier(case["id"]) not in cases, "duplicate-case")
        cases.add(case["id"])
        require(type(case["steps"]) is list and case["steps"], "empty-case")
        steps = set()
        for step in case["steps"]:
            fields(step, "id mode expect")
            require(identifier(step["id"]) not in steps, "duplicate-step")
            steps.add(step["id"])
            require(step["mode"] in ("read", "write"), "invalid-mode")
            observation(step["expect"])
    return cases


def source_evidence(order):
    if "previous_release" in order:
        yield order["previous_release"]["evidence"]
    if "distribution" in order:
        yield order["distribution"]["mapping"]["evidence"]


def reserved(order, internal=()):
    """Check each source against all internal roles before reserving its evidence."""
    names = ("tool", "image", "suite", "fixture", "environment", "start")
    result = {fingerprint(order), fingerprint(order["target"]), fingerprint([]), *internal}
    result.update(order[k] for k in names if k in order)
    result.update(order.get("admission", {}).values())
    if "colima" in order:
        result.update((fingerprint(order["colima"]), order["colima"]["field"],
                       fingerprint(order["colima"]["capacity"])))
    if "cases" in order:
        result.add(fingerprint([case["id"] for case in order["cases"]]))
    result.update(step["expect"] for case in order.get("cases", []) for step in case["steps"]
                  if type(step["expect"]) is str)
    if "probe" in order:
        pod = order["probe"]
        if type(pod) is list:
            require(pod, "empty-probe")
            require(len(pod) == 1, "multiple-probes-unsupported")
        require(type(pod) is dict and type(pod.get("spec")) is dict, "invalid-probe")
        result.add(fingerprint(pod))
        # A helper or init image is also an artifact, never independent evidence.
        spec = pod["spec"]
        for group in ("containers", "initContainers"):
            require(type(spec.get(group, [])) is list, "invalid-probe")
            for container in spec.get(group, []):
                require(type(container) is dict and "image" in container, "invalid-probe")
                result.add(identifier(container["image"]).partition("@")[2])
    if "previous_release" in order:
        source = order["previous_release"]
        result.update((source["image"], fingerprint(source)))
    if "distribution" in order:
        mapping = order["distribution"]["mapping"]
        result.update((mapping["index"], mapping["build"], fingerprint(mapping),
                       *mapping["images"].values()))
    for evidence in source_evidence(order):
        require(digest(evidence) not in result, "reused-evidence")
        result.add(evidence)
    return result


def envelope_fields(extras):
    return "target observed_at evidence challenge " + extras


def envelope(data, order, extras, challenge="initial", since=0):
    fields(data, envelope_fields(extras))
    require(data["target"] == order["target"], "wrong-target")
    require(data["challenge"] == challenge, "wrong-challenge")
    now = int(time.time())
    observed = data["observed_at"]
    require(type(observed) is int and max(since, now - MAX_AGE) <= observed <= now,
            "stale-or-future-evidence")
    require(digest(data["evidence"]) not in reserved(order) | {challenge}, "reused-evidence")
