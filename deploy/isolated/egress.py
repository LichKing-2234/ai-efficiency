"""Host-only Docker Hub transport for an independently pinned preflight.

Nothing here discovers a proxy, starts one or exports a route to a subprocess.
The only HTTP sent outside the end-to-end TLS connection is CONNECT host:443.
"""
import ctypes
import hashlib
import os
import re
import ssl
import stat
import subprocess
import sys
from urllib.parse import urlencode

from delivery.common import Blocked, digest, fields, require, sha256

LOOPBACK = "127.0.0.1"
AUTH = "auth.docker.io"
REGISTRY = "registry-1.docker.io"
CDN = r"(?:production\.cloudflare\.docker\.com|docker-images-prod\.[a-z0-9]+\.r2\.cloudflarestorage\.com)"
LIBRARIES = ("library/node", "library/postgres", "library/redis")


def validate(route, actor):
    fields(route, "kind actor port endpoint pid uid executable origins")
    hosts, port = route["origins"], route["port"]
    require(route["kind"] == "docker-hub-connect" and digest(route["actor"]) == digest(actor)
            and type(port) is int and 1 <= port <= 65535
            and route["endpoint"] == sha256(f"http://{LOOPBACK}:{port}".encode())
            and type(route["pid"]) is int and 1 <= route["pid"] < 2**31
            and type(route["uid"]) is int and 0 <= route["uid"] < 2**32
            and digest(route["executable"]) and type(hosts) is list and 2 <= len(hosts) <= 4
            and all(type(h) is str and (h in (AUTH, REGISTRY) or re.fullmatch(CDN, h)) for h in hosts)
            and hosts == sorted(set(hosts)) and {AUTH, REGISTRY} <= set(hosts),
            "unapproved-public-egress")


def routed(route, origin, host, path, pins):
    if route is None or origin not in (AUTH, REGISTRY):
        return False
    validate(route, route["actor"])
    require(host in route["origins"], "unapproved-public-egress")
    if host == AUTH:
        allowed = origin == AUTH and path in {
            "/token?" + urlencode(dict(service="registry.docker.io", scope="repository:" + name + ":pull"))
            for name in LIBRARIES}
    elif host == REGISTRY:
        allowed = origin == REGISTRY and any(
            path == "/v2/" + name + "/manifests/" + pins[name]
            or re.fullmatch("/v2/" + name + r"/blobs/sha256:[a-f0-9]{64}", path)
            for name in LIBRARIES)
    else:
        # The single Location came from the verified registry TLS stream. No
        # caller URL or Authorization header can select a CDN as a first hop.
        allowed = origin == REGISTRY and re.fullmatch(CDN, host)
    require(allowed, "unapproved-public-egress")
    return True


def tls():
    # Do not accept ambient extra roots or key logging. Do not mutate the
    # process environment or the system trust store.
    require(not any(k in os.environ for k in ("SSL_CERT_FILE", "SSL_CERT_DIR", "SSLKEYLOGFILE")),
            "ambient-tls-configuration")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.set_default_verify_paths()
    require(context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED, "unverified-public-tls")
    return context


def executable(pid):
    path = ctypes.create_string_buffer(4096)
    require(ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid, path, len(path)) > 0,
            "wrong-public-egress-owner")
    with os.fdopen(os.open(path.value, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_mode & 0o111 and 0 < info.st_size <= 512 * 1024**2,
                "wrong-public-egress-owner")
        result = hashlib.sha256()
        while chunk := stream.read(1024**2):
            result.update(chunk)
        require(os.fstat(stream.fileno()).st_mtime_ns == info.st_mtime_ns, "wrong-public-egress-owner")
        return "sha256:" + result.hexdigest()


def owner(route, sock=None):
    """Check the selected Darwin process and the reverse end of *this* TCP pair."""
    require(sys.platform == "darwin", "wrong-public-egress-owner")
    endpoint = f'{LOOPBACK}:{route["port"]}'
    expected = endpoint
    state = "LISTEN"
    if sock is not None:
        client, port = sock.getsockname()
        require(client == LOOPBACK and sock.getpeername() == (LOOPBACK, route["port"]),
                "wrong-public-egress-peer")
        state, expected = "ESTABLISHED", endpoint + f"->{client}:{port}"
    pid = route["pid"]
    try:
        result = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), "-iTCP@" + endpoint, "-sTCP:" + state, "-Fpun"],
            check=True, timeout=5, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/usr/sbin:/bin", "LC_ALL": "C", "HOME": "/var/empty"})
        rows = result.stdout.decode("ascii").splitlines()
        require([r for r in rows if r.startswith(("p", "u"))] == ["p" + str(pid), "u" + str(route["uid"])]
                and rows.count("n" + expected) == 1 and executable(pid) == route["executable"],
                "wrong-public-egress-owner")
    except (OSError, subprocess.SubprocessError, UnicodeError, AttributeError):
        raise Blocked("wrong-public-egress-owner") from None
