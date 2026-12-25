"""Fixed directory actions appended to the isolated probe. No input strings are evaluated."""
import asyncio
import datetime
import json
import time
from urllib.parse import parse_qs, urlencode, urlsplit

if __name__ != "__main__":
    from . import browser as ui

SETTINGS = "/settings?section=organization-login"
TRIGGER = "admin-department-picker-trigger"
PICKER = "admin-department-picker-"
SECTION = "quota-reset-approval-settings"
APPROVER = "quota-reset-approver-"
SAVE = "quota-reset-save-approvers"


def navigation(cat, n):
    return "/admin/users?" + urlencode(dict(department_id=cat.target)) if n == 11 else SETTINGS


def steps(p):
    """An action receipt is required for each element. A window also has per-delivery observations."""
    n = p["number"]
    open_target = ["open", "find-name", "choose-999"]
    visit = ["open", "find-id", "choose-999"]
    if "variants" in p:
        if p["race"] == "candidate":
            return ["hold", *[f"issue-{i}" for i in range(len(p["order"]))], "deliver"]
        return ["open", *(["next-2"] if n == 23 else []), "hold", "issue-0",
                *(["issue-1"] if n != 23 else []), "deliver", *(["retry"] if n == 23 else [])]
    if n in (3, 4):
        return ["open", "prefix", "advance-120", "term",
                *(["advance-80", "pointer", "advance-219"] if n == 4 else ["advance-299"]),
                "inspect", "advance-1", "inspect", "advance-450", "inspect", "received"]
    if n in (211, 212):
        return ["tap", "tap-next", "tap-option", "tap-again"]
    if n in (213, 215):
        return ["focus", "key-Enter", "key-Tab", "key-Tab", "key-Enter", "key-Escape"]
    if n in (25, 26):
        return ["open", *(["next-2"] if n == 26 else []), "find-name", "choose-999", "approver", "first", "wait-400"]
    return {
        2: ["wait-700", "trigger"], 5: ["open", *[f"next-{i}" for i in range(2, 7)], "choose-101"],
        6: ["open", "find-name", "offered"], 7: ["open", "find-id", "offered"],
        8: ["open", "find-path"], 9: ["open", "find-raw"], 10: [*open_target, "open", "next-2", "absent", "key-Escape"],
        11: ["cold"], 12: [*visit, "leave", "switch", "enter", *visit, "lookup",
                             "leave", "restore", "enter", *visit, "lookup", "restored"],
        21: ["open", "choose-5", "open", "choose-3", "approver"],
        22: ["open", "find-twin", "choose-3", "open", "find-twin", "choose-4"],
        24: ["permissions"], 27: ["open", "geometry", "next-2", "find-name", "choose-999"],
        28: ["focus", "key-Enter", "key-Escape", "key-Enter", "find-twin",
             "key-ArrowDown", "key-Home", "key-ArrowDown", "key-Enter"],
        29: ["wait-700", *open_target, "wait-800"],
        210: [*open_target, "approver", "representative", "save", "reload", "notifications"],
        214: ["focus", "key-Enter", "term", "received"],
        216: ["focus", "key-Enter", "term", "pointer", "received"],
    }[n]


def terms(cat):
    return dict(name=cat.name, id=cat.target, path=cat.path(999), raw=cat.raw(999), twin=cat.label(3))


def issue(p, i, cat):
    if p["race"] == "candidate":
        return "choose", (3, 4, 3)[i]
    if p["race"] == "page" and not i:
        return "next", 3 if p["number"] == 23 else 2
    return "find", cat.label(101) if not i else cat.name


def steps_module():
    if __name__ == "__main__":
        import sys
        return sys.modules[__name__]
    return ui


class Session:
    def __init__(self, page, traffic, token, db):
        self.page, self.t, self.api, self.token = page, traffic, traffic.api, token
        self.p, self.cat, self.db = traffic.params, traffic.api.CATALOG, db
        self.n = self.p["number"]
        self.ui = steps_module()
        self.area = page.get_by_test_id(SECTION)
        self.trigger = self.area.get_by_test_id(TRIGGER)
        self.search = self.area.locator('input[data-testid="admin-department-picker-search"], '
                                        '[data-testid="admin-department-picker-search"] input').first
        self.next = self.area.get_by_test_id(PICKER + "pagination").locator(".btn-next")
        self.switched = False
        self.term_start = None
        if traffic.window:
            traffic.window.source, traffic.window.token = db["source"], token

    async def view(self, point):
        return await self.ui.snapshot(self.page, self.api, point)

    async def navigate(self, destination, reload=False):
        page = self.page
        if self.t.controls is not None:
            await self.t.record_controls()
            self.t.controls = None
        op = page.reload(wait_until="domcontentloaded") if reload else page.goto(
            self.api.ORIGIN + destination, wait_until="domcontentloaded")
        await self.ui.wait_for(self.api, "navigate" if destination == navigation(self.cat, self.n)
                               and not self.t.ids else "revisit", op)
        self.t.controls = await self.ui.interactions(page, detailed=True)

    async def enter(self, reload=False):
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.CONFIGS
                                             and r.request.method == "GET") as loaded:
            await self.navigate(SETTINGS, reload)
        reply = await loaded.value
        await reply.finished()
        await self.area.wait_for(state="attached")
        await self.t.finish_bodies()
        self.api.check(reply.status == 200)
        self.api.event("attached", request=self.t.ids[reply.request], path=urlsplit(self.page.url).path)

    async def browse(self, operation):
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.OPTIONS) as sent:
            await operation()
        await (await sent.value).finished()
        await self.t.finish_bodies()
        # Wait for the page's independent source read and DOM update, including empty results.
        await self.page.wait_for_function("""() => {
          const e=document.querySelector('[data-testid="admin-department-picker-menu"]')
          return e && !e.querySelector('button[role=option]:disabled') &&
            !!e.querySelector('[role=option],[data-testid="admin-department-picker-empty"],[data-testid="admin-department-picker-error"]')
        }""", polling=20)
        await self.t.finish_bodies()

    async def choose(self, rank, held=False, tap=False):
        node = self.area.get_by_test_id(PICKER + "option-" + self.cat.dept(rank))
        if held:
            await node.click()
            return
        async with self.page.expect_response(lambda r: urlsplit(r.url).path == self.api.CANDIDATES) as loaded:
            await (node.tap() if tap else node.click())
        await (await loaded.value).finished()
        await self.t.finish_bodies()

    async def control(self, step):
        window = self.t.window
        if step == "hold":
            await self.view("open")
            window.active = True
        elif step.startswith("issue-"):
            i = int(step[6:])
            kind, arg = issue(self.p, i, self.cat)
            if kind == "choose":
                await self.browse(self.trigger.click)
                await self.choose(arg, held=True)
            elif kind == "next":
                await self.next.click()
            else:
                await self.search.fill(arg)
            await window.wait("ready", i)
            await self.view("pending-" + str(i))
        else:
            await self.view("issued")
            for i in self.p["order"]:
                window.send[i].set()
                await window.wait("done", i)
                await self.ui.wait_for(self.api, "render", asyncio.wait_for(self.page.evaluate(
                    "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))"), 6))
                await self.view("release-" + str(i))
            window.active = False
            await self.ui.wait_for(self.api, "settle", self.page.wait_for_load_state("networkidle"))
            await self.view("settled")

    async def commit(self):
        save = self.area.get_by_test_id(SAVE)
        traffic, api = self.t, self.api
        label = await self.area.get_by_test_id(TRIGGER + "-label").inner_text()
        traffic.choice = [self.cat.target, label, self.db["people"][0], True]
        api.check(traffic.choice == self.cat.row(999, self.db["people"][0]))
        traffic.clicks = await save.evaluate_handle("""button => {
            let trusted = 0
            button.addEventListener('click', e => { if (e.isTrusted) trusted++ }, true)
            return () => trusted
        }""")
        async with self.page.expect_response(lambda r: r.request.method == "PUT"
                                            and urlsplit(r.url).path == api.CONFIGS) as write:
            traffic.saving = True
            api.event("intent", target=SAVE, choice=traffic.choice)
            await save.click()
        traffic.saving = False
        reply = await write.value
        api.event("put-response", request=traffic.ids[reply.request], status=reply.status,
                  **api.body_fact(api.CONFIGS, await reply.body()))
        api.configs(api.authenticated("admin"))
        api.database()
        await traffic.finish_bodies()
        await self.view("after-save")

    async def tab_to_trigger(self):
        # The enclosing action has the same six-second deadline as other page actions.
        # Do not force focus, click a substitute or activate any intervening element.
        while True:
            await self.page.keyboard.press("Tab")
            if await self.trigger.evaluate("e => e === document.activeElement"):
                return

    async def type_search(self, text):
        if self.n not in (28, 214, 216):
            await self.search.fill(text)
            return
        await self.page.wait_for_function("""() => document.activeElement?.closest('[data-testid]')
            ?.dataset.testid === 'admin-department-picker-search'""")
        await self.page.keyboard.type(text)

    async def perform(self, step):
        page, api, cat = self.page, self.api, self.cat
        if step in ("hold", "deliver") or step.startswith("issue-"):
            await self.control(step)
        elif step == "trigger":
            node = self.trigger if await self.trigger.count() else self.area.locator(
                'input[data-testid="quota-reset-department-select"]:enabled, '
                '[data-testid="quota-reset-department-select"] input:enabled').first
            await node.click()
            await page.wait_for_load_state("networkidle")
        elif step in ("open", "tap", "tap-again"):
            await self.browse(self.trigger.click if step == "open" else self.trigger.tap)
        elif step == "tap-option":
            await self.choose(21, tap=True)
        elif step.startswith("next-") or step in ("tap-next", "retry"):
            await self.browse(self.next.tap if step == "tap-next" else self.next.click)
        elif step.startswith("find-"):
            await self.browse(lambda: self.type_search(terms(cat)[step[5:]]))
        elif step.startswith("choose-"):
            await self.choose(int(step[7:]))
        elif step == "offered":
            if await self.area.get_by_test_id(PICKER + "option-" + cat.target).count():
                await self.choose(999)
        elif step == "absent":
            await self.area.get_by_test_id(PICKER + "option-" + cat.target).wait_for(state="detached", timeout=1200)
        elif step == "approver":
            await self.area.get_by_test_id(APPROVER + "select").click()
            await self.area.locator('[data-testid^="quota-reset-approver-option-"]').first.wait_for()
        elif step in ("first", "representative"):
            choice = self.area.locator('[data-testid^="quota-reset-approver-option-"]').first if step == "first" else (
                self.area.get_by_test_id(APPROVER + "option-" + str(self.db["people"][0])))
            await choice.click()
        elif step == "focus":
            await self.tab_to_trigger()
        elif step.startswith("key-"):
            pressed = step[4:]
            if pressed == "Enter" and await self.trigger.evaluate("e => e === document.activeElement"):
                await self.browse(lambda: page.keyboard.press(pressed))
            elif self.n == 28 and pressed == "Enter":
                async with page.expect_response(lambda r: urlsplit(r.url).path == api.CANDIDATES) as selected:
                    await page.keyboard.press(pressed)
                await (await selected.value).finished()
                await self.t.finish_bodies()
            else:
                await page.keyboard.press(pressed)
        elif step.startswith("wait-"):
            await asyncio.sleep(int(step[5:])/1000)
        elif step in ("prefix", "term"):
            self.term_start = len(self.t.responses)
            await self.type_search(cat.deb[int(step == "term")])
        elif step == "pointer":
            box = await self.next.bounding_box()
            api.check(box and box["width"] and box["height"])
            x, y = (box[pos] + box[size]/2 for pos, size in (("x", "width"), ("y", "height")))
            api.event("pointer", x=x, y=y, box=box)
            await page.mouse.click(x, y)
        elif step.startswith("advance-"):
            await page.clock.run_for(int(step[8:]))
        elif step == "received":
            def matching(r):
                u = urlsplit(r.url)
                return u.path == api.OPTIONS and parse_qs(u.query).get("q") == [cat.deb[1]]
            reply = next((r for r in self.t.responses[self.term_start:] if matching(r)), None)
            if reply is None:
                reply = await page.wait_for_event("response", predicate=matching,
                                                  timeout=2500 if self.n in (3, 4) else 6000)
            await reply.finished()
            await self.t.finish_bodies()
        elif step == "permissions":
            await page.wait_for_load_state("networkidle")
            for path in api.denied_calls(cat, self.db["source"]):
                api.call(path, self.token)
        elif step == "cold":
            await page.get_by_test_id("admin-users-filter-grid").wait_for(state="attached")
            await self.view("cold-entry")
            await self.ui.wait_for(api, "cold-readback", page.wait_for_load_state("networkidle"))
            await self.t.finish_bodies()
            await self.view("cold-resolved")
        elif step == "leave":
            await self.leave()
        elif step == "switch":
            api.database("switch")
            self.switched = True
        elif step == "restore":
            self.switched = False
            api.database("restore")
        elif step == "restored":
            api.check(not self.switched and api.database() == self.db)
        elif step == "enter":
            await self.enter()
        elif step == "lookup":
            api.call(api.lookup(cat.label(3), selected=cat.target), self.token)
        elif step == "save":
            await self.commit()
        elif step == "reload":
            api.event("refresh", path=SETTINGS)
            await self.enter(reload=True)
            await self.view("after-refresh")
        elif step == "notifications":
            api.call(api.NOTIFY, self.token)
        else:
            api.check(step in ("inspect", "geometry"))

    async def leave(self):
        await self.t.record_controls()
        self.t.controls = None
        await self.t.finish_bodies()
        # Leave the real section without loading another service surface.
        await self.page.goto("about:blank", wait_until="domcontentloaded")

    async def run(self):
        api, page = self.api, self.page
        if self.n in (3, 4):
            now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            await page.clock.install(time=now - datetime.timedelta(seconds=10))
            await page.clock.pause_at(now)
            api.event("clock", start=await page.evaluate("Date.now()"))
        path = navigation(self.cat, self.n)
        api.event("navigate", path=path)
        if self.n in (11, 24):
            await self.navigate(path)
        else:
            await self.enter()
        try:
            for i, step in enumerate(steps(self.p)):
                api.event("action", index=i, name=step, page_ms=await page.evaluate("Date.now()"))
                await asyncio.wait_for(self.perform(step), 2.5 if step == "received" and self.n in (3, 4) else 6)
                await self.t.record_controls()
                state = await self.ui.snapshot(page, api, step, emit=False)
                api.event("view", index=i, name=step, state=state,
                          tick=await page.evaluate("Date.now()") if self.n in (3, 4) else None)
        finally:
            if self.switched:
                self.switched = False
                api.database("restore")
        api.event("location", path=urlsplit(page.url).path)
