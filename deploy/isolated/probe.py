"""Container-only probes. Receives a fixed operation name, never expected results."""
import errno
import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

BASE = "/api/v1"
OPTIONS = BASE + "/admin/users/department-options"
LEGACY = BASE + "/admin/directory/departments"
CONFIGS = BASE + "/admin/quota-reset/approver-configs"
CANDIDATES = BASE + "/admin/quota-reset/approver-candidates"
ME = BASE + "/auth/me"
ORIGIN = "http://127.0.0.1:8081"
INPUTS = Path("/tmp/fixture-inputs")
SESSIONS = Path("/tmp/synthetic-sessions")
RECEIPTS = Path("/run/receipts")
ACTIVE = None
PREPARED = __name__ == "__main__" and os.environ.get("AE_ISOLATED_PACKAGES") == "1"
if PREPARED:
    sys.path.insert(0, "/opt/ae-python")


class Catalog:
    """The unique site is chosen before oracle freeze. No SQL or names come from the job."""

    def __init__(self, site):
        if site is not None and not re.fullmatch(r"ae-private-[a-z0-9][a-z0-9-]{7,39}", site):
            raise ValueError("invalid isolated site")
        self.key = hashlib.sha256(("directory-v1/" + site).encode()).hexdigest()[:20] + "-" if site else ""
        self.target, self.other = self.dept(101), self.dept(102)
        self.name = self.label(101)
        self.queries = {
            "api.open": {}, "api.name": dict(q=self.name), "api.external": dict(q=self.target),
            "api.path": dict(q=self.path(101)), "api.page": dict(page=6),
            "api.restore": dict(q=self.other, selected_id=self.target),
        }

    def dept(self, number):
        return "dept-" + self.key + f"{number:04d}"

    def label(self, number):
        return "Department " + self.key + f"{101 if number == 102 else number:04d}"

    def path(self, number):
        return "Area " + self.key + ("2" if number == 102 else "1") + " / " + self.label(number)

    def row(self, number, person):
        return [self.dept(number), self.path(number), person, True]


# Imports expose the vocabulary to the host. Inside a container the site is mandatory.
CATALOG = Catalog(os.environ["AE_ISOLATED_SITE"] if __name__ == "__main__" else None)
TARGET, OTHER, NAME, QUERIES = CATALOG.target, CATALOG.other, CATALOG.name, CATALOG.queries


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def checksum(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class Capture:
    """Keep the first error and the actual event order, including an incomplete attempt."""

    def __init__(self, file, probe):
        self.file = file
        self.probe = probe
        self.seq = 0
        self.first_error = None
        self.started = time.monotonic_ns()

    def record(self, event, **data):
        self.seq += 1
        if event == "error" and self.first_error is None:
            self.first_error = self.seq
        row = dict(event=event, seq=self.seq, us=(time.monotonic_ns() - self.started) // 1000, **data)
        raw = encode(row) + b"\n"
        check(self.file.tell() + len(raw) <= 8 * 1024 * 1024)
        self.file.write(raw)
        self.file.flush()
        os.fsync(self.file.fileno())
        return self.seq


def event(kind, **data):
    if ACTIVE is not None:
        return ACTIVE.record(kind, **data)


def body_fact(path, raw):
    fact = dict(size=len(raw), sha=checksum(raw))
    # Never collect browser headers, session, auth or unrelated administrator responses.
    if path.split("?", 1)[0] in (OPTIONS, LEGACY, CANDIDATES, CONFIGS):
        fact["body"] = raw.decode()
    return fact


def check(condition):
    if not condition:
        raise RuntimeError("isolated probe failed")


def enclosed():
    check(CATALOG.key and sys.argv[0] == "-c" and Path("/.dockerenv").exists()
          and {n for _, n in socket.if_nameindex()} == {"lo"})


def call(path, token=None, login=None, port=8081):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        rid = event("service", channel="relay" if port == 8181 else "api",
                    path=path, method="POST" if login else "GET")
        if login:
            check(path == BASE + "/auth/login")
            conn.request("POST", path, body=json.dumps(login), headers=headers)
        else:
            conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        raw = reply.read(4 * 1024 * 1024 + 1)
        check(len(raw) <= 4 * 1024 * 1024)
        fact = {} if path in (ME, BASE + "/auth/login") else body_fact(path, raw)
        event("response", request=rid, status=reply.status, **fact)
        if reply.status >= 400:
            event("error", request=rid, status=reply.status)
        return reply.status, json.loads(raw)
    finally:
        conn.close()


def network():
    if PREPARED:
        from importlib.metadata import version
        from playwright.async_api import async_playwright
        import psycopg
        browsers = json.loads(Path("/opt/ae-python/playwright/driver/package/browsers.json").read_bytes())
        pair = {"chromium", "chromium-headless-shell"}
        check(sys.version_info[:2] == (3, 12) and os.uname().machine == "aarch64"
              and os.confstr("CS_GNU_LIBC_VERSION") == "glibc 2.39"
              and version("playwright") == "1.55.0" and version("psycopg") == version("psycopg-binary") == "3.2.10"
              and callable(async_playwright) and psycopg.pq.__impl__ == "binary"
              and os.access("/opt/ae-python/playwright/driver/node", os.X_OK)
              and {b["name"] for b in browsers["browsers"] if b.get("revision") == "1187"
                   and b.get("browserVersion") == "140.0.7339.16"} == pair
              and all((Path("/ms-playwright") / (name.replace("-", "_") + "-1187")).is_dir() for name in pair))
    interfaces = sorted(name for _, name in socket.if_nameindex())
    check(interfaces == ["lo"] and Path("/.dockerenv").exists())
    # Never try an off-host connection on a namespace that has a non-loopback interface.
    with socket.socket() as sock:
        sock.settimeout(1)
        result = sock.connect_ex(("192.0.2.1", 443))
        check(result == errno.ENETUNREACH)
    sockets = ("/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock")
    return dict(interfaces=interfaces, socket=any(Path(path).exists() for path in sockets),
                outbound="no-route", relay=call("/health", port=8181)[0])


def health():
    result = {}
    for key in ("live", "ready"):
        status, body = call(BASE + "/health/" + key)
        result[key] = dict(http=status, status=body["status"], version=body["version"])
        if key == "ready":
            result[key]["checks"] = [dict(name=c["name"], status=c["status"]) for c in body["checks"]]
    return result


def wait_service(command):
    deadline = time.monotonic() + 30
    while True:
        try:
            if command == "network":
                return network()
            if command == "database":
                with socket.create_connection(("127.0.0.1", 5432), timeout=1):
                    return 5432
            return health()
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


def login():
    os.umask(0o077)
    accounts = json.loads(INPUTS.read_bytes())
    check(len(accounts) == 2)
    sessions = {}
    for name, password in accounts.items():
        expected = name.split("-", 1)[0]
        check(expected in ("admin", "user") and expected not in sessions)
        event("login-intent", role=expected)
        status, body = call(BASE + "/auth/login", login=dict(username=name, password=password, source="sso"))
        check(status == 200)
        token = body["data"]["tokens"]["access_token"]
        status, body = call(ME, token)
        role = body["data"]["role"]
        check(status == 200 and role in ("admin", "user") and name.startswith(role + "-")
              and body["data"]["email"] == name and role not in sessions)
        sessions[role] = token
        event("identity", role=role)
    with SESSIONS.open("x") as stream:
        json.dump(sessions, stream)
    return sorted(sessions)


def authenticated(role):
    token = json.loads(SESSIONS.read_bytes())[role]
    status, body = call(ME, token)
    check(status == 200 and body["data"]["role"] == role)
    return token


def configs(token):
    status, body = call(CONFIGS, token)
    check(status == 200)
    return config_data(body)


def config_data(body):
    data = body["data"]
    return dict(source=data["current_directory_source_id"], rows=rows(data["items"]))


DB_READ = """SELECT json_build_object('source', s.id, 'name', s.name, 'rows',
    coalesce((SELECT json_agg(json_build_array(department_external_id, department_display_path,
                      approver_user_id, enabled) ORDER BY department_external_id, approver_user_id)
              FROM quota_reset_approver_configs WHERE directory_source_id = s.id), '[]'::json))
FROM directory_sources s WHERE s.last_successful_run_id IS NOT NULL AND NOT s.deleted;"""
DB_AUDIT = """SELECT json_build_object(
    'active', EXISTS(SELECT 1 FROM pg_trigger
        WHERE tgrelid = 'quota_reset_approver_configs'::regclass AND tgname = 'ae_isolated_record'
          AND tgfoid = 'ae_isolated_record()'::regprocedure AND tgenabled IN ('O', 'A')),
    'writes', coalesce((SELECT json_agg(json_build_array(id,xid,operation) ORDER BY id)
                        FROM ae_isolated_writes), '[]'::json),
    'rows', coalesce((SELECT json_agg(json_build_array(directory_source_id, department_external_id,
                        department_display_path, approver_user_id, enabled) ORDER BY id)
                        FROM quota_reset_approver_configs), '[]'::json));"""


def database(change=None):
    env = dict(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", PSQL_HISTORY="/dev/null")
    if change in (None, "audit"):
        env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        sql = DB_READ if change is None else DB_AUDIT
    else:
        check(ACTIVE.probe == "browser.source" and os.environ["AE_ISOLATED_SLOT"] == "candidate")
        old, new = {"switch": ("Synthetic Directory", "Synthetic Alternate"),
                    "restore": ("Synthetic Alternate", "Synthetic Directory")}[change]
        sql = f"""BEGIN;
LOCK TABLE directory_sources IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF (SELECT count(*) FROM directory_sources) <> 2
        OR (SELECT count(*) FROM directory_sources WHERE last_successful_run_id IS NOT NULL) <> 1
        OR NOT EXISTS (SELECT 1 FROM directory_sources WHERE name = '{old}' AND last_successful_run_id IS NOT NULL)
        OR NOT EXISTS (SELECT 1 FROM directory_sources WHERE name = '{new}' AND last_successful_run_id IS NULL)
    THEN RAISE EXCEPTION 'unexpected fixture source'; END IF;
END $$;
UPDATE directory_sources s SET last_successful_run_id =
    CASE WHEN s.name = '{new}' THEN (SELECT id FROM directory_sync_runs WHERE source_id = s.id) END;
COMMIT;
""" + DB_READ
    event("database-request", operation=change or "read")
    if PREPARED:
        import psycopg
        # Use libpq's text result bytes, including the original JSON spacing.
        with psycopg.connect(host="127.0.0.1", port=5432, dbname="ae", user="ae", sslmode="disable",
                             connect_timeout=5, autocommit=True,
                             options="-c statement_timeout=8000 " + env.get("PGOPTIONS", "")) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, prepare=False)
                while cur.nextset():
                    pass
                check(cur.pgresult.ntuples == 1 and cur.pgresult.nfields == 1)
                raw = cur.pgresult.get_value(0, 0)
        event("database-response", operation=change or "read", raw=raw.decode())
        return json.loads(raw)
    result = subprocess.run(["/usr/bin/psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                             "-U", "ae", "-d", "ae"], input=sql.encode(), env=env, check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8)
    event("database-response", operation=change or "read", raw=result.stdout.decode())
    return json.loads(result.stdout)


def authorize_put(raw):
    check(ACTIVE.probe == "browser.save" and os.environ["AE_ISOLATED_SLOT"] == "candidate")
    key = Path(ACTIVE.file.name).name
    check(re.fullmatch("[a-f0-9]{64}", key))
    with (RECEIPTS / "put-authorization").open("xb") as stream:
        stream.write(encode(dict(key=key, payload=checksum(raw))))
        stream.flush()
        os.fsync(stream.fileno())


def audit():
    ledger = (RECEIPTS / "ingress").read_bytes()
    check(ledger.endswith(b"\n"))
    entries = [json.loads(line) for line in ledger.splitlines()]
    check(entries[0]["event"] == "open" and entries[0]["site"] == os.environ["AE_ISOLATED_SITE"]
          and entries[0]["slot"] == os.environ["AE_ISOLATED_SLOT"])
    return dict(ingress=entries, database=database("audit"))


def witness(key, point):
    """Write each observation once beside the raw events inside the original probe namespace."""
    enclosed()
    check(re.fullmatch("[a-f0-9]{64}", key) and point in ("before", "runtime", "after"))
    with (RECEIPTS / key).open("xb") as file:
        now = time.time_ns()
        data = dict(network=network(), health=health()) if point == "runtime" else audit()
        raw = encode(dict(key=key, point=point, started_ns=now, at_ns=time.time_ns(), data=data)) + b"\n"
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())
    return checksum(raw)


def rows(items):
    return sorted([[x[k] for k in ("department_external_id", "department_display_path",
                                    "approver_user_id", "enabled")] for x in items])


def option_data(command, body):
    data = body.get("data") or {}
    if command in QUERIES:
        return {k: data.get(k) for k in ("items", "total", "page", "page_size", "selected")}
    return dict(eligible=[[x["user_id"], x["directory_member_external_id"], x["representative"]]
                          for x in data.get("items", [])],
                unmatched=[x["directory_member_external_id"] for x in data.get("unmatched_representatives", [])])


def browser_reply(path, method, status, raw):
    """A deterministic projection, reconstructible from the recorded response bytes."""
    check(path in (OPTIONS, LEGACY, CONFIGS, CANDIDATES))
    item = dict(path=path, method=method, status=status)
    if status == 200:
        data = json.loads(raw)["data"]
        item["count"] = len(data["items"])
        if path == OPTIONS:
            item.update(page=data["page"], page_size=data["page_size"], total=data["total"],
                        ids=[x["external_id"] for x in data["items"]])
        elif path == CANDIDATES:
            item.update(ids=[x["directory_member_external_id"] for x in data["items"]],
                        unmatched=[x["directory_member_external_id"]
                                   for x in data.get("unmatched_representatives", [])])
        elif path == CONFIGS:
            item.update(source=data["current_directory_source_id"], rows=rows(data["items"]))
    return item


def api(command):
    token = authenticated("user" if command == "api.deny" else "admin")
    if command == "api.deny":
        return {path: call(path, token)[0] for path in (OPTIONS, CONFIGS, CANDIDATES)}
    before = configs(token)
    if command in QUERIES:
        params = dict(page=1, page_size=20)
        params.update(QUERIES[command])
        status, body = call(OPTIONS + "?" + urlencode(params), token)
    else:
        check(command in ("api.candidates", "api.unmatched"))
        params = dict(source_id=before["source"],
                      department_external_id=TARGET if command == "api.candidates" else OTHER)
        status, body = call(CANDIDATES + "?" + urlencode(params), token)
    return dict(params=params, status=status, result=option_data(command, body), unchanged=before == configs(token))


def run(command):
    enclosed()
    if command in ("network", "health", "database"):
        return wait_service(command)
    if command == "read-fixture":
        return database()
    if command == "read-audit":
        return audit()
    raise RuntimeError("unsupported probe")


def execute(command, key, driver=None):
    global ACTIVE
    enclosed()
    os.umask(0o077)
    check(re.fullmatch("[a-f0-9]{64}", key) and command != "original")
    slot = os.environ["AE_ISOLATED_SLOT"]
    check(slot in ("red", "candidate", "promoted") or slot == "previous" and command == "setup-login")
    with (RECEIPTS / key).open("xb") as file:
        ACTIVE = Capture(file, command)
        event("begin", probe=command, key=key, dataset=CATALOG.key, at_ns=time.time_ns())
        try:
            if command in ("browser.save", "browser.source"):
                check(os.environ["AE_ISOLATED_SLOT"] == "candidate")
                (RECEIPTS / command).touch(exist_ok=False)
            if command == "setup-login":
                (RECEIPTS / command).touch(exist_ok=False)
                result = dict(vector=dict(roles=login()), trace=[])
            elif driver is None:
                result = dict(vector=api(command), trace=[])
            else:
                import asyncio
                result = asyncio.run(driver(sys.modules[__name__], command))
        except Exception as error:
            result = dict(failure=type(error).__name__, trace=[], vector={})
        if "failure" in result:
            event("error", failure=result["failure"])
        event("end", result=checksum(encode(result)), first_error=ACTIVE.first_error, at_ns=time.time_ns())
        return result


def original(key):
    enclosed()
    check(re.fullmatch("[a-f0-9]{64}", key))
    raw = (RECEIPTS / key).read_bytes()
    check(len(raw) <= 8 * 1024 * 1024)
    return dict(raw=raw.decode(), sha=checksum(raw))


if __name__ == "__main__" and not sys.argv[1].startswith("browser."):
    operation = sys.argv[1]
    if operation == "original":
        output = original(sys.argv[2])
    elif operation == "witness":
        output = witness(sys.argv[2], sys.argv[3])
    elif operation.startswith("api.") or operation == "setup-login":
        output = execute(operation, sys.argv[2])
    else:
        output = run(operation)
    print(json.dumps(output, allow_nan=False, separators=(",", ":")))
