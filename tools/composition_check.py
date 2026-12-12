"""Offline popup regression check for delayed compositions and retrying missing ones."""
from __future__ import annotations

import json
import os
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

if __package__:
    from .collections_check import HOME, ROOT, SEARCH, active, browser, product
else:
    from collections_check import HOME, ROOT, SEARCH, active, browser, product

SKUS = [str(970000001 + i) for i in range(5)]


def ingredients(sku):
    return f"Aqua, Glycerin, Panthenol, Пример {sku}"


def card(sku):
    button = '<button>Перейти к описанию</button>' if sku in SKUS[1::2] else ""
    delay = 6600 if sku == SKUS[-1] else 350
    return f"""<!doctype html><meta charset="utf-8">
    <h1>Товар №{sku}</h1><div data-widget="webPrice">725 ₽</div>{button}
    <dl><dt>Тип</dt><dd>Маска</dd></dl>
    <div style="height:2400px"></div>
    <section data-widget="webDescription" style="min-height:180px">Загрузка описания…</section>
    <div style="height:900px"></div>
    <script>
    const widget = document.querySelector('section');
    const button = document.querySelector('button');
    let opened = !button, started = false;
    function loadDescription() {{
      const rect = widget.getBoundingClientRect();
      if (started || !opened || document.hidden || !scrollY || rect.top >= innerHeight || rect.bottom <= 0) return;
      started = true;
      setTimeout(() => {{
        if (document.hidden) {{ started = false; return; }}
        widget.innerHTML = '<h3>Состав</h3><p>{ingredients(sku)}</p>' +
          '<p>Способ применения</p><p>Нанесите на влажные волосы.</p>';
      }}, {delay});
    }}
    button?.addEventListener('click', () => {{
      opened = true;
      widget.scrollIntoView({{block: 'center'}});
      loadDescription();
    }});
    addEventListener('scroll', loadDescription);
    document.addEventListener('visibilitychange', loadDescription);
    </script>"""


def fixture(route, visits):
    path = urlsplit(route.request.url).path
    if path == "/search/":
        cards = "".join(f'<article><a href="{product(s)}">Товар №{s}</a><div>725 ₽</div></article>'
                        for s in SKUS)
        html = f'<main data-widget="searchResultsV2">{cards}</main>'
    elif match := re.fullmatch(r"/product/(?:test-)?(\d+)/", path):
        visits.append(match[1])
        html = card(match[1])
    else:
        return route.abort()
    route.fulfill(content_type="text/html; charset=utf-8", body=html)


def run_batch(popup, button, visits, requested, size, selected=None):
    visits.clear()
    window = popup.evaluate("async () => (await chrome.tabs.getCurrent()).windowId")
    popup.locator(button).click()
    popup.wait_for_function("""async origin => (await chrome.tabs.query({active:true})).some(
        tab => tab.windowId !== origin && tab.url?.includes('/product/'))""", arg=window, polling=100)
    cid, _, job = active(popup, size, selected, batch=len(requested))
    assert visits == requested, (visits, requested)
    assert job["found"] == len(requested), job
    assert len(popup.context.pages) == 2, "Рабочее окно не закрылось"
    with popup.expect_download() as download:
        popup.locator("#save").click()
    rows = json.loads(download.value.path().read_text(encoding="utf-8-sig"))
    assert [r["rank"] for r in rows] == list(range(1, size + 1)), rows
    return cid, rows


def main():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    with TemporaryDirectory() as profile, sync_playwright() as pw, browser(pw, profile) as session:
        popup, open_at, visits = session
        popup.context.route(re.compile(r"^https://www\.ozon\.ru/(?:search|product)/"),
                            lambda route: fixture(route, visits))
        open_at(SEARCH)
        source = next(p for p in popup.context.pages if p.url == SEARCH)
        expect(popup.locator("#visible")).to_be_checked()
        popup.locator("#count").fill(str(len(SKUS)))
        first, rows = run_batch(popup, "#start", visits, SKUS, len(SKUS))
        assert [(r["sku"], r["composition"]) for r in rows] == [(s, ingredients(s)) for s in SKUS], rows
        assert not source.is_closed() and source.url == SEARCH
        expect(source.locator("main article")).to_have_count(len(SKUS))
        print("OK: five visible cards, scroll, description button, delayed 6.6 s, section boundary")

        open_at(HOME)
        popup.locator("#new").click()
        second, _, _ = active(popup, 0)
        assert first != second
        known = "Aqua, Sodium PCA, Исходный состав"
        skus = [SKUS[3], SKUS[1], SKUS[0], SKUS[2]]
        imported = [{"sku": s, "url": product(s), "price": 1100 + i, "composition": value}
                    for i, (s, value) in enumerate(zip(skus, [None, known, "", "Не указано"]))]
        with popup.expect_file_chooser() as chooser:
            popup.locator("#import-button").click()
        chooser.value.set_files({"name": "missing.json", "mimeType": "application/json",
                                 "buffer": json.dumps(imported, ensure_ascii=False).encode()})
        active(popup, len(imported), second)
        missing = [s for s in skus if s != SKUS[1]]
        _, rows = run_batch(popup, "#retry", visits, missing, len(imported), second)
        assert [(r["sku"], r["price"]) for r in rows] == [(r["sku"], r["price"]) for r in imported], rows
        assert [r["composition"] for r in rows] == [ingredients(s) if s in missing else known for s in skus], rows
        assert not source.is_closed() and source.url == HOME
        print("OK: retry from homepage, 3 missing rows updated once, original composition, prices and order intact")


if __name__ == "__main__":
    main()
