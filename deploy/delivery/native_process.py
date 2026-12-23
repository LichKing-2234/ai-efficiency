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
    except (OSError, subprocess.TimeoutExpired):
        raise Blocked("native-read-unavailable") from None
    if result.returncode and name == "gh":
        error = (result.stderr + result.stdout).lower()
        require(b"http 401" not in error and b"authentication required" not in error, "github-auth")
        require(b"rate limit" not in error and b"http 429" not in error, "github-quota")
    return result
