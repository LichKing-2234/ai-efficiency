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


def input_node(nodes, event):
    """One observed element has one tag for the lifetime of this document's WeakMap."""
    if __name__ == "__main__":
        matches = target_matches
    else:
        from .interaction import target_matches as matches
    node, tag = event.get("node"), event.get("tag")
    return (type(node) is int and node > 0 and type(tag) is str and bool(tag.strip())
            and matches(event.get("target"), tag, event.get("next"))
            and matches(event.get("related"), event.get("related_tag"))
            and nodes.setdefault(node, tag) == tag)


def current_config(api, reply, before):
    """The app's own read must be for the exact source and unchanged synthetic rows."""
    try:
        items = reply["data"]["items"]
        return (reply["code"] == 200 and type(items) is list and all(
            api.encode(row["directory_source_id"]) == api.encode(before["source"]) for row in items)
            and api.encode(api.config_data(reply)) == api.encode({k: before[k] for k in ("source", "rows")}))
    except (TypeError, KeyError, ValueError, AttributeError):
        return False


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
                          ...(e.type === 'pointerdown' || e.type === 'wheel' ? {x: e.clientX, y: e.clientY} : {}),
                          ...(e.type === 'wheel' ? {delta:e.deltaY, mode:e.deltaMode} : {}),
                          next: !!e.target.closest?.('.btn-next')})
        }
        for (const type of ['focusin', 'focusout', 'pointerdown', 'touchstart', 'keydown', 'click', 'input'])
            document.addEventListener(type, observe, {capture: true, passive: true})
        if (detailed) document.addEventListener('wheel',observe,{capture:true,passive:true})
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
        self.linking = None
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
            if failed == (index == self.params["abort"]) and rid != self.linking:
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
        self.input_nodes = {}
        self.saving = False
        self.inspecting = False
        self.candidate_query = self.release_index = self.approval_frame = None
        self.recheck = None
        self.reading = {}
        self.pre_save = None
        self.source_ready = asyncio.Event()
        self.hold_source = False
        self.held, self.release = asyncio.Event(), asyncio.Event()

    async def block(self, route, label, reason=None):
        self.blocked.append(label)
        self.aborted[route.request] = self.api.event("error", reason=reason or label)
        return await route.abort()

    def source_request(self, req):
        if __name__ == "__main__":
            origin, settings = recheck_origin, SETTINGS
        else:
            from .interaction import recheck_origin as origin, SETTINGS as settings
        if (self.release_index is None or self.recheck is not None or self.blocked or not self.window
                or req.method != "GET" or req.url != ORIGIN+self.api.CONFIGS or req.post_data is not None
                or req.redirected_from is not None or req.resource_type not in ("xhr", "fetch")
                or req.frame is not self.approval_frame or req.frame.url != ORIGIN+settings
                or self.window.source != self.before["source"]):
            return None
        cursor = origin(self.api.ACTIVE.entries, self.params, self.api.CATALOG, self.window.source)
        if (not cursor or self.release_index != cursor["index"] or cursor["parent"] not in self.controlled
                or cursor["parent"] not in self.reading or not self.window.active):
            return None
        # The document, failed operation and app recheck must share the same page frame.
        owners = {cursor["document"], cursor["parent"]}
        observed = [r for r, rid in self.ids.items() if rid in owners]
        if len(observed) != 2 or any(r.frame is not req.frame for r in observed):
            return None
        return dict(cursor, resource=req.resource_type)

    async def forward_source(self, route, rid, cursor):
        # A browser callback may be scheduled before save_body finishes. Join only that
        # receipt. The service event keeps its real position, even in an incomplete prefix.
        self.recheck = rid
        parent, index = cursor["parent"], cursor["index"]
        # When the read has already arrived, finish linking that exact receipt
        # before advancing the existing done cursor. Never await the source
        # response here or hold the cursor open for a hypothetical request.
        self.window.linking = parent
        try:
            if (not await self.reading[parent] or self.blocked or self.release_index != index
                    or not any(r["event"] == "delivery" and r["request"] == parent and r["index"] == index
                               and r["failed"] is False for r in self.api.ACTIVE.entries[cursor["release"]:])):
                return await self.block(route, "unknown-failure-source")
            self.api.event("source-read", request=rid, **cursor)
            self.window.done[index].set()
            response = await fetch_once(self.api, route, rid)
            data = await response.body()
            self.api.event("source-upstream", request=rid, status=response.status,
                           **self.api.body_fact(self.api.CONFIGS, data))
            try:
                reply = json.loads(data)
            except (ValueError, RecursionError):
                return await self.block(route, "invalid-failure-source")
            if response.status != 200 or not current_config(self.api, reply, self.before):
                return await self.block(route, "changed-failure-source")
            return await route.fulfill(response=response)
        except Exception:
            self.blocked.append("incomplete-failure-source")
            raise

    async def route(self, route):
        req = route.request
        recheck = self.source_request(req) if self.inspecting else None
        if self.inspecting and not recheck:
            extra = (req.method == "GET" and type(req.url) is str
                     and req.url.split("?")[0] == ORIGIN+self.api.CANDIDATES)
            return await self.block(route, "extra-candidate" if extra else "observation-request")
        url = urlsplit(req.url)
        params = parse_qs(url.query, keep_blank_values=self.command == "browser.cold")
        path = url.path
        if url.scheme + "://" + url.netloc != ORIGIN:
            return await self.block(route, "non-local", "blocked-non-local")
        if not application_path(path):
            return await self.block(route, "non-application", "blocked-non-application")
        if ("number" in self.params and self.params.get("race") == "candidate"
                and path == self.api.CANDIDATES and req.method == "GET"):
            if (not self.window.matches(path, req.method) or self.candidate_query is None
                    or parse_qs(url.query, keep_blank_values=True) != self.candidate_query):
                return await self.block(route, "extra-candidate")
            self.candidate_query = None  # Reserve this issue before awaiting its upstream.
        if (path == self.api.CONFIGS and self.params.get("race") == "candidate"
                and "number" in self.params and self.window.count == len(self.window.ready) and not recheck):
            # A check for selection precedes the corresponding candidate GET.
            # There is no further selection between the final issue and deliver.
            return await self.block(route, "unattributed-source")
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
            if recheck:
                return await self.forward_source(route, rid, recheck)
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
            self.reading[rid] = asyncio.create_task(self.save_body(response, path, rid))
            self.body_tasks.append(self.reading[rid])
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
            # Flush the whole original batch before stopping on a conflicting identity.
            if "number" in self.params:
                self.api.check(all(input_node(self.input_nodes, r) for r in rows))


SNAPSHOT = """() => {
        const id = name => document.querySelector('[data-testid="' + name + '"]')
        const text = name => id(name)?.textContent?.trim() ?? null
        const fields = selector => [...document.querySelectorAll(selector)]
            .filter(e => e.getClientRects().length).map(e => e.textContent.trim()).slice(0, 25)
        const shown = e => !!e.getClientRects().length && e.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})
        const disabled = e => !!e.disabled || e.matches(':disabled,[aria-disabled=true],.is-disabled') ||
            !!e.querySelector('input:disabled, [role=combobox][aria-disabled=true]')
        const read = e => [e.dataset.testid ?? null, shown(e), e.textContent.trim()]
        const menu = id('admin-department-picker-menu')
        const lists = [...(menu?.querySelectorAll('[role=listbox]') ?? [])]
        const list = lists[0]
        const owner = list?.closest('[data-testid]')
        const notices = [...(menu?.querySelectorAll('[data-testid], [role=status], [role=alert], [aria-busy], [role=listbox] > p') ?? [])]
            .filter(e => !e.matches('[role=option]'))
        const combo = menu?.querySelector('input[role=combobox]')
        const approver = id('quota-reset-approver-select')
        const next = approver?.nextElementSibling
        const inputs = approver ? [...approver.querySelectorAll('input[role=combobox]')] : []
        const chooser = inputs.length === 1 ? inputs[0] : null
        const panelId = chooser?.getAttribute('aria-controls')
        const popup = panelId ? document.getElementById(panelId) : null
        const owned = !!popup && popup.getAttribute('role') === 'listbox' &&
            approver.contains(popup) && document.querySelectorAll('#'+CSS.escape(panelId)).length===1
        const members = [...document.querySelectorAll('[data-testid^=quota-reset-approver-option-]')]
        const selection = approver?.querySelector('.el-select__selection')
        let scroller = null
        if (owned) {
            for (let p=popup; p && p!==approver; p=p.parentElement) {
                if (['auto','scroll','overlay'].includes(getComputedStyle(p).overflowY)) {
                    scroller=p
                    break
                }
            }
        }
        const alerts = [...document.querySelectorAll('[role=alert]')]
        const diagnostic = id('quota-reset-unmatched-representatives')
        const following = next && !next.matches('[role=alert]') && next !== diagnostic &&
            !next.querySelector('input, textarea, button, [role=alert]') ? next : null
        const hints = [...notices, ...alerts, ...[diagnostic,following].filter(Boolean)]
        const details = []
        const surfaces = []
        const positions = new Map()
        const options = [...document.querySelectorAll('[data-testid^=admin-department-picker-option-], [data-testid=admin-department-picker-all]')]
        const ordinals = new Map(options.map((e,i) => [e,i]))
        // Keep the clipping ancestors in inner-to-outer order. Only the
        // measured list can supply scroll travel, never a page-wide guess.
        const ports = new Map()
        const clips = e => {
            const chain = []
            for (let p=e.parentElement; p && p!==document.documentElement; p=p.parentElement) {
                if (!ports.has(p)) {
                    const {overflowX:ox, overflowY:oy} = getComputedStyle(p)
                    const {left,top} = p.getBoundingClientRect()
                    const kind = p===list ? 'list' : p===scroller ? 'panel' : 'clip'
                    ports.set(p, kind==='clip' && ox==='visible' && oy==='visible' ? null :
                        [kind, String(left+p.clientLeft), String(top+p.clientTop),
                         p.clientWidth, p.clientHeight, ox, oy,
                         kind==='clip' ? null : [p.scrollLeft,p.scrollTop,p.scrollWidth,p.scrollHeight]])
                }
                if (ports.get(p)) chain.push(ports.get(p))
            }
            return chain
        }
        const owns = (e,x,y) => e.contains(document.elementFromPoint(x,y))
        // The surface and the optional safe point describe the same bounds
        // in this read. Do not round the surface to the input coordinate.
        const bounds = new Map()
        const measure = e => {
            if (!bounds.has(e)) bounds.set(e,e.getBoundingClientRect())
            return bounds.get(e)
        }
        const middle = r => [(r.left+r.right)/2,(r.top+r.bottom)/2]
        // A missed centre does not decide whether any fragment is exposed.
        // Sample the clipped portion without scrolling, clicking or focusing.
        const fragments = (e,box,chain) => {
            let {left:l,top:t,right:r,bottom:b} = box
            r = Math.min(innerWidth,r)
            b = Math.min(innerHeight,b)
            l = Math.max(l,0)
            t = Math.max(t,0)
            for (const [,sx,sy,width,height,ox,oy] of chain) {
                const x=Number(sx), y=Number(sy)
                if (ox!=='visible') { l=Math.max(l,x); r=Math.min(r,x+width) }
                if (oy!=='visible') { t=Math.max(t,y); b=Math.min(b,y+height) }
            }
            if (r<=l || b<=t) return []
            return [1,3].flatMap(i => [1,3].map(j => owns(e,l+(r-l)*i/4,t+(b-t)*j/4)))
        }
        const named = [...document.querySelectorAll('[data-testid^=admin-department-picker], [data-testid^=quota-reset-approver], [data-testid=quota-reset-save-approvers], [data-testid=quota-reset-unmatched-representatives], [data-testid=quota-reset-department-select], [data-testid=admin-department-picker-pagination] .btn-next')]
        const boxes = [...new Set([...named,...hints])].filter(e => e.getClientRects().length).map((e, index) => {
                positions.set(e, index)
                const box = measure(e)
                const {left:x,top:y,right,bottom,width,height} = box
                const id = e.classList.contains('btn-next') ? 'next' : e.dataset.testid ?? 'notice-'+hints.indexOf(e)
                const hit = owns(e,...middle(box))
                const visible = shown(e)
                const title = e.hasAttribute('title') ? e : e.querySelector('[title]')
                // JSON evidence uses integers. Round outwards so fractional
                // overflow cannot disappear at either viewport edge.
                const left = Math.floor(x), top = Math.floor(y)
                const rect = [left, top, width ? Math.ceil(right)-left : 0, height ? Math.ceil(bottom)-top : 0]
                const chain = clips(e)
                const samples = fragments(e,box,chain)
                const edges = [x,y,right,bottom].map(String)
                details.push([id, e.getAttribute('role'), e.getAttribute('title'), title?.getAttribute('title') ?? null,
                              e.getAttribute('aria-expanded'), e.clientWidth, e.scrollWidth, e.clientHeight, e.scrollHeight,
                              [ordinals.get(e) ?? null,chain,samples,edges]])
                surfaces.push([id,visible ? 'visible' : 'hidden',hit,e.getAttribute('aria-selected')])
                return [id, disabled(e), ...rect]
            })
        if (scroller && !ports.has(scroller)) clips(popup.firstElementChild ?? popup)
        const centre = e => {
            if (!e || !shown(e)) return null
            const box = measure(e)
            const {width,height} = box
            const [a,b] = middle(box).map(Math.floor)
            const on = document.elementFromPoint(a,b)
            return width>0 && height>0 && e.contains(on) &&
                (e === scroller || (on.closest('.el-select__wrapper') && !on.closest('[role=option],button,.el-select__clear')))
                ? [a,b] : null
        }
        const focus = document.activeElement
        // Only the elements of this read, in document order. Preserve
        // the entire (possibly anonymous) path to the nearest name.
        const listRefs = () => {
            const refs = [menu,list,owner,approver,owned ? popup : null,
                          ...positions.keys(),...options,...members,...hints]
            const nodes = new Set([...refs.filter(Boolean),...lists])
            const messages = new Set(notices), warnings = new Set(alerts)
            for (let e=list; e && e!==owner; e=e.parentElement) nodes.add(e)
            const order = [...nodes].sort((a,b) => a===b ? 0 : a.compareDocumentPosition(b)&4 ? -1 : 1)
            const index = new Map(order.map((e,i) => [e,i+1]))
            return [refs.map(e => index.get(e) || 0), order.map(e => {
                let p=e.parentElement
                while (p && !index.has(p)) p=p.parentElement
                return [(index.get(p)||0) * (p===e.parentElement ? 1 : -1),
                        +e.hasAttribute('data-testid') + 2*e.matches('[role=listbox]') +
                        4*messages.has(e) + 8*warnings.has(e)]
            }), lists.map(e => index.get(e))]
        }
        const panel = !approver ? null : {
            point:centre(approver), wheel:centre(scroller), prefix:!!approver.querySelector('.el-select__prefix'),
            id: panelId || null, owned, expanded:chooser?.getAttribute('aria-expanded') ?? null,
            filter:chooser?.value ?? null, selection:selection?.textContent.trim() ?? null,
            selected:members.filter(e => e.getAttribute('aria-selected')==='true').map(e=>e.dataset.testid),
            focus:chooser && focus===chooser ? 'input' : focus===document.body ? 'body' :
                approver.contains(focus) ? 'inside' : 'other',
            port:ports.get(scroller) ?? null, rows:members.map(e=>owned && popup.contains(e))
        }
        return {
            signals: {
                watch:null, details, page_ms:Date.now(), x:scrollX, y:scrollY,
                list:list ? [list.scrollLeft, list.scrollTop, list.clientWidth, list.scrollWidth,
                    list.clientHeight, list.scrollHeight, list.getAttribute('role')] : null,
                list_owner:list ? [owner?.dataset.testid ?? null, list.tagName] : null,
                list_refs:list ? listRefs() : null,
                list_focus:!!list && focus === list,
                active:document.getElementById(combo?.getAttribute('aria-activedescendant') ?? '')?.dataset.testid ?? null,
                options:options.map(read),
                panel, members:members.map(e => [...read(e), positions.get(e) ?? null]),
                empty:notices.flatMap((e,i) => e.dataset.testid==='admin-department-picker-empty' ? [i] : []),
                messages:notices.map(read),
                message_nodes:notices.map(e => [e.tagName, e.parentElement === list]),
                loading:notices.flatMap((e, i) => e.parentElement === list && e.matches('p:not([data-testid])') ? [i] : []),
                hints:hints.map(e=>positions.get(e) ?? null),
                alerts:alerts.map(read), diagnostic:diagnostic ? read(diagnostic) : null,
                candidate_alert:next?.matches('[role=alert]') && next!==diagnostic ? alerts.indexOf(next) : null,
                approver:approver ? [shown(approver), !disabled(approver)] : null,
                following:following ? read(following) : null
            },
            focused: focus?.closest('[data-testid]')?.dataset.testid ?? null,
            focused_tag: focus?.tagName ?? null,
            focused_next: !!focus?.closest('.btn-next'),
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
    }"""


async def watch_directory(page):
    """Watch picker DOM commits in the existing sample intervals without polling or driving the UI."""
    return await page.evaluate_handle("""() => {
        const read = """ + SNAPSHOT + """
        const now = () => Math.round(performance.now()*1000)
        const picker = '[data-testid=admin-department-picker-menu]'
        const option = '[data-testid^=admin-department-picker-option-]'
        let slot=0, ordinal=0, changes=[], size=0, truncated=false, cut=null
        function record(cause, removed) {
            if (truncated) return
            const item = {ordinal:++ordinal, at:now(), cause, removed, state:read()}
            size += JSON.stringify(item).length
            if (size > 8*1024*1024) truncated=true
            else changes.push(item)
        }
        const near = e => e?.closest?.(picker) || e?.matches?.(picker) || e?.querySelector?.(picker)
        function collect(batch) {
            const removed=[]
            let relevant=false
            for (const change of batch) {
                const target=change.target.parentElement
                if (change.target.closest?.(picker) || target?.closest(picker) ||
                    [...change.removedNodes,...change.addedNodes].some(near)) relevant=true
                for (const node of change.removedNodes) {
                    if (node.matches?.(option)) removed.push(node.dataset.testid)
                    for (const row of node.querySelectorAll?.(option) ?? []) removed.push(row.dataset.testid)
                }
            }
            if (relevant || removed.length) record('mutation', removed)
        }
        const observer = new MutationObserver(collect)
        observer.observe(document, {subtree:true,childList:true,attributes:true,characterData:true})
        const scroll = e => { if (e.target===document || near(e.target)) record('scroll',[]) }
        document.addEventListener('scroll',scroll,{capture:true,passive:true})
        return final => {
            collect(observer.takeRecords())
            if (Number.isInteger(final)) {
                // A cursor, not a render wait or an extra prescribed view.
                cut=[final,ordinal,now()]
                return
            }
            const state = read()
            state.signals.watch={slot:slot++,cursor:ordinal,at:now(),changes,truncated,cut}
            cut=null
            changes=[]
            if (final) {
                observer.disconnect()
                document.removeEventListener('scroll',scroll,true)
            }
            return state
        }
    }""")


async def snapshot(page, api, name, *, emit=True, history=None):
    state = (await page.evaluate(SNAPSHOT) if history is None else
             await history.evaluate("(read,final) => read(final)", name == "deliver"))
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
