"""Physical peak and free-space checks. No credit for existing caches or deduplication."""
import os
import math
import platform
import re
import stat
import subprocess
from pathlib import Path

from delivery.common import Blocked, fields, fingerprint, require

MIB = 1024 ** 2
GIB = 1024 ** 3
IMAGES = ("builder", "postgres", "redis", "probe", "previous", "red", "candidate")
FLOORS = dict(source=32*MIB, build=2*GIB, database=256*MIB, cache=64*MIB,
              browser=512*MIB, evidence=128*MIB, scratch=256*MIB, reserve=GIB)


def size(value, minimum=1):
    require(type(value) is int and minimum <= value <= (1 << 50), "invalid-isolated-size")
    return value


def peak(limits):
    """All values in bytes. Old release, red, candidate and promotion coexist."""
    fields(limits, "images " + " ".join(FLOORS))
    for key, floor in FLOORS.items():
        size(limits[key], floor)
    images = fields(limits["images"], " ".join(IMAGES))
    packed = unpacked = 0
    for image in images.values():
        fields(image, "packed unpacked")
        packed += size(image["packed"])
        unpacked += size(image["unpacked"])
    # Local image import can stage an entire archive while extracting its layers.
    # One candidate build. Include two frozen originals, the untagged candidate,
    # separate volumes, browser profiles and both copies of each receipt.
    inputs = limits["source"]
    retained = 4 * limits["evidence"]
    runtime = 4 * (limits["database"] + limits["cache"] + limits["browser"]
                   + 4 * limits["scratch"] + 16 * MIB) + retained
    workspace = limits["build"] + inputs
    archive = sum(images[k]["unpacked"] + MIB for k in ("previous", "red", "candidate"))
    return {
        "sources": inputs, "archives": archive, "transfer": packed, "layers": unpacked,
        "runtime": runtime, "workspace": workspace, "evidence": retained,
        "host": inputs + archive + retained + limits["scratch"],
        "root": packed + archive + limits["scratch"],
        "data": packed + 2 * unpacked + archive + workspace + runtime,
        "reserve": limits["reserve"],
    }


def evaluate(limits, disks):
    """Group aliases before comparing. VM images may grow on the host's same APFS pool."""
    demand = peak(limits)
    fields(disks, "host root_backing data_backing root data containerd")
    for disk in disks.values():
        fields(disk, "device free")
        require(type(disk["device"]) is int and disk["device"] >= 0, "unknown-isolated-disk")
        size(disk["free"], 0)

    groups = {}
    for name in ("root", "data", "containerd"):
        disk = disks[name]
        group = groups.setdefault(disk["device"], dict(free=disk["free"], costs={}))
        group["free"] = min(group["free"], disk["free"])
        key = "root" if name == "root" else "data"
        group["costs"][key] = demand[key]

    guest = sum(sum(group["costs"].values()) for group in groups.values())
    host = demand["host"] + guest
    headroom = {}
    for name in ("host", "root_backing", "data_backing"):
        headroom[name] = disks[name]["free"] - host - demand["reserve"]
    for name in ("root", "data", "containerd"):
        group = groups[disks[name]["device"]]
        headroom[name] = group["free"] - sum(group["costs"].values()) - demand["reserve"]
    result = dict(peak=demand, host_including_vm=host, disks=disks, headroom=headroom)
    require(min(headroom.values()) >= 0, "insufficient-isolated-space", capacity=result)
    return result


def local_disk(path):
    stat = os.statvfs(path)
    return dict(device=path.stat().st_dev, free=stat.f_bavail * stat.f_frsize)


# Fixed guest commands. Never interpolate a path, project, profile or argument from a request.
GUEST_DISKS = """set -eu
for d in / /var/lib/docker /var/lib/containerd; do
    test -d "$d"
    dev=$(stat -L -c %d "$d")
    line=$(df -Pk "$d")
    printf '%s ' "$dev"
    printf '%s\\n' "$line" | awk 'END {print $4}'
done"""


def backing_identity(paths):
    """P0 authenticates actual Colima VM disk files, never just the socket's directory."""
    fields(paths, "root data")
    identity = {}
    for role, filename in paths.items():
        path = Path(filename)
        info = path.lstat()
        require(path.is_absolute() and path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
                and info.st_uid == os.getuid() and info.st_nlink == 1 and info.st_size > 0,
                "wrong-colima-backing")
        identity[role] = [str(path), info.st_dev, info.st_ino]
    return fingerprint(identity)


def available(private, raw, paths, expected):
    require(backing_identity(paths) == expected, "wrong-colima-backing")
    rows = raw.splitlines()
    require(len(rows) == 3, "unknown-isolated-disk")
    disks = dict(host=local_disk(private), root_backing=local_disk(Path(paths["root"])),
                 data_backing=local_disk(Path(paths["data"])))
    for name, row in zip(("root", "data", "containerd"), rows):
        pair = row.split()
        require(len(pair) == 2 and all(x.isdigit() for x in pair), "unknown-isolated-disk")
        disks[name] = dict(device=int(pair[0]), free=int(pair[1]) * 1024)
    require(backing_identity(paths) == expected, "changed-colima-backing")
    return disks


# One bounded, read-only sample. Never count swap, memory totals or every vCPU
# as currently available. The host and the VM may have other active workloads.
GUEST_SAMPLE = GUEST_DISKS + r"""
awk '/^MemAvailable:/ { print $2 }' /proc/meminfo
getconf _NPROCESSORS_ONLN
for i in 1 2; do
    awk '/^cpu / {printf "%.0f %.0f\n", $2+$3+$4+$5+$6+$7+$8+$9, $5; exit}' /proc/stat
    if [ "$i" = 1 ]; then sleep 0.25; fi
done"""


def host_sample():
    count = os.cpu_count()
    require(type(count) is int and count > 0, "unknown-host-capacity")
    busy = math.ceil(os.getloadavg()[0] * 1000)
    if platform.system() == "Darwin":
        try:
            output = subprocess.run(["/usr/bin/vm_stat"], cwd="/", env={"LC_ALL": "C"},
                                    capture_output=True, check=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            raise Blocked("unknown-host-capacity") from None
        page = re.search(rb"page size of (\d+) bytes", output)
        free = re.search(rb"(?m)^Pages free:\s+(\d+)\.", output)
        require(page and free, "unknown-host-capacity")
        memory = int(page[1]) * int(free[1])
    else:
        memory = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    return dict(cpu_millis=max(0, count * 1000 - busy), memory_bytes=memory)


def sample(private, raw, paths, expected, limits):
    lines = raw.splitlines()
    require(len(lines) == 7 and all(re.fullmatch(rb"\d+( \d+)?", line) for line in lines[3:]),
            "unknown-guest-capacity")
    disks = available(private, b"\n".join(lines[:3]), paths, expected)
    before, after = [list(map(int, line.split())) for line in lines[5:]]
    require(len(before) == len(after) == 2 and before[0] < after[0]
            and 0 <= after[1] - before[1] <= after[0] - before[0], "unknown-guest-capacity")
    guest = dict(memory_bytes=int(lines[3])*1024,
                 cpu_millis=int(lines[4])*1000*(after[1]-before[1])//(after[0]-before[0]))
    return dict(evaluate(limits, disks), host_sample=host_sample(), guest_sample=guest)


def resources(limits, report, required):
    """P0's three published numbers supplement, never replace, the physical peak checks."""
    fields(required, "cpu_millis memory_bytes disk_bytes")
    verified = evaluate(limits, report["disks"])
    host, guest = report["host_sample"], report["guest_sample"]
    require(report == dict(verified, host_sample=host, guest_sample=guest), "wrong-field-capacity")
    for sample in (host, guest):
        fields(sample, "cpu_millis memory_bytes")
        for value in sample.values():
            size(value, 0)
    values = {key: min(host[key], guest[key]) for key in host}
    values["disk_bytes"] = min(d["free"] for d in report["disks"].values()) - limits["reserve"]
    require(all(type(v) is int and 0 < v <= values[k] for k, v in required.items()),
            "insufficient-local-capacity", capacity=report)
    return values
