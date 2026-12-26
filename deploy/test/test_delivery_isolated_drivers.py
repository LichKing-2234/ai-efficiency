"""Run the real hold/release adapter against in-process inert routes only."""
import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_delivery_isolated as unit
from test_delivery_isolated_catalog import SITE
from test_delivery_isolated_observations import RecheckingStream, config_response, fixture_reply, state
from delivery.common import canonical, fingerprint
from isolated import browser, interaction, probe, scenarios


class Drivers(unit.Offline, unittest.IsolatedAsyncioTestCase):
    async def test_native_tab_and_text_do_not_call_focus_click_or_fill(self):
        for n in (28, 213, 214, 215, 216):
            with self.subTest(n=n):
                name, params = scenarios.recipe(n)
                page = Mock()
                page.keyboard.press = AsyncMock()
                page.keyboard.type = AsyncMock()
                page.wait_for_function = AsyncMock()
                session = interaction.Session(page, browser.Traffic(probe, name, {}, params), None, {})
                session.trigger.evaluate = AsyncMock(side_effect=[False, True])
                session.trigger.click = AsyncMock()
                session.trigger.focus = AsyncMock()
                session.search.fill = AsyncMock()
                await session.perform("focus")
                self.assertEqual([c.args for c in page.keyboard.press.await_args_list], [("Tab",), ("Tab",)])
                if n in (214, 216, 28):
                    await session.type_search("test-value")
                    page.keyboard.type.assert_awaited_once_with("test-value")
                session.trigger.focus.assert_not_called()
                session.trigger.click.assert_not_called()
                session.search.fill.assert_not_called()

    async def test_observe_closed_panel_uses_only_native_input_and_never_repeats(self):
        from test_delivery_isolated_business import inspection_stream
        missing = {"before-open": 0, "opened": 1, "advanced": 2, "returned": 3, "closed": 4}
        conflicts = {"body": 0, "scroll": 2, "centre": 4, "disabled-conflict": 0, "filter-null": 0,
                     "missing-selection": 1, "wrong-owner-text": 3, **missing}
        for issue in ("normal", "filtered", "disabled", "held", "focus", "selection", "untrusted", "outbound",
                      "alias", "pager", *conflicts):
            with self.subTest(issue=issue):
                s, frames = inspection_stream(48)
                start = frames["release-2"]
                panels = [row for row in s.rows if row["event"] == "panel"]
                inputs, previous = [], panels[0]["origin"]
                for event in panels:
                    inputs.append([{k: v for k, v in r.items() if k not in ("event", "us", "seq")}
                                   for r in s.rows[previous:event["seq"]-1]])
                    previous = event["seq"]
                if issue == "untrusted":
                    inputs[0][0]["trusted"] = False
                elif issue == "alias":
                    inputs[-1][0]["node"] = inputs[0][0]["node"]
                elif issue == "filtered":
                    start["signals"]["panel"]["filter"] = "existing"
                elif issue in ("disabled", "disabled-conflict"):
                    start["signals"]["approver"][1] = False
                    if issue == "disabled":
                        start["boxes"][0][1] = True
                elif issue == "filter-null":
                    start["signals"]["panel"]["filter"] = None
                elif issue == "missing-selection":
                    panels[0]["state"]["surfaces"][1][3] = "true"
                elif issue == "wrong-owner-text":
                    panels[2]["state"]["selected"] = ""
                elif issue == "selection":
                    panels[0]["state"]["signals"]["panel"]["prefix"] = True
                elif issue == "focus":
                    panels[0]["state"]["signals"]["panel"]["focus"] = "other"
                elif issue == "body":
                    start["focused"] = interaction.TRIGGER
                elif issue in ("pager", "scroll"):
                    panels[int(issue == "scroll")]["state"]["focused_next"] = True
                elif issue == "centre":
                    panels[-1]["state"]["surfaces"][0][2] = False
                elif issue in missing:
                    index = missing[issue]
                    frame = panels[index-1]["state"] if index else start
                    frame["signals"]["active"] = interaction.PICKER+"option-absent"
                page = Mock(wait_for_function=AsyncMock(), evaluate=AsyncMock(side_effect=[e["state"] for e in panels]))
                page.mouse.move, page.mouse.click, page.mouse.wheel = AsyncMock(), AsyncMock(), AsyncMock()
                page.keyboard.press = AsyncMock()
                with tempfile.TemporaryFile() as raw, patch.multiple(
                        probe, PREPARED=True, ACTIVE=probe.Capture(raw, s.probe), CATALOG=s.cat):
                    traffic = browser.Traffic(probe, s.probe, s.db, s.p)
                    traffic.controls = Mock(evaluate=AsyncMock(side_effect=inputs))
                    session = interaction.Session(page, traffic, None, s.db)
                    probe.event("state", point="release-2", state=start)
                    if issue == "outbound":
                        route = Mock(abort=AsyncMock(), continue_=AsyncMock(), fetch=AsyncMock())
                        async def unexpected(*args):
                            await traffic.route(route)
                        page.mouse.click.side_effect = unexpected
                    if issue in conflicts:
                        with self.assertRaises(RuntimeError):
                            await session.inspect(2, start)
                        # Retain the contradiction, then stop before any further input.
                        count = conflicts[issue]
                        self.assertEqual(probe.ACTIVE.entries[-1]["state"], panels[count-1]["state"] if count else start)
                        self.assertEqual(page.mouse.click.await_count, int(count > 0))
                        self.assertEqual(page.mouse.wheel.await_count, min(2, max(count-1, 0)))
                        self.assertEqual(page.keyboard.press.await_count, int(count == 4))
                    elif issue == "alias":
                        with self.assertRaises(RuntimeError):
                            await session.inspect(2, start)
                        page.keyboard.press.assert_awaited_once_with("Escape")
                        # The contradictory input itself survives, the operation gets no closing frame.
                        last = probe.ACTIVE.entries[-1]
                        self.assertEqual((last["event"], last["tag"], last["node"]),
                                         ("dom", "INPUT", inputs[0][0]["node"]))
                    elif issue in ("selection", "focus", "pager", "untrusted", "outbound"):
                        with self.assertRaises(RuntimeError):
                            await session.inspect(2, start)
                        self.assertEqual(page.mouse.click.await_count, 1)
                        self.assertEqual(probe.ACTIVE.entries[-1]["operation"], "open")
                        page.mouse.wheel.assert_not_called()
                        page.keyboard.press.assert_not_called()
                        if issue == "outbound":
                            route.abort.assert_awaited_once()
                            route.fetch.assert_not_called()
                            route.continue_.assert_not_called()
                    else:
                        await session.inspect(0 if issue == "held" else 2, start)
                        if issue == "normal":
                            page.mouse.click.assert_awaited_once_with(90, 36)
                            self.assertEqual([c.args for c in page.mouse.wheel.await_args_list], [(0, 40), (0, -40)])
                            page.keyboard.press.assert_awaited_once_with("Escape")
                            self.assertEqual([r["operation"] for r in probe.ACTIVE.entries if r["event"] == "panel"],
                                             ["open", "advance", "back", "close"])
                        else:
                            page.mouse.click.assert_not_called()
                            page.keyboard.press.assert_not_called()
                            page.mouse.wheel.assert_not_called()
                    self.assertFalse(traffic.inspecting)
                    self.assertFalse(any(r["event"] == "service" for r in probe.ACTIVE.entries))

    async def test_held_generations_only_signal_after_body_receipt(self):
        for n in (13, 20, 23, 31, 49, 69, 209):
            with self.subTest(number=n):
                await self.drive(n)

    async def test_only_the_current_app_failure_can_recheck_its_source(self):
        for issue in ("normal", "in-flight", "once", "frame", "controller", "old", "outside", "source",
                      "department", "redirect", "query", "retry", "extra", "observation", "changed", "write",
                      "early", "malformed", "mixed", "incomplete", "expired"):
            with self.subTest(issue=issue), tempfile.TemporaryFile() as raw:
                s = RecheckingStream(209)
                cursor = s.row("source-read")
                capture = probe.Capture(raw, s.probe)
                capture.entries = s.rows[:cursor["request"]-1]
                capture.seq = len(capture.entries)
                frame = Mock(url=probe.ORIGIN+interaction.SETTINGS)
                t = browser.Traffic(probe, s.probe, s.db, s.p)
                t.approval_frame, t.inspecting = frame, True
                t.window.active, t.window.source = True, s.db["source"]
                t.window.count = len(s.holds)
                t.release_index = cursor["index"]
                parent = cursor["parent"]
                t.controlled.add(parent)
                t.ids.update({Mock(frame=frame): rid for rid in (cursor["document"], parent)})
                t.window.done[t.release_index].set()
                t.reading[parent] = asyncio.get_running_loop().create_future()
                t.reading[parent].set_result(True)
                req = Mock(method="GET", url=probe.ORIGIN+probe.CONFIGS, frame=frame,
                           resource_type="xhr", post_data=None, redirected_from=None)
                if issue == "frame":
                    req.frame = Mock(url=frame.url)
                elif issue == "controller":
                    req.resource_type = "document"
                elif issue == "old":
                    t.release_index = 0  # Same department, different generation.
                elif issue == "outside":
                    t.release_index = None
                elif issue == "early":
                    t.inspecting = False
                    t.release_index = None
                elif issue == "source":
                    t.window.source += 1
                elif issue == "department":
                    capture.entries[parent-1]["query"] = "source_id=10"
                elif issue == "redirect":
                    req.redirected_from = Mock()
                elif issue == "query":
                    req.url += "?retry=1"
                elif issue == "retry":
                    t.recheck = 1
                elif issue == "extra":
                    req.url = probe.ORIGIN+probe.candidates(t.window.source, cursor["department"])
                elif issue == "observation":
                    capture.entries.append(dict(event="dom", input_type="wheel"))
                elif issue == "write":
                    req.method = "PUT"
                elif issue in ("in-flight", "incomplete", "expired"):
                    receipt = capture.entries[-2:]
                    self.assertEqual([r["event"] for r in receipt], ["body", "delivery"])
                    capture.entries = capture.entries[:-2]
                    capture.seq -= 2
                    t.window.done[t.release_index].clear()

                    async def received():
                        if issue == "incomplete":
                            return False
                        for r in receipt:
                            probe.event(r["event"], **{k: v for k, v in r.items() if k not in ("event", "seq", "us")})
                        t.window.done[t.release_index].set()
                        if issue == "expired":
                            t.release_index = None
                        return True
                    t.reading[parent] = asyncio.create_task(received())
                config = config_response(s.data(switch=issue == "changed"))
                if issue == "mixed":
                    config["data"]["items"][0]["directory_source_id"] += 1
                data = b"{" if issue == "malformed" else canonical(config)
                response = Mock(request=req, status=200, url=req.url, body=AsyncMock(return_value=data))
                route = Mock(request=req, abort=AsyncMock(), continue_=AsyncMock(),
                             fetch=AsyncMock(return_value=response), fulfill=AsyncMock(side_effect=t.response))
                with patch.multiple(probe, PREPARED=True, CATALOG=s.cat, ACTIVE=capture):
                    await t.route(route)
                    await t.finish_bodies()
                    if issue == "once":
                        await t.route(route)
                route.continue_.assert_not_called()
                if issue in ("normal", "in-flight", "once", "changed", "malformed", "mixed"):
                    route.fetch.assert_awaited_once_with(max_redirects=0, max_retries=0, timeout=6000)
                    self.assertEqual([e["index"] for e in capture.entries if e["event"] == "source-read"],
                                     [cursor["index"]])
                else:
                    route.fetch.assert_not_called()
                if issue in ("normal", "in-flight", "once"):
                    route.fulfill.assert_awaited_once_with(response=response)
                    self.assertEqual([e["event"] for e in capture.entries if e.get("request") == t.recheck],
                                     ["source-read", "source-upstream", "response", "body"])
                else:
                    route.fulfill.assert_not_called()
                if issue in ("normal", "in-flight"):
                    route.abort.assert_not_called()
                else:
                    route.abort.assert_awaited_once()
                    self.assertTrue(t.blocked)
                if issue == "extra":
                    self.assertEqual(t.blocked, ["extra-candidate"])
                if issue == "in-flight":
                    self.assertEqual([e["seq"] for e in capture.entries], list(range(1, capture.seq+1)))
                    self.assertEqual([e["event"] for e in capture.entries[t.recheck-1:t.recheck+3]],
                                     ["service", "body", "delivery", "source-read"])

    async def test_optional_app_read_inside_the_release_loop(self):
        for n in (32, 38, 47, 209):
            with self.subTest(n=n):
                await self.drive(n, app_read=True)

    async def drive(self, n, *, app_read=False):
        command, params = scenarios.recipe(n, fingerprint(n))
        cat = probe.Directory(SITE)
        db = cat.expected([10, 11], [1, 2, 3, 4, 5])
        page = Mock(evaluate=AsyncMock(side_effect=lambda _: state(params)), wait_for_load_state=AsyncMock())
        page.evaluate_handle = AsyncMock(return_value=Mock(evaluate=AsyncMock(side_effect=lambda *_: state(params))))
        traffic = browser.Traffic(probe, command, db, params)
        tasks, deliveries = [], []
        latest = len(params["order"])-1

        async def application_read():
            req = Mock(method="GET", url=probe.ORIGIN+probe.CONFIGS, frame=page.main_frame, resource_type="xhr",
                       post_data=None, redirected_from=None)
            reply = Mock(url=req.url, request=req, status=200,
                         body=AsyncMock(return_value=canonical(config_response(db))))
            route = Mock(request=req, fetch=AsyncMock(return_value=reply), abort=AsyncMock(),
                         fulfill=AsyncMock(side_effect=traffic.response))
            await traffic.route(route)
            route.abort.assert_not_called()
            route.fetch.assert_awaited_once_with(max_redirects=0, max_retries=0, timeout=6000)
            route.fulfill.assert_awaited_once_with(response=reply)

        def request(path):
            req = Mock(method="GET", url=probe.ORIGIN + path, frame=page.main_frame)
            data = canonical(fixture_reply(path, cat, db))
            response = Mock(url=req.url, request=req, status=200, body=AsyncMock(return_value=data))

            async def sent(**kwargs):
                self.assertFalse(traffic.window.done[traffic.window.pending[traffic.ids[req]]].is_set())
                if "response" in kwargs:
                    self.assertIs(kwargs["response"], response)
                    reply = response
                else:
                    reply = Mock(url=req.url, request=req, status=kwargs["status"],
                                 body=AsyncMock(return_value=kwargs["body"]))
                index = traffic.window.pending[traffic.ids[req]]
                traffic.response(reply)
                deliveries.append(reply)
                if app_read and index == latest and reply.status == 503:
                    await application_read()

            route = Mock(request=req, fetch=AsyncMock(return_value=response), fulfill=AsyncMock(side_effect=sent))
            tasks.append(asyncio.create_task(traffic.route(route)))
            return route

        with tempfile.TemporaryFile() as raw, patch.multiple(
                probe, PREPARED=True, ACTIVE=probe.Capture(raw, command), CATALOG=cat), patch.object(
                probe.http.client, "HTTPConnection") as http:
            sample = fixture_reply(probe.candidates(10, cat.other), cat, db)
            http.return_value.getresponse.return_value = Mock(status=200, read=Mock(return_value=canonical(sample)))
            session = interaction.Session(page, traffic, None, db)
            if app_read:
                page.main_frame.url = probe.ORIGIN+interaction.SETTINGS
                page.evaluate.side_effect = lambda _: state(params, label=cat.path((3, 4, 3)[latest]))
                document = Mock(method="GET", url=page.main_frame.url, frame=page.main_frame)
                await traffic.route(Mock(request=document, continue_=AsyncMock()))
                traffic.response(Mock(request=document, status=200, url=document.url, body=AsyncMock(return_value=b"doc")))
            session.browse = AsyncMock()

            async def select(rank, *, held):
                self.assertTrue(held)
                return request(probe.candidates(10, cat.dept(rank)))

            session.choose = AsyncMock(side_effect=select)
            session.next.click = AsyncMock(side_effect=lambda: request(probe.lookup(page=3 if n == 23 else 2)))
            session.search.fill = AsyncMock(side_effect=lambda value: request(probe.lookup(value)))
            await session.control("hold")
            for i in range(len(params["order"])):
                await session.control("issue-" + str(i))
            self.assertFalse(deliveries)
            self.assertTrue(all(r.is_set() for r in traffic.window.ready))
            await session.control("deliver")
            await asyncio.gather(*tasks)
            await traffic.finish_bodies()
            self.assertFalse(traffic.window.active)
            self.assertEqual(len(deliveries), len(params["order"]))
            self.assertEqual(http.call_count, params["variants"].count("diagnostic"))
            records = probe.ACTIVE.entries
            reads = [r for r in records if r["event"] == "source-read"]
            self.assertEqual(len(reads), int(app_read))
            if reads:
                cursor = reads[0]
                self.assertEqual(cursor["index"], latest)
                self.assertEqual(cursor["position"], params["order"].index(latest)+1)
                self.assertEqual(cursor["parent"], traffic.ids[deliveries[cursor["position"]-1].request])
                self.assertEqual(cursor["document"], traffic.ids[document])
                self.assertEqual([e["event"] for e in records if e.get("request") == cursor["request"]],
                                 ["source-read", "source-upstream", "response", "body"])
            self.assertEqual([r["index"] for r in records if r["event"] == "delivery"], params["order"])
            for index, reply in zip(params["order"], deliveries):
                variant = params["variants"][index]
                rid = traffic.ids[reply.request]
                chain = [r for r in records if r.get("request") == rid]
                self.assertEqual([r["event"] for r in chain], [
                    "upstream", *(["alter"] if variant != "real" else []), "release", "response",
                    *(["error"] if variant == "error" else []), "body", "delivery"])
                self.assertFalse(chain[-1]["failed"])
                self.assertEqual(chain[-2]["sha"], probe.checksum(await reply.body()))
                self.assertEqual(reply.status, 503 if variant == "error" else 200)
                if variant in ("ok", "diagnostic"):
                    self.assertIn(cat.marker(n, index+1), chain[-2]["body"])
                elif variant == "real":
                    self.assertEqual(chain[0]["body"], chain[-2]["body"])

    def test_network_interruption_never_releases_an_error_generation(self):
        _, params = scenarios.recipe(23)
        window = browser.Window(probe, params)
        window.pending[7] = 0
        window.acknowledge(7, True)
        self.assertFalse(window.done[0].is_set())
        window.acknowledge(7, False)
        self.assertFalse(window.done[0].is_set())
