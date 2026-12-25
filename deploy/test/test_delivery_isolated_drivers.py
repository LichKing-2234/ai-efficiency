"""Run the real hold/release adapter against in-process inert routes only."""
import asyncio
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_delivery_isolated as unit
from test_delivery_isolated_catalog import SITE
from test_delivery_isolated_observations import fixture_reply, state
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

    async def test_held_generations_only_signal_after_body_receipt(self):
        for n in (13, 20, 23, 31, 49, 69, 209):
            with self.subTest(number=n):
                await self.drive(n)

    async def drive(self, n):
        command, params = scenarios.recipe(n, fingerprint(n))
        cat = probe.Directory(SITE)
        db = cat.expected([10, 11], [1, 2, 3, 4, 5])
        page = Mock(evaluate=AsyncMock(side_effect=lambda _: state(params)), wait_for_load_state=AsyncMock())
        traffic = browser.Traffic(probe, command, db, params)
        tasks, deliveries = [], []

        def request(path):
            req = Mock(method="GET", url=probe.ORIGIN + path)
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
                traffic.response(reply)
                deliveries.append(reply)

            route = Mock(request=req, fetch=AsyncMock(return_value=response), fulfill=AsyncMock(side_effect=sent))
            tasks.append(asyncio.create_task(traffic.route(route)))
            return route

        with tempfile.TemporaryFile() as raw, patch.multiple(
                probe, PREPARED=True, ACTIVE=probe.Capture(raw, command), CATALOG=cat), patch.object(
                probe.http.client, "HTTPConnection") as http:
            sample = fixture_reply(probe.candidates(10, cat.other), cat, db)
            http.return_value.getresponse.return_value = Mock(status=200, read=Mock(return_value=canonical(sample)))
            session = interaction.Session(page, traffic, None, db)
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
