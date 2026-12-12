"""Offline popup integration check. Run with python tools/collections_check.py."""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HOME = "https://www.ozon.ru/"
SEARCH = HOME + "search/?text=test"
IMPORTED = [str(950000050 - i) for i in range(50)]  # Descending so an accidental sort fails.
PRODUCTS = [str(930000001 + i) for i in range(8)]
CARD = "920000001"


def product(sku):
    return HOME + f"product/test-{sku}/"


def fixture(route, visits):
    path = urlsplit(route.request.url).path
    if path == "/":
        html = "<h1>Главная</h1>"
    elif path == "/search/":
        cards = "".join(f'<article><a href="{product(s)}">Товар №{s}</a><div>500 ₽</div></article>'
                        for s in PRODUCTS)
        html = f'<main data-widget="searchResultsV2">{cards}</main>'
    elif match := re.fullmatch(r"/product/(?:test-)?(\d+)/", path):
        sku = match[1]
        visits.append(sku)
        html = (f"<h1>Товар №{sku}</h1><dl><dt>Тип</dt><dd>Маска</dd></dl>"
                f"<h3>Состав</h3><p>Aqua, Glycerin, Пример {sku}</p>")
    else:
        return route.abort()
    route.fulfill(content_type="text/html; charset=utf-8", body=html)


@contextmanager
def browser(pw, profile, popup_url=None):
    extension = ROOT / "extension"
    with pw.chromium.launch_persistent_context(
        profile, channel="chromium", headless=True, offline=True, locale="ru-RU",
        args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"],
    ) as context:
        visits, errors = [], []
        context.set_default_timeout(10000)
        context.route(re.compile("^https?://"), lambda route: fixture(route, visits))
        # On restart, opening the known popup can wake an idle service worker.
        if not popup_url:
            worker = (context.service_workers or [context.wait_for_event("serviceworker")])[0]
            popup_url = worker.url.rsplit("/", 1)[0] + "/popup.html"
        source = context.pages[0]
        popup = context.new_page()
        popup.on("pageerror", lambda exc: errors.append(str(exc)))

        def open_at(url):
            source.goto(url)
            source.bring_to_front()
            popup.goto(popup_url)
            expect(popup.locator("#collection")).to_be_visible()
            expect(popup.locator("#new")).to_be_enabled()

        yield popup, open_at, visits
        assert not errors, errors


def active(popup, size, selected=None, *, batch=None):
    """Wait for the worker commit and the popup selection, including after reload."""
    deadline = monotonic() + (45 if batch else 10)
    while True:
        state = popup.evaluate("() => chrome.runtime.sendMessage({action:'state'})")
        assert state["ok"], state
        cid = state["activeId"]
        counts = {c["id"]: c["count"] for c in state["collections"]}
        job = state["job"] or {}
        if counts.get(cid) == size and (selected is None or cid == selected):
            if not batch or (job.get("collectionId") == cid and job.get("status") == "done"):
                if batch:
                    assert job["attempted"] == batch and not job["errors"], job
                expect(popup.locator("#collection")).to_have_value(cid)
                expect(popup.locator("#new")).to_be_enabled()
                expect(popup.locator('#message[data-error="true"]')).to_have_count(0)
                return cid, counts, state["job"]
        assert monotonic() < deadline, (size, selected, batch, state, popup.locator("body").inner_text())
        popup.wait_for_timeout(150)


def check_json(popup, expected):
    with popup.expect_download() as download:
        popup.locator("#save").click()
    rows = json.loads(download.value.path().read_text(encoding="utf-8-sig"))
    actual = [row["sku"] for row in rows]
    assert actual == expected and len(set(actual)) == len(expected), (actual, expected)
    for rank, row in enumerate(rows, 1):
        assert row["rank"] == rank, row
        if row["sku"] in IMPORTED:
            assert row["price"] == 500, row
        else:
            assert row["composition"] == f"Aqua, Glycerin, Пример {row['sku']}", row


def main():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    with TemporaryDirectory() as profile, sync_playwright() as pw:
        with browser(pw, profile) as (popup, open_at, visits):
            open_at(product(CARD))
            expect(popup.locator("#add-card")).to_be_visible()
            rows = [{"sku": s, "url": product(s), "title": f"Товар №{s}", "price": 500} for s in IMPORTED]
            with popup.expect_file_chooser() as chooser:
                popup.locator("#import-button").click()
            chooser.value.set_files({
                "name": "sample.json", "mimeType": "application/json",
                "buffer": json.dumps(rows, ensure_ascii=False).encode(),
            })
            first, _, _ = active(popup, 50)
            for _ in range(2):
                popup.locator("#add-card").click()
                expect(popup.locator("#add-card")).to_be_enabled()
                active(popup, 51, first)
            check_json(popup, IMPORTED + [CARD])
            print("OK: 50 + 1, duplicate, JSON order")

            popup.locator("#new-card").click()
            single, counts, _ = active(popup, 1)
            assert counts == {first: 51, single: 1}, counts
            check_json(popup, [CARD])
            popup.locator("#collection").select_option(first)
            active(popup, 51, first)
            check_json(popup, IMPORTED + [CARD])

            open_at(SEARCH)
            visits.clear()
            popup.locator("#count").fill("5")
            popup.locator("#start").click()
            batch, counts, _ = active(popup, 5, batch=5)
            assert counts == {first: 51, single: 1, batch: 5}, counts
            assert visits == PRODUCTS[:5], visits
            open_at(product(PRODUCTS[5]))
            popup.locator("#add-card").click()
            active(popup, 6, batch)
            check_json(popup, PRODUCTS[:6])

            open_at(SEARCH)
            visits.clear()
            popup.locator("#count").fill("2")
            popup.locator("#visible").check()
            popup.locator("#append").click()
            active(popup, 8, batch, batch=2)
            assert visits == PRODUCTS[6:], visits
            assert len(popup.context.pages) == 2, "Temporary window was not closed"
            check_json(popup, PRODUCTS)
            print("OK: new from card, switch, batch 5 + card + 2 unseen products")

            open_at(HOME)
            popup.locator("#new").click()
            empty, counts, _ = active(popup, 0)
            assert counts == {first: 51, single: 1, batch: 8, empty: 0}, counts
            expect(popup.locator("#save")).to_be_disabled()
            popup.locator("#manage").click()
            popup.locator("#name").fill("Тестовая подборка")
            popup.locator("#rename-form button[type=submit]").click()
            expect(popup.locator("#collection option:checked")).to_contain_text("Тестовая подборка")
            popup_url = popup.url

        with browser(pw, profile, popup_url) as (popup, open_at, _):
            open_at(HOME)
            _, restored, job = active(popup, 0, empty)
            assert restored == counts and job is None, (restored, job)
            for cid, expected in [(first, IMPORTED + [CARD]), (single, [CARD]), (batch, PRODUCTS)]:
                popup.locator("#collection").select_option(cid)
                _, _, job = active(popup, len(expected), cid)
                assert job is None, job
                check_json(popup, expected)
            print("OK: empty collection on homepage, four collections after browser restart")
            popup.locator("#collection").select_option(empty)
            active(popup, 0, empty)
            expect(popup.locator("#collection option:checked")).to_contain_text("Тестовая подборка")
            popup.locator("#item").fill(CARD)
            popup.locator("#add-item").click()
            active(popup, 1, empty, batch=1)
            check_json(popup, [CARD])
            popup.locator("#manage").click()
            popup.locator("#remove").click()
            popup.locator("#cancel-remove").click()
            check_json(popup, [CARD])
            popup.locator("#remove").click()
            popup.locator("#confirm-remove").click()
            _, remaining, _ = active(popup, 51, first)
            assert remaining == {first: 51, single: 1, batch: 8}
            print("OK: rename, manual SKU, cancellation and deletion of one test collection")

            def merge(rows):
                return popup.evaluate("args => chrome.runtime.sendMessage(args)",
                                      {"action": "import", "id": first, "rows": rows})
            change = merge([{"sku": IMPORTED[0], "composition": "Aqua, Glycerin, Panthenol"}])
            assert change["ok"] and change["collections"][0]["compositions"] == 2, change
            mismatch = {"sku": "250", "url": product("251")}
            assert not merge([{"sku": "888"}, mismatch])["ok"]
            original = popup.evaluate("id => chrome.runtime.sendMessage({action: 'export', id})", first)
            assert len(original["results"]) == 51 and original["results"][0]["price"] == 500
            assert original["results"][0]["composition"] == "Aqua, Glycerin, Panthenol"
            print("OK: duplicate fills a missing field, invalid import leaves all 51 rows intact")


if __name__ == "__main__":
    main()
