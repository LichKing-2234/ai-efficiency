"""Offline event examples, not live receipts. Every identity and payload is synthetic."""
import ast
import hashlib
from urllib.parse import urlsplit, parse_qs

import test_delivery_isolated as unit
from test_delivery_isolated_catalog import SITE
from delivery.common import Blocked, fingerprint, decode, canonical
from isolated import actions, evidence, field, interaction as ui, probe as a, relay, scenarios
from isolated.browser import SNAPSHOT


KEY = "3" * 64
VERSION = dict(commit="6"*40, version="test-version")


def settings(data):
    keys = "department_external_id department_display_path approver_user_id enabled".split()
    return dict(code=200, data=dict(current_directory_source_id=data["source"],
                                    items=[dict(zip(keys, r)) for r in data["rows"]]))


def config_response(data):
    response = settings(data)
    for row in response["data"]["items"]:
        row["directory_source_id"] = data["source"]
    return response


def fixture_reply(path, cat, data, *, denied=False):
    if path == a.ME:
        name = cat.account("a" if denied else "admin")
        return dict(code=200, data=dict(username=name, email=name+"@example.com", id=1 if denied else 5,
                                        role="user" if denied else "admin"))
    if denied:
        return dict(code=403)
    if path == a.VERSION:
        return dict(code=200, data=dict(version=VERSION))
    if path == a.READY:
        return dict(status="ready", version=VERSION, checks=[dict(name=k, status="up")
                                                           for k in ("database", "redis", "relay")])
    u = urlsplit(path)
    query = parse_qs(u.query)
    if u.path == a.CONFIGS:
        return settings(data)
    if u.path == a.CANDIDATES:
        if query.get("department_external_id") == [cat.dept(5)]:
            return dict(code=200, data=dict(items=[], unmatched_representatives=[
                dict(directory_member_external_id="member-"+cat.key+"missing", display_name="Sample")]))
        return dict(code=200, data=dict(items=[dict(directory_member_external_id="member-"+cat.key+"a",
                                                     user_id=1, display_name="Sample")]))
    if u.path == a.OPTIONS:
        return dict(code=200, data=dict(items=[dict(external_id=cat.target)], page=int(query.get("page", [1])[0]),
                                        page_size=20, total=1000, selected=None))
    if u.path == a.NOTIFY:
        return dict(code=200, data=dict(enabled=False, channel="generic_webhook", url="", auth_type="none"))
    return dict(code=200, data=dict(enabled=False))


def state(params, **more):
    signals = dict(details=[], watch=None, page_ms=1000, x=0, y=0, list=None, list_owner=None, list_refs=None, list_focus=False,
                   active=None, options=[], members=[], messages=[], message_nodes=[], loading=[],
                   alerts=[], candidate_alert=None, diagnostic=None, approver=None, panel=None, empty=[], hints=[], following=None)
    return dict(focused=None, focused_tag="BODY", focused_next=False, label="sample", pager=None, query=None,
                open=None, options=[], disabled=None, save=None, diagnostics=None, choices=[], rows=[],
                errors=[], width=params["width"], height=params["height"], scroll=params["width"],
                boxes=[], surfaces=[], signals=signals, section=1, errorText=None, selected=None, fullChoices=[],
                entry=1, address="/settings") | more


def raw(rows):
    return b"".join(canonical(e)+b"\n" for e in rows)


class Stream:
    def __init__(self, n, site=SITE, key=KEY):
        self.probe, self.p = scenarios.recipe(n, fingerprint("example-"+str(n)))
        self.n, self.cat, self.site = n, a.Directory(site), site
        self.rows, self.trace, self.db = [], [], self.data()
        self.key = key
        self.time, self.tick, self.holds = 0, 1000, []
        self.query = None
        self.inputs = []
        self.emit("begin", key=key, probe=self.probe, dataset=self.cat.key, at_ns=1)
        if n == 1:
            self.matrix()
        else:
            self.browser()
        self.emit("end", first_error=next((e["seq"] for e in self.rows if e["event"] == "error"), None),
                  at_ns=10**12, result=fingerprint(self.result))

    def data(self, switch=False, save=False):
        return self.cat.expected([10, 11], [1, 2, 3, 4, 5], switch, save)

    def emit(self, event, **kwargs):
        self.time += 1
        seq = len(self.rows)+1
        self.rows.append(dict(event=event, seq=seq, us=self.time, **kwargs))
        return seq

    def state(self, label):
        if label == "pending-1" and self.p["race"] != "candidate":
            self.watch = 0
        self.emit("state", point=label, state=self.snapshot())

    def snapshot(self):
        view = state(self.p, query=self.query, address="/admin/users" if self.n == 11 else "/settings")
        view["signals"]["page_ms"] = self.tick
        if hasattr(self, "watch"):
            cut = [self.p["order"][self.watch-3], 0, self.time] if self.watch in (3, 4) else None
            view["signals"]["watch"] = dict(slot=self.watch, cursor=0, at=self.time, changes=[], truncated=False, cut=cut)
            self.watch += 1
        return view

    def exchange(self, path, method="GET", body=None, hold=False):
        u = urlsplit(path)
        tracked = u.path in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY)
        args = dict(query_keys=sorted(parse_qs(u.query)))
        if u.path in ("/settings", "/admin/users"):
            args["document"] = u.query
        rid = self.emit("service", method=method, channel="browser", path=u.path, body=body,
                        query=u.query if tracked else "", **args)
        if tracked:
            self.trace.append(dict(path=u.path, method=method, query=parse_qs(u.query), elapsed_ms=None))
        b = a.encode(fixture_reply(path, self.cat, self.db))
        fact = a.body_fact(u.path, b)
        if hold:
            i = len(self.holds)
            self.emit("upstream", request=rid, index=i, status=200, **fact)
            kind = self.p["variants"][i]
            diag = None
            if kind == "diagnostic":
                diag = len(self.rows)+1
                b = a.encode(self.direct(a.candidates(self.db["source"], self.cat.other)))
            status, sent = a.transform(self.cat, self.n, i, kind, b)
            self.holds.append((rid, u.path, status, sent, diag))
        else:
            if method == "PUT":
                self.emit("write-upstream", request=rid, status=200, **fact)
            self.emit("response", request=rid, status=200, channel="browser", path=u.path)
            if tracked:
                self.emit("body", request=rid, **fact)
            else:
                self.emit("asset", request=rid, path=u.path, **fact)
            if method == "PUT":
                self.emit("put-response", request=rid, status=200, **fact)
        return rid

    def direct(self, path):
        rid = self.emit("service", method="GET", channel="api", path=path)
        data = fixture_reply(path, self.cat, self.db, denied=self.n == 24)
        status = data.get("code", 200)
        self.emit("response", request=rid, status=status, **({} if path == a.ME else a.body_fact(path, a.encode(data))))
        if path == a.ME:
            self.emit("principal", user=data["data"]["id"], role=data["data"]["role"])
        if status >= 400:
            self.emit("error", request=rid, status=status)
        elif path == a.NOTIFY:
            self.emit("notification", request=rid, settings=a.disabled_notice(a.encode(data)))
        return data

    def database(self, op="read"):
        self.emit("database-request", operation=op)
        data = dict(self.db, clock=[3000000, 4000000 if self.db["source"] == 11 else 2000000],
                    stamp=[len(self.db["all"]), "1"*32 if len(self.db["all"]) == 3 else "2"*32])
        self.emit("database-response", operation=op, raw=a.encode(data).decode())

    def matrix(self):
        self.direct(a.ME)
        self.database()
        self.direct(a.CONFIGS)
        data = [[path, 200, self.direct(path)] for path in a.matrix_calls(self.cat)]
        self.direct(a.CONFIGS)
        self.database()
        cfg = a.config_data(settings(self.db))
        self.result = dict(trace=[], vector=dict(before=cfg, after=cfg, db_before=self.db, db_after=self.db, direct=data))

    def pause(self, point, **kwargs):
        self.emit("wait", point=point, **kwargs)
        self.emit("resume", point=point, **kwargs)

    def navigation(self, destination, point):
        self.emit("wait", point=point)
        self.exchange(destination)
        self.exchange("/assets/example.js")
        self.emit("resume", point=point)
        self.input_nodes = {}
        if self.n not in (11, 24):
            self.emit("attached", request=self.exchange(a.CONFIGS), path="/settings")

    def browser(self):
        rid = self.emit("service", channel="relay", method="GET", path="/health")
        self.emit("response", request=rid, status=200, **a.body_fact("/health", relay.reply_body(200)))
        self.emit("network-check", network=dict(interfaces=["lo"], socket=False, outbound="no-route", relay=200))
        self.direct(a.ME)
        if self.n != 24:
            self.direct(a.CONFIGS)
        self.database()
        if self.n == 210:
            self.direct(a.NOTIFY)
        if self.n == 2:
            self.direct(a.VERSION)
            self.direct(a.READY)
        self.emit("context", viewport=dict(width=self.p["width"], height=self.p["height"]),
                  touch=self.p["device"] == "touch")
        if self.n in (3, 4):
            self.emit("clock", start=self.tick)
        destination = ui.navigation(self.cat, self.n)
        self.emit("navigate", path=destination)
        self.navigation(destination, "navigate")
        for i, step in enumerate(ui.steps(self.p)):
            self.emit("action", index=i, name=step, page_ms=self.tick)
            self.perform(step)
            self.read_inputs()
            self.emit("view", index=i, name=step, state=self.snapshot(),
                      tick=self.tick if self.n in (3, 4) else None)
        self.emit("location", path=urlsplit(destination).path)
        self.pause("complete")
        self.emit("closed")
        if self.n != 24:
            self.direct(a.CONFIGS)
        self.database()
        if self.n == 2:
            self.emit("redacted", status=0, data=a.entry_data(self.rows))
        self.result = dict(trace=self.trace, vector=a.project_capture(self.rows, self.p))

    def dom(self, target, kind="click", key=None, touch=False, next_button=False, tag=None):
        tag = tag or ("INPUT" if target == ui.PICKER+"search" else "BUTTON")
        node = self.input_nodes.setdefault((target, tag), len(self.input_nodes)+1)
        # Capture the page clocks at dispatch. Only read_inputs writes the
        # buffered listener entries to the Python stream.
        row = dict(input_type=kind, key=key, target=target, trusted=True, at_us=self.time+len(self.inputs),
                   next=next_button, node=node, detail=1 if kind == "click" else None,
                   tag=tag, role=None, related=None, related_tag=None,
                   page_ms=self.tick, value=self.query if kind == "input" else None,
                   pointer="mouse" if kind == "pointerdown" else None,
                   **(dict(x=2, y=2) if kind == "pointerdown" else {}))
        self.inputs.append(row)
        return row

    def read_inputs(self):
        for row in self.inputs:
            self.emit("dom", **row)
        self.inputs.clear()

    def control(self, step):
        if step == "hold":
            self.state("open")
        elif step.startswith("issue-"):
            i = int(step[6:])
            kind, arg = ui.issue(self.p, i, self.cat)
            if kind == "choose":
                self.perform("open")
                self.dom(ui.PICKER+"option-"+self.cat.dept(arg))
                path = a.candidates(10, self.cat.dept(arg))
            elif kind == "find":
                self.query = arg
                self.dom(ui.PICKER+"search", "input")
                path = a.lookup(arg)
            else:
                self.dom(ui.PICKER+"pagination", next_button=True)
                path = a.lookup(page=arg)
            self.exchange(path, hold=True)
            self.pause("ready", index=i)
            self.state("pending-"+str(i))
        else:
            self.state("issued")
            for i in self.p["order"]:
                rid, path, status, sent, diagnostic = self.holds[i]
                self.emit("wait", point="done", index=i)
                fact = a.body_fact(path, sent)
                kind = self.p["variants"][i]
                if kind != "real":
                    self.emit("alter", request=rid, index=i, kind_name=kind, diagnostic=diagnostic, status=status, **fact)
                self.emit("release", request=rid, index=i, sha=fact["sha"])
                self.emit("response", request=rid, path=path, channel="controlled", status=status)
                if status >= 400:
                    self.emit("error", request=rid, status=status)
                self.emit("body", request=rid, **fact)
                self.emit("delivery", request=rid, index=i, failed=False)
                self.emit("resume", point="done", index=i)
                self.pause("render")
                self.state("release-"+str(i))
            self.pause("settle")
            self.state("settled")

    def perform(self, step):
        if step == "hold" or step.startswith("issue-") or step == "deliver":
            self.control(step)
        elif step == "cold":
            self.state("cold-entry")
            self.emit("wait", point="cold-readback")
            self.exchange(a.lookup(selected=self.cat.target))
            self.emit("resume", point="cold-readback")
            self.state("cold-resolved")
        elif step in ("switch", "restore"):
            self.db = self.data(switch=step == "switch")
            self.database(step)
        elif step == "restored":
            self.database()
        elif step == "enter":
            self.navigation(ui.SETTINGS, "revisit")
        elif step == "lookup":
            self.direct(a.lookup(self.cat.label(3), selected=self.cat.target))
        elif step == "save":
            choice = self.cat.row(999, 1)
            self.emit("intent", target=ui.SAVE, choice=choice)
            self.dom(ui.SAVE)
            self.emit("interaction", action="click", target=ui.SAVE, trusted=True)
            self.exchange(a.CONFIGS)
            self.pause("save-source")
            self.db = self.data(save=True)
            payload = dict(mode="replace_all", items=settings(self.db)["data"]["items"])
            self.exchange(a.CONFIGS, "PUT", a.encode(payload).decode())
            self.direct(a.ME)
            self.direct(a.CONFIGS)
            self.database()
            self.state("after-save")
        elif step == "reload":
            self.emit("refresh", path=ui.SETTINGS)
            self.navigation(ui.SETTINGS, "revisit")
            self.state("after-refresh")
        elif step == "notifications":
            self.direct(a.NOTIFY)
        elif step == "permissions":
            for path in a.denied_calls(self.cat, 10):
                self.direct(path)
        elif step in ("open", "tap", "tap-again", "trigger"):
            self.dom(ui.TRIGGER, "touchstart" if step.startswith("tap") else "click", touch=step.startswith("tap"))
            self.exchange(a.lookup())
        elif step.startswith("next-") or step in ("tap-next", "retry"):
            self.dom(ui.PICKER+"pagination", "touchstart" if step == "tap-next" else "click", next_button=True)
            self.exchange(a.lookup(page=int(step[-1]) if step.startswith("next-") else (2 if step == "tap-next" else 3)))
        elif step.startswith("find-"):
            self.query = ui.terms(self.cat)[step[5:]]
            if self.n == 28:
                self.dom(ui.PICKER+"search", "keydown")
            self.dom(ui.PICKER+"search", "input")
            self.exchange(a.lookup(self.query))
        elif step in ("prefix", "term"):
            self.query = self.cat.deb[int(step == "term")]
            if self.n in (214, 216):
                self.dom(ui.PICKER+"search", "keydown")
            self.dom(ui.PICKER+"search", "input")
        elif step.startswith("advance-"):
            self.tick += int(step[8:])
            if step == "advance-1":
                self.exchange(a.lookup(self.query))
        elif step.startswith("wait-"):
            self.time += int(step[5:])*1000
        elif step == "received" and self.n in (214, 216):
            self.exchange(a.lookup(self.query))
        elif step == "pointer":
            self.emit("pointer", x=2, y=2, box=dict(x=1, y=1, width=2, height=2))
            self.dom(ui.PICKER+"pagination", "pointerdown", next_button=True)
        elif step.startswith("choose-") or step in ("offered", "tap-option"):
            rank = int(step[7:]) if step.startswith("choose-") else (21 if step == "tap-option" else 999)
            self.dom(ui.PICKER+"option-"+self.cat.dept(rank), "touchstart" if step == "tap-option" else "click")
            self.exchange(a.candidates(self.db["source"], self.cat.dept(rank)))
        elif step == "approver":
            self.dom(ui.APPROVER+"select")
        elif step in ("first", "representative"):
            self.dom(ui.APPROVER+"option-1")
        elif step == "focus":
            self.dom(None, "keydown", "Tab")
            self.dom(ui.TRIGGER, "focusin")
        elif step.startswith("key-"):
            self.dom(ui.TRIGGER, "keydown", step[4:])
            if step == "key-Enter" and self.query is None:
                self.exchange(a.lookup())
            elif step == "key-Enter" and self.n == 28:
                self.exchange(a.candidates(10, self.cat.dept(4)))

    def check(self):
        return evidence.check_capture(raw(self.rows), self.key, self.probe, self.p, self.result, site=self.site)

    def interrupt(self, failure="RuntimeError", *, inner=True, blocked=(), reserved=None):
        """Finish just the retained prefix with the handler's own partial result."""
        trace, vector = [], {}
        if inner:
            calls = [r for r in self.rows if r["event"] == "service" and r["channel"] == "browser"
                     and r["path"] in (a.OPTIONS, a.CONFIGS, a.CANDIDATES, a.LEGACY)]
            put = next((decode(r["body"].encode()) for r in calls if r["method"] == "PUT"), reserved)
            trace, vector = self.trace[:len(calls)], dict(blocked=list(blocked), put=put)
            self.emit("error", failure=failure)
        self.result = dict(failure=failure, trace=trace, vector=vector)
        self.emit("error", failure=failure)
        first = self.row("error")["seq"]
        self.emit("end", first_error=first, result=fingerprint(self.result), at_ns=10**12)
        return first

    def row(self, event):
        return next(e for e in self.rows if e["event"] == event)

    def reanchor(self):
        self.result["vector"] = a.project_capture(self.rows, self.p)
        self.rows[-1]["result"] = fingerprint(self.result)

    def replace(self, kind, **kwargs):
        row = self.row(kind)
        row.update(kwargs)
        return row


class MouseStream(Stream):
    """A trusted press recorded before each scripted click, including fractional client coordinates."""

    def dom(self, target, kind="click", key=None, **options):
        if kind == "click":
            super().dom(target, "pointerdown", **options).update(x=2.75, y=3.0)
        return super().dom(target, kind, key, **options)


class RecheckingStream(Stream):
    """An app rechecking its own source. Nothing is dispatched outside this in-memory stream."""
    repetitions = 1
    after = None

    def emit(self, event, **fields):
        seq = super().emit(event, **fields)
        if event == "state" and fields["point"] == "issued":
            fields["state"]["label"] = self.cat.path((3, 4, 3)[len(self.holds)-1])
        if event == "delivery":
            latest = len(self.holds)-1
            if fields["index"] == (latest if self.after is None else self.after):
                for _ in range(self.repetitions):
                    self.application_get(latest)
        return seq

    def application_get(self, i):
        request = super().emit("service", method="GET", channel="browser", path=a.CONFIGS, body=None,
                               query="", query_keys=[])
        self.trace.append(dict(path=a.CONFIGS, method="GET", query={}, elapsed_ms=None))
        document = next(e["seq"] for e in self.rows if "document" in e)
        release = next(e for e in self.rows if e["event"] == "release" and e["index"] == i)
        super().emit("source-read", request=request, resource="xhr", document=document, parent=release["request"],
                     release=release["seq"], index=i, position=self.p["order"].index(i)+1, source=self.db["source"],
                     department=self.cat.dept((3, 4, 3)[i]))
        payload = a.body_fact(a.CONFIGS, a.encode(config_response(self.db)))
        super().emit("source-upstream", request=request, status=200, **payload)
        super().emit("response", request=request, path=a.CONFIGS, channel="browser", status=200)
        super().emit("body", request=request, **payload)


class CallbackOrder(unit.Offline):
    @staticmethod
    def move(s, batch, anchor, *, before=False):
        for row in batch:
            s.rows.remove(row)
        pos = s.rows.index(anchor) + int(not before)
        s.rows[pos:pos] = batch

    @staticmethod
    def finish(s, cut=None):
        # Only the order changes. Rebind the original requests, including
        # the diagnostic and source links, in the original clock slots.
        order = {r["seq"]: i for i, r in enumerate(s.rows, 1)}
        times = sorted(r["us"] for r in s.rows)
        for i, row in enumerate(s.rows, 1):
            for k in ("request", "parent", "document", "release", "diagnostic"):
                if type(row.get(k)) is int:
                    row[k] = order[row[k]]
            row.update(seq=i, us=times[i-1])
        if cut:
            s.rows = s.rows[:cut["seq"]]
            s.time = cut["us"]
            s.interrupt("TimeoutError")
        else:
            s.rows[-1]["first_error"] = next((r["seq"] for r in s.rows if r["event"] == "error"), None)
            if s.n == 2:
                s.row("redacted")["data"] = a.entry_data(s.rows)
            s.reanchor()
        return s.check()

    def test_attach_waits_for_registered_tasks_not_every_dispatched_get(self):
        for n in (2, 12, 210):
            for when in ("before", "late", "cut", "during", "unregistered", "waiting"):
                with self.subTest(n=n, when=when):
                    s = Stream(n)
                    attach = next(r for r in reversed(s.rows) if r["event"] == "attached")
                    asset = next(r for r in reversed(s.rows) if r["event"] == "asset" and r["path"].endswith(".js"))
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    body = next(r for r in s.rows if r["event"] == "body" and r["request"] == attach["request"])
                    self.assertLess(reply["seq"], attach["request"])
                    if when == "during":
                        self.move(s, [reply], body)
                    self.move(s, [reply, asset] if when == "unregistered" else [asset], attach, before=when == "before")
                    if when in ("late", "cut"):
                        with self.assertRaisesRegex(Blocked, "incomplete-browser-drain"):
                            self.finish(s, attach if when == "cut" else None)
                    else:
                        self.finish(s, body if when == "waiting" else None)

    def test_identical_script_urls_cannot_swap_batches(self):
        class TwoScripts(Stream):
            def exchange(self, path, *args, **kwargs):
                if path.endswith(".js"):
                    super().exchange(path, *args, **kwargs)
                return super().exchange(path, *args, **kwargs)

        for older_late in (False, True):
            s = TwoScripts(2)
            older, newer = [r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js")]
            reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == newer["request"])
            self.move(s, [reply, newer], s.row("body"))
            self.move(s, [older if older_late else newer], s.row("attached"))
            if older_late:
                with self.assertRaisesRegex(Blocked, "incomplete-browser-drain"):
                    self.finish(s)
            else:
                self.finish(s)

    def test_a_second_drain_includes_arrivals_during_the_first(self):
        for n in (5, 34, 211):
            for during in (True, False):
                with self.subTest(n=n, during=during):
                    s = Stream(n)
                    asset = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    option = next(r for r in s.rows if r["event"] == "response" and r.get("path") == a.OPTIONS)
                    body = next(r for r in s.rows if r["event"] == "body" and r["request"] == option["request"])
                    stop = (next(r for r in s.rows if r["event"] == "service" and r["path"] == a.CANDIDATES)
                            if n == 34 else s.row("view"))
                    self.move(s, [reply], option if during else body)
                    self.move(s, [asset], stop)
                    if during:
                        with self.assertRaisesRegex(Blocked, "incomplete-browser-drain"):
                            self.finish(s)
                    else:
                        self.finish(s)

    def test_callback_cannot_be_deferred_past_its_own_observed_drain(self):
        for n, point in ((11, "cold-resolved"), (210, "after-save"), (12, "leave"), (3, "received"),
                         (6, "offered"), (28, "key-Enter")):
            for before in (True, False):
                with self.subTest(n=n, before=before):
                    s = Stream(n)
                    asset = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
                    reply = next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"])
                    candidates = [r for r in s.rows if r["event"] in ("view", "state")
                                  and r.get("name", r.get("point")) == point]
                    stop = candidates[-1 if n == 28 else 0]
                    if n not in (11, 210):
                        self.move(s, [reply], next(r for r in s.rows if r["event"] == "action"
                                                   and r["index"] == stop["index"]), before=True)
                    elif n == 210:
                        self.move(s, [reply], s.row("put-response"), before=True)
                    if before and n in (6, 28):
                        start = next(r for r in s.rows if r["event"] == "action" and r["index"] == stop["index"])
                        stop = next(r for r in s.rows[start["seq"]:stop["seq"]] if r["event"] == "dom")
                    self.move(s, [asset], stop, before=before)
                    if before:
                        self.finish(s)
                    else:
                        with self.assertRaisesRegex(Blocked, "incomplete-browser-drain"):
                            self.finish(s)

    def test_response_batch_is_drained_before_the_input_read_even_on_cutoff(self):
        for n, step in ((6, "open"), (6, "find-name"), (6, "offered"), (2, "trigger")):
            for earlier in (True, False):
                for stopped in (True, False):
                    with self.subTest(step=step, earlier=earlier, stopped=stopped):
                        s = Stream(n)
                        action = next(r for r in s.rows if r.get("name") == step)
                        view = next(r for r in s.rows if r.get("name") == step and r["event"] == "view")
                        batch = s.rows[action["seq"]:view["seq"]-1]
                        body, = [r for r in batch if r["event"] == "body"]
                        event, = [r for r in batch if r["event"] == "dom"]
                        if earlier:
                            self.move(s, [event], body, before=True)
                        cut = (body if earlier else event) if stopped else None
                        if earlier and step != "trigger":
                            with self.assertRaisesRegex(Blocked, "incomplete-browser-drain"):
                                self.finish(s, cut)
                        else:
                            self.finish(s, cut)

    @staticmethod
    def script(s):
        asset = next(r for r in s.rows if r["event"] == "asset" and r["path"].endswith(".js"))
        return [next(r for r in s.rows if r["event"] == "response" and r["request"] == asset["request"]), asset]

    def test_one_listener_read_is_contiguous(self):
        for n, step in ((34, "issue-0"), (34, "issue-1"), (28, "focus"), (28, "find-twin")):
            for offset in (0, 1, 2):
                with self.subTest(step=step, offset=offset):
                    s = Stream(n)
                    view = next(r for r in s.rows if r["event"] == "view" and r["name"] == step)
                    pair = s.rows[view["seq"]-3:view["seq"]-1]
                    self.assertEqual([r["event"] for r in pair], ["dom", "dom"])
                    self.move(s, self.script(s), (pair+[view])[offset], before=True)
                    if offset == 1:
                        with self.assertRaisesRegex(Blocked, "split-control-read"):
                            self.finish(s)
                    else:
                        self.finish(s)

    def test_callbacks_can_cross_a_wait_but_not_its_synchronous_entry(self):
        for n, point in ((2, "complete"), (11, "cold-readback"), (34, "done"), (13, "done"), (23, "settle")):
            for where in ("before", "during", "timeout"):
                with self.subTest(n=n, point=point, where=where):
                    s = Stream(n)
                    wait = next(e for e in s.rows if e["event"] == "wait" and e["point"] == point)
                    self.move(s, self.script(s), wait, before=where != "during")
                    if n == 2:
                        # Preserve the wait budget when moving earlier callbacks across it.
                        view = s.rows.index(s.row("view"))
                        for i, row in enumerate(s.rows):
                            row["us"] = i+1 + 700000*(i >= view)
                    cut = wait if where == "timeout" else None
                    # Only the history driver awaits mark(index) here.
                    if where != "during" and n != 13:
                        with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                            self.finish(s, cut)
                    else:
                        self.finish(s, cut)

    def test_an_interrupted_turn_ends_at_the_handler_even_without_the_next_wait(self):
        for n, point in ((34, "render"), (11, "cold-readback"), (34, "done"),
                         (23, "settle"), (13, "done"), (2, "complete")):
            for where in ("before", "gap", "waiting", "cleanup"):
                with self.subTest(n=n, point=point, where=where):
                    s = Stream(n)
                    wait = next(r for r in s.rows if r["event"] == "wait" and r["point"] == point)
                    left = s.rows[wait["seq"]-2]
                    batch = self.script(s)
                    # The final view, location and wait complete are one run.
                    start = s.rows[left["seq"]-2] if point == "complete" else left
                    if where == "before":
                        self.move(s, batch, start, before=True)
                    else:
                        self.move(s, batch, wait if where == "waiting" else left)
                    if where == "gap" and n != 13:  # history.evaluate precedes this send on 13
                        with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                            self.finish(s, batch[-1])
                        continue
                    self.finish(s, left if where in ("before", "cleanup") else batch[-1])
                    if where == "cleanup":
                        # The read can fail without logging the wait. Cleanup
                        # can then drain the script before the outer error.
                        s.rows[-2:-2] = batch
                        for i, r in enumerate(s.rows, 1):
                            r.update(seq=i, us=i)
                    self.assertEqual(s.check()["checkpoints"], 0)

    def test_direct_turn_cannot_be_split_just_before_an_interruption(self):
        for n, kind, label, inline in (
                (24, "action", "permissions", False), (24, "error", None, True),
                (12, "action", "switch", True), (12, "database-request", "switch", True),
                (12, "database-response", "switch", False), (210, "put-response", None, True),
                (210, "action", "reload", True), (210, "refresh", None, False)):
            for crossed in (False, True):
                with self.subTest(n=n, kind=kind, label=label, crossed=crossed):
                    s = Stream(n)
                    left = next(r for r in s.rows if r["event"] == kind
                                and r.get("name", r.get("operation")) == label)
                    batch = self.script(s)
                    self.move(s, batch, left)
                    if crossed and inline:
                        with self.assertRaisesRegex(Blocked, "interrupted-browser-step|wrong-directory-save|"
                                                           "unobserved-permissions"):
                            self.finish(s, batch[-1])
                    else:
                        self.finish(s, batch[-1] if crossed else left)

    def test_click_geometry_is_already_bound_before_mouse_input(self):
        for n in (4, 216):
            for change in ("before", "original", "half", "subpixel", "missing", "zero", "bool", "other", "rounded"):
                with self.subTest(n=n, change=change):
                    s = Stream(n)
                    row = s.row("pointer")
                    row.update(x=2.0, y=2.0)
                    if change == "before":
                        self.finish(s, s.rows[row["seq"]-2])
                        continue
                    if change in ("half", "rounded"):
                        row["box"]["width"] = 3
                        if change == "half":
                            row["x"] = 2.5
                    elif change == "subpixel":
                        row["box"].update(x=0.75, height=2.5)
                        row.update(x=1.75, y=2.25)
                    elif change == "missing":
                        del row["box"]
                    elif change == "zero":
                        row["box"]["width"] = 0
                        row["x"] = 1
                    elif change == "bool":
                        row["box"]["x"] = True
                    elif change == "other":
                        row["x"] = 12
                    if change in ("original", "half", "subpixel"):
                        self.assertEqual(self.finish(s, row)["checkpoints"], 0)
                    else:
                        with self.assertRaisesRegex(Blocked, "wrong-directory-pointer"):
                            self.finish(s, row)

    def test_detailed_listener_filters_each_row_before_the_next_view(self):
        for cut in (False, True):
            for target, key, valid in ((None, None, False), (None, "Tab", True), (ui.PICKER+"search", None, True)):
                with self.subTest(cut=cut, target=target, key=key):
                    s = Stream(4)
                    search = next(r for r in s.rows if r.get("input_type") == "input")
                    press = dict(search, seq=len(s.rows)+1, input_type="keydown", target=target, key=key,
                                 value=None, trusted=False, related=ui.TRIGGER, related_tag="BUTTON")
                    for row in s.rows[search["seq"]-1:]:
                        if row["event"] == "dom" and row["node"] >= press["node"]:
                            row["node"] += 1
                    s.rows.insert(search["seq"]-1, press)
                    if valid:
                        self.finish(s, press if cut else None)
                    else:
                        with self.assertRaisesRegex(Blocked, "wrong-directory-input"):
                            self.finish(s, press if cut else None)
            for pointer in (None, "", " ", "pen"):
                with self.subTest(cut=cut, pointer=pointer):
                    s = Stream(4)
                    click = s.replace("dom", pointer=pointer)
                    if pointer == "":
                        with self.assertRaisesRegex(Blocked, "wrong-directory-input"):
                            self.finish(s, click if cut else None)
                    else:
                        self.finish(s, click if cut else None)

    def test_unnamed_detailed_input_depends_on_kind_even_in_cleanup(self):
        for kind in ("focusin", "focusout", "touchstart", "click", "pointerdown", "wheel", "input", "keydown"):
            with self.subTest(kind=kind):
                s = Stream(211 if kind == "touchstart" else 4)
                row = s.row("dom")
                self.finish(s, s.rows[row["seq"]-2])
                row.update(input_type=kind, target=None, trusted=False, role="", detail=0 if kind == "click" else None)
                if kind in ("pointerdown", "wheel"):
                    row.update(x=1.25, y=2.0)
                if kind == "wheel":
                    row.update(delta=40, mode=0)
                s.rows.insert(-2, row)
                for i, entry in enumerate(s.rows, 1):
                    entry.update(seq=i, us=i)
                if kind in ("input", "keydown", "wheel"):
                    with self.assertRaisesRegex(Blocked, "wrong-directory-input"):
                        s.check()
                else:
                    self.assertEqual(s.check()["checkpoints"], 0)

    def test_event_numbers_are_local_to_real_coordinate_slots(self):
        s = Stream(4)
        point = s.row("pointer")
        point["x"] = 2.0
        down = next(r for r in s.rows if r.get("input_type") == "pointerdown")
        down.update(x=2.875, y=1.5)
        receipt = raw(s.rows)
        self.assertEqual(s.check()["checkpoints"], 1)
        self.assertEqual(raw(map(evidence.event_row, receipt.splitlines())), receipt)
        with self.assertRaisesRegex(Blocked, "invalid-json-number"):
            decode(canonical(point))
        for path in (dict(us=2.0), dict(extra=2.0), dict(box=dict(point["box"], z=2.0))):
            with self.assertRaisesRegex(Blocked, "invalid-json-number"):
                evidence.event_row(canonical(dict(point, **path)))
        for token in (b"NaN", b"Infinity", b"-Infinity", b"1e999", b'2.0,"x":2.0'):
            with self.assertRaises(Blocked):
                evidence.event_row(canonical(point).replace(b'"x":2.0', b'"x":'+token))
        for field in ("at_us", "page_ms", "node"):
            with self.assertRaisesRegex(Blocked, "invalid-json-number"):
                evidence.event_row(canonical(dict(down, **{field: 2.0})))
        down["x"] = 3.0
        with self.assertRaisesRegex(Blocked, "missing-directory-pointer"):
            s.check()
        down["x"] = True
        with self.assertRaisesRegex(Blocked, "wrong-directory-input"):
            s.check()

    def test_a_cut_does_not_add_a_yield_after_the_last_view(self):
        for position in ("previous", "last", "location"):
            for completed in (False, True):
                with self.subTest(position=position, completed=completed):
                    s = Stream(6)
                    stop = s.row("location") if position == "location" else (
                        [r for r in s.rows if r["event"] == "view"][0 if position == "previous" else -1])
                    reply, asset = self.script(s)
                    self.move(s, [reply, asset], stop)
                    if completed and position != "previous":
                        with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                            self.finish(s, asset)
                    else:
                        self.finish(s, asset if completed else stop)

    def test_an_attempted_write_still_needs_its_own_upstream_before_delivery(self):
        for missing in (True, False):
            s = Stream(210)
            upstream = s.row("write-upstream")
            response = next(r for r in s.rows if r.get("request") == upstream["request"] and r["event"] == "response")
            if missing:
                s.rows.remove(upstream)
                with self.assertRaisesRegex(Blocked, "missing-write-upstream"):
                    self.finish(s, response)
            else:
                self.finish(s, response)

    @staticmethod
    def focus(s, before):
        row = dict(s.row("dom"), seq=len(s.rows)+1, us=before["us"], input_type="focusin",
                   at_us=before["us"], detail=None)
        s.rows.insert(s.rows.index(before), row)
        return row

    def test_only_reachable_reads_can_flush_a_focus_change(self):
        for n, kind, point, index, valid in (
                (6, "attached", None, 0, False), (6, "view", "open", 0, True),
                (6, "resume", "complete", 0, False), (6, "closed", None, 0, True),
                (12, "resume", "revisit", 0, False), (12, "attached", None, 1, False),
                (12, "view", "enter", 0, True), (34, "state", "pending-0", 0, False),
                (34, "state", "release-0", 0, True), (13, "state", "release-0", 0, False),
                (34, "state", "settled", 0, False), (34, "view", "deliver", 0, True),
                (210, "wait", "revisit", 0, True), (210, "state", "after-refresh", 0, False),
                (210, "view", "reload", 0, True)):
            with self.subTest(n=n, kind=kind, point=point, index=index):
                s = Stream(n)
                boundary = [r for r in s.rows if r["event"] == kind
                            and r.get("point", r.get("name")) == point][index]
                self.focus(s, boundary)
                if valid:
                    self.finish(s)
                else:
                    with self.assertRaisesRegex(Blocked, "unexpected-control-read|wrong-document-input-node"):
                        self.finish(s)

    def test_cleanup_has_one_read_independent_of_the_interrupted_action(self):
        for placement in ("before", "within", "after"):
            with self.subTest(placement=placement):
                s = Stream(6)
                reply, asset = self.script(s)
                self.move(s, [reply, asset], s.row("dom"))
                # The action completed its normal input read. Snapshot then
                # failed with a script still in flight and two focus changes.
                self.finish(s, reply)
                outer = s.rows[-2]
                batch = [self.focus(s, outer) for _ in range(2)]
                s.rows.insert(s.rows.index(dict(before=batch[0], within=batch[1], after=outer)[placement]), asset)
                for i, row in enumerate(s.rows, 1):
                    row.update(seq=i, us=i)
                if placement == "within":
                    with self.assertRaisesRegex(Blocked, "split-control-read"):
                        s.check()
                else:
                    self.assertEqual(s.check()["checkpoints"], 0)

    def test_leave_and_reload_read_the_old_document_at_different_boundaries(self):
        for n, name in ((12, "leave"), (210, "reload")):
            for late in (False, True):
                with self.subTest(n=n, late=late):
                    s = Stream(n)
                    action = next(r for r in s.rows if r.get("name") == name)
                    stop = next(r for r in s.rows if r.get("point") == "revisit") if n == 210 else (
                        next(r for r in s.rows if r["event"] == "view" and r["name"] == name))
                    focus = self.focus(s, stop)
                    reply, asset = self.script(s)
                    self.move(s, [reply], s.row("refresh") if n == 210 else action)
                    self.move(s, [asset], focus, before=not late)
                    if late and n == 210:
                        with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                            self.finish(s)
                    else:
                        self.finish(s)

    def test_unplanned_restore_cannot_yield_before_the_handler(self):
        for place in ("before", "script", "input"):
            with self.subTest(place=place):
                s = Stream(12)
                view = [r for r in s.rows if r.get("name") == "open" and r["event"] == "view"][1]
                click = s.rows[view["seq"]-2]
                restore = [r for r in s.rows if r.get("operation") == "restore"]
                self.move(s, restore, click, before=place == "input")
                self.move(s, self.script(s), view if place == "script" else restore[0], before=True)
                last = s.rows[s.rows.index(view)-1]
                if place == "before":
                    self.finish(s, last)
                else:
                    with self.assertRaisesRegex(Blocked, "interrupted-browser-step"):
                        self.finish(s, last)

    def test_final_window_callback_in_a_failed_prefix(self):
        for n in (23, 34):
            for point in ("alter", "release", "awaiting", "body", "delivery", "index", "network", "missing"):
                with self.subTest(n=n, point=point):
                    s = Stream(n)
                    sent = next(r for r in reversed(s.rows) if r["event"] == "release")
                    rid = sent["request"]
                    rows = {r["event"]: r for r in s.rows if r.get("request") == rid}
                    if point in ("network", "missing"):
                        # requestfailed can acknowledge a reserved slot before upstream.
                        s.rows = s.rows[:rid]
                        s.emit("error", request=rid, failure="network")
                        if point == "network":
                            s.emit("delivery", request=rid, index=sent["index"], failed=True)
                        s.interrupt()
                        if point == "missing":
                            with self.assertRaisesRegex(Blocked, "wrong-client-delivery"):
                                s.check()
                        else:
                            s.check()
                    elif point == "alter":
                        with self.assertRaisesRegex(Blocked, "changed-directory-release"):
                            self.finish(s, rows[point])
                    elif point in ("body", "index"):
                        if point == "index":
                            rows["delivery"]["index"] += 1
                        with self.assertRaisesRegex(Blocked, "wrong-client-delivery"):
                            self.finish(s, rows["delivery" if point == "index" else point])
                    else:
                        self.finish(s, s.rows[rows["body"]["seq"]-2] if point == "awaiting" else rows[point])

    def test_candidate_route_reserves_the_query_before_fetching(self):
        for change in (False, True):
            s = Stream(34)
            req = next(r for r in s.rows if r["event"] == "service" and r["path"] == a.CANDIDATES)
            if change:
                req["query"] = "source_id=10&department_external_id=wrong"
                next(r for r in s.trace if r["path"] == a.CANDIDATES)["query"] = parse_qs(req["query"])
                with self.assertRaisesRegex(Blocked, "wrong-directory-generation"):
                    self.finish(s, req)
            else:
                self.finish(s, req)

    def test_pending_source_can_link_during_cleanup_but_cannot_start_there(self):
        for pending in (False, True):
            s = RecheckingStream(32)
            marker = s.row("source-read")
            call = s.rows[marker["request"]-1]
            body = next(r for r in s.rows if r["event"] == "body" and r["request"] == marker["parent"])
            if pending:
                self.move(s, [call], body, before=True)
            s.rows = s.rows[:s.rows.index(marker)+1]
            s.interrupt("TimeoutError")
            self.move(s, [s.rows[-3]], body, before=True)
            # All three callbacks happen after the main error and before
            # the outer handler. No second request is made in cleanup.
            marker["request"] = s.rows.index(call)+1
            for i, row in enumerate(s.rows, 1):
                row.update(seq=i, us=i)
            s.rows[-1]["first_error"] = s.row("error")["seq"]
            if pending:
                self.assertEqual(s.check()["checkpoints"], 0)
            else:
                with self.assertRaisesRegex(Blocked, "wrong-direct-response"):
                    s.check()

    def test_linked_source_marks_its_parent_before_resume_but_can_reply_later(self):
        for early, delayed in ((False, True), (True, False), (True, True)):
            with self.subTest(early=early, delayed=delayed):
                s = RecheckingStream(32)
                marker = s.row("source-read")
                start = marker["request"]-1
                chain = s.rows[start:start+5]
                body = next(r for r in s.rows if r["event"] == "body" and r["request"] == marker["parent"])
                wait = next(r for r in reversed(s.rows) if r["event"] == "wait" and r["point"] == "render")
                if early:
                    self.move(s, [chain[0]], body, before=True)
                later = chain if not early else chain[1:] if delayed else chain[2:]
                self.move(s, later, wait)
                if early and delayed:
                    with self.assertRaisesRegex(Blocked, "wrong-source-cursor"):
                        self.finish(s)
                else:
                    self.finish(s)


class Observed(unit.Offline):
    def test_application_recheck_is_optional_and_tied_to_the_failed_generation(self):
        for n in (32, 38, 47, 209):
            with self.subTest(n=n):
                self.assertEqual(Stream(n).check()["source_rechecks"], 0)
                s = RecheckingStream(n)
                counts = s.check()
                self.assertEqual(counts["source_recheck_limit"], 1)
                self.assertEqual(counts["source_rechecks"], 1)
                self.assertEqual(counts["source_recheck_bytes"], s.row("source-upstream")["size"])
                self.assertEqual(counts["source_received_bytes"], counts["source_recheck_bytes"])
                self.assertEqual((counts["browser_config_reads"], counts["api_config_reads"]), (2, 2))
                self.assertEqual(counts["browser_candidates"], len(s.holds))
                self.assertEqual(counts["controlled"], len(s.holds))
                self.assertEqual(counts["states"], len(s.holds)+1)
        for issue in ("document", "parent", "index", "position", "release", "department", "resource",
                      "source", "unbound", "changed", "missing-source", "mixed-source", "wrong-body",
                      "success", "old", "label", "extra", "late"):
            with self.subTest(issue=issue):
                class Sample(RecheckingStream):
                    repetitions = 2 if issue == "extra" else 1
                    after = 0 if issue == "late" else None

                s = Sample(48 if issue == "success" else 209)
                marker = s.row("source-read")
                if issue in marker:
                    marker[issue] = False if issue == "index" else "different"
                elif issue == "unbound":
                    for r in (marker, s.row("source-upstream")):
                        s.rows[r["seq"]-1] = dict(event="error", failure="page-error", seq=r["seq"], us=r["us"])
                elif issue == "old":
                    marker.update(index=0, parent=s.holds[0][0])
                elif issue == "label":
                    next(r for r in s.rows if r.get("point") == "issued")["state"]["label"] = s.cat.path(4)
                elif issue in ("changed", "wrong-body", "mixed-source", "missing-source"):
                    changed = config_response(s.data(switch=issue in ("changed", "wrong-body")))
                    if issue == "mixed-source":
                        changed["data"]["items"][0]["directory_source_id"] += 1
                    if issue == "missing-source":
                        del changed["data"]["items"][0]["directory_source_id"]
                    for r in s.rows:
                        if r.get("request") == marker["request"] and (r["event"] == "body" or
                                issue != "wrong-body" and r["event"] == "source-upstream"):
                            r.update(a.body_fact(a.CONFIGS, a.encode(changed)))
                s.reanchor()
                with self.assertRaises(Blocked):
                    s.check()

    def test_unattributed_get_after_final_issue_cannot_escape_its_cursor(self):
        class Early(Stream):
            def state(self, label):
                if label == "pending-2":
                    self.exchange(a.CONFIGS)
                super().state(label)

        with self.assertRaisesRegex(Blocked, "unbound-panel-event"):
            Early(209).check()

    def test_bound_source_body_can_drain_until_close_but_not_afterwards(self):
        for after in (False, True):
            s = RecheckingStream(32)
            rid = s.row("source-read")["request"]
            body = next(r for r in s.rows if r["event"] == "body" and r["request"] == rid)
            times = [r["us"] for r in s.rows]
            s.rows.remove(body)
            s.rows.insert(s.rows.index(s.row("closed")) + int(after), body)
            for seq, (row, stamp) in enumerate(zip(s.rows, times), 1):
                row.update(seq=seq, us=stamp)
            s.reanchor()
            if after:
                with self.assertRaises(Blocked):
                    s.check()
            else:
                self.assertEqual(s.check()["source_received_bytes"], body["size"])

    def test_node_tags_span_actions_but_not_new_documents(self):
        s = Stream(22)
        inputs = [e for e in s.rows if e.get("input_type") == "input"]
        self.assertEqual(len(inputs), 2)
        inputs[-1]["node"] = max(e["node"] for e in s.rows if e["event"] == "dom")+1
        s.check()  # A new input element can have the same test id and tag.
        for invalid in (None, "", "  ", "BUTTON"):
            with self.subTest(tag=invalid):
                inputs[-1].update(node=inputs[0]["node"], tag=invalid)
                with self.assertRaisesRegex(Blocked, "wrong-document-input-node"):
                    s.check()
        s = Stream(12)
        second, third = [e["seq"] for e in s.rows if e["event"] == "resume" and e["point"] == "revisit"]
        for e in s.rows[second:third-1]:
            if e["event"] == "dom":
                e["node"] = {1: 2, 2: 1}.get(e["node"], e["node"])
        s.check()  # The same number can be a different tag after a fresh navigation.
        s.rows[second-1]["point"] = "other"
        with self.assertRaises(Blocked):
            s.check()

    def test_input_ancestry_is_checked_on_each_target_and_related_element(self):
        for name, tag, related, related_tag, next_button, valid in (
                (ui.TRIGGER, "BUTTON", None, "BODY", False, True),
                (ui.TRIGGER, "BODY", None, None, False, False),
                (ui.TRIGGER, "BUTTON", ui.PICKER+"search", "BODY", False, False),
                (ui.TRIGGER, "BUTTON", ui.PICKER+"search", "INPUT", False, True),
                (ui.TRIGGER, "BUTTON", None, None, True, False)):
            with self.subTest(tag=tag, related=related_tag, next_button=next_button):
                s = Stream(214)
                focus = next(e for e in s.rows if e.get("input_type") == "focusin")
                focus.update(node=1+max(e["node"] for e in s.rows if e["event"] == "dom"),
                             target=name, tag=tag, related=related, related_tag=related_tag, next=next_button)
                s.reanchor()
                if valid:
                    self.assertIsNotNone(s.check()["supplement"])
                else:
                    with self.assertRaisesRegex(Blocked, "wrong-document-input-node"):
                        s.check()

    def test_contradictions_survive_recomputed_vector_and_transport_hashes(self):
        for n, problem in ((210, "wrong-put-source"), (210, "notice-change"), (211, "wrong-touch"),
                           (12, "missing-revisit"), (28, "wrong-source"), (5, "foreign-state"),
                           (2, "unexpected-input"), (27, "wrong-context")):
            with self.subTest(n=n, problem=problem):
                s = Stream(n)
                s.check()
                if problem == "wrong-put-source":
                    rid = s.row("put-response")["request"]
                    for e in s.rows:
                        if e.get("request") == rid and "body" in e:
                            e.update(a.body_fact(a.CONFIGS, canonical(settings(s.data(switch=True)))))
                elif problem == "notice-change":
                    rid = [e["seq"] for e in s.rows if e.get("path") == a.NOTIFY][-1]
                    s.rows[rid].update(sha="sha256:"+"b"*64)
                elif problem == "wrong-touch":
                    s.replace("dom", pointer="mouse")
                elif problem == "missing-revisit":
                    next(e for e in s.rows if e.get("point") == "revisit")["point"] = "replay"
                elif problem == "wrong-source":
                    self.assertTrue(any(e.get("path") == a.CANDIDATES for e in s.rows))
                    for e in s.rows:
                        if e.get("path") == a.CANDIDATES and e["event"] == "service":
                            e["query"] = a.candidates(11, s.cat.dept(101)).split("?")[1]
                            s.trace[-1]["query"] = parse_qs(e["query"])
                elif problem == "foreign-state":
                    s.replace("view", state=state(s.p, address="/admin/users"))
                elif problem == "unexpected-input":
                    s.replace("dom", target=ui.TRIGGER+"-unrelated")
                else:
                    s.replace("context", touch=False)
                s.reanchor()
                with self.assertRaises(Blocked):
                    s.check()

    def test_network_error_is_not_authorized_error_and_no_serial_issuance(self):
        for kind in ("real", "error", "ok", "diagnostic"):
            n = dict(real=13, error=16, ok=30, diagnostic=34)[kind]
            for fault in ("wrong-channel", "network", "wrong-request", "late", "delivery", "mixed"):
                with self.subTest(kind=kind, fault=fault):
                    stream = Stream(n)
                    upstream = stream.row("upstream")
                    rid = upstream["request"]
                    response = next(r for r in stream.rows if r.get("request") == rid and r["event"] == "response")
                    if fault == "wrong-channel":
                        response.update(channel="browser")
                    elif fault == "network":
                        marker = next(r for r in stream.rows if r.get("point") == "issued")
                        marker.clear()
                        marker.update(event="error", seq=stream.rows.index(marker)+1,
                                      us=stream.rows.index(marker)+1, failure="network", request=rid)
                        stream.rows[-1]["first_error"] = marker["seq"]
                    elif fault == "late":
                        ready = next(r for r in stream.rows if r.get("point") == "ready" and r["event"] == "resume")
                        i, j = upstream["seq"], ready["seq"]
                        stream.rows[i-1], stream.rows[j-1] = ready, upstream
                        ready.update(seq=i, us=i)
                        upstream.update(seq=j, us=j)
                    elif fault == "wrong-request":
                        request = stream.rows[rid-1]
                        request["query"] += "&page=8"
                        request["query_keys"] = sorted(parse_qs(request["query"]))
                        item = next(r for r in stream.trace if r["path"] == request["path"]
                                    and r["query"] == parse_qs(request["query"].rsplit("&", 1)[0]))
                        item.update(query=parse_qs(request["query"]))
                    elif fault == "delivery":
                        stream.replace("delivery", failed=True)
                    else:
                        stream.replace("release", index=5)
                    with self.assertRaises(Blocked):
                        stream.check()

    def test_unanchored_business_error_or_mark_even_with_consistent_delivery_and_vector(self):
        for n in (16, 23, 30, 34):
            stream = Stream(n)
            change = stream.row("alter")
            rid = change["request"]
            original = decode(change["body"].encode())
            value = canonical(dict(original, unauthorized=True))
            fact = a.body_fact(stream.rows[rid-1]["path"], value)
            for item in stream.rows:
                if item.get("request") == rid:
                    if item["event"] in ("alter", "body"):
                        item.update(fact)
                    if item["event"] == "release":
                        item.update(sha=fact["sha"])
            stream.reanchor()
            with self.subTest(n=n), self.assertRaises(Blocked):
                stream.check()

    def test_same_count_inputs_wrong_source_time_boundary_actor_or_response(self):
        for n, kind, wrong in [
            (1, "principal", dict(user=1)), (24, "principal", dict(role="admin")),
            (2, "redacted", dict(status=1)), (2, "attached", dict(request=2)),
            (3, "clock", dict(start=0)), (4, "pointer", dict(x=4)), (5, "view", dict(name="next-6")),
            (6, "dom", dict(trusted=False)), (11, "navigate", dict(path="/admin/users?view=users")),
            (12, "database-response", dict(raw='{"clock":[3,2]}')),
            (23, "alter", dict(kind_name="ok")), (34, "alter", dict(diagnostic=0)),
            (49, "state", dict(point="issued")), (210, "interaction", dict(trusted=False)),
            (211, "dom", dict(input_type="click")), (213, "dom", dict(target="unrelated")),
            (216, "pointer", dict(y=0))]:
            stream = Stream(n)
            stream.replace(kind, **wrong)
            with self.subTest(n=n, event=kind), self.assertRaises(Blocked):
                stream.check()

    def test_lost_original_or_capture_failure_has_no_observation(self):
        stream = Stream(23)
        stream.rows = stream.rows[:stream.row("upstream")["seq"]]
        stream.interrupt("TimeoutError")
        stats = stream.check()
        self.assertEqual((stats["checkpoints"], stats["groups"], stats["states"]), (0, 0, 0))
        self.assertEqual(field.measurement_record(stream.result), "measurement-incomplete")
        stream.rows.pop()
        with self.assertRaises(Blocked):
            stream.check()

    def test_driver_is_always_the_frozen_module_list(self):
        for command, params in (scenarios.recipe(2), scenarios.recipe(1)):
            code = actions.probe_source(command, params)
            compile(code, "<isolated-probe>", "exec")
            self.assertEqual("class Session:" in code, command.startswith("browser."))
            self.assertLess(len(code.encode()), 128*1024)
        base = actions.script("probe.py")
        browser = actions.script("browser.py")
        self.assertEqual(actions.probe_source("api.read", {}), base)
        self.assertEqual(actions.probe_source("browser.cold", {}), base+"\n"+browser)
        numbered = actions.probe_source(*scenarios.recipe(48, fingerprint("ordered")))
        # Preserve the syntax tree, all source lines and every embedded
        # script for all three numbered modules. No test-site code.
        def numbered_part(source, names):
            functions = {node.name: node for node in ast.parse(source).body
                         if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            omitted = {i for key in names for i in range(functions[key].lineno, functions[key].end_lineno+1)}
            return "".join("\n" if i in omitted else line for i, line in enumerate(source.splitlines(True), 1))

        expected = numbered_part(browser, ("race", "focus", "exercise"))
        base = numbered_part(base, ("health", "wait_service", "login", "audit", "witness", "option_data",
                                    "matrix_calls", "api", "run", "original"))
        driver = actions.script("interaction.py")
        code = numbered.splitlines(True)
        first = len(base.splitlines())
        second = first+1+len(driver.splitlines())
        self.assertEqual((code[first], code[second]), ("\n", "\n"))
        for source, part in ((base, code[:first]), (driver, code[first+1:second]), (expected, code[second+1:])):
            original, assembled = ast.parse(source), ast.parse("".join(part))
            self.assertEqual(ast.dump(assembled), ast.dump(original))
            self.assertEqual([[n.lineno, n.end_lineno] for n in ast.walk(assembled) if hasattr(n, "lineno")],
                             [[n.lineno, n.end_lineno] for n in ast.walk(original) if hasattr(n, "lineno")])
        self.assertIn(SNAPSHOT, numbered)
        self.assertIn("def check_readings(", numbered)
        self.assertLess(len(numbered.encode()), 128*1024)
        compile(numbered, "<isolated-directory>", "exec")
        entry = scenarios.recipe(2)
        self.assertEqual(actions.probe_source(*entry), numbered)
        fact = dict(holder="isolated", key=KEY, status=0, code="sha256:"+hashlib.sha256(numbered.encode()).hexdigest())
        actions.driver_exit({"driver-exit": fact}, "isolated", *entry, KEY)
        fact["code"] = "sha256:"+hashlib.sha256(numbered.encode()+b"\n").hexdigest()
        with self.assertRaisesRegex(Blocked, "wrong-entry-driver"):
            actions.driver_exit({"driver-exit": fact}, "isolated", *entry, KEY)

    def test_driver_compaction_preserves_literal_commas_and_debug_expressions(self):
        self.assertEqual(actions._compact_driver('a = "# in a string"  # inline\n'), 'a="# in a string"\n')
        source = 'x, y = "a, b", """c, d\ne, f"""\nvalue = f"{(x, y)=}"\nvalid = x != "x == y" and y == "a = b"\n'
        self.assertEqual(actions._compact_driver(source),
                         'x,y="a, b","""c, d\ne, f"""\nvalue = f"{(x, y)=}"\nvalid=x!="x == y" and y=="a = b"\n')
        operators = ('x = 1 .real\nif (x + 2) >= 0 and x in [1, 2]:\n'
                     '    y = {"a + b": x - -1, "compare": f"{(x + 1) >= 0 = }"}\n')
        compact = actions._compact_driver(operators)
        self.assertIn('if(x+2)>=0 and x in[1,2]:', compact)
        self.assertEqual(ast.dump(ast.parse(compact)), ast.dump(ast.parse(operators)))

    def test_plain_api_and_real_page_roles(self):
        for n in (1, 2, 11, 12, 24, 210):
            with self.subTest(n=n):
                self.assertEqual(Stream(n).check()["checkpoints"], 1)

    def test_synchronous_reads_cannot_cross_context_or_save_receipt(self):
        def move(s, group, before):
            times = [e["us"] for e in s.rows]
            for part in group:
                s.rows.remove(part)
                s.rows.insert(s.rows.index(before), part)
            indices = {e["seq"]: i for i, e in enumerate(s.rows, 1)}
            for i, (e, us) in enumerate(zip(s.rows, times), 1):
                e.update(seq=i, us=us)
                if "request" in e:
                    e["request"] = indices[e["request"]]
            s.reanchor()

        for n, path, reason in ((2, a.VERSION, "wrong-entry-redaction"), (2, a.READY, "wrong-entry-redaction"),
                                (210, a.NOTIFY, "wrong-directory-save")):
            s = Stream(n)
            request = next(e for e in s.rows if e.get("path") == path)
            move(s, [s.row("context")], request)
            with self.subTest(path=path), self.assertRaisesRegex(Blocked, reason):
                s.check()
        for stage in ("intent", "put-response"):
            s = Stream(210)
            second = [e for e in s.rows if e.get("channel") == "api" and e["path"] == a.ME][1]
            i = s.rows.index(second)
            move(s, s.rows[i:i+3], s.row(stage))
            with self.subTest(stage=stage), self.assertRaisesRegex(Blocked, "wrong-directory-save"):
                s.check()
        # PUT body handling can finish on either side of the synchronous
        # identity/config/DB group, but never inside it.
        for phase in ("after", "inside"):
            s = Stream(210)
            put = next(e for e in s.rows if e.get("method") == "PUT")
            body = next(e for e in s.rows if e["event"] == "body" and e["request"] == put["seq"])
            marker = (next(e for e in s.rows if e.get("point") == "after-save") if phase == "after" else
                      [e for e in s.rows if e.get("channel") == "api" and e["path"] == a.CONFIGS][1])
            move(s, [body], marker)
            if phase == "after":
                s.check()
            else:
                with self.assertRaisesRegex(Blocked, "wrong-directory-save"):
                    s.check()

    def test_multiple_lengths_orders_adaptations_and_retry(self):
        for n in (13, 16, 17, 20, 23, 30, 34, 35, 47, 48, 209):
            with self.subTest(n=n):
                stream = Stream(n)
                counts = stream.check()
                self.assertEqual(counts["checkpoints"], 1)
                self.assertEqual(counts["states"], len(stream.p["order"])+1 if n >= 30 else 0)

    def test_actions_and_separate_controls(self):
        for n in (*range(3, 11), 21, 22, 25, 26, 27, 28, 29, *scenarios.AUXILIARY):
            with self.subTest(n=n):
                counts = Stream(n).check()
                self.assertEqual(counts["checkpoints"], int(n < 211))
                self.assertEqual(counts["supplement"], None if n < 211 else scenarios.FOCUS[n-211])
