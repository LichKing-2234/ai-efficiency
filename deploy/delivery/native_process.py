"""Fixed local programs only. Never echo argv, environment, raw output or errors."""
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from .common import Blocked, decode, require, sha256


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


def watch_id(name, args):
    if name == "gh" and args[:2] == ["run", "watch"]:
        require(len(args) > 2 and re.fullmatch(r"[1-9]\d*", args[2]), "invalid-native-command")
        return args[2]
    return None


def github_status(name, result, *, watch=None):
    """Classify GitHub diagnostics, including partial output on timeout.

    Only watch produces progress instead of a payload. Never scan successful
    API data or build logs for errors or forward process output to a caller.
    """
    stderr = (getattr(result, "stderr", None) or b"").strip()
    stdout = getattr(result, "stdout", None) or b""
    code = getattr(result, "returncode", None)
    error = stderr.lower()
    # A contradictory zero exit can include an explicit denial in the
    # companion gh error response. Clean API data and build logs stay opaque.
    if watch or code != 0 or (stderr and re.match(rb"(?i)\s*(?:gh:|http[ /]|\{)", stdout)):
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
    if watch and code == 0 and not watch_progress(stdout, watch, exited=True):
        raise Blocked("github-read-failed") from None
    return codes


TEMPORARY_HTTP = {
    b"404": (b"not found",),
    b"500": (b"internal server error", b"server error"),
    b"502": (b"bad gateway",),
    b"503": (b"service unavailable", b"unavailable"),
    b"504": (b"gateway timeout",),
}


def gh_diagnostic(line):
    return re.sub(rb"^failed to (?:get|fetch) (?:run|jobs|annotations): ", b"",
                  line.lower().removeprefix(b"gh: "))


def http_diagnostic(line, code):
    """Match the whole gh diagnostic. A status anywhere in a message isn't sufficient."""
    line = gh_diagnostic(line)
    line = re.sub(rb" \(https://api\.github\.com/[^()\s]+\)$", b"", line)
    reasons = TEMPORARY_HTTP[code]
    if any(line == reason + b" (http " + code + b")" for reason in reasons):
        return True
    match = re.fullmatch(rb"http(?:/\d+(?:\.\d+)?)?(?: (?:status(?: code)?|error))?[: ]+(\d{3})(?::? (.+))?", line)
    return bool(match and match[1] == code and (not match[2] or match[2] in reasons))


def api_error_body(raw, code):
    """gh api can emit both a diagnostic and the corresponding JSON response."""
    try:
        obj = decode(raw)
        return (type(obj) is dict and set(obj) <= {"message", "status", "documentation_url"}
                and ("message" in obj or "status" in obj)
                and str(obj.get("status", code.decode())) == code.decode()
                and ("message" not in obj or type(obj["message"]) is str
                     and obj["message"].lower().encode() in TEMPORARY_HTTP[code])
                and ("documentation_url" not in obj or type(obj["documentation_url"]) is str
                     and re.fullmatch(r"https://docs\.github\.com/[\w./#-]+", obj["documentation_url"]) is not None))
    except (Blocked, ValueError, RecursionError):
        return False


def watch_progress(raw, number, *, exited=False):
    """Accept compact output for the requested run, never infer its conclusion."""
    try:
        rows = raw.decode("utf-8").splitlines()
    except UnicodeError:
        return False
    if exited and len(rows) == 1:
        done = re.fullmatch(r"Run [^:]+ \((\d+)\) has already completed with '[a-z_]+'", rows[0])
        if done:
            return done[1] == number
    # A non-TTY watch can print several frames. Annotation messages may span
    # lines, but must end at a location belonging to a job in that frame.
    section = None
    jobs = set()
    for row in rows:
        if not row:
            continue
        if not row.isprintable():
            return False
        if section == "message":
            job, _, location = row.partition(": ")
            if job in jobs and re.fullmatch(r".+#\d+", location):
                section = "annotations"
            continue
        if re.fullmatch(r"Refreshing run status every \d+ seconds?\. Press Ctrl\+C to quit\.", row):
            section = "refresh"
        elif header := re.fullmatch(r"[*X✓!-] [^:]+ · (\d+)", row):
            if header[1] != number:
                return False
            jobs.clear()
            section = "header"
        elif section == "header" and re.fullmatch(r"Triggered via (?:pull_request|push) [a-z0-9 ]+", row):
            section = "trigger"
        elif section == "trigger" and row == "JOBS":
            section = "jobs"
        elif section == "jobs" and (job := re.fullmatch(r"[*X✓!-] ([^:]+?)(?: in \S+)? \(ID \d+\)", row)):
            jobs.add(job[1])
        elif section == "jobs" and jobs and re.fullmatch(r"  [*X✓!-] [^:]+", row):
            continue
        elif section == "jobs" and jobs and row == "ANNOTATIONS":
            section = "annotations"
        elif section == "annotations" and re.fullmatch(r"[X!-] .+", row):
            section = "message"
        else:
            return False
    return section not in ("header", "message")


def temporary_github_read(result, codes, *, watch=None):
    """A failure needs affirmative evidence of a missing or transient read."""
    timeout = isinstance(result, subprocess.TimeoutExpired)
    if not timeout and result.returncode != 1:
        return False
    stderr = (getattr(result, "stderr", None) or b"").strip()
    stdout = (getattr(result, "stdout", None) or b"").strip()
    if codes:
        if len(codes) != 1 or not codes <= TEMPORARY_HTTP.keys():
            return False
        code, = codes
        if stderr and not http_diagnostic(stderr, code):
            return False
        if not stdout:
            return bool(stderr)
        if not stderr and http_diagnostic(stdout, code):
            return True
        if watch:
            return bool(stderr) and watch_progress(stdout, watch)
        return api_error_body(stdout, code)
    if timeout and not stderr:
        return not stdout or watch and watch_progress(stdout, watch)
    # No HTTP response. Only accept a single recognizable network diagnostic
    # from gh, never a body, an arbitrary error or an ambiguous partial read.
    return not getattr(result, "stdout", None) and re.fullmatch(
        rb'(?:(?:get|post) "https://api\.github\.com/[^"\s]*": )?'
        rb'(?:(?:read|write|dial) tcp \S+: )?(?:(?:read|write): )?'
        rb'(?:connection reset(?: by peer)?|connection timed out|i/o timeout|net/http: tls handshake timeout)',
        gh_diagnostic(stderr)) is not None


def invoke(ctx, name, args, *, data=None, timeout=45, cwd=None, transport=None):
    env = environment(name)
    watch = watch_id(name, args)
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
            codes = github_status(name, error, watch=watch)
            # A git transport can emit ordinary transfer progress on stderr.
            if (name == "gh" or codes) and not temporary_github_read(error, codes, watch=watch):
                raise Blocked("github-read-failed") from None
            if watch and (codes or (error.stderr or b"").strip()):
                # Transport failures consume the bounded retry budget. Only a
                # plain timeout ends the watch interval without spending it.
                raise Blocked("native-event-unavailable") from None
        raise Blocked("native-read-unavailable") from None
    except OSError:
        if name in ("gh", "git"):
            raise Blocked("native-program-unavailable") from None
        raise Blocked("native-read-unavailable") from None
    # Even a direct caller must never receive an access-denied response.
    if name == "gh" or (name == "git" and result.returncode):
        github_status(name, result, watch=watch)
    return result
