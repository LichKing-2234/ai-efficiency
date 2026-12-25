"""Playwright probes. Appended to probe.py inside the private probe container only."""
import asyncio
import json
import sys
import time
from urllib.parse import parse_qs, urlsplit

if __name__ != "__main__":
    from .probe import CANDIDATES, CATALOG, CONFIGS, ME, OPTIONS, ORIGIN


def application_path(path):
    """Browser receipts store a local path, with tracked query strings kept separately."""
    return (type(path) is str and path.startswith("/")
            and not path.startswith(("//", "/@", "/src/", "/__test", "/test/"))
            and not any(c in path for c in ("?", "#", "\\"))
            and (not path.startswith("/api/v1/auth/") or path in (ME, "/api/v1/auth/options")))


def deployed_asset(path):
    return path in ("/admin/users", "/settings") or path.startswith("/assets/") and path.endswith(".js")


def tracked_query(query):
    allowed = {"q", "page", "page_size", "selected_id", "source_id", "department_external_id"}
    return set(parse_qs(query, keep_blank_values=True)) <= allowed


def race_path(race):
    return {"candidate": CANDIDATES, "source": CONFIGS}.get(race, OPTIONS)


def same_target(request, response):
    url = urlsplit(response.url)
    return (url.scheme + "://" + url.netloc == ORIGIN
            and url._replace(fragment="") == urlsplit(request.url)._replace(fragment=""))


def permit_put(payload, before, choice, catalog=CATALOG):
    if type(payload) is not dict or set(payload) != {"mode", "items"} or payload["mode"] != "replace_all":
        return False
    if (type(choice) is not list or len(choice) != 4 or choice != catalog.row(999 if hasattr(catalog, "marker") else 101, choice[2])
            or type(choice[2]) is not int or choice[2] <= 0 or choice[3] is not True):
        return False
    if hasattr(catalog, "marker"):
        if (type(before) is not list or len(before) != 2 or type(before[1]) is not list or len(before[1]) != 4
                or type(before[1][2]) is not int or before[1][2] <= 0 or before[1][2] == choice[2]
                or before[1][3] is not False or before != [
                    catalog.row(3, choice[2]), [catalog.dept(4), catalog.path(4), before[1][2], False]]):
            return False
    elif before != [catalog.row(1, choice[2])]:
        return False
    if type(before[0][2]) is not int or before[0][3] is not True:
        return False
    keys = ["department_external_id", "department_display_path", "approver_user_id", "enabled"]
    items = payload["items"]
    if type(items) is not list or any(type(row) is not dict or set(row) != set(keys)
                                      or type(row[keys[0]]) is not str or type(row[keys[1]]) is not str
                                      or type(row[keys[2]]) is not int or type(row[keys[3]]) is not bool
                                      for row in items):
        return False
    return sorted([[row[key] for key in keys] for row in items]) == sorted([*before, choice])


async def fetch_once(api, route, rid):
    timeout = 6000 if getattr(api, "PREPARED", False) is True else 8000
    upstream = await route.fetch(max_redirects=0, max_retries=0, timeout=timeout)
    if not same_target(route.request, upstream):
        api.event("error", request=rid, reason="unattributed-upstream")
        await route.abort()
        raise RuntimeError("unattributed-upstream")
    return upstream


async def hold_response(api, route, path, rid, index):
    upstream = await fetch_once(api, route, rid)
    body = await upstream.body()
    api.event("upstream", request=rid, index=index, status=upstream.status, **api.body_fact(path, body))
    return upstream, api.checksum(body)


async def wait_for(api, point, operation):
    api.event("wait", point=point)
    result = await operation
    api.event("resume", point=point)
    return result


async def interactions(page, *, detailed=False):
    """Observe the real controls without injecting inputs, changing handlers or exporting credentials."""
    return await page.evaluate_handle("""detailed => {
        const entries = []
        const nodes = new WeakMap()
        let serial = 0
        const node = el => {
            if (!nodes.has(el)) nodes.set(el, ++serial)
            return nodes.get(el)
        }
        const ref = el => {
            const id = el?.closest?.('[data-testid]')?.dataset.testid
            return /^(admin-department-picker|quota-reset-(department|approver|save))/.test(id) ? id : null
        }
        function observe(e) {
            const key = ['Enter', 'Tab', 'Escape', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)
                ? e.key : null
            const target = ref(e.target)
            if (!target && !key && e.type !== 'pointerdown' &&
                !(detailed && ['focusin','focusout','touchstart','click'].includes(e.type))) return
            entries.push({input_type: e.type, target, key, pointer: e.pointerType || null,
                          trusted: e.isTrusted, at_us: Math.round(e.timeStamp * 1000),
                          ...(detailed ? {node:node(e.target), tag:e.target.tagName ?? null, role:e.target.getAttribute?.('role') ?? null,
                            related:ref(e.relatedTarget), related_tag:e.relatedTarget?.tagName ?? null,
                            detail:e.type === 'click' ? e.detail : null,
                            page_ms:Date.now(), value:e.type === 'input' && target === 'admin-department-picker-search'
                                ? e.target.value ?? null : null} : {}),
                          ...(e.type === 'pointerdown' ? {x: e.clientX, y: e.clientY} : {}),
                          next: !!e.target.closest?.('.btn-next')})
        }
        for (const type of ['focusin', 'focusout', 'pointerdown', 'touchstart', 'keydown', 'click', 'input'])
            document.addEventListener(type, observe, {capture: true, passive: true})
        return () => entries.splice(0)
    }""", detailed)


class Window:
    """A bounded set of real server replies, released in the frozen permutation."""

    def __init__(self, api, params):
        self.api, self.params = api, params
        self.active = self.params["race"] == "cold"
        self.count = 0
        self.ready = [asyncio.Event() for _ in params["order"]]
        self.send = [asyncio.Event() for _ in self.ready]
        self.done = [asyncio.Event() for _ in self.ready]
        self.pending = {}
        self.source = self.token = None

    def matches(self, path, method):
        target = race_path(self.params["race"])
        return self.active and method == "GET" and path == target and self.count < len(self.ready)

    async def hold(self, route, path, rid):
        index = self.count
        self.count += 1
        self.pending[rid] = index
        upstream, anchor = await hold_response(self.api, route, path, rid, index)
        variants = self.params.get("variants")
        if variants:
            self.api.check(upstream.status == 200)
            variant = variants[index]
            original = await upstream.body()
            self.api.check(self.api.checksum(original) == anchor)
            diagnostic = None
            if variant == "diagnostic":
                # Fetch the actual unmatched record, independently of the held request.
                diagnostic = self.api.ACTIVE.seq + 1
                status, data = self.api.call(self.api.candidates(self.source, self.api.CATALOG.other), self.token)
                self.api.check(status == 200)
                original = self.api.encode(data)
            status, body = self.api.transform(self.api.CATALOG, self.params["number"], index, variant, original)
        self.ready[index].set()
        await asyncio.wait_for(self.send[index].wait(), 6 if variants else 30)
        if index == self.params["abort"]:
            self.api.event("injection", request=rid, index=index, fault="abort-after-read")
            await route.abort()
        elif variants and variant != "real":
            self.api.event("alter", request=rid, index=index, kind_name=variant, diagnostic=diagnostic,
                           status=status, **self.api.body_fact(path, body))
            self.api.event("release", request=rid, index=index, sha=self.api.checksum(body))
            await route.fulfill(status=status, content_type="application/json", body=body)
        else:
            self.api.event("release", request=rid, index=index, sha=anchor)
            await route.fulfill(response=upstream)

    def acknowledge(self, rid, failed):
        # A returned route.fulfill only confirms dispatch, not receipt by the page.
        if rid in self.pending:
            index = self.pending.pop(rid)
            self.api.event("delivery", request=rid, index=index, failed=failed)
            if failed == (index == self.params["abort"]):
                self.done[index].set()

    async def wait(self, group, index):
        self.api.event("wait", point=group, index=index)
        await asyncio.wait_for(getattr(self, group)[index].wait(), 6 if "variants" in self.params else 10)
        self.api.event("resume", point=group, index=index)


class Traffic:
    """Forward actual requests, recording the upstream and any explicitly controlled delivery."""

    def __init__(self, api, command, before, params):
        self.api, self.command, self.before = api, command, before
        self.params = params
        self.body_tasks = []
        self.replies = {}
        self.window = Window(api, params) if command == "browser.race" or "variants" in params else None
        self.seen, self.responses, self.blocked = [], [], []
        self.ids, self.controlled, self.aborted = {}, set(), {}
        self.put = self.choice = self.last_input = self.clicks = None
        self.controls = None
        self.saving = False
        self.pre_save = None
        self.source_ready = asyncio.Event()
        self.hold_source = False
        self.held, self.release = asyncio.Event(), asyncio.Event()

    async def block(self, route, label, reason=None):
        self.blocked.append(label)
        self.aborted[route.request] = self.api.event("error", reason=reason or label)
        return await route.abort()

    async def route(self, route):
        req = route.request
        url = urlsplit(req.url)
        params = parse_qs(url.query, keep_blank_values=self.command == "browser.cold")
        path = url.path
        if url.scheme + "://" + url.netloc != ORIGIN:
            return await self.block(route, "non-local", "blocked-non-local")
        if not application_path(path):
            return await self.block(route, "non-application", "blocked-non-application")
        if req.method == "POST" and path == "/api/v1/telemetry/web-vitals" and not url.query:
            # The published predecessor can sample telemetry. Never send or fake this optional POST.
            # An abort can also emit requestfailed. Link it to the filter, never to an AE service.
            self.aborted[req] = self.api.event("filtered", method="POST", path=path)
            return await route.abort()
        checking = (self.command == "browser.save" and self.saving
                    and req.method == "GET" and path == self.api.CONFIGS)
        if checking:
            if (self.pre_save is not None or url.query or self.clicks is None
                    or await self.clicks.evaluate("read => read()") != 1):
                return await self.block(route, "unattributed-source")
            self.api.event("interaction", action="click", target="quota-reset-save-approvers", trusted=True)
        if req.method != "GET":
            if (self.api.os.environ.get("AE_ISOLATED_SLOT") != "candidate"
                    or self.command != "browser.save" or not self.saving or self.put is not None
                    or req.method != "PUT" or path != self.api.CONFIGS or url.query
                    or not permit_put(req.post_data_json, self.before["rows"], self.choice, self.api.CATALOG)):
                return await self.block(route, "unexpected-write", "blocked-write")
            # Reserve the sole request before awaiting anything. The listener
            # lives on the actual save button, outside the application state.
            self.put = req.post_data_json
            if (self.pre_save is None or self.clicks is None or self.blocked
                    or await self.clicks.evaluate("read => read()") != 1):
                return await self.block(route, "unattributed-write")
            await wait_for(self.api, "save-source", asyncio.wait_for(self.source_ready.wait(), 5))
            current = self.replies.get(self.pre_save, {})
            if (current.get("status") != 200 or self.pre_save in self.controlled
                    or self.before != dict(source=current.get("source"), rows=current.get("rows"))):
                return await self.block(route, "changed-save-source")
        tracked = path in (self.api.OPTIONS, self.api.LEGACY, self.api.CONFIGS, self.api.CANDIDATES)
        if tracked and not tracked_query(url.query):
            return await self.block(route, "unexpected-query")
        keys = {}
        if "number" in self.params:
            keys = dict(query_keys=sorted(parse_qs(url.query, keep_blank_values=True)))
            if path in ("/admin/users", "/settings"):
                if not set(keys["query_keys"]) <= {"section", "department_id", "view"}:
                    return await self.block(route, "unexpected-navigation")
                keys["document"] = url.query
        rid = self.api.event("service", channel="browser", method=req.method, path=path, **keys,
                             query=url.query if tracked else "", body=req.post_data if req.method == "PUT" else None)
        self.ids[req] = rid
        if checking:
            self.pre_save = rid
        if tracked:
            elapsed = (time.monotonic_ns() - self.last_input) // 1000000 if self.last_input else None
            if "number" in self.params:
                elapsed = None  # The original stream records both monotonic and frozen-clock boundaries.
            self.seen.append(dict(path=path, query=params, method=req.method, elapsed_ms=elapsed))
            if self.window and self.window.matches(path, req.method):
                self.controlled.add(rid)
                return await self.window.hold(route, path, rid)
            hold_search = (self.command == "browser.reorder" and path == self.api.OPTIONS
                           and params.get("q") == [self.api.OTHER])
            hold_choice = (self.command == "browser.aba" and path == self.api.CANDIDATES
                           and params.get("department_external_id") == [self.api.TARGET])
            hold_config = self.hold_source and path == self.api.CONFIGS and req.method == "GET"
            # Reserve the single delayed GET before fetch can yield to another request.
            if (hold_search or hold_choice or hold_config) and not self.controlled:
                self.controlled.add(rid)
                upstream, anchor = await hold_response(self.api, route, path, rid, 0)
                self.held.set()
                self.api.event("wait", point="before-delivery", request=rid)
                await asyncio.wait_for(self.release.wait(), 15)
                self.api.event("resume", point="before-delivery", request=rid)
                self.api.event("release", request=rid, index=0, sha=anchor)
                return await route.fulfill(response=upstream)
        if req.method == "PUT":
            # Never let the client retry an idempotent verb or follow a 307/308.
            self.api.authorize_put(req.post_data_buffer)
            response = await fetch_once(self.api, route, rid)
            self.api.event("write-upstream", request=rid, status=response.status,
                           **self.api.body_fact(path, await response.body()))
            if 300 <= response.status < 400:
                self.api.event("error", request=rid, reason="write-redirect")
                return await route.abort()
            return await route.fulfill(response=response)
        await route.continue_()

    def response(self, response):
        rid = self.ids.get(response.request)
        # The receipt retains paths, not full URLs. Check the origin and target before reading any bytes.
        if rid is None or not same_target(response.request, response):
            self.blocked.append("unattributed-response")
            self.api.event("error", request=rid, reason="unattributed-response")
            return
        path = urlsplit(response.url).path
        self.api.event("response", request=rid, status=response.status, path=path,
                       channel="controlled" if rid in self.controlled else "browser")
        if response.status >= 400:
            self.api.event("error", request=rid, status=response.status)
        if path in (self.api.OPTIONS, self.api.LEGACY, self.api.CANDIDATES, self.api.CONFIGS):
            self.responses.append(response)
            self.body_tasks.append(asyncio.create_task(self.save_body(response, path, rid)))
        elif deployed_asset(path):
            self.body_tasks.append(asyncio.create_task(self.record_asset(response, path, rid)))

    def failed(self, request):
        rid = self.ids.get(request, self.aborted.get(request))
        self.api.event("error", request=rid, failure="network")
        if self.window:
            self.window.acknowledge(rid, True)

    async def record_asset(self, response, path, rid):
        data = await response.body()
        self.api.event("asset", request=rid, path=path, size=len(data), sha=self.api.checksum(data))
        return True

    async def save_body(self, response, path, rid):
        try:
            raw = await response.body()
            self.api.event("body", request=rid, **self.api.body_fact(path, raw))
            self.replies[rid] = self.api.browser_reply(path, response.request.method, response.status, raw)
            if self.window:
                self.window.acknowledge(rid, False)
        except Exception as error:
            self.api.event("error", request=rid, failure=type(error).__name__)
            return False
        finally:
            if rid == self.pre_save:
                self.source_ready.set()
        return True

    async def finish_bodies(self):
        pending, self.body_tasks = self.body_tasks, []
        self.api.check(all(await asyncio.gather(*pending)))

    async def results(self):
        await self.record_controls()
        await self.finish_bodies()
        return [self.replies[self.ids[response.request]] for response in self.responses]

    async def record_controls(self):
        if self.controls is not None:
            rows = await self.controls.evaluate("read => read()")
            for row in rows:
                self.api.event("dom", **row)


async def snapshot(page, api, name, *, emit=True):
    state = await page.evaluate("""() => {
        const id = name => document.querySelector('[data-testid="' + name + '"]')
        const text = name => id(name)?.textContent?.trim() ?? null
        const fields = selector => [...document.querySelectorAll(selector)]
            .filter(e => e.getClientRects().length).map(e => e.textContent.trim()).slice(0, 25)
        const shown = e => !!e.getClientRects().length && e.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})
        const disabled = e => !!e.disabled || e.matches(':disabled,[aria-disabled=true],.is-disabled') ||
            !!e.querySelector('input:disabled, [role=combobox][aria-disabled=true]')
        const read = e => [e.dataset.testid ?? null, shown(e), e.textContent.trim()]
        const menu = id('admin-department-picker-menu')
        const list = menu?.querySelector('[role=listbox]')
        const notices = [...(menu?.querySelectorAll('[data-testid], [role=status], [role=alert], [aria-busy], [role=listbox] > p') ?? [])]
            .filter(e => !e.matches('[role=option]'))
        const combo = menu?.querySelector('input[role=combobox]')
        const approver = id('quota-reset-approver-select')
        const next = approver?.nextElementSibling
        const details = []
        const surfaces = []
        const positions = new Map()
        const boxes = [...document.querySelectorAll('[data-testid^=admin-department-picker], [data-testid^=quota-reset-approver], [data-testid=quota-reset-save-approvers], [data-testid=quota-reset-unmatched-representatives], [data-testid=quota-reset-department-select], [data-testid=admin-department-picker-pagination] .btn-next')]
            .filter(e => e.getClientRects().length).map((e, index) => {
                positions.set(e, index)
                const {x,y,width,height} = e.getBoundingClientRect()
                const id = e.classList.contains('btn-next') ? 'next' : e.dataset.testid
                const hit = document.elementFromPoint(x+width/2,y+height/2)
                const title = e.hasAttribute('title') ? e : e.querySelector('[title]')
                details.push([id, e.getAttribute('role'), e.getAttribute('title'), title?.getAttribute('title') ?? null,
                              e.getAttribute('aria-expanded'), e.clientWidth, e.scrollWidth, e.clientHeight, e.scrollHeight])
                surfaces.push([id,shown(e) ? 'visible' : 'hidden',!!hit && e.contains(hit),e.getAttribute('aria-selected')])
                // JSON evidence uses integers. Round outwards so fractional
                // overflow cannot disappear at either viewport edge.
                const left = Math.floor(x), top = Math.floor(y)
                return [id, disabled(e), left, top,
                        width ? Math.ceil(x+width)-left : 0, height ? Math.ceil(y+height)-top : 0]
            })
        return {
            signals: {
                details, page_ms:Date.now(), x:scrollX, y:scrollY,
                list:list ? [list.scrollLeft, list.scrollTop, list.clientWidth, list.scrollWidth,
                    list.clientHeight, list.scrollHeight, list.getAttribute('role')] : null,
                list_owner:list ? [list.closest('[data-testid]')?.dataset.testid ?? null, list.tagName] : null,
                list_focus:!!list && document.activeElement === list,
                active:document.getElementById(combo?.getAttribute('aria-activedescendant') ?? '')?.dataset.testid ?? null,
                options:[...document.querySelectorAll('[data-testid^=admin-department-picker-option-], [data-testid=admin-department-picker-all]')].map(read),
                members:[...document.querySelectorAll('[data-testid^=quota-reset-approver-option-]')]
                    .map(e => [...read(e), positions.get(e) ?? null]),
                messages:notices.map(read),
                message_nodes:notices.map(e => [e.tagName, e.parentElement === list]),
                loading:notices.flatMap((e, i) => e.parentElement === list && e.matches('p:not([data-testid])') ? [i] : []),
                alerts:[...document.querySelectorAll('[role=alert]')].map(read),
                diagnostic:id('quota-reset-unmatched-representatives') ? read(id('quota-reset-unmatched-representatives')) : null,
                approver:approver ? [shown(approver), !disabled(approver)] : null,
                following:next && !next.querySelector('input, textarea, button') ? read(next) : null
            },
            focused: document.activeElement?.closest('[data-testid]')?.dataset.testid ?? null,
            focused_tag: document.activeElement?.tagName ?? null,
            focused_next: !!document.activeElement?.closest('.btn-next'),
            label: text('admin-department-picker-trigger-label'),
            pager: text('admin-department-picker-pagination'),
            query: id('admin-department-picker-search')?.value
                ?? id('admin-department-picker-search')?.querySelector('input')?.value ?? null,
            open: id('admin-department-picker-trigger')?.getAttribute('aria-expanded') ?? null,
            options: fields('[data-testid^=admin-department-picker-option-]'),
            disabled: (() => { const e = id('admin-department-picker-pagination')?.querySelector('.btn-next')
                               return e ? disabled(e) : null })(),
            save: id('quota-reset-save-approvers') ? disabled(id('quota-reset-save-approvers')) : null,
            diagnostics: text('quota-reset-unmatched-representatives'),
            choices: fields('[data-testid^=quota-reset-approver-option-]'),
            rows: fields('[data-approver-config-row]'),
            errors: fields('[role=alert]'),
            width: innerWidth, scroll: document.documentElement.scrollWidth,
            boxes, surfaces, height: innerHeight, section: document.querySelectorAll('[data-testid=quota-reset-approval-settings]').length,
            errorText: text('admin-department-picker-error'),
            selected: text('quota-reset-approver-select'),
            fullChoices: [...document.querySelectorAll('[data-testid^=quota-reset-approver-option-]')].map(e => e.textContent.trim()),
            entry: document.querySelectorAll('[data-testid=quota-reset-department-select]').length,
            address: location.pathname,
        }
    }""")
    if not isinstance(getattr(api, "CATALOG", None), getattr(api, "Directory", ())):
        for key in ("boxes", "surfaces", "signals", "height", "section", "errorText", "selected", "fullChoices", "entry", "address"):
            state.pop(key, None)
    if emit:
        api.event("state", point=name, state=state)
    return state


async def race(page, traffic, open_page, choose, search, next_button, trigger):
    api, window = traffic.api, traffic.window
    params = traffic.params
    states = {}

    async def observe(point):
        state = await snapshot(page, api, point)
        if point in params["states"]:
            states[point] = state

    cold = params["race"] == "cold"
    if not cold:
        await open_page()
    await observe("open")
    window.active = True
    for index in range(len(window.ready)):
        dept = (api.TARGET, api.OTHER, api.TARGET)[index]
        if cold and index == 0:
            pass  # The real deep link already issued selected_id on mount.
        elif params["race"] == "candidate":
            if index:
                await open_page()
            await choose(dept)
        elif params["race"] == "page" and index == 0:
            await next_button.click()
        else:
            if cold and index == 1:
                await trigger.click()
            await search.fill(dept)
        await window.wait("ready", index)
        await snapshot(page, api, "pending-" + str(index))
    await observe("issued")
    for index in params["order"]:
        window.send[index].set()
        await window.wait("done", index)
        await wait_for(api, "render", page.evaluate(
            "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))"))
        await observe("release-" + str(index))
    await wait_for(api, "settle", page.wait_for_load_state("networkidle"))
    await observe("settled")
    return dict(group=params["group"], states=states, fault=params["abort"])


async def focus(page, traffic, trigger, search, next_button, options):
    api = traffic.api
    control, params = traffic.params["control"], traffic.params
    device = params.get("device", "touch")
    api.event("supplement", parameters=params)
    await (trigger.tap() if device == "touch" else trigger.click())
    await wait_for(api, "focus-options", options.first.wait_for())
    before = await snapshot(page, api, "focus-open")
    if control == "tap-next":
        await next_button.tap()
    elif control == "tap-disabled":
        await search.fill(api.NAME)
        await wait_for(api, "disabled-pager", page.wait_for_function(
            "() => document.querySelector('[data-testid=admin-department-picker-pagination] .btn-next')?.disabled"))
        box = await next_button.bounding_box()
        await page.touchscreen.tap(box["x"] + box["width"]/2, box["y"] + box["height"]/2)
    elif control in ("tab", "tab-enter"):
        await search.press("Tab")
        if control == "tab-enter":
            await snapshot(page, api, "after-tab")
            api.check(await next_button.evaluate("el => document.activeElement === el"))
            await page.keyboard.press("Enter")
    elif control in ("focus-next", "focus-click"):
        await next_button.focus()
        await snapshot(page, api, "focused-control")
        if control == "focus-click":
            await next_button.click()
    elif control == "enter":
        await next_button.focus()
        await page.keyboard.press("Enter")
    elif control == "escape":
        await search.press("Escape")
    immediate = await snapshot(page, api, "immediate")
    await wait_for(api, "focus-settle", page.wait_for_load_state("networkidle"))
    return dict(control=control, supplement=params.get("supplement"), device=device, before_focus=before,
                immediate=immediate, settled=await snapshot(page, api, "settled"))


async def exercise(page, traffic):
    api = traffic.api
    command = traffic.command
    users = command == "browser.cold" or traffic.params.get("surface") == "users"
    cold = command == "browser.cold" or traffic.params.get("race") == "cold"
    path = "/admin/users" if users else "/settings?section=organization-login"
    if cold:
        path += "?department_id=" + api.TARGET
    api.event("navigate", path=path)
    await wait_for(api, "navigate", page.goto(api.ORIGIN + path, wait_until="domcontentloaded"))
    traffic.controls = await interactions(page)
    if command == "browser.deny":
        await page.wait_for_timeout(750)
        observed = dict(path=urlsplit(page.url).path,
                        approval=await page.get_by_test_id("quota-reset-approval-settings").count())
        api.event("state", point="permission", state=observed)
        return observed
    area = page.get_by_test_id("admin-users-filter-grid" if users else "quota-reset-approval-settings")
    trigger = area.get_by_test_id("admin-department-picker-trigger")
    label = area.get_by_test_id("admin-department-picker-trigger-label")
    picker = area.get_by_test_id("admin-department-picker" if users else "quota-reset-department-select")
    search = area.locator('input[data-testid="admin-department-picker-search"], '
                          '[data-testid="admin-department-picker-search"] input').first
    next_button = area.get_by_test_id("admin-department-picker-pagination").locator(".btn-next")
    save = area.get_by_test_id("quota-reset-save-approvers")
    options = area.locator('[data-testid^="admin-department-picker-option-"]')
    await picker.wait_for()
    if command == "browser.cold":
        await snapshot(page, api, "cold-entry")
        await wait_for(api, "cold-readback", page.wait_for_load_state("networkidle"))
        # The final DOM read itself can deliver request callbacks.
        resolved = await snapshot(page, api, "cold-resolved")
        return dict(cold=resolved, lookups=[e["query"] for e in traffic.seen if e["path"] == api.OPTIONS])
    if not await trigger.count():
        # Observe the original remote select, including any requests on open.
        api.check(command in ("browser.open", "browser.search", "browser.page") and not users)
        legacy = area.locator('input[data-testid="quota-reset-department-select"]:enabled, '
                              '[data-testid="quota-reset-department-select"] input:enabled').first
        await wait_for(api, "legacy-enabled", legacy.wait_for())
        await legacy.click()
        await wait_for(api, "legacy-open", page.wait_for_load_state("networkidle"))
        previous = area.locator('[data-testid^="quota-reset-department-option-"]')
        observed = dict(visible=await previous.count(), pager=await next_button.count(), legacy=True)
        await snapshot(page, api, "legacy-open")
        if command != "browser.open":
            terms = (("by_name", api.NAME), ("by_id", api.TARGET))
            for key, term in terms if command == "browser.search" else (("beyond_first_page", "Department"),):
                async with page.expect_response(lambda r: urlsplit(r.url).path == api.LEGACY) as response:
                    await legacy.fill(term)
                await (await response.value).finished()
                await page.wait_for_timeout(100)
                observed[key] = dict(count=await previous.count(), options=await previous.all_text_contents(),
                                     target=await area.get_by_test_id("quota-reset-department-option-" + api.TARGET).count())
                await snapshot(page, api, "legacy-" + key)
        return observed

    def option(dept):
        return area.get_by_test_id("admin-department-picker-option-" + dept)

    async def open_page():
        await trigger.click()
        await options.first.wait_for()

    async def choose(dept):
        await search.fill(dept)
        await page.wait_for_function(
            """id => { const rows = document.querySelectorAll('[data-testid^="admin-department-picker-option-"]');
            return rows.length === 1 && rows[0].dataset.testid === 'admin-department-picker-option-' + id
                && !rows[0].disabled }""", arg=dept)
        await option(dept).click()

    async def choose_eligible(*, from_page=False, commit_choice=True):
        def target_candidates(reply):
            url = urlsplit(reply.url)
            return (url.path == api.CANDIDATES and reply.request.method == "GET"
                    and parse_qs(url.query).get("department_external_id") == [api.TARGET])

        async with page.expect_response(target_candidates) as candidates:
            if from_page:
                await option(api.TARGET).click()
            else:
                await choose(api.TARGET)
        reply = await wait_for(api, "candidate-response", candidates.value)
        selected = (await reply.json())["data"]["items"][0]["user_id"]
        select = area.get_by_test_id("quota-reset-approver-select")
        enabled = area.locator('input[data-testid="quota-reset-approver-select"]:enabled, '
                               '[data-testid="quota-reset-approver-select"] input:enabled').first
        await wait_for(api, "candidate-ready", enabled.wait_for(state="attached"))
        await select.click()
        entry = area.get_by_test_id("quota-reset-approver-option-" + str(selected))
        await wait_for(api, "candidate-option", entry.wait_for())
        if commit_choice:
            await entry.click()
        return selected

    async def release_after(path):
        async with page.expect_response(lambda r: urlsplit(r.url).path == path
                                        and traffic.ids.get(r.request) in traffic.controlled) as later:
            traffic.release.set()
        response = await later.value
        await response.finished()
        await page.wait_for_timeout(150)

    if command == "browser.race":
        return await race(page, traffic, open_page, choose, search, next_button, trigger)
    if command == "browser.focus":
        return await focus(page, traffic, trigger, search, next_button, options)
    await open_page()
    await snapshot(page, api, "opened")
    vector = dict(visible=await options.count(), pager=await next_button.count(),
                  legacy=False, initial_save_enabled=await save.is_enabled())
    if command == "browser.open":
        await page.wait_for_timeout(350)
    elif command == "browser.search":
        await search.fill("Depart")
        await search.fill("Department " + api.CATALOG.key + "01")
        traffic.last_input = time.monotonic_ns()
        await search.fill(" " + api.NAME + " ")
        vector["pending_disabled"] = await next_button.is_disabled() and await options.first.is_disabled()
        await snapshot(page, api, "debounce")
        await option(api.TARGET).wait_for()
        vector["same_name"] = await options.all_text_contents()
        await snapshot(page, api, "same-name")
        reads = [x for x in traffic.seen if x["path"] == api.OPTIONS and x["query"].get("q")]
        vector["terms"] = [x["query"]["q"] for x in reads]
        vector["debounced"] = len(reads) == 1 and (reads[0]["elapsed_ms"] or 0) >= 300
        async with page.expect_response(lambda r: urlsplit(r.url).path == api.OPTIONS
                                        and parse_qs(urlsplit(r.url).query).get("q") == [api.OTHER]):
            await search.fill(api.OTHER)
        await option(api.TARGET).wait_for(state="detached")
        vector["by_id"] = await options.all_text_contents()
        await snapshot(page, api, "external-id")
    elif command == "browser.reorder":
        await search.fill(api.OTHER)
        await asyncio.wait_for(traffic.held.wait(), 5)
        await search.fill(api.TARGET)
        await option(api.TARGET).wait_for()
        await release_after(api.OPTIONS)
        vector["latest"] = await options.all_text_contents()
    elif command == "browser.aba":
        await choose(api.TARGET)
        await asyncio.wait_for(traffic.held.wait(), 5)
        await open_page()
        await choose(api.OTHER)
        alert = area.get_by_test_id("quota-reset-unmatched-representatives")
        await alert.wait_for()
        vector["diagnostic"] = await alert.inner_text()
        await open_page()
        await choose_eligible(commit_choice=False)
        await release_after(api.CANDIDATES)
        vector.update(label=await label.inner_text(), diagnostic_visible=await alert.is_visible())
    elif command == "browser.source":
        await choose_eligible()
        vector["draft"] = await snapshot(page, api, "draft")
        vector["alternate"] = api.database("switch")
        vector["switched_get"] = api.configs(api.authenticated("admin"))
        async with page.expect_response(lambda r: urlsplit(r.url).path == api.CONFIGS):
            await trigger.click()
        await page.wait_for_timeout(250)
        vector["switched_page"] = await snapshot(page, api, "source-change")
        vector["restored"] = api.database("restore")
        vector["before_refresh"] = await traffic.results()
        traffic.responses.clear()
        api.event("refresh", path="/settings?section=organization-login")
        async with page.expect_response(lambda r: urlsplit(r.url).path == api.CONFIGS) as restored:
            await page.reload(wait_until="domcontentloaded")
        traffic.controls = await interactions(page)
        await (await restored.value).finished()
        await picker.wait_for()
        vector["reloaded"] = await snapshot(page, api, "source-restored")
    elif command in ("browser.page", "browser.restore", "browser.mobile", "browser.keyboard", "browser.save"):
        for n in range(2, 7):
            api.event("wait", point="page", index=n)
            if command == "browser.keyboard":
                await next_button.focus()
                await next_button.press("Enter")
            else:
                await next_button.click()
            await option(api.CATALOG.dept((n - 1) * 20)).wait_for()
            api.event("resume", point="page", index=n)
            await snapshot(page, api, "page-" + str(n))
        if command == "browser.keyboard":
            vector["focus"] = await search.evaluate("e => document.activeElement === e")
            await search.press("Escape")
            vector["returned"] = await trigger.evaluate("e => document.activeElement === e")
            return vector
        selected = await choose_eligible(from_page=True)
        vector.update(label=await label.inner_text(), save_enabled=await save.is_enabled())
        if command == "browser.restore":
            await open_page()
            vector["off_page"] = await option(api.TARGET).count() == 0
            await search.press("Escape")
            vector["restored"] = await label.inner_text()
            api.event("state", point="restored", state=dict(off_page=vector["off_page"], restored=vector["restored"]))
        if command == "browser.mobile":
            vector["width"] = await page.evaluate("window.innerWidth")
            vector["overflow"] = await page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
            vector["mobile_rows"] = await area.locator('[data-approver-config-list="mobile"]').count()
        if command == "browser.save":
            traffic.choice = [api.TARGET, vector["label"], selected, True]
            api.check(type(selected) is int and selected > 0
                      and traffic.before["rows"] == [api.CATALOG.row(1, selected)]
                      and traffic.choice == api.CATALOG.row(101, selected))
            late = traffic.params.get("sequence") == "late-source"
            if late:
                traffic.hold_source = True
                await trigger.click()
                await asyncio.wait_for(traffic.held.wait(), 5)
                traffic.hold_source = False
                await snapshot(page, api, "held-source")
                await search.press("Escape")
            traffic.clicks = await save.evaluate_handle("""button => {
                let trusted = 0
                button.addEventListener('click', event => { if (event.isTrusted) trusted++ }, true)
                return () => trusted
            }""")
            async with page.expect_response(lambda r: r.request.method == "PUT"
                                            and urlsplit(r.url).path == api.CONFIGS) as write:
                traffic.saving = True
                api.event("intent", target="quota-reset-save-approvers", choice=traffic.choice)
                await save.click()
            traffic.saving = False
            reply = await write.value
            api.event("put-response", request=traffic.ids[reply.request], status=reply.status,
                      **api.body_fact(api.CONFIGS, await reply.body()))
            vector["put_status"] = reply.status
            vector["readback"] = api.configs(api.authenticated("admin"))
            vector["database"] = api.database()
            await area.locator("[data-approver-config-row]").filter(has_text=api.TARGET).first.wait_for()
            if late:
                vector["before_late"] = await snapshot(page, api, "before-late-source")
                await release_after(api.CONFIGS)
                vector["after_late"] = await snapshot(page, api, "after-late-source")
            vector["saved_row"] = await area.locator("[data-approver-config-row]").filter(
                has_text=api.TARGET).first.inner_text()
            vector["save_after"] = await save.is_enabled()
            vector["saved_page"] = await snapshot(page, api, "after-save")
            vector["before_refresh"] = await traffic.results()
            traffic.responses.clear()
            api.event("refresh", path="/settings?section=organization-login")
            async with page.expect_response(lambda r: urlsplit(r.url).path == api.CONFIGS
                                            and r.request.method == "GET") as refreshed_get:
                await page.reload(wait_until="domcontentloaded")
            traffic.controls = await interactions(page)
            vector["refresh_get"] = api.config_data(await (await refreshed_get.value).json())
            refreshed = area.locator("[data-approver-config-row]").filter(has_text=api.TARGET).first
            await refreshed.wait_for()
            vector["refreshed"] = await refreshed.inner_text()
            vector["refreshed_save_enabled"] = await save.is_enabled()
            vector["refreshed_page"] = await snapshot(page, api, "after-refresh")
    else:
        raise RuntimeError("unknown browser probe")
    return vector


async def browser(api, command):
    from playwright.async_api import async_playwright

    params = json.loads(sys.argv[3])
    numbered = "number" in params
    net = api.network()
    if numbered:
        api.check(api.PREPARED)
        api.event("network-check", network=net)
    token = api.authenticated("user" if command == "browser.deny" else "admin")
    before = api.configs(token) if command != "browser.deny" else None
    database_before = api.database()
    if numbered:
        api.check(database_before == api.CATALOG.expected(database_before["sources"], database_before["people"]))
        api.check(before is None or before == {k: database_before[k] for k in ("source", "rows")})
        if command == "browser.save":
            api.call(api.NOTIFY, token)
        if command == "browser.entry":
            api.check(api.call(api.VERSION, token)[0] == 200 and api.call(api.READY, token)[0] == 200)
    elif command in ("browser.source", "browser.save"):
        api.check(database_before["name"] == "Synthetic Directory"
                  and database_before["source"] == before["source"] and database_before["rows"] == before["rows"])
    mobile = (params.get("device", "touch") == "touch" if command == "browser.focus"
              else command == "browser.mobile" or params.get("width", 1280) < 768)
    traffic = Traffic(api, command, before, params)
    state = {"cookies": [], "origins": [{"origin": api.ORIGIN, "localStorage": [{"name": "token", "value": token}]}]}
    async with async_playwright() as playwright:
        chromium = await playwright.chromium.launch(headless=True, args=["--disable-background-networking"])
        try:
            context = await chromium.new_context(storage_state=state, service_workers="block",
                                                 viewport={"width": params.get("width", 390 if mobile else 1280),
                                                           "height": params.get("height", 844)},
                                                 is_mobile=mobile, has_touch=mobile)
            context.set_default_timeout(6000)
            await context.route("**/*", traffic.route)
            page = await context.new_page()
            if numbered:
                api.event("context", viewport=page.viewport_size,
                          touch=await page.evaluate("navigator.maxTouchPoints > 0"))
            page.on("response", traffic.response)
            page.on("pageerror", lambda error: api.event("error", failure="page-error"))
            page.on("requestfailed", traffic.failed)
            try:
                if numbered:
                    if __name__ != "__main__":
                        from .interaction import Session as driver
                    else:
                        driver = Session
                    await driver(page, traffic, token, database_before).run()
                    vector = {}
                else:
                    vector = await exercise(page, traffic)
                await wait_for(api, "complete", page.wait_for_load_state("networkidle"))
                vector["responses"] = await traffic.results()
            except Exception as error:
                # Keep the partial trace, never Playwright messages, headers or body text.
                api.event("error", failure=type(error).__name__)
                await asyncio.gather(traffic.record_controls(), *traffic.body_tasks, return_exceptions=True)
                return dict(failure=type(error).__name__, trace=traffic.seen,
                            vector=dict(blocked=traffic.blocked, put=traffic.put))
            await context.close()
            if numbered:
                await traffic.finish_bodies()
                api.check(not traffic.blocked)
                api.event("closed")
        finally:
            traffic.release.set()
            await chromium.close()
    if numbered:
        if before:
            api.configs(token)
        api.database()
        if command == "browser.entry":
            api.redact_entry()
        return dict(vector=api.project_capture(api.ACTIVE.entries, params), trace=traffic.seen)
    vector.update(blocked=traffic.blocked, put=traffic.put, before=before,
                  after=api.configs(token) if before else None, db_before=database_before, db_after=api.database())
    return dict(vector=vector, trace=traffic.seen)


if __name__ == "__main__":
    print(json.dumps(sys.modules[__name__].execute(sys.argv[1], sys.argv[2], browser), allow_nan=False))
