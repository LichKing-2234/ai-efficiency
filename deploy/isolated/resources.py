"""Create-only resources and positive checks before starting any workload."""
from base64 import b32encode
from dataclasses import dataclass

from delivery.common import fingerprint, require

from .colima import ID, MANIFESTS, OCI_MANIFEST, image_address
from .policy import ROOT, build_spec, container_name, project, volume_name

PREFIX = "ae.isolated."
VOLUMES = {"postgres": "/var/lib/postgresql/data", "redis": "/data"}
ROLES = ("probe", "postgres", "redis", "app")
USERS = {"probe": "1000:1000", "postgres": "999:999", "redis": "999:999",
         "app": "65532:65532", "builder": "1000:1000"}
BUILD = r"""set -eu
umask 022
node -e '
const fs = require("node:fs")
const sockets = ["/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock"]
if (Object.keys(require("node:os").networkInterfaces()).join() !== "lo" || sockets.some(fs.existsSync))
    process.exit(31)
const socket = require("node:net").createConnection(443, "192.0.2.1")
socket.on("error", e => process.exit(e.code === "ENETUNREACH" ? 0 : 32))
socket.on("connect", () => process.exit(33))
socket.setTimeout(1000, () => process.exit(34))
'
mkdir /work/job
cp -R /src/frontend /src/backend /work/job/
cd /work/job/frontend
npm ci --offline --no-audit --no-fund --cache /opt/npm
VITE_WEB_VITALS_SAMPLE_RATE=0 npm run build
cd ../backend
mkdir -p internal/web/dist
cp -R ../frontend/dist/. internal/web/dist/
CGO_ENABLED=0 GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local GOMODCACHE=/opt/go-mod \
  go build -mod=readonly -trimpath -tags timetzdata -buildvcs=false \
  -ldflags "-X github.com/ai-efficiency/backend/internal/buildinfo.BuildVersion=$1 -X github.com/ai-efficiency/backend/internal/buildinfo.BuildCommit=$2" \
  -o /work/ae ./cmd/server
"""


# The public builder starts from a pinned Node image with a private dependency layer.
# Resolve file URLs in a throwaway lock copy only. The actual source and lock blobs stay untouched.
OFFLINE = r"""node -e 'if (process.versions.node !== "20.20.2" || process.arch !== "arm64" ||
    !process.report.getReport().header.glibcVersionRuntime) process.exit(36)'
test "$(npm --version)" = 10.8.2
tar -xzf /opt/ae-input/go.tar.gz -C /work
export PATH=/work/go/bin:$PATH GOPATH=/work/gopath GOMODCACHE=/work/go-mod GOSUMDB=off GOTOOLCHAIN=local
test "$(go version)" = "go version go1.24.3 linux/arm64"
cd /work/job/backend
GOPROXY=file:///opt/ae-input/proxy go mod download
GOPROXY=off go mod verify
mkdir /work/dependencies
cp /work/job/frontend/package.json /work/job/frontend/package-lock.json /work/dependencies/
cd /work/dependencies
node -e '
const fs = require("node:fs")
const lock = JSON.parse(fs.readFileSync("package-lock.json"))
for (const [key, spec] of Object.entries(lock.packages)) {
    if (!key) continue
    const id = Buffer.from(spec.integrity.slice(7), "base64").toString("hex")
    const file = "/opt/ae-input/npm/" + id + ".tgz"
    if (id.length !== 128 || !fs.statSync(file).isFile()) process.exit(35)
    spec.resolved = "file:" + file
}
fs.writeFileSync("package-lock.json", JSON.stringify(lock))
'
npm ci --offline --no-audit --no-fund --cache /work/npm
mv node_modules /work/job/frontend/
cd /work/job/frontend
"""
PREPARED_BUILD = (BUILD[:BUILD.index("cd /work/job/frontend")] + OFFLINE
                  + BUILD[BUILD.index("VITE_WEB_"):].replace("/opt/go-mod", "/work/go-mod"))


def application_environment(s):
    return ("AE_SERVER_MODE=release", "AE_SERVER_PORT=8082", "AE_SERVER_FRONTEND_URL=http://127.0.0.1:8081",
            "AE_DB_DSN=postgres://ae@127.0.0.1:5432/ae?sslmode=disable",
            "AE_REDIS_ADDR=127.0.0.1:6379", "AE_REDIS_NAMESPACE=" + cache_namespace(s),
            "AE_RELAY_URL=http://127.0.0.1:8181", "AE_VERSION_CHECK_ENABLED=false",
            "AE_STATE_DIR=/tmp", "AE_AUTH_JWT_SECRET", "AE_ENCRYPTION_KEY")


def script(name):
    return (ROOT / name).read_text(encoding="utf-8")


def stamp(s, role, origin):
    return {PREFIX + k: v for k, v in dict(order=s["anchor"], scope=fingerprint(s), role=role,
                                          request=origin, project=project(s)).items()}


def cache_namespace(s):
    # AE validates at most 63 characters. Keep all 256 bits and distinguish all slots.
    # Recovery configuration is frozen *before* the order digest is computed.
    anchor = (fingerprint(["previous", s["local"]]) if s["slot"] == "previous" and s["commit"] == s["red"]
              else s["anchor"])
    order = b32encode(bytes.fromhex(anchor[7:])).decode().rstrip("=").lower()
    return "p1-" + s["slot"][:4] + "-" + order


def previous_configuration(config, local, proof):
    """The concrete red launch specification. Ephemeral keys are represented by names only."""
    s = dict(slot="previous", platform="linux/arm64", local=local, helpers=config["helpers"], limits=config["limits"],
             commit=proof["artifact"]["commit"], red=proof["artifact"]["commit"])
    roles = {}
    for role in ROLES:
        item = resource(s, role, holder=None if role == "probe" else "0"*64, verified=proof)
        roles[role] = dict(image=item.manifest, config=item.config, user=USERS[role],
                           command=fingerprint(item.command), environment=list(item.environment))
    return dict(version=1, adapter=config["adapter"], local=local, platform=s["platform"],
                limits=config["limits"], roles=roles, binary=proof["binary"])


@dataclass(frozen=True)
class Resource:
    role: str
    config: str
    manifest: str
    network: str
    command: tuple
    environment: tuple = ()

    def memory(self, s):
        limits = s["limits"]
        return {"postgres": limits["database"], "redis": limits["cache"],
                "builder": limits["build"], "probe": limits["browser"]}.get(self.role, limits["scratch"])

    def target(self, s, machine):
        if "managed" not in s:
            return self.config
        if machine is None:
            return self.manifest
        info = machine.inspect_image(self.manifest, self.config)
        return image_address(info, self.manifest, self.config)

    def create_args(self, s, origin, *, machine=None):
        limits = s["limits"]
        role = self.role
        memory = self.memory(s)
        args = ["container", "create", "--pull=never", "--name", container_name(s, role),
                "--platform", s["platform"], "--network", self.network, "--ipc=private",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--no-healthcheck",
                "--log-driver=none", "--restart=no", "--pids-limit=512", "--cpus=2",
                "--user", USERS[role], "--memory", str(memory), "--memory-swap", str(memory),
                "--tmpfs", "/tmp:rw,mode=1777,size=" + str(limits["scratch"])]
        if role == "builder":
            args += ["--workdir", "/src"]
        else:
            args.append("--read-only")
        if role in VOLUMES:
            args += ["--mount", "type=volume,src=" + volume_name(s, role) + ",dst=" + VOLUMES[role]]
        if role == "postgres":
            args += ["--tmpfs", "/var/run/postgresql:rw,mode=0770,uid=999,gid=999,size=16777216"]
        if role == "probe":
            args += ["--shm-size", str(limits["browser"] // 2),
                     "--tmpfs", "/run/receipts:rw,noexec,mode=0700,uid=1000,gid=1000,size=" + str(limits["evidence"])]
        for key, value in stamp(s, role, origin).items():
            args += ["--label", key + "=" + value]
        for value in self.environment:
            args += ["--env", value]
        target = self.target(s, machine)
        return [*args, "--entrypoint", self.command[0], target, *self.command[1:]]

    def check(self, s, origin, info, status, *, machine=None):
        role = self.role
        host = info["HostConfig"]
        labels = {k: v for k, v in info["Config.Labels"].items() if k.startswith(PREFIX)}
        require(labels == stamp(s, role, origin) and info["Name"] == "/" + container_name(s, role)
                and info["Image"] == self.target(s, machine)
                and info["ImageManifestDescriptor"]["digest"] == self.manifest
                and info["ImageManifestDescriptor"].get("mediaType") in (
                    (OCI_MANIFEST,) if role == "app" and s["slot"] in ("candidate", "promoted") else MANIFESTS)
                and info["Config.User"] == USERS[role]
                and info["Config.Entrypoint"] == [self.command[0]]
                and (info["Config.Cmd"] or []) == list(self.command[1:]) and info["RestartCount"] == 0
                and info["State.Status"] == status, "isolated-resource-drift")
        temp = {"postgres": {"/var/run/postgresql"}, "probe": {"/run/receipts"}}
        require(info["Config.Healthcheck"]["Test"] == ["NONE"]
                and host["NetworkMode"] == self.network and not any((info["NetworkSettings.Ports"] or {}).values())
                and set(info["NetworkSettings.Networks"] or {}) <= ({"none"} if self.network == "none" else set())
                and host["Privileged"] is False and host["ReadonlyRootfs"] is (role != "builder")
                and host["IpcMode"] == "private" and not host["PidMode"] and not host["UTSMode"]
                and host["PidsLimit"] == 512 and host["NanoCpus"] == 2_000_000_000
                and host["Memory"] == host["MemorySwap"] == self.memory(s)
                and host["CapDrop"] == ["ALL"] and host["RestartPolicy"]["Name"] == "no"
                and host["LogConfig"]["Type"] == "none"
                and host["SecurityOpt"] in (["no-new-privileges"], ["no-new-privileges=true"])
                and set(host["Tmpfs"]) == {"/tmp"} | temp.get(role, set())
                and not any(host.get(k) for k in ("Binds", "VolumesFrom", "Links", "CapAdd", "Devices",
                                                  "DeviceRequests", "PortBindings", "PublishAllPorts",
                                                  "ExtraHosts", "DeviceCgroupRules")),
                "unsafe-isolated-container")
        mounts = info["Mounts"]
        if role in VOLUMES:
            expected = dict(Type="volume", Source=volume_name(s, role), Target=VOLUMES[role])
            require(host.get("Mounts") in ([expected], [dict(expected, VolumeOptions={})])
                    and len(mounts) == 1 and mounts[0]["Type"] == "volume"
                    and mounts[0]["Destination"] == VOLUMES[role] and mounts[0]["Driver"] == "local"
                    and mounts[0]["RW"] is True and mounts[0]["Name"] == volume_name(s, role),
                    "unsafe-isolated-mount")
            return mounts[0]["Name"]
        require(not mounts and not host.get("Mounts"), "unsafe-isolated-mount")
        return None


def resource(s, role, *, holder=None, verified=None):
    if role == "app":
        image = dict(config=verified["config"], source=verified["artifact"]["images"][s["platform"]])
    else:
        image = s["helpers"][role]
    env = ()
    if role == "builder":
        spec = build_spec(s)
        build = PREPARED_BUILD if "managed" in s else BUILD
        cmd = ("/bin/sh", "-ec", build, "build", spec["version"], spec["commit"])
        env = ("HOME=/work", "GOCACHE=/work/go-cache")
    elif role == "probe":
        cmd = ("python3", "-I", "-B", "-c", script("relay.py"))
        slot = "red" if s["slot"] == "previous" and s["commit"] == s["red"] else s["slot"]
        env = ("HOME=/tmp", "TMPDIR=/tmp", "PYTHONDONTWRITEBYTECODE=1", "AE_ISOLATED_SLOT=" + slot,
               "AE_ISOLATED_SITE=" + s["local"]["name"])
        if "managed" in s:
            env += ("AE_ISOLATED_PACKAGES=1", "PLAYWRIGHT_BROWSERS_PATH=/ms-playwright")
    elif role == "postgres":
        cmd = ("docker-entrypoint.sh", "postgres", "-c", "listen_addresses=127.0.0.1")
        env = ("POSTGRES_USER=ae", "POSTGRES_DB=ae", "POSTGRES_HOST_AUTH_METHOD=trust",
               "PGDATA=/var/lib/postgresql/data", "POSTGRES_INITDB_ARGS=--locale=C --encoding=UTF8")
    elif role == "redis":
        cmd = ("redis-server", "--bind", "127.0.0.1", "--save", "", "--appendonly", "no",
               "--maxmemory", str(s["limits"]["cache"] // 2))
    else:
        require(role == "app", "unknown-isolated-role")
        cmd = ("/app/ai-efficiency-server" if s["slot"] in ("previous", "red") else "/ae",)
        env = application_environment(s)
    require((holder is None) == (role in ("builder", "probe"))
            and (holder is None or ID.fullmatch(holder)), "wrong-isolated-network")
    return Resource(role, image["config"], image["source"], "container:" + holder if holder else "none",
                    cmd, env)


def check_resource(machine, item, origin, cid, status):
    info = machine.inspect(cid, environment=item.environment)
    require(info["Id"] == cid, "changed-isolated-id")
    volume = item.check(machine.s, origin, info, status, machine=machine)
    if volume:
        machine.volume(volume, stamp(machine.s, item.role, origin), cid)
    return dict(id=cid, image=item.manifest, config=item.config, volume=volume,
                started=info["State.StartedAt"], status=status, exit=info["State.ExitCode"])
