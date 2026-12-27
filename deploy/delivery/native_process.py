"""Fixed local programs only. Never echo argv, environment, raw output or errors."""
import hashlib
import os
import re
import shutil
import subprocess
from http import HTTPStatus
from pathlib import Path

from . import site_window
from .common import Blocked, decode, require, sha256


def program(ctx, name):
    require(name in ("orca", "gh", "git"), "invalid-native-command")
    candidate = (os.environ.get("ORCA_CLI_COMMAND") if name == "orca" else None) or shutil.which(name)
    require(candidate and os.path.isabs(candidate) and Path(candidate).name == name,
            "native-program-unavailable")
    with site_window.part():
        path = Path(candidate).resolve(strict=True)
    h = hashlib.sha256()
    site_window.check()
    with path.open("rb") as stream:
        while True:
            with site_window.part():
                chunk = stream.read(1048576)
            if not chunk:
                break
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


QUOTA = (b"rate limit", b"rate_limit", b"rate-limit", b"too many requests", b"quota exceeded")
DENIED = (b"bad credentials", b"authenticat", b"not accessible", b"permission denied", b"forbidden",
          b"access denied", b"unauthorized", b"not authorized", b"insufficient permission",
          b"insufficient_scope", b"insufficient scope", b"required scopes", b"gh auth login",
          b"access to repository not granted", b"terminal prompts disabled")
HTTP_CODE = re.compile(rb"\bhttp(?:/[\d.]+)?(?: (?:status(?: code)?|error))?[:\s]+(\d{3})\b")
JSON_CODE = re.compile(rb'"status"\s*:\s*"?(\d{3})\b')
TRANSPORT_ERROR = re.compile(
    rb'(?:(?:get|post) "https://api\.github\.com/[^"\s]*": )?'
    rb'(?:(?:read|write|dial) tcp \S+: )?(?:(?:read|write): )?'
    rb'(?:connection reset(?: by peer)?|connection timed out|i/o timeout|net/http: tls handshake timeout)')


def github_status(name, result, *, watch=None):
    """Classify GitHub diagnostics, including partial output on timeout.

    Only watch produces progress instead of a payload. Never scan successful
    API data or build logs for errors or forward process output to a caller.
    """
    stderr = (getattr(result, "stderr", None) or b"").strip(b" \t\r\n" if watch else None)
    stdout = getattr(result, "stdout", None) or b""
    code = getattr(result, "returncode", None)
    error = stderr.lower()
    problem = None
    # Keep display text out of the error channel, even if a different line
    # failed. Branch names and job messages can mention auth or HTTP codes.
    if watch:
        problem = watch_problem(stdout, watch, exited=code == 0)
        if problem is not None:
            error += b"\n" + problem.lower()
    elif code != 0 or (stderr and re.match(rb"(?i)\s*(?:gh:|http[ /]|\{)", stdout)):
        error += b"\n" + stdout.lower()
    codes = set(HTTP_CODE.findall(error))
    codes.update(JSON_CODE.findall(error))
    if name == "git":
        codes.update(re.findall(rb'requested url returned error:\s*(\d{3})\b', error))
    # A rate-limited request can itself be a 403. Preserve the precise stop.
    if b"429" in codes or any(s in error for s in QUOTA):
        raise Blocked("github-quota") from None
    if ((name == "gh" and code == 4)
            or codes.intersection({b"401", b"403", b"407"}) or any(s in error for s in DENIED)):
        raise Blocked("github-auth") from None
    # A zero exit with contradictory diagnostics isn't a clean response.
    # A watch can interleave CLI diagnostics and progress on the same pipe.
    if name == "gh" and code == 0 and (codes or stderr or problem is not None):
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


# gh prints annotation text without escaping it. Reserve diagnostic envelopes
# even inside a message: a quoted request failure and mixed output can have
# identical bytes. Prose mentioning a status or an auth term is not an error.
COMMAND_ERROR = re.compile(
    rb'\b(?:get|post|put|head|patch|delete|options|connect|trace) "https?://[^"\s]*(?:" *:|"?$)'
    rb'|\b(?:gh|failed to (?:get|fetch) (?:run|jobs|annotations)):')
HTTP_REASONS = {str(s.value).encode(): s.phrase.lower().encode() for s in HTTPStatus}


def ambiguous_message(line):
    line = line.strip()
    text = line.lower()
    if (COMMAND_ERROR.search(text) or line.startswith((b"tls:", b"x509:"))
            or TRANSPORT_ERROR.fullmatch(text) or JSON_CODE.search(text)
            or text in DENIED or text in QUOTA or text in (b"authentication failed", b"rate limit exceeded")):
        return True
    for match in HTTP_CODE.finditer(text):
        if text.startswith((b":", b")"), match.end()):
            return True
        if match.start() == 0 and (match.end() == len(text) or
                                   text[match.end():].strip() == HTTP_REASONS.get(match[1])):
            return True
    return False


def watch_problem(raw, number, *, exited=False):
    """Return None for a display, otherwise the first offending line or an incomplete frame."""
    try:
        rows = raw.decode("utf-8").replace("\r\n", "\n").removesuffix("\n").split("\n")
    except UnicodeError:
        return b""
    if exited and len(rows) == 1 and rows[0].isprintable():
        done = re.fullmatch(r"Run [^:]+ \((\d+)\) has already completed with '[a-z_]+'", rows[0])
        if done:
            return None if done[1] == number else b""
    # A non-TTY watch can print several frames. Annotation messages may span
    # lines, but must end at a location belonging to a job in that frame.
    section = None
    jobs = set()
    for row in rows:
        if not row:
            continue
        if not row.isprintable():
            return b""
        refresh = re.fullmatch(r"Refreshing run status every \d+ seconds?\. Press Ctrl\+C to quit\.", row)
        header = re.fullmatch(r"[*X✓!-] [^:]+ · (\d+)", row)
        if section in ("first_note", "after_note") and not header and re.fullmatch(r"[X!-] .+", row):
            if ambiguous_message(row[2:].encode()):
                return row.encode()
            section = "message"
            continue
        if section == "first_note" or section == "header" and (refresh or header):
            return row.encode()
        if section == "message":
            if refresh or header or row in ("JOBS", "ANNOTATIONS") or ambiguous_message(row.encode()):
                return row.encode()  # a new frame cannot finish a truncated annotation
            job, _, location = row.partition(": ")
            if job in jobs and re.fullmatch(r".+#\d+", location):
                section = "after_note"
            continue
        if refresh:
            section = "refresh"
        elif header:
            if header[1] != number:
                return b""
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
            section = "first_note"
        else:
            return row.encode()
    return b"" if section in ("header", "first_note", "message") else None


def watch_progress(raw, number, *, exited=False):
    return watch_problem(raw, number, exited=exited) is None


def temporary_github_read(result, codes, *, watch=None):
    """A failure needs affirmative evidence of a missing or transient read."""
    timeout = isinstance(result, subprocess.TimeoutExpired)
    if not timeout and result.returncode != 1:
        return False
    stderr = (getattr(result, "stderr", None) or b"").strip(b" \t\r\n" if watch else None)
    stdout = getattr(result, "stdout", None) or b""
    if not watch:
        stdout = stdout.strip()
    if codes:
        if len(codes) != 1 or not codes <= TEMPORARY_HTTP.keys():
            return False
        code, = codes
        if stderr and not http_diagnostic(stderr, code):
            return False
        if not stdout:
            return bool(stderr)
        if not stderr and http_diagnostic(stdout.strip(b" \t\r\n"), code):
            return True
        if watch:
            return bool(stderr) and watch_progress(stdout, watch)
        return api_error_body(stdout, code)
    if timeout and not stderr:
        return not stdout or watch and watch_progress(stdout, watch)
    # No HTTP response. Only accept a single recognizable network diagnostic
    # from gh, never a body, an arbitrary error or an ambiguous partial read.
    return not getattr(result, "stdout", None) and TRANSPORT_ERROR.fullmatch(gh_diagnostic(stderr)) is not None


def invoke(ctx, name, args, *, data=None, timeout=45, cwd=None, transport=None, issue=None, timeout_evidence=None):
    env = environment(name)
    watch = watch_id(name, args)
    if name in ("gh", "git"):
        env.update(transport_environment(ctx))
    if transport:
        require(name == "git", "invalid-native-command")
        env.update(GIT_ALLOW_PROTOCOL="https", GIT_OBJECT_DIRECTORY=str(transport))
    unavailable = "native-program-unavailable" if name in ("gh", "git") else "native-read-unavailable"
    try:
        command = [program(ctx, name), *args]
    except OSError:
        raise Blocked(unavailable) from None
    # Only the caller's fixed write path can supply this hook. An interrupted
    # journal write must not be classified as a program or transport error.
    # Resolving and verifying the pinned executable can consume the read window.
    if name == "orca":
        site_window.check()
    if issue is not None:
        issue()
    try:
        result = subprocess.run(command, cwd=cwd or ctx.root, env=env,
                                input=data, stdin=subprocess.DEVNULL if data is None else None,
                                capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        # A timed-out send has no exit result. Only return its caller's
        # non-echoing comparison evidence, never the process or its output.
        if name == "orca" and timeout_evidence is not None and error.stdout:
            raise Blocked(unavailable, **timeout_evidence(error.stdout)) from None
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
        raise Blocked(unavailable) from None
    # Even a direct caller must never receive an access-denied response.
    if name == "gh" or (name == "git" and result.returncode):
        github_status(name, result, watch=watch)
    return result
