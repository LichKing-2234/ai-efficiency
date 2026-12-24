"""One Colima 0.9.1 / Lima 2.2.1 VZ profile under the exclusive order directory."""
import os
import platform
import stat
import time
from pathlib import Path

from delivery.common import decode, digest, fields, fingerprint, require, sha256
from delivery.flow import directory, wire

from . import capacity, colima, policy, store
from .public_inputs import DISK, DISK_NAME, disk_evidence

CLIENTS = {"colima": b"colima version 0.9.1", "limactl": b"limactl version 2.2.1",
           "docker": b"Docker version 29.2.1, build a5c7197d72"}

# These commands run in a freshly booted, empty guest only. They do not change host firewall settings.
# Only replies on the VM's SSH control channel may leave loopback. No Docker bridge forwarding.
MOUNTS = r"""set -eu
test "$(uname -m)" = aarch64
test ! -S /run/lima-guestagent.sock
awk '$3 ~ /^(virtiofs|9p|nfs[0-9]*|fuse[.]sshfs|cifs)$/ {exit 21} END {if (!NR) exit 21}' /proc/mounts
vm=$(hostname)
printf '%s\n' "$vm" | grep -Eq '^colima-p1-[0-9a-f]{16}$'
data=/mnt/lima-$vm
test -d "$data"
test "$(stat -Lc %d "$data")" != "$(stat -Lc %d /)"
for dir in docker containerd; do
    test -d "$data/$dir" && test -d "/var/lib/$dir" || exit 22
    test "$(stat -Lc '%d:%i' "$data/$dir")" = "$(stat -Lc '%d:%i' "/var/lib/$dir")"
done
"""
FENCE = MOUNTS + r"""
for f in iptables ip6tables; do
    "$f" -w 5 -N AE_LOCAL
    "$f" -w 5 -A AE_LOCAL -o lo -j ACCEPT
    "$f" -w 5 -A AE_LOCAL -p tcp --sport 22 -m conntrack --ctstate ESTABLISHED --ctdir REPLY -j ACCEPT
    "$f" -w 5 -A AE_LOCAL -j DROP
    "$f" -w 5 -I OUTPUT 1 -j AE_LOCAL
    "$f" -w 5 -I FORWARD 1 -j DROP
done
"""
RULES = MOUNTS + r"""
for f in iptables ip6tables; do
    test "$("$f" -S OUTPUT | sed -n 2p)" = "-A OUTPUT -j AE_LOCAL"
    test "$("$f" -S FORWARD | sed -n 2p)" = "-A FORWARD -j DROP"
    test "$("$f" -S AE_LOCAL | wc -l)" -eq 4
    "$f" -C AE_LOCAL -o lo -j ACCEPT
    "$f" -C AE_LOCAL -p tcp --sport 22 -m conntrack --ctstate ESTABLISHED --ctdir REPLY -j ACCEPT
    "$f" -C AE_LOCAL -j DROP
done
drops() { iptables -n -v -x -L AE_LOCAL | awk '$3=="DROP" {print $1}'; }
"""
VERIFY = RULES + "drops\n"
NEGATIVE = RULES + r"""
# Only once, after checking all rules. Later inspections just read the counter.
before=$(drops)
# A local DROP can cause sendto itself to fail. The observed counter, not the exit code, is authoritative.
bash -c 'printf x >/dev/udp/192.0.2.1/9' || :
after=$(drops)
printf '%s %s\n' "$before" "$after"
"""


def file_id(path, *, socket=False):
    st = path.lstat()
    check = stat.S_ISSOCK if socket else stat.S_ISDIR
    require(check(st.st_mode) and st.st_uid == os.getuid() and path.resolve(strict=True) == path,
            "wrong-private-profile-owner")
    return fingerprint([str(path), st.st_dev, st.st_ino])


def checked_clients(clients):
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "native-vz-required")
    fields(clients, "docker colima buildx compose limactl")
    # The top-level --version flags do not query a daemon. Never run the version subcommands here.
    empty = dict(HOME="/var/empty", COLIMA_HOME="/var/empty", LIMA_HOME="/var/empty",
                 DOCKER_CONFIG="/var/empty", DOCKER_HOST="unix:///var/empty/unavailable.sock")
    for name, expected in CLIENTS.items():
        version = colima._command(name, ["--version"], digest(clients[name]), extra=empty)
        require(version.strip() == expected, "wrong-profile-client-version")
    colima.plugin_files(clients)
    return fingerprint(clients)


def settings_record(settings):
    return dict(settings=digest(settings), versions={k: v.decode() for k, v in CLIENTS.items()})


def check_negative(control):
    fields(control, "policy blocked_before blocked_after")
    require(control["policy"] == sha256(NEGATIVE.encode())
            and type(control["blocked_before"]) is type(control["blocked_after"]) is int
            and 0 <= control["blocked_before"] < control["blocked_after"], "unconfirmed-guest-egress")
    return control


class Profile:
    def __init__(self, private, order, clients):
        self.root = Path(private) / "field" / "vm"
        self.order, self.clients = digest(order), clients
        self.name = "p1-" + order[7:23]
        self.context = "colima-" + self.name
        self.socket = self.root / "engine.sock"
        self.lima_home = self.root / "c" / "_lima"
        self.lima = self.lima_home / self.context
        # Darwin Unix sockets use a short sun_path. Never fall back to another home.
        require(len(os.fsencode(self.lima / "ssh.sock")) < 103 and not any(
            c.isspace() or c in "{}" for c in str(self.root)), "private-profile-path-too-long")

    def vacant(self):
        require(not os.path.lexists(self.root), "isolated-profile-conflict")
        return fingerprint([self.order, self.context, directory(store.folder(self.root.parent))])

    @property
    def data(self):
        # The published directory description and Lima's disk store use different spellings.
        # Both are confined to this new home. Require one owner and never adopt a pre-existing disk.
        options = [self.lima_home / key / self.context for key in ("_disks", "_disk")]
        present = [p for p in options if os.path.lexists(p)]
        require(len(present) <= 1, "ambiguous-private-disk")
        return present[0] if present else options[0]

    @property
    def paths(self):
        return dict(root=str(self.lima / "disk"), data=str(self.data / "datadisk"))

    def environment(self):
        base = store.folder(self.root)
        values = dict(COLIMA_HOME="c", LIMA_HOME="c/_lima", DOCKER_CONFIG="client", COLIMA_CACHE_HOME="cache",
                      XDG_CONFIG_HOME="config", XDG_CACHE_HOME="cache", XDG_DATA_HOME="data", TMPDIR="tmp")
        return dict(HOME=str(base), DOCKER_HOST="unix://" + str(self.socket),
                    PATH=str(colima.prefix() / "bin") + ":/usr/bin:/bin:/usr/sbin:/sbin",
                    **{k: str(store.folder(base / name)) for k, name in values.items()})

    def command(self, action, *options, timeout=30):
        require(action in ("start", "ssh", "list", "stop", "delete"), "unexpected-profile-action")
        if action in ("list", "stop", "delete"):
            require(options == (("--data", "--force") if action == "delete" else ()), "unexpected-profile-action")
        args = [action, "--profile", self.name, *options] if action != "list" else ["list", "--json"]
        return colima._command("colima", args, self.clients["colima"], extra=self.environment(), timeout=timeout)

    def guest(self, script):
        require(script in (FENCE, VERIFY, NEGATIVE, capacity.GUEST_SAMPLE), "unexpected-profile-command")
        return self.command("ssh", "--", "sudo", "-n", "sh", "-ec", script, timeout=45)

    def verify_isolation(self, control):
        after = check_negative(control)["blocked_after"]
        checked_clients(self.clients)
        value = self.guest(VERIFY).strip()
        require(value.isdigit() and int(value) >= after, "unconfirmed-guest-egress")

    def listing(self):
        rows = [decode(raw) for raw in self.command("list").splitlines()]
        require(not rows or len(rows) == 1 and rows[0]["name"] == self.name, "foreign-private-profile")
        return rows

    def start_options(self, vm, disk):
        return ["--runtime=docker", "--arch=aarch64", "--vm-type=vz", "--hostname=" + self.context,
                "--cpus=" + str(vm["cpu"]), "--memory=" + str(vm["memory"]), "--disk=" + str(vm["data"]),
                "--root-disk=" + str(vm["root"]), "--mount-inotify=false", "--ssh-config=false", "--ssh-agent=false",
                "--activate=false", "--kubernetes=false", "--binfmt=false", "--vz-rosetta=false",
                "--network-address=false", "--port-forwarder=ssh", "--template=true",
                "--dns=127.0.0.1", "--disk-image=" + str(disk)]

    def settings(self, *, create=False):
        # Colima 0.9.1 lacks the two "none" switches. Lima plain disables both implicit mounts and
        # dynamic forwarding. Only this static SSH Unix socket is needed to reach the new daemon.
        override = dict(plain=True, propagateProxyEnv=False, ssh=dict(loadDotSSHPubKeys=False, forwardAgent=False),
                        portForwards=[dict(guestSocket="/var/run/docker.sock", hostSocket=str(self.socket),
                                           proto="tcp", static=True)])
        template = dict(docker={"features": {"containerd-snapshotter": True}})
        pins = {}
        for path, data in ((self.lima_home / "_config/override.yaml", override),
                           (self.root / "c/_templates/default.yaml", template)):
            raw = wire(data)  # JSON is a YAML subset. No template expressions or interpolation of commands.
            if create:
                store.folder(path.parent, create=True, exclusive=True)
                store.put(path, raw)
            require(store.read(path) == raw, "changed-private-profile-settings")
            pins[path.name] = sha256(raw)
        return fingerprint(pins)

    def proof(self):
        owner = self.data / "in_use_by"
        require(owner.is_symlink() and owner.resolve(strict=True) == self.lima, "wrong-private-disk-owner")
        return dict(context=self.context, home=directory(store.folder(self.root)), socket=file_id(self.socket, socket=True),
                    lima=file_id(self.lima), data=file_id(self.data), backing=capacity.backing_identity(self.paths),
                    settings=self.settings())

    def assert_owner(self, record, *, live=True):
        require(record["order"] == self.order and record["context"] == self.context
                and record["home"] == directory(store.folder(self.root)) and record["settings"] == self.settings()
                and store.read(self.root / "owner") == wire({k: record[k] for k in ("order", "request", "context", "home")}),
                "wrong-private-profile-owner")
        if live:
            require(all(record[k] == v for k, v in self.proof().items()), "changed-private-profile")

    def create(self, ctx, facts, inputs, check):
        require(ctx.action == "provision" and self.vacant() == check and self.order == ctx.scope["anchor"],
                "wrong-profile-approval")
        disk = ctx.intake / DISK_NAME
        require(disk_evidence(disk, DISK) == inputs["boot"], "wrong-colima-disk")
        checked_clients(self.clients)
        vm = ctx.plan["vm"]
        require(inputs["boot"]["virtual"] <= vm["root"] * capacity.GIB, "insufficient-planned-disk")
        args = self.start_options(vm, disk)
        policy.permit(ctx.job, ctx.flow, ctx.policy, int(time.time()))
        facts.reserve(["new-profile"])
        facts.save("profile-intent", dict(order=self.order, request=facts.key, profile=self.name,
                                           disk=inputs["boot"], args=fingerprint(args)))
        store.folder(self.root, create=True, exclusive=True)
        owner = dict(order=self.order, request=facts.key, context=self.context, home=directory(self.root))
        store.put(self.root / "owner", wire(owner))
        for child in ("c", "c/_lima", "client", "cache", "config", "data", "tmp"):
            store.folder(self.root / child, create=True, exclusive=True)
        store.put(self.root / "client/config.json",
                  wire(dict(cliPluginsExtraDirs=[str(colima.prefix() / "lib/docker/cli-plugins")])))
        facts.save("profile-settings", settings_record(self.settings(create=True)))
        # No default profile, context activation, host mounts, agent forwarding or interactive prompt.
        policy.permit(ctx.job, ctx.flow, ctx.policy, int(time.time()))
        self.command("start", *args, timeout=600)
        rows = self.listing()
        require(rows and rows[0]["status"] == "Running" and rows[0]["runtime"] == "docker"
                and rows[0]["arch"] == "aarch64" and rows[0]["cpus"] == vm["cpu"]
                and rows[0]["memory"] == vm["memory"] * capacity.GIB
                and rows[0]["disk"] == vm["data"] * capacity.GIB, "wrong-created-profile")
        facts.save("profile-running", rows[0])
        record = {**owner, **self.proof()}
        require(settings_record(record["settings"]) == facts.get("profile-settings"), "changed-private-profile-settings")
        facts.save("profile-created", record)
        require(time.time() < ctx.policy["expires_at"], "expired-private-grant")
        facts.reserve(["fence-guest"])
        facts.save("fence-intent", dict(profile=fingerprint(record), script=sha256(FENCE.encode())))
        self.guest(FENCE)
        require(time.time() < ctx.policy["expires_at"], "expired-private-grant")
        facts.reserve(["guest-negative-control"])
        facts.save("negative-intent", dict(profile=fingerprint(record), script=sha256(NEGATIVE.encode())))
        counts = self.guest(NEGATIVE).strip().split()
        require(len(counts) == 2 and all(v.isdigit() for v in counts), "unconfirmed-guest-egress")
        control = dict(policy=sha256(NEGATIVE.encode()), blocked_before=int(counts[0]), blocked_after=int(counts[1]))
        facts.save("negative-control", control)
        check_negative(control)
        self.assert_owner(record)
        return record

    def retire(self, ctx, facts, record, inventory):
        require(ctx.action == "close" and ctx.scope["anchor"] == self.order, "wrong-profile-approval")
        checked_clients(self.clients)
        self.assert_owner(record)
        require(self.listing()[0]["status"] == "Running", "wrong-created-profile")
        require(time.time() < ctx.policy["expires_at"], "expired-private-grant")
        facts.reserve(["retire-profile"])
        facts.save("profile-stop-intent", dict(profile=fingerprint(record), inventory=inventory))
        self.command("stop", timeout=180)
        stopped = self.listing()
        require(stopped and stopped[0]["status"] == "Stopped" and not os.path.lexists(self.socket)
                and record["backing"] == capacity.backing_identity(self.paths)
                and file_id(self.lima) == record["lima"] and file_id(self.data) == record["data"],
                "unconfirmed-profile-stop")
        facts.save("profile-stopped", stopped[0])
        self.assert_owner(record, live=False)
        require(time.time() < ctx.policy["expires_at"], "expired-private-grant")
        facts.save("profile-delete-intent", dict(profile=fingerprint(record), request=facts.key))
        # --force means no prompt, and is only used after an independently checked graceful stop.
        self.command("delete", "--data", "--force", timeout=180)
        facts.save("profile-absent", self.absent(record))

    def absent(self, record):
        checked_clients(self.clients)
        self.assert_owner(record, live=False)
        require(not self.listing() and all(not os.path.lexists(path) for path in
                (self.socket, self.lima, self.data, *map(Path, self.paths.values()))), "unconfirmed-profile-removal")
        return dict(home=record["home"], order=self.order, instance=fingerprint(record), absent=True)
