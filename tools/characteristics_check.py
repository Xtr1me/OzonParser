"""Offline MV3 regression for delayed product specifications and field-specific retries.

Run with python tools/characteristics_check.py and a local Playwright Chromium.
The browser helper uses an offline, temporary profile and serves pages from memory.
"""
from __future__ import annotations

import json
import os
import re
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

if __package__:
    from .collections_check import HOME, ROOT, SEARCH, browser, product
else:
    from collections_check import HOME, ROOT, SEARCH, browser, product

BATCH_SKU = "980000004"
SAVED_ID = "e8085038-e34c-467c-935e-1f6cde5b06ee"
NEEDS_DETAILS, ALREADY_COMPLETE, LAST_MISSING = "980000003", "980000001", "980000002"
RETRY = "#retry-characteristics"


def ingredients(sku):
    return f"Aqua, Glycerin, Panthenol, Пример {sku}"


def specifications(sku):
    return {"Тип волос": "Нормальные", "Модель": f"Серия {sku}"}


def old_rows():
    rows = []
    for rank, sku in enumerate((NEEDS_DETAILS, ALREADY_COMPLETE, LAST_MISSING), 1):
        row = dict(sku=sku, rank=rank, url=product(sku), title=f"Сохранённый товар {sku}",
                   composition=f"Aqua, Betaine, Исходный состав {rank}", price=1400 + rank)
        if sku == ALREADY_COMPLETE:
            row["characteristics"] = {"Тип волос": "Окрашенные", "Объём": "50 мл"}
        elif sku == LAST_MISSING:
            row["characteristics"] = {}
        rows.append(row)
    return rows


def seed_old_library(worker, rows):
    """Populate the actual v0.3.1 schema before the new worker receives its first UI message."""
    worker.evaluate("""([id, rows]) => new Promise((resolve, reject) => {
        const open = indexedDB.open('ozon-parser-collections', 1);
        open.onupgradeneeded = () => {
            const db = open.result;
            db.createObjectStore('settings');
            const sets = db.createObjectStore('collections', {keyPath: 'id'});
            sets.createIndex('name', 'name');
            const items = db.createObjectStore('rows', {keyPath: ['collectionId', 'row.rank']});
            items.createIndex('sku', ['collectionId', 'row.sku'], {unique: true});
        };
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
            const db = open.result;
            const tx = db.transaction(['settings', 'collections', 'rows'], 'readwrite');
            tx.objectStore('settings').put({activeId:id, nextNumber:2, nextOrder:2}, 'library');
            tx.objectStore('collections').put({id, name:'Старая подборка', order:1,
                                               count:rows.length, compositions:rows.length, errors:0});
            for (const row of rows) tx.objectStore('rows').put({collectionId:id, row});
            tx.onabort = () => { db.close(); reject(tx.error); };
            tx.oncomplete = () => { db.close(); resolve(true); };
        };
    })""", [SAVED_ID, rows])


def card(sku, available):
    # The composition renders with the product heading. Specifications stay absent
    # until the visible page scrolled, the user-facing control opened, and the timer fired.
    table = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in specifications(sku).items())
    payload = "<dl>" + table + "</dl>" if available else "<p>Продавец не указал характеристики.</p>"
    return f"""<!doctype html><meta charset="utf-8">
    <h1>Товар {sku}</h1><div data-widget="webPrice">725 ₽</div>
    <section data-widget="webDescription"><h3>Состав</h3><p>{ingredients(sku)}</p>
    <h3>Способ применения</h3><p>Нанесите на влажные волосы.</p></section>
    <div style="height:2200px"></div>
    <section data-widget="webCharacteristics" id="section-characteristics" style="min-height:180px">
      <h2>Характеристики</h2>
      <button aria-controls="spec-values" aria-expanded="false">Все характеристики</button>
      <div id="spec-values"></div>
    </section>
    <div style="height:800px"></div>
    <script>
    const button = document.querySelector('button');
    const widget = document.querySelector('#section-characteristics');
    let pending = false;
    function populate() {{
        const rect = widget.getBoundingClientRect();
        if (document.hidden || !scrollY || rect.top >= innerHeight || rect.bottom <= 0 ||
            button.getAttribute('aria-expanded') !== 'true' || pending) return;
        pending = true;
        setTimeout(() => {{
            if (document.hidden) {{ pending = false; return; }}
            document.querySelector('#spec-values').innerHTML = {json.dumps(payload, ensure_ascii=False)};
        }}, 2100);
    }}
    button.addEventListener('click', () => {{
        button.setAttribute('aria-expanded', 'true');
        widget.scrollIntoView({{block:'center'}}); populate();
    }});
    addEventListener('scroll', populate);
    document.addEventListener('visibilitychange', populate);
    </script>"""


def fixture(route, visits, available):
    path = urlsplit(route.request.url).path
    if path == "/search/":
        html = (f'<main data-widget="searchResultsV2"><article><a href="{product(BATCH_SKU)}">'
                f'Товар {BATCH_SKU}</a><div>725 ₽</div></article></main>')
    elif match := re.fullmatch(r"/product/(?:test-)?(\d+)/", path):
        sku = match[1]
        visits.append(sku)
        html = card(sku, sku in available)
    else:
        return route.abort()
    route.fulfill(content_type="text/html; charset=utf-8", body=html)


def snapshot(popup):
    state = popup.evaluate("() => chrome.runtime.sendMessage({action:'state'})")
    assert state["ok"], state
    return state


def selected(state):
    return next(c for c in state["collections"] if c["id"] == state["activeId"])


def download_rows(popup):
    with popup.expect_download(timeout=10000) as downloaded:
        popup.locator("#save").click()
    return json.loads(downloaded.value.path().read_text(encoding="utf-8-sig"))


def run(popup, button, visits, expected_skus, kind):
    visits.clear()
    origin = popup.evaluate("async () => (await chrome.tabs.getCurrent()).windowId")
    popup.locator(button).click()
    # Synchronize with this click before reading state: an older completed job may
    # have the same kind and collection. Also verify the actual visible work window.
    deadline = monotonic() + 75
    opened = False
    while True:
        state = snapshot(popup)
        if not opened:
            opened = popup.evaluate("""async origin => (await chrome.tabs.query({active:true})).some(
                t => t.windowId !== origin && t.url?.includes('/product/'))""", origin)
        if opened and state.get("job") and state["job"]["status"] != "running":
            break
        assert monotonic() < deadline, (opened, visits, state)
        popup.wait_for_timeout(150)
    job = state["job"]
    assert job["status"] == "done" and job["kind"] == kind and job["visible"], job
    assert job["attempted"] == len(expected_skus) and not job["errors"], job
    assert job["collectionId"] == state["activeId"] and visits == expected_skus, (job, visits)
    expect(popup.locator("#new")).to_be_enabled(timeout=5000)
    assert len(popup.context.pages) == 2, "После сбора осталось рабочее окно"
    return state


def check_counter(popup, state, filled, size):
    collection = selected(state)
    assert collection["count"] == size and collection["characteristicsCount"] == filled, collection
    expect(popup.locator("#total-characteristics")).to_be_visible()
    expect(popup.locator("#total-characteristics")).to_have_text(str(filled))
    missing = size - filled
    if missing:
        expect(popup.locator(RETRY)).to_have_text(f"Дособрать характеристики · {missing}")
        expect(popup.locator(RETRY)).to_be_enabled()
    else:
        expect(popup.locator(RETRY)).to_be_hidden()


def check_saved(rows, original, newly_filled):
    def identity(row):
        return row["sku"], row["rank"], row["composition"], row["price"]
    assert list(map(identity, rows)) == list(map(identity, original)), rows
    for row, prior in zip(rows, original):
        expected = specifications(row["sku"]) if row["sku"] in newly_filled else prior.get("characteristics")
        assert (row.get("characteristics") or {}) == (expected or {}), row


def main():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    saved = old_rows()
    available = {BATCH_SKU, NEEDS_DETAILS}
    with TemporaryDirectory() as profile, sync_playwright() as pw, browser(pw, profile) as session:
        popup, open_at, visits = session
        seed_old_library(popup.context.service_workers[0], saved)
        popup.context.route(re.compile(r"^https://www\.ozon\.ru/(?:search|product)/"),
                            lambda route: fixture(route, visits, available))
        open_at(SEARCH)
        state = snapshot(popup)
        assert state["activeId"] == SAVED_ID, state
        check_counter(popup, state, 1, 3)
        expect(popup.locator("#visible")).to_be_checked()
        popup.locator("#count").fill("1")
        state = run(popup, "#start", visits, [BATCH_SKU], "batch")
        assert state["activeId"] != SAVED_ID
        check_counter(popup, state, 1, 1)
        row, = download_rows(popup)
        assert row["sku"] == BATCH_SKU and row["composition"] == ingredients(BATCH_SKU), row
        assert row["characteristics"] == specifications(BATCH_SKU), row
        print("OK: batch waited for delayed specifications after composition was already available")

        open_at(HOME)
        popup.locator("#collection").select_option(SAVED_ID)
        expect(popup.locator(RETRY)).to_have_text("Дособрать характеристики · 2")
        state = run(popup, RETRY, visits, [NEEDS_DETAILS, LAST_MISSING], "retry")
        assert state["activeId"] == SAVED_ID
        assert state["job"]["targetField"] == "characteristics" and state["job"]["found"] == 1, state["job"]
        check_counter(popup, state, 2, 3)
        expect(popup.locator("#summary")).to_contain_text("с характеристиками за проход — 1")
        check_saved(download_rows(popup), saved, {NEEDS_DETAILS})
        print("OK: migrated count, only two missing SKUs visited, one still available for retry")

        available.add(LAST_MISSING)
        state = run(popup, RETRY, visits, [LAST_MISSING], "retry")
        assert state["activeId"] == SAVED_ID and state["job"]["found"] == 1
        check_counter(popup, state, 3, 3)
        check_saved(download_rows(popup), saved, {NEEDS_DETAILS, LAST_MISSING})
        print("OK: final retry preserved SKU order, prices, saved compositions and existing specifications")


if __name__ == "__main__":
    main()
