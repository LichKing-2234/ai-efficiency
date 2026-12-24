"""Explicit Colima engines only. No Docker daemon discovery or pull."""
import json
import os
import platform
import re
import stat
import subprocess
from pathlib import Path

from delivery.common import Blocked, ROOT, decode, fingerprint, require, sha256
from delivery.flow import wire

from .capacity import GUEST_SAMPLE, backing_identity, sample
from .policy import HELPERS, check_target, container_name, project, target, volume_name
from . import store

PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
NATIVE = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}
ID = re.compile("[0-9a-f]{64}")
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
MANIFESTS = (OCI_MANIFEST, "application/vnd.docker.distribution.manifest.v2+json")
INFO = ("ID", "Name", "OSType", "Architecture", "DockerRootDir")
MANAGED_INFO = (*INFO, "ServerVersion", "DriverStatus")
IMAGE = ("Id", "Os", "Architecture", "Size", "Config.Volumes", "Descriptor")
PLUGINS = ("buildx", "compose")
CONTAINER = ("Id", "Name", "Image", "ImageManifestDescriptor", "Config.Labels", "Config.User",
             "Config.Entrypoint", "Config.Cmd", "Config.Healthcheck", "HostConfig", "Mounts",
             "NetworkSettings.Networks", "NetworkSettings.Ports", "State.Status", "State.ExitCode",
             "State.StartedAt", "RestartCount")


def engine_identity(info, native, name="colima"):
    arch = NATIVE.get(info["Architecture"])
    require(arch and arch == NATIVE.get(native) and info["OSType"] == "linux"
            and info["Name"] == name and info["DockerRootDir"] == "/var/lib/docker"
            and info["ID"], "wrong-colima-engine")
    if name != "colima":
        # Core v0.9.0-2 bundles Docker Engine 28.4.0. The desktop CLI version is independent.
        require(info.get("ServerVersion") == "28.4.0" and
                ["driver-type", "io.containerd.snapshotter.v1"] in (info.get("DriverStatus") or []),
                "wrong-colima-image-store")
    return fingerprint(info), "linux/" + arch


def prefix():
    return Path("/opt/homebrew" if platform.machine() == "arm64" else "/usr/local")


def _command(program, args, pin, *, data=None, timeout=30, extra=None):
    executable = prefix() / "bin" / program
    require((program in ("docker", "colima") or program == "limactl" and args == ["--version"])
            and executable.is_file() and os.access(executable, os.X_OK) and sha256(executable.read_bytes()) == pin,
            "wrong-colima-client")
    env = dict(PATH=PATH, LC_ALL="C", DOCKER_CLI_HINTS="false")
    if not extra or "HOME" not in extra:
        env["HOME"] = str(Path.home())
    source = dict(stdin=data) if hasattr(data, "fileno") else dict(input=data or b"")
    try:
        result = subprocess.run([executable, *args], cwd="/", env={**env, **(extra or {})},
                                **source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked("isolated-command-unknown") from None
    require(result.returncode == 0, "isolated-command-failed", exit_code=result.returncode)
    return result.stdout


def _projection(names):
    return "\n".join("{{json ." + key + "}}" for key in names)


def _read(names, raw):
    values = raw.splitlines()
    require(len(values) == len(names), "missing-colima-fields")
    return dict(zip(names, map(decode, values)))


def environment_projection(expected):
    """Emit only indices, never environment values, even when the runtime does not match."""
    # All values come from Resource.environment. Docker injects the two ephemeral
    # keys from the private process environment, so only check their shape here.
    template = ['env,{{range .Config.Env}}{{$name := index (split . "=") 0}}']
    for index, entry in enumerate(expected):
        name, fixed, _ = entry.partition("=")
        if fixed:
            condition = "eq . " + json.dumps(entry)
        else:
            require(name in ("AE_AUTH_JWT_SECRET", "AE_ENCRYPTION_KEY"), "unknown-ephemeral-key")
            condition = f"eq (len .) {len(name) + 1 + 64}"
        template.append('{{if eq $name ' + json.dumps(name) + '}}{{if ' + condition + '}}' +
                        str(index) + ',{{else}}invalid,{{end}}{{end}}')
    template.append("{{end}}")
    return "".join(template)


def client_layout(root, endpoint, *, create=False, name="colima"):
    """Write the fixed, credential-free client metadata once, then check exact bytes and paths."""
    plugins = prefix() / "lib/docker/cli-plugins"
    context = sha256(name.encode())[7:]
    expected = {
        "config.json": wire(dict(currentContext=name, cliPluginsExtraDirs=[str(plugins)])),
        "contexts/meta/" + context + "/meta.json": wire(dict(Name=name, Metadata={},
            Endpoints=dict(docker=dict(Host=endpoint, SkipTLSVerify=False)))),
    }
    for folder in (root, root / "contexts", root / "contexts/meta", root / "contexts/meta" / context):
        store.folder(folder, create=create, exclusive=create)
    for path, raw in expected.items():
        if create:
            store.put(root / path, raw)
        require(store.read(root / path) == raw, "changed-docker-config")
    paths = {p.relative_to(root).as_posix() for p in root.rglob("*")}
    require(paths == {*expected, "contexts", "contexts/meta", "contexts/meta/" + context},
            "changed-docker-config")
    return fingerprint({path: sha256(raw) for path, raw in expected.items()})


def plugin_files(clients):
    paths = {}
    for name in PLUGINS:
        path = prefix() / "lib/docker/cli-plugins" / ("docker-" + name)
        require(path.is_file() and os.access(path, os.X_OK) and sha256(path.read_bytes()) == clients[name],
                "wrong-docker-plugin")
        paths[name] = path
    return paths


def plugin_resolution(rows, paths):
    resolved = {}
    for name in PLUGINS:
        matches = [p for p in rows if p.get("Name") == name]
        require(len(matches) == 1 and not matches[0].get("Err") and matches[0].get("Version")
                and Path(matches[0]["Path"]) in (paths[name], paths[name].resolve(strict=True)),
                "wrong-docker-plugin-resolution")
        resolved[name] = fingerprint(matches[0])
    return resolved


def image_address(info, child, config):
    # Docker API 1.51 exposes the local image ID separately from the OCI descriptor.
    # Accept a configuration-based engine ID only with its own untagged listing and exact child.
    local = info["Id"]
    require(local in (child, config) and (local == child or info.get("listed") == local + " <none> <none>")
            and (info.get("Descriptor") or {}).get("digest") == child, "wrong-isolated-local-image")
    return local


def helper_image(role, info, s):
    pin = s["helpers"][role]
    volumes = {"postgres": {"/var/lib/postgresql/data"}, "redis": {"/data"}}
    descriptor = info["Descriptor"]
    accepted = {(kind, pin["source"]) for kind in MANIFESTS}
    target_id = image_address(info, pin["source"], pin["config"]) if "managed" in s else pin["config"]
    require(info["Id"] == target_id and info["Os"] + "/" + info["Architecture"] == s["platform"]
            and (descriptor.get("mediaType"), descriptor["digest"]) in accepted
            and set(info["Config.Volumes"] or {}) == volumes.get(role, set())
            and 0 < info["Size"] <= image_limit(s, role),
            "unapproved-local-image")


def image_limit(s, role):
    limits = s["limits"]["images"][role]
    # Modern containerd reports stored content plus unpacked snapshot usage.
    return limits["unpacked"] + (limits["packed"] if "managed" in s else 0)


def application_image(info, s, proof):
    artifact = proof["artifact"]
    child = artifact["images"][s["platform"]]
    descriptor = info["Descriptor"]
    media = (proof["media"] if "origin" in proof else
             dict(index="application/vnd.oci.image.index.v1+json", child=OCI_MANIFEST))
    # Some stores report the OCI index here. The created and running
    # containers must still identify exactly its independently checked child.
    approved = {(media["child"], child), (media["index"], artifact["index"])}
    if proof.get("reproduce", {}).get("storage") == "local-oci":
        # The constrained single-child transport is recomputed from the signed
        # original bytes. Only ImageManifestDescriptor can identify a running child.
        approved.add(("application/vnd.oci.image.index.v1+json", media["transport"]))
    target_id = proof["config"]
    if "managed" in s:
        target_id = image_address(info, child, proof["config"])
        approved = {(media["child"], child)}
    require(info["Id"] == target_id and info["Os"] + "/" + info["Architecture"] == s["platform"]
            and not info["Config.Volumes"] and (descriptor["mediaType"], descriptor["digest"]) in approved,
            "wrong-isolated-local-image")
    result = dict(image=child, source=descriptor["digest"], config=proof["config"])
    if "listed" in info:
        result.update(listed=info["listed"], local_id=target_id)
    return result


class Colima:
    # Legacy, fixed private policy only. Public jobs must bind the dedicated owner before any client use.
    profile, context = None, "colima"

    def __init__(self, s, private, *, backing=None):
        self.s = s
        self.images = {}
        self.backing = backing
        root = Path(private)
        require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir()
                and root.stat().st_uid == os.getuid() and stat.S_IMODE(root.stat().st_mode) == 0o700
                and not root.is_relative_to(ROOT.parent.parent)
                and sha256(os.fsencode(root)) == s["workspace"], "wrong-isolated-private-root")
        self.private = root
        self.client_dir = root / "field" / ("docker-" + s["anchor"][7:]) if "buildx" in s["clients"] else None
        if "managed" in s:
            from .profile import Profile
            self.profile = Profile(root, s["anchor"], s["clients"])
            self.context = self.profile.context

    def client(self, *, create=False):
        if self.profile is not None:
            self.profile.assert_owner(self.s["managed"]["profile"])
            socket = self.profile.socket
        else:
            require(not self.s.get("refs", {}).get("public"), "dedicated-profile-required")
            socket = Path.home() / ".colima/default/docker.sock"
        endpoint = "unix://" + str(socket)
        require(socket.is_socket() and socket.stat().st_uid == os.getuid(), "wrong-colima-context")
        if self.client_dir is None:
            return endpoint, None
        return endpoint, client_layout(self.client_dir, endpoint, create=create, name=self.context)

    def _client(self, *args, **options):
        if self.client_dir is not None:
            directory = str(self.client_dir)
            extra = options.get("extra") or {}
            require(set(extra) <= {"AE_AUTH_JWT_SECRET", "AE_ENCRYPTION_KEY"}, "unexpected-client-environment")
            options["extra"] = dict(HOME=directory, DOCKER_CONFIG=directory, **extra)
            args = ("--config", directory, *args)
        return _command("docker", args, self.s["clients"]["docker"], **options)

    def resolve(self):
        # Resolve the explicit context, then pin the *actual* command to that Unix
        # socket. An empty client config prevents ambient proxy and auth injection.
        endpoint, _ = self.client()
        ctx = self._client("--context", self.context, "context", "inspect", self.context,
                           "--format", "{{.Endpoints.docker.Host}}")
        require(ctx.strip() == endpoint.encode(), "wrong-colima-context")
        client = (["--config", "/var/empty"] if self.client_dir is None else []) + ["--host", endpoint]
        names = MANAGED_INFO if self.profile is not None else INFO
        info = _read(names, self._client(*client, "info", "--format", _projection(names)))
        return client, engine_identity(info, platform.machine(), self.context)

    def docker(self, *args, **options):
        client, actual = self.resolve()
        require(actual == (self.s["engine"], self.s["platform"]), "colima-engine-drift")
        return self._client(*client, *args, **options)

    def facilities(self):
        check_target(target(self.s))
        require(backing_identity(self.backing) == self.s["backing"], "wrong-colima-backing")
        if self.client_dir is not None:
            paths = plugin_files(self.s["clients"])
            actual = self.docker("info", "--format", "{{json .ClientInfo.Plugins}}")
            self.plugins = plugin_resolution(decode(actual), paths)
        # Host and VM are remeasured, never supplied by a request or reused after approval.
        if self.profile is not None:
            self.profile.assert_owner(self.s["managed"]["profile"])
            self.profile.verify_isolation(self.s["managed"]["negative"])
            raw = self.profile.guest(GUEST_SAMPLE)
        else:
            require(not self.s.get("refs", {}).get("public"), "dedicated-profile-required")
            raw = _command("colima", ["ssh", "--profile", "default", "--", "sh", "-ec", GUEST_SAMPLE],
                           self.s["clients"]["colima"])
        return sample(self.private, raw, self.backing, self.s["backing"], self.s["limits"])

    def inspect_image(self, child, config):
        if self.profile is None:
            return _read(IMAGE, self.docker("image", "inspect", "--format", _projection(IMAGE), config))
        # No speculative pulls or alternative inspect retries. Select one untagged ID and prove its target.
        if (child, config) not in self.images:
            rows = self.docker("image", "ls", "-a", "--no-trunc", "--format",
                               "{{.ID}} {{.Repository}} {{.Tag}}").decode().splitlines()
            aliases = {child, config}
            matches = [row for row in rows if row.partition(" ")[0] in aliases]
            require(len(aliases) == 2 and len(matches) == 1, "ambiguous-local-image")
            local = matches[0].partition(" ")[0]
            require(matches[0] == local + " <none> <none>", "foreign-private-image")
            info = _read(IMAGE, self.docker("image", "inspect", "--format", _projection(IMAGE), local))
            info["listed"] = matches[0]
            require(image_address(info, child, config) == local and info["Descriptor"]["mediaType"] in MANIFESTS
                    and info["Os"] + "/" + info["Architecture"] == "linux/arm64", "wrong-isolated-local-image")
            self.images[child, config] = info
        return self.images[child, config]

    def inspect_helper(self, role):
        image = self.s["helpers"][role]
        info = self.inspect_image(image["source"], image["config"])
        helper_image(role, info, self.s)
        return info

    def preflight(self):
        report = self.facilities()
        for role in HELPERS:
            self.inspect_helper(role)
        return report

    def read_image(self, proof):
        info = self.inspect_image(proof["artifact"]["images"][self.s["platform"]], proof["config"])
        slot = "candidate" if "archive" in proof else (
            "red" if proof["artifact"]["commit"] == self.s["red"] and "reproduce" not in proof else "previous")
        require(0 < info["Size"] <= image_limit(self.s, slot),
                "unapproved-image-size")
        return application_image(info, self.s, proof)

    def inventory(self, *, exclude=()):
        # No environment, commands, mount paths, credentials or other tenants' data.
        # Keep only the set digests. Use exact IDs for the exclusion, never a prefix.
        ignored = set(exclude)
        result = {}
        for name, args in (("containers", ("container", "ls", "-a", "--no-trunc", "--format",
                                           "{{.ID}} {{.State}}")),
                           ("networks", ("network", "ls", "-q", "--no-trunc")),
                           ("volumes", ("volume", "ls", "-q"))):
            rows = self.docker(*args).decode().splitlines()
            require(all(row and row.strip() == row for row in rows)
                    and len(rows) == len(set(rows)), "ambiguous-local-inventory")
            keys = {row.split()[0] for row in rows}
            removed = keys & ignored if name != "networks" else set()
            ignored -= removed
            result[name] = fingerprint(sorted(row for row in rows if row.split()[0] not in removed))
        require(not ignored, "missing-owned-resource")
        return result

    def vacant(self, *names):
        require(names and all(re.fullmatch("[a-z0-9-]+", name) for name in names), "invalid-isolated-name")
        matches = self.docker("container", "ls", "-aq", "--no-trunc", "--filter",
                              "name=^/(" + "|".join(names) + ")$")
        require(not matches.strip(), "isolated-name-conflict")

    def vacant_projects(self, slots, *, builder=None):
        subjects = [dict(self.s, slot=slot) for slot in slots]
        if builder is not None:
            require(list(slots) == ["candidate"] and ID.fullmatch(builder), "invalid-colima-resource")
            name = container_name(subjects[0], "builder")
            out = self.docker("container", "ls", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$")
            require(out.decode().split() == [builder], "changed-isolated-builder")
        self.vacant(*(container_name(s, role) for s in subjects
                      for role in ("probe", "postgres", "redis", "app", "builder")
                      if role != "builder" or builder is None))
        names = [volume_name(s, role) for s in subjects for role in ("postgres", "redis")]
        networks = [container_name(s, "probe") for s in subjects]
        for kind, reserved in (("volume", names), ("network", networks)):
            matches = self.docker(kind, "ls", "-q", "--filter", "name=^(" + "|".join(reserved) + ")$")
            require(not matches.strip(), "isolated-name-conflict")
        # Do not adopt an existing compose project even if it used different role names.
        for s in subjects:
            label = "label=com.docker.compose.project=" + project(s)
            require(not self.docker("container", "ls", "-aq", "--filter", label).strip(),
                    "isolated-name-conflict")
            label = "label=ae.isolated.project=" + project(s)
            ids = self.docker("container", "ls", "-aq", "--no-trunc", "--filter", label)
            require(ids.decode().split() == ([] if builder is None else [builder]), "isolated-name-conflict")
            for kind in ("network", "volume"):
                require(not self.docker(kind, "ls", "-q", "--filter", label).strip(), "isolated-name-conflict")

    def inspect(self, key, *, environment=()):
        require(type(key) is str and ID.fullmatch(key), "invalid-colima-resource")
        projection = _projection(CONTAINER)
        if environment:
            projection += "\n" + environment_projection(environment)
        raw = self.docker("container", "inspect", "--format", projection, key)
        if environment:
            raw, _, report = raw.rstrip(b"\n").rpartition(b"\n")
            tokens = report.split(b",")
            require(tokens[0] == b"env" and tokens[-1] == b"" and len(tokens) == len(environment) + 2
                    and set(tokens[1:-1]) == {str(n).encode() for n in range(len(environment))},
                    "wrong-isolated-environment")
        info = _read(CONTAINER, raw)
        require(info["Id"] == key, "invalid-colima-resource")
        return info

    def owned(self, role, labels):
        """Check name and owner using IDs only. Never inspect a colliding workload."""
        name = container_name(self.s, role)
        lookup = ("container", "ls", "-aq", "--no-trunc", "--filter", "name=^/" + name + "$")
        ids = self.docker(*lookup).decode().split()
        if not ids:
            return None
        filters = [word for k, v in labels.items() for word in ("--filter", "label=" + k + "=" + v)]
        require(len(ids) == 1 and ID.fullmatch(ids[0])
                and self.docker(*lookup, *filters).decode().split() == ids, "isolated-name-conflict")
        info = self.inspect(ids[0])
        require(info["Name"] == "/" + name and all(info["Config.Labels"].get(k) == v for k, v in labels.items()),
                "isolated-name-conflict")
        return info

    def volume(self, name, labels, owner=None):
        require(name in {volume_name(self.s, role) for role in ("postgres", "redis")},
                "invalid-isolated-volume")
        keys = ("Name", "Driver", "Scope", "Options", "Labels")
        raw = self.docker("volume", "inspect", "--format", _projection(keys), name)
        volume = _read(keys, raw)
        owners = self.docker("container", "ls", "-aq", "--no-trunc", "--filter", "volume=" + name)
        require(volume["Name"] == name and volume["Driver"] == "local" and volume["Scope"] == "local"
                and not volume["Options"] and volume["Labels"] == labels
                and owners.decode().split() == ([] if owner is None else [owner]), "shared-isolated-volume")
        return name

    def run_probe(self, cid, script, *args, timeout=75):
        require(ID.fullmatch(cid), "invalid-colima-resource")
        return decode(self.docker("exec", cid, "python3", "-I", "-B", "-c", script, *args, timeout=timeout))
