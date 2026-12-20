"""Run against the local frontend with AE_E2E_BASE_URL and Playwright Chromium."""

import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

from e2e_role_test import BASE, do_dev_login, fulfill_json


class DepartmentPickerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        browser = playwright.chromium.launch()
        cls.addClassCleanup(browser.close)
        cls.page = browser.new_page(viewport={"width": 390, "height": 844}, locale="en-US")
        do_dev_login(cls.page)
        cls.page.clock.install()
        cls.page.route(
            "**/api/v1/admin/quota-reset/approver-configs",
            lambda route: fulfill_json(route, {"current_directory_source_id": 1, "items": []}),
        )
        cls.page.route(
            "**/api/v1/admin/quota-reset/notification-settings",
            lambda route: fulfill_json(route, {"enabled": False}),
        )

    def setUp(self):
        self.requests = []
        self.page.route("**/api/v1/admin/users/department-options**", self.departments)
        self.addCleanup(self.page.unroute, "**/api/v1/admin/users/department-options**")
        self.page.goto(f"{BASE}/settings?section=organization-login")
        self.trigger = self.page.get_by_test_id("admin-department-picker-trigger")
        self.trigger.click()
        self.search = self.page.get_by_test_id("admin-department-picker-search")
        self.next_page = self.page.get_by_role("button", name="Go to next page")
        expect(self.next_page).to_be_enabled()
        self.next_page.scroll_into_view_if_needed()
        expect(self.search).to_be_focused()

    def departments(self, route):
        params = parse_qs(urlparse(route.request.url).query)
        self.requests.append(params)
        page = int(params["page"][0])
        start = (page - 1) * 20
        items = [
            {"external_id": f"team-{i}", "name": f"Team {i}", "display_path": f"Example / Team {i}"}
            for i in range(start, min(start + 20, 21))
        ]
        fulfill_json(route, {"items": items, "page": page, "page_size": 20, "total": 21, "selected": None})

    def test_pressing_disabled_pager_preserves_debounced_search(self):
        self.page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=30))
        self.addCleanup(self.page.clock.resume)
        self.search.fill("Team")
        self.page.clock.run_for(90)
        expect(self.next_page).to_be_disabled()
        # The browser must hit the disabled button itself, without Playwright waiting for it to enable.
        box = self.next_page.bounding_box()
        self.page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        expect(self.search).to_be_focused()
        self.page.clock.run_for(209)
        self.assertEqual(len(self.requests), 1)
        self.page.clock.run_for(1)
        expect(self.next_page).to_be_enabled()
        self.assertEqual(self.requests, [
            {"page": ["1"], "page_size": ["20"]},
            {"q": ["Team"], "page": ["1"], "page_size": ["20"]},
        ])
        self.search.press("Escape")
        expect(self.trigger).to_be_focused()

    def test_tab_and_enter_page_without_dismissing_the_menu(self):
        self.search.press("Tab")
        # Chromium can add the scrollable listbox to the tab order.
        if self.page.evaluate("document.activeElement.getAttribute('role') === 'listbox'"):
            self.page.keyboard.press("Tab")
        expect(self.next_page).to_be_focused()
        self.page.keyboard.press("Enter")
        expect(self.page.get_by_test_id("admin-department-picker-option-team-20")).to_be_visible()
        expect(self.search).to_be_focused()
        self.assertEqual(self.requests[-1], {"page": ["2"], "page_size": ["20"]})
        self.page.get_by_test_id("quota-reset-approval-settings").locator("h3").click()
        expect(self.search).to_be_hidden()


if __name__ == "__main__":
    unittest.main()
