"""Synthetic loopback Relay. Runs inside the new network namespace only."""
import hashlib
import http.client
import json
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

RECEIPTS = Path("/run/receipts")
SAVE = "/api/v1/admin/quota-reset/approver-configs"
LOGIN = "/api/v1/auth/login"
HOP = {"connection", "content-length", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailer", "transfer-encoding", "upgrade"}


class Audit:
    """Append at the loopback ingress, independently of Playwright and the application database."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tail = (RECEIPTS / "ingress").open("xb", buffering=0)
        self.record(event="open", site=os.environ["AE_ISOLATED_SITE"], slot=os.environ["AE_ISOLATED_SLOT"])

    def record(self, **entry):
        with self.lock:
            raw = json.dumps(dict(entry, at_ns=time.time_ns()), sort_keys=True).encode() + b"\n"
            if self.tail.write(raw) != len(raw):
                raise OSError("short audit record")
            os.fsync(self.tail.fileno())

    def allows(self, method, path, body):
        if method == "GET" or (method == "POST" and path == LOGIN):
            return True
        exact = method == "PUT" and path == SAVE
        self.record(event="attempt", method=method, target="approvers" if exact else "other")
        if not exact or os.environ["AE_ISOLATED_SLOT"] != "candidate":
            return False
        try:
            permit = json.loads((RECEIPTS / "put-authorization").read_bytes())
            if permit["payload"] != "sha256:" + hashlib.sha256(body).hexdigest():
                return False
            (RECEIPTS / "put-dispatched").touch(exist_ok=False)
        except (KeyError, ValueError, OSError):
            return False
        self.record(event="dispatch", key=permit["key"], payload=permit["payload"])
        return True


class Ingress(BaseHTTPRequestHandler):
    """One fixed upstream. Forward the original response, never a substitute page or test API."""

    def log_message(self, *args):
        pass

    def forward(self):
        self.close_connection = True
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Host") != "127.0.0.1:8081" or not self.path.startswith("/")
                or self.headers.get("Transfer-Encoding") or len(lengths) > 1
                or lengths and (not lengths[0].isdigit() or int(lengths[0]) > 1024 * 1024)):
            return self.send_error(400)
        body = self.rfile.read(int(lengths[0])) if lengths else b""
        if lengths and len(body) != int(lengths[0]):
            return self.send_error(400)
        if not self.server.audit.allows(self.command, self.path, body):
            return self.send_error(403)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        connection = http.client.HTTPConnection("127.0.0.1", 8082, timeout=10)
        try:
            connection.request(self.command, self.path, body=body if lengths else None, headers=headers)
            response = connection.getresponse()
            self.send_response_only(response.status)
            for key, val in response.getheaders():
                if key.lower() not in HOP:
                    self.send_header(key, val)
            if response.length is not None:
                self.send_header("Content-Length", str(response.length))
            self.send_header("Connection", "close")
            self.end_headers()
            while chunk := response.read(65536):
                self.wfile.write(chunk)
        except (OSError, http.client.HTTPException):
            # Do not produce a fake service error, success page or retry.
            self.close_connection = True
        finally:
            connection.close()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = forward


def reply_body(status, data=None):
    return json.dumps({"code": 0 if status == 200 else status, "data": data}).encode()


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data=None):
        body = reply_body(status, data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200)
        user = self.server.pending.pop(self.headers.get("Authorization"), None)
        if self.path == "/api/v1/auth/me" and user:
            return self.reply(200, user)
        self.reply(401)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/api/v1/auth/login" or not 0 < length <= 1024:
            return self.reply(400)
        body = json.loads(self.rfile.read(length))
        email = body.get("email")
        if email not in self.server.inputs or self.server.inputs[email] != body.get("password"):
            return self.reply(401)
        del self.server.inputs[email]
        key = secrets.token_urlsafe(32)
        self.server.pending["Bearer " + key] = self.server.accounts[email]
        self.reply(200, {"access_token": key})


def account(role, site):
    key = hashlib.sha256(("directory-v1/" + site).encode()).hexdigest()[:20]
    return role + "-" + key + ("-owner" if role == "admin" else "-a")


def serve():
    if (sys.argv[0] != "-c" or {name for _, name in socket.if_nameindex()} != {"lo"}
            or not os.path.exists("/.dockerenv")):
        raise SystemExit(1)
    os.umask(0o077)
    server = HTTPServer(("127.0.0.1", 8181), Relay)
    ingress = ThreadingHTTPServer(("127.0.0.1", 8081), Ingress)
    ingress.audit = Audit()
    server.pending, server.accounts, server.inputs = {}, {}, {}
    for number, role in enumerate(("admin", "user"), 1):
        name = (account(role, os.environ["AE_ISOLATED_SITE"]) if os.environ.get("AE_ISOLATED_PACKAGES") == "1"
                else role + "-" + secrets.token_hex(10))
        email = name + "@example.com"
        server.accounts[email] = dict(username=name, email=email, role=role, id=number, status="active")
        server.inputs[email] = secrets.token_urlsafe(32)
    with open("/tmp/fixture-inputs", "x") as stream:
        json.dump(server.inputs, stream)
    threading.Thread(target=ingress.serve_forever, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    serve()
