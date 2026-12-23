"""Fixed local programs only. Never echo argv, environment, raw output or errors."""
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from .common import Blocked, require, sha256


def program(ctx, name):
    require(name in ("orca", "gh", "git"), "invalid-native-command")
    candidate = (os.environ.get("ORCA_CLI_COMMAND") if name == "orca" else None) or shutil.which(name)
    require(candidate and os.path.isabs(candidate) and Path(candidate).name == name,
            "native-program-unavailable")
    path = Path(candidate).resolve(strict=True)
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    require("sha256:" + h.hexdigest() == ctx.config["binaries"][name], "native-program-drift")
    return str(path)


def environment(name):
    # Inherit locations, never inline credentials, alternate API hosts, Git
    # injection variables, executable overrides or agent launch options.
    keep = {"HOME", "PATH", "TMPDIR", "LANG", "USER", "LOGNAME"}
    if name == "orca":
        keep.update({"ORCA_AGENT_SESSION_ID", "ORCA_TERMINAL_HANDLE", "ORCA_STRUCTURED_SESSION",
                     "ORCA_USER_DATA_PATH", "ORCA_CLI_COMMAND"})
    result = {key: os.environ[key] for key in keep if key in os.environ}
    result.update(GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
                  GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                  GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1",
                  GH_NO_EXTENSION_UPDATE_NOTIFIER="1", NO_COLOR="1", LC_ALL="C")
    return result


def transport_environment(ctx):
    if "proxy" not in ctx.config:
        return {}
    # Only an explicitly pinned existing local route. Never accept an
    # upstream URL, userinfo, credentials or a host from the request.
    route = os.environ.get("AE_DELIVERY_HTTPS_PROXY", "")
    port = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", route)
    require(port and int(port[1]) <= 65535 and sha256(route.encode()) == ctx.config["proxy"],
            "unapproved-transport")
    return {"HTTPS_PROXY": route, "https_proxy": route}


def github_status(name, result, *, watch=False):
    """Classify GitHub diagnostics, including partial output on timeout.

    Only watch produces progress instead of a payload. Never scan successful
    API data or build logs for errors or forward process output to a caller.
    """
    stderr = (getattr(result, "stderr", None) or b"").strip()
    stdout = getattr(result, "stdout", None) or b""
    code = getattr(result, "returncode", None)
    error = stderr.lower()
    if watch or code != 0:
        error += b"\n" + stdout.lower()
    codes = set(re.findall(rb"\bhttp(?:/[\d.]+)?(?: (?:status(?: code)?|error))?[:\s]+(\d{3})\b", error))
    codes.update(re.findall(rb'"status"\s*:\s*"?(\d{3})\b', error))
    if name == "git":
        codes.update(re.findall(rb'requested url returned error:\s*(\d{3})\b', error))
    # A rate-limited request can itself be a 403. Preserve the precise stop.
    quota = (b"rate limit", b"rate_limit", b"rate-limit", b"too many requests", b"quota exceeded")
    if b"429" in codes or any(s in error for s in quota):
        raise Blocked("github-quota") from None
    denied = (b"bad credentials", b"authenticat", b"not accessible", b"permission denied", b"forbidden",
              b"access denied", b"unauthorized", b"not authorized", b"insufficient permission",
              b"insufficient_scope", b"insufficient scope", b"required scopes", b"gh auth login",
              b"access to repository not granted", b"terminal prompts disabled")
    if ((name == "gh" and code == 4)
            or codes.intersection({b"401", b"403", b"407"}) or any(s in error for s in denied)):
        raise Blocked("github-auth") from None
    # A zero exit with contradictory diagnostics isn't a clean response.
    # A watch can interleave CLI diagnostics and progress on the same pipe.
    if name == "gh" and code == 0 and (codes or stderr):
        raise Blocked("github-read-failed") from None
    if watch and code in (0, None) and re.search(rb"(?im)^\s*(?:gh|error|fatal):", stdout):
        raise Blocked("github-read-failed") from None
    return codes


def temporary_github_read(result, codes):
    """A failure needs affirmative evidence of a missing or transient read."""
    timeout = isinstance(result, subprocess.TimeoutExpired)
    if not timeout and result.returncode != 1:
        return False
    if codes:
        return len(codes) == 1 and codes <= {b"404", b"500", b"502", b"503", b"504"}
    if timeout and not (result.stderr or b"").strip():
        return True
    # No HTTP response. Only accept a single recognizable network diagnostic
    # from gh, never a body, an arbitrary error or an ambiguous partial read.
    return not getattr(result, "stdout", None) and re.fullmatch(
        rb'(?:gh: )?(?:(?:get|post) "https://api\.github\.com/[^"\s]*": )?'
        rb'(?:(?:read|write|dial) tcp \S+: )?(?:(?:read|write): )?'
        rb'(?:connection reset(?: by peer)?|connection timed out|i/o timeout|net/http: tls handshake timeout)',
        (getattr(result, "stderr", None) or b"").strip().lower()) is not None


def invoke(ctx, name, args, *, data=None, timeout=45, cwd=None, transport=None):
    env = environment(name)
    if name in ("gh", "git"):
        env.update(transport_environment(ctx))
    if transport:
        require(name == "git", "invalid-native-command")
        env.update(GIT_ALLOW_PROTOCOL="https", GIT_OBJECT_DIRECTORY=str(transport))
    try:
        result = subprocess.run([program(ctx, name), *args], cwd=cwd or ctx.root, env=env,
                                input=data, stdin=subprocess.DEVNULL if data is None else None,
                                capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        if name in ("gh", "git"):
            codes = github_status(name, error, watch=name == "gh" and args[:2] == ["run", "watch"])
            # A git transport can emit ordinary transfer progress on stderr.
            if (name == "gh" or codes) and not temporary_github_read(error, codes):
                raise Blocked("github-read-failed") from None
        raise Blocked("native-read-unavailable") from None
    except OSError:
        if name in ("gh", "git"):
            raise Blocked("native-program-unavailable") from None
        raise Blocked("native-read-unavailable") from None
    # Even a direct caller must never receive an access-denied response.
    if name == "gh" or (name == "git" and result.returncode):
        github_status(name, result, watch=name == "gh" and args[:2] == ["run", "watch"])
    return result
