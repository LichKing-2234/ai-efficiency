"""One anonymous, bounded reader. Only official public release coordinates or the red Git locks."""
import base64
import hashlib
import http.client
import os
import re
import stat
import time
import zipfile
from contextlib import contextmanager
from pathlib import PurePosixPath
from urllib.parse import quote, urlencode, urlsplit

from delivery.assurance import git
from delivery.common import Blocked, decode, digest, fields, require, sha256

from . import egress, store
from .capacity import GIB, MIB

# Colima v0.9.1, 0cbf719f5409ce04b9f0607b681c005d2ff7d94a. Core release asset 293870995.
DISK_NAME = "ubuntu-24.04-minimal-cloudimg-arm64-docker.qcow2"
DISK = "https://github.com/abiosoft/colima-core/releases/download/v0.9.0-2/" + DISK_NAME
DISK_SIZE = 363724800
DISK_SHA256 = "sha256:a770314a1e35d03cd74183f577b72e1f6049ed86da6e28e1e7f10f4cdff7a968"
DISK_SHA512 = ("6c0dd36483e111a0f146d28875c3a595c75caf5b5f244ccb55c1320acab1df03"
               "ba48194a9379749187863504710a5109658b91eeed228882dd4cc4a5f4c904bc")
# Conservative transfer reservation. Only the exact published length is admitted.
DISK_MAX = 2 * GIB
REGISTRY = {
    "previous": ("ghcr.io", "lichking-2234/ai-efficiency"),
    "postgres": ("registry-1.docker.io", "library/postgres"),
    "redis": ("registry-1.docker.io", "library/redis"),
    "builder": ("registry-1.docker.io", "library/node"),
    "probe": ("mcr.microsoft.com", "playwright/python"),
}
# Single-platform manifests and matching configuration objects from docker-library/repo-info.
# These are upstream inputs only. The two overlays produce distinct, measured local manifests.
IMAGE_PINS = {
    "builder": ("sha256:f5b23dfa20dc91f65416e7d8dbee9f7a728a5677a53f711a1047f0eaac77d8f0",
                "sha256:197941e0d0b6415af3939acdf594cf7af7dfe2f6ca5e014dddde1461f0bb1d4d"),
    "postgres": ("sha256:5ed4c76b6cf3d3e56b8f2472a25d1313f73cf4465ec22ddb0cc1033264cadacd",
                 "sha256:2852d7814e642a2b37e29c8ce01e19a508dd57b7f9f6bd1f29ee1a771c21202f"),
    "redis": ("sha256:4e3fa216a8e0cfd0d336f3057ad3c90e2bf513acd67933da17fd3f7f4e412b15",
              "sha256:efd090a02f74c20f2fa31432cafe2abd7f330fff5d2527bb04f607622a8f844c"),
}
GO = dict(version="1.24.3", digest="sha256:a463cb59382bd7ae7d8f4c68846e73c4d589f223c589ac76871b66811ded7836")
WHEELS = {"playwright": "1.55.0", "greenlet": "3.2.4", "pyee": "13.0.0", "typing_extensions": "4.15.0",
          "psycopg": "3.2.10", "psycopg_binary": "3.2.10"}
PROBE_INDEX = "https://mcr.microsoft.com/v2/playwright/python/manifests/v1.55.0-noble"
PYPI = {k: "https://pypi.org/pypi/" + k.replace("_", "-") + "/" + v + "/json" for k, v in WHEELS.items()}
PACKAGES = "https://files.pythonhosted.org/packages/"
LOCKS = ("backend/go.mod", "backend/go.sum", "frontend/package.json", "frontend/package-lock.json")
MANIFEST_TYPES = ", ".join(("application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json"))
REDIRECTS = {
    "github.com": r"release-assets\.githubusercontent\.com",
    "ghcr.io": r"pkg-containers\.githubusercontent\.com",
    "registry-1.docker.io": egress.CDN,
    "mcr.microsoft.com": r"[a-z0-9.-]+\.data\.mcr\.microsoft\.com",
    "proxy.golang.org": r"storage\.googleapis\.com",
    "go.dev": r"dl\.google\.com",
}
ORIGINS = {*REDIRECTS, "auth.docker.io", "registry.npmjs.org", "files.pythonhosted.org"}


def compatible_wheel(name, filename):
    """CPython 3.12, glibc 2.39, aarch64. Never infer ABI from the architecture suffix alone."""
    native = name in ("greenlet", "psycopg_binary")
    prefix = name + "-" + WHEELS[name] + ("-cp312-cp312-" if native else "-py3-none-")
    if not filename.startswith(prefix) or not filename.endswith(".whl"):
        return False
    tags = filename[len(prefix):-4].split(".")
    if not native and name != "playwright":
        return tags == ["any"]
    return all(re.fullmatch(r"manylinux(?:2014|_2_(?:1[7-9]|[23][0-9]))_aarch64", tag) for tag in tags)


def release_sources(originals):
    """Pure conversion for the independent issuer. No I/O and no mutable tag accepted by a FieldJob."""
    require(type(originals) is dict and set(originals) == {PROBE_INDEX, *PYPI.values()}
            and all(type(raw) is bytes and 0 < len(raw) <= 4*MIB for raw in originals.values()),
            "wrong-public-metadata")
    try:
        return _select_releases(originals)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise Blocked("wrong-public-metadata") from None


def probe_descriptor(raw):
    """Keep the exact parent as the source of all three child constraints, also on reopen."""
    require(type(raw) is str and 0 < len(raw.encode()) <= 4*MIB, "wrong-probe-index")
    index = decode(raw.encode())
    require(type(index["schemaVersion"]) is int and index["schemaVersion"] == 2
            and type(index["manifests"]) is list and index["mediaType"] in (
        "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json"),
        "wrong-probe-index")
    choices = [m for m in index["manifests"] if m.get("platform", {}).get("os") == "linux"
               and m["platform"].get("architecture") == "arm64"]
    require(len(choices) == 1 and choices[0]["platform"].get("variant", "v8") == "v8"
            and choices[0]["mediaType"] in ("application/vnd.oci.image.manifest.v1+json",
                                            "application/vnd.docker.distribution.manifest.v2+json")
            and type(choices[0]["size"]) is int and 0 < choices[0]["size"] <= 4*MIB, "wrong-probe-platform")
    child = digest(choices[0]["digest"])
    require(child != sha256(raw.encode()) and sum(m.get("digest") == child for m in index["manifests"]) == 1,
            "ambiguous-probe-platform")
    return choices[0]


def _select_releases(originals):
    parent = originals[PROBE_INDEX].decode("utf-8")
    images = {k: pair[0] for k, pair in IMAGE_PINS.items()}
    images["probe"] = probe_descriptor(parent)["digest"]
    wheels = {}
    for key, url in PYPI.items():
        spec = decode(originals[url])
        require(spec["info"]["version"] == WHEELS[key] and spec["info"]["name"].replace("-", "_") == key,
                "wrong-wheel-project")
        matches = [x for x in spec["urls"] if x["packagetype"] == "bdist_wheel" and x["yanked"] is False
                   and compatible_wheel(key, x["filename"])]
        require(len(matches) == 1 and matches[0]["url"].startswith(PACKAGES)
                and matches[0]["url"].split("/")[-1] == matches[0]["filename"], "missing-compatible-wheel")
        row = matches[0]
        wheels[key] = dict(path=row["url"][len(PACKAGES):], size=row["size"],
                           digest="sha256:" + row["digests"]["sha256"])
    return validate_sources(dict(images=images, go=dict(GO), wheels=wheels, probe_index=parent))


def validate_sources(sources):
    fields(sources, "images go wheels probe_index")
    images = fields(sources["images"], "builder postgres redis probe")
    require(len({digest(v) for v in images.values()}) == 4, "duplicate-helper-source")
    require(all(images[k] == pair[0] for k, pair in IMAGE_PINS.items()), "wrong-helper-release")
    require(probe_descriptor(sources["probe_index"])["digest"] == images["probe"], "wrong-probe-platform")
    tool = fields(sources["go"], "version digest")
    require(tool == GO, "wrong-go-release")
    wheels = fields(sources["wheels"], " ".join(WHEELS))
    for name, spec in wheels.items():
        fields(spec, "path digest size")
        require(type(spec["size"]) is int and 0 < spec["size"] <= 256*MIB and digest(spec["digest"])
                and re.fullmatch(r"[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{60}/[a-z0-9._-]+", spec["path"])
                and compatible_wheel(name, spec["path"].split("/")[-1]), "wrong-probe-wheel")
    return sources


def checked_url(url, origin=None):
    part = urlsplit(url)
    name = part.hostname
    allowed = (name in ORIGINS if origin is None else
               origin in REDIRECTS and re.fullmatch(REDIRECTS[origin], name or ""))
    require(allowed and part.scheme == "https" and part.netloc == name and not part.fragment
            and not any(ord(c) <= 32 for c in url) and part.path.startswith("/") and not part.path.startswith("//")
            and ".." not in part.path.split("/"), "unapproved-public-source")
    return name, part.path + ("?" + part.query if part.query else "")


@contextmanager
def response(url, headers, expires, *, route=None):
    # No ambient CLI config, cookies, proxy, account, persisted auth, referrers or redirects with headers.
    origin, path = checked_url(url)
    pins = {REGISTRY[role][1]: item[0] for role, item in IMAGE_PINS.items()}
    require(not headers.keys() - {"Accept", "Authorization"}
            and ("Authorization" not in headers or origin in ("ghcr.io", egress.REGISTRY)
                 and path.startswith("/v2/")), "unapproved-public-headers")
    host = origin
    for hop in range(2):
        require(time.time() < expires, "expired-private-grant")
        via = egress.routed(route, origin, host, path, pins)
        if via:
            egress.owner(route)
            require(time.time() < expires, "expired-private-grant")
        connection = http.client.HTTPSConnection(egress.LOOPBACK if via else host,
            port=route["port"] if via else 443, timeout=30, context=egress.tls())
        try:
            connection.set_debuglevel(0)
            if via:
                connection.set_tunnel(host, 443)
                connection.connect()
                connection.auto_open = False
                sock = connection.sock
                require(sock is not None and sock.server_hostname == host and sock.getpeercert(),
                        "unverified-public-tls")
                egress.owner(route, sock)
            require(time.time() < expires, "expired-private-grant")
            connection.request("GET", path, headers=headers if not hop else {})
            reply = connection.getresponse()
            if reply.status in (301, 302, 303, 307, 308):
                require(not hop, "unapproved-public-redirect")
                host, path = checked_url(reply.getheader("Location", ""), origin)
                continue
            require(reply.status not in (401, 403, 429), "public-source-not-anonymous-or-limited")
            require(reply.status == 200 and reply.getheader("Content-Encoding", "identity") == "identity",
                    "public-source-unavailable")
            yield reply
            return
        except (OSError, http.client.HTTPException) as error:
            if isinstance(error, FileExistsError):
                raise
            raise Blocked("public-transfer-interrupted") from None
        finally:
            connection.close()
    raise Blocked("unapproved-public-redirect")


def pull_header(role, expires, *, route=None):
    host, name = REGISTRY[role]
    if host == "mcr.microsoft.com":
        return {}
    server, service = (("auth.docker.io", "registry.docker.io") if host == "registry-1.docker.io"
                       else ("ghcr.io", "ghcr.io"))
    scope = urlencode(dict(service=service, scope="repository:" + name + ":pull"))
    with response("https://" + server + "/token?" + scope, {}, expires, route=route) as request:
        raw = request.read(65537)
    require(len(raw) <= 65536, "public-token-too-large")
    try:
        token = decode(raw).get("token")
    except (AttributeError, Blocked, ValueError, RecursionError):
        raise Blocked("anonymous-read-unavailable") from None
    require(type(token) is str and re.fullmatch("[A-Za-z0-9_+./=-]+", token), "anonymous-read-unavailable")
    return {"Authorization": "Bearer " + token}


@contextmanager
def private_file(path):
    store.folder(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
                and st.st_nlink == 1 and st.st_uid == os.getuid() and st.st_size > 0, "unsafe-public-blob")
        yield stream
        require(os.path.samestat(st, path.lstat()) and st.st_mtime_ns == os.fstat(fd).st_mtime_ns
                and st.st_size == os.fstat(fd).st_size, "changed-public-blob")


def identity(path, maximum, algorithm="sha256"):
    with private_file(path) as stream:
        return stream_identity(stream, maximum, algorithm)


def stream_identity(stream, maximum, algorithm="sha256"):
    length = os.fstat(stream.fileno()).st_size
    require(0 < length <= maximum, "public-input-too-large")
    value = hashlib.new(algorithm)
    while data := stream.read(MIB):
        value.update(data)
    return dict(size=length, digest=algorithm + ":" + value.hexdigest())


def disk_evidence(path, source):
    """Check the original qcow2, not a derivative converted by VZ or a checksum sidecar."""
    require(path.name == DISK_NAME and source == DISK, "wrong-colima-source")
    with private_file(path) as stream:
        require(os.fstat(stream.fileno()).st_size == DISK_SIZE <= DISK_MAX, "wrong-colima-size")
        header = stream.read(104)
        version = int.from_bytes(header[4:8], "big")
        virtual = int.from_bytes(header[24:32], "big")
        require(len(header) == 104 and header[:4] == b"QFI\xfb" and version in (2, 3)
                and not any(header[8:20]) and not any(header[32:36]) and virtual > 0
                and (version == 2 or not int.from_bytes(header[72:80], "big") & 4),
                "wrong-colima-format")
        a, b = hashlib.sha256(), hashlib.sha512()
        stream.seek(0)
        while chunk := stream.read(MIB):
            a.update(chunk)
            b.update(chunk)
        require("sha256:" + a.hexdigest() == DISK_SHA256 and b.hexdigest() == DISK_SHA512, "wrong-colima-disk")
    return dict(size=DISK_SIZE, digest=DISK_SHA256, sha512=DISK_SHA512, source=sha256(source.encode()),
                format="qcow2", virtual=virtual)


@contextmanager
def create(path):
    store.folder(path.parent)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise Blocked("isolated-original-required") from None
    with os.fdopen(fd, "wb") as stream:
        yield stream
        stream.flush()
        os.fsync(fd)
    store.sync(path.parent)


class Reader:
    """Only called after issued preflight. Files are append-only, including failed attempts."""

    def __init__(self, root, budget, expires, *, verify=False, route=None):
        self.root, self.remaining, self.expires = root, budget, expires
        self.verify = verify
        self.route = None if verify else route
        self.records = {}

    def _read(self, path, url, maximum, expected=None, *, headers=None, length=None):
        maximum = min(maximum, self.remaining)
        require(maximum > 0 and path.is_relative_to(self.root), "public-input-too-large")
        if self.verify:
            record = identity(path, maximum)
        else:
            record = self._download(path, url, maximum, headers)
        n = record["size"]
        require(n and (length is None or length == n) and (expected is None or record["digest"] == expected),
                "wrong-public-blob")
        self.remaining -= n
        self.records[str(path.relative_to(self.root))] = dict(record, source=sha256(url.encode()))
        return record

    def _download(self, path, url, maximum, headers):
        require(not self.verify, "read-only-public-inputs")
        h, n = hashlib.sha256(), 0
        with create(path) as file, response(url, headers or {}, self.expires, route=self.route) as reply:
            declared = reply.getheader("Content-Length")
            require(declared is None or declared.isdigit() and 0 < int(declared) <= maximum,
                    "public-input-too-large")
            while True:
                require(time.time() < self.expires, "expired-private-grant")
                chunk = reply.read(min(MIB, maximum - n + 1))
                if not chunk:
                    break
                n += len(chunk)
                require(n <= maximum, "public-input-too-large")
                h.update(chunk)
                file.write(chunk)
        record = dict(size=n, digest="sha256:" + h.hexdigest())
        require(n and (declared is None or n == int(declared)) and identity(path, maximum) == record,
                "wrong-public-blob")
        return record

    def oci(self, role, path, ref, *, blob=False, length=None, maximum=4*MIB):
        host, name = REGISTRY[role]
        kind = "blobs" if blob else "manifests"
        url = "https://" + host + "/v2/" + name + "/" + kind + "/" + digest(ref)
        headers = {} if self.verify else pull_header(role, self.expires, route=self.route)
        if not blob:
            headers["Accept"] = MANIFEST_TYPES
        return self._read(path, url, maximum, ref, headers=headers, length=length)

    def boot(self):
        path = self.root / DISK_NAME
        record = self._read(path, DISK, DISK_SIZE, DISK_SHA256, length=DISK_SIZE)
        evidence = disk_evidence(path, DISK)
        require(all(evidence[k] == v for k, v in record.items()), "changed-public-blob")
        return evidence

    def packages(self, locks, sources, *, maximum=None):
        # The store has no upload path. Package names can only originate in the immutable public red tree.
        validate_sources(sources)
        reserved = 0 if maximum is None else max(0, self.remaining - maximum)
        self.remaining -= reserved
        packages = store.folder(self.root / "packages", create=not self.verify, exclusive=True)
        node, modules = lock_material(locks)
        files = {}
        for key, item in node.items():
            target = packages / key
            self._read(target, item["url"], 128*MIB)
            require(identity(target, 128*MIB, "sha512")["digest"] == "sha512:" + key, "wrong-npm-package")
            files["npm/" + key + ".tgz"] = target
        for name, version, kind, check in modules:
            location = escaped(name) + "/@v/" + escaped(version) + "." + kind
            target = packages / sha256(location.encode())[7:]
            self._read(target, "https://proxy.golang.org/" + quote(location, safe="@/!+."), 256*MIB)
            verify_module(target, name, version, kind, check)
            files["proxy/" + location] = target
            if kind == "mod":
                info = target.with_suffix(".info")
                raw = ('{"Version":"' + version + '"}').encode()
                require(self.remaining >= len(raw), "unbacked-package-limit")
                self.remaining -= len(raw)
                if self.verify:
                    require(store.read(info) == raw, "wrong-go-dependency")
                else:
                    store.put(info, raw)
                files["proxy/" + location[:-3] + "info"] = info
        go = sources["go"]
        url = "https://go.dev/dl/go" + go["version"] + ".linux-arm64.tar.gz"
        self._read(packages / "go", url, 512*MIB, go["digest"])
        files["go.tar.gz"] = packages / "go"
        for key, spec in sources["wheels"].items():
            self._read(packages / (key + ".whl"), PACKAGES + spec["path"], spec["size"],
                       spec["digest"], length=spec["size"])
        self.remaining += reserved
        return files


def git_locks(repo, commit):
    from .policy import RED
    from .refs import revision
    require(commit == RED["commit"] and revision(repo, commit)[0] == RED["tree"], "wrong-dependency-tree")
    locks = {name: git(repo, "show", commit + ":" + name) for name in LOCKS}
    require(git(repo, "show", commit + ":.nvmrc").strip() == b"20.20.2"
            and b"toolchain go1.24.3" in locks["backend/go.mod"].splitlines(), "wrong-toolchain-lock")
    return locks


def escaped(value):
    return re.sub("[A-Z]", lambda m: "!" + m[0].lower(), value)


def lock_material(locks):
    require(set(locks) == set(LOCKS), "missing-offline-lock")
    npm = {}
    for key, spec in decode(locks["frontend/package-lock.json"])["packages"].items():
        if not key:
            continue
        uri = urlsplit(spec["resolved"])
        require(uri.netloc in ("registry.npmjs.org", "registry.npmmirror.com")
                and uri.scheme == "https" and not uri.query and not uri.fragment
                and re.fullmatch(r"/(?:@[A-Za-z0-9_.-]+/)?[A-Za-z0-9_.-]+/-/[A-Za-z0-9_.+-]+\.tgz", uri.path)
                and ".." not in uri.path.split("/") and spec["integrity"].startswith("sha512-"),
                "unsupported-locked-package")
        key = base64.b64decode(spec["integrity"][7:], validate=True).hex()
        require(len(key) == 128, "unsupported-locked-package")
        npm[key] = dict(url="https://registry.npmjs.org" + uri.path)
    sums = {}
    for row in locks["backend/go.sum"].decode().splitlines():
        name, version, check = row.split()
        require((name, version) not in sums and check.startswith("h1:"), "unexpected-go-lock")
        sums[name, version] = check
    mods, required = [], set()
    for row in locks["backend/go.mod"].decode().splitlines():
        if not row or row.startswith(("module ", "go ", "toolchain ", "require (", ")")):
            continue
        match = re.fullmatch(r"\s+([A-Za-z0-9._/-]+) (v[A-Za-z0-9_.+-]+)(?: // indirect)?", row)
        require(match and all(p not in ("", ".", "..") for p in match[1].split("/")), "unsupported-go-require")
        name, version = match.groups()
        require((name, version) not in required, "duplicate-go-module")
        required.add((name, version))
        for suffix, ext in (("/go.mod", "mod"), ("", "zip")):
            check = sums.get((name, version + suffix))
            require(check, "unlocked-go-dependency")
            mods.append((name, version, ext, check))
    require(npm and required, "empty-dependency-plan")
    # Go 1.24 loads graph metadata even when it only downloads explicitly required zip archives.
    for (name, entry), check in sorted(sums.items()):
        version, suffix = entry.removesuffix("/go.mod"), entry.endswith("/go.mod")
        if not suffix or (name, version) in required:
            continue
        require(re.fullmatch(r"[A-Za-z0-9._/-]+", name) and re.fullmatch(r"v[A-Za-z0-9_.+-]+", version)
                and all(p not in ("", ".", "..") for p in name.split("/")), "unsupported-go-require")
        mods.append((name, version, "mod", check))
    return npm, mods


def verify_module(path, name, version, kind, expected):
    # Go's h1 sum is over the ordered file names and individual byte hashes, not the zip transport.
    checks = {}
    if kind == "mod":
        checks["go.mod"] = identity(path, 4*MIB)["digest"][7:]
    else:
        prefix = name + "@" + version + "/"
        with private_file(path) as file, zipfile.ZipFile(file) as archive:
            total = 0
            for item in archive.infolist():
                entry = item.filename
                total += item.file_size
                require(entry.startswith(prefix) and entry not in checks and "\n" not in entry and "\\" not in entry
                        and ".." not in PurePosixPath(entry).parts and total <= 512*MIB, "unsafe-go-module")
                h = hashlib.sha256()
                with archive.open(item) as data:
                    while chunk := data.read(MIB):
                        h.update(chunk)
                checks[entry] = h.hexdigest()
    canonical = "".join(checks[n] + "  " + n + "\n" for n in sorted(checks))
    actual = "h1:" + base64.b64encode(hashlib.sha256(canonical.encode()).digest()).decode()
    require(checks and actual == expected, "wrong-go-dependency")
