"""Offline recovery, restart, and filling a pre-update collection in Chromium."""
from __future__ import annotations

import os
import re
from tempfile import TemporaryDirectory
from time import monotonic

from playwright.sync_api import expect, sync_playwright

from tools.collections_check import HOME, PRODUCTS, ROOT, SEARCH, active, browser, check_json


def send(popup, action="state", **values):
    response = popup.evaluate("m => chrome.runtime.sendMessage(m)", dict(action=action, **values))
    assert response["ok"], response
    return response


def wait_state(popup, predicate):
    until = monotonic() + 40
    while True:
        state = send(popup)
        if predicate(state):
            return state
        assert monotonic() < until, state
        popup.wait_for_timeout(80)


def main():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    with TemporaryDirectory() as profile, sync_playwright() as pw:
        with browser(pw, profile) as (popup, open_at, visits):
            open_at(SEARCH)
            popup_url = popup.url
            first = send(popup, "import", rows=[
                {"sku": sku, "composition": f"Aqua, Glycerin, Пример {sku}"} for sku in PRODUCTS[:3]
            ])["activeId"]
            open_at(SEARCH)
            expect(popup.locator("#top-up")).to_have_text("Добрать до 50 · ещё 47")
            popup.locator("#count").fill("5")
            expect(popup.locator("#top-up")).to_have_text("Добрать до 5 · ещё 2")
            popup.locator("#top-up").click()
            active(popup, 5, first, batch=2)
            assert visits == PRODUCTS[3:5], visits
            check_json(popup, PRODUCTS[:5])
            print("OK: a 3-row import can be topped up without duplicating existing SKUs")

            open_at(SEARCH)
            gate = re.compile(r"^https://www\.ozon\.ru/product/test-" + PRODUCTS[2] + "/")
            popup.context.route(gate, lambda route: route.fulfill(
                status=403, content_type="text/html", body="<h1>Access denied</h1>"))
            visits.clear()
            popup.locator("#count").fill("8")
            popup.locator("#start").click()
            state = wait_state(popup, lambda s: (s.get("job") or {}).get("status") == "blocked")
            second = state["activeId"]
            record = next(c for c in state["collections"] if c["id"] == second)
            assert record["count"] == 3 and record["pendingCount"] == 6 and record["errors"] == 1
            assert visits == PRODUCTS[:2], visits
            expect(popup.locator("#resume")).to_be_visible()
            assert popup.evaluate("document.body.scrollWidth <= 412")
            send(popup, "select", id=first)
            open_at(HOME)
            expect(popup.locator("#resume")).to_be_hidden()
            check_json(popup, PRODUCTS[:5])

        with browser(pw, profile, popup_url) as (popup, open_at, visits):
            open_at(HOME)
            popup.locator("#collection").select_option(second)
            expect(popup.locator("#resume")).to_have_text("Продолжить сбор · ещё 6")
            assert send(popup)["job"] is None
            popup.locator("#retry-characteristics").click()
            state = wait_state(popup, lambda s: (s.get("job") or {}).get("status") == "done")
            job = state["job"]
            assert job["offset"] == 3 and job["attempted"] == 5, state
            assert visits == PRODUCTS[2:], visits
            expect(popup.locator("#resume")).to_be_hidden()
            expect(popup.locator("#new")).to_be_enabled()
            check_json(popup, PRODUCTS)
            print("OK: queue survives collection switch and browser restart, retry restores all 8 in order")

            open_at(SEARCH)
            visits.clear()
            popup.locator("#count").fill("8")
            popup.locator("#start").click()
            start = wait_state(popup, lambda s: s["job"] and s["job"]["status"] == "running"
                               and s["job"]["attempted"] >= 1)
            third = start["activeId"]
            send(popup, "stop")
            state = wait_state(popup, lambda s: s["job"]["status"] == "stopped")
            record = next(c for c in state["collections"] if c["id"] == third)
            assert record["paused"] and record["count"] + record["pendingCount"] == 8
            assert record["pendingCount"] > 0
            open_at(HOME)
            expect(popup.locator("#resume")).to_be_visible()
            popup.locator("#discard").click()
            popup.locator("#cancel-discard").click()
            expect(popup.locator("#resume")).to_be_visible()
            popup.locator("#discard").click()
            popup.locator("#confirm-discard").click()
            expect(popup.locator("#resume")).to_be_hidden()
            active(popup, record["count"], third)
            check_json(popup, PRODUCTS[:record["count"]])
            print("OK: manual stop persists, clearing the queue preserves completed rows")


if __name__ == "__main__":
    main()
