"""Local 100-item browser test with lazy loading, duplicates and a forced pause."""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from openpyxl import load_workbook

from ozonparser import jobs
from ozonparser.session import session


def listing():
    # 20 products at a time, plus one duplicate per screen and a recommendation.
    return """<!doctype html><meta charset="utf-8"><title>Контрольная выдача</title>
    <main data-widget="searchResultsV2"></main>
    <aside><a href="/product/other-8000/">Лишний товар</a></aside>
    <script>
    let next = 1;
    const batch = () => {
      if(next > 100) return;
      const main = document.querySelector("main");
      for (let n = 0; n < 20; n++, next++) {
        const card = document.createElement('article');
        card.style.height = '110px';
        card.innerHTML = '<a href="/product/test-'+next+'/">Товар №' + next + '</a><div>'+(200+next)+' ₽</div>';
        main.appendChild(card);
      }
      main.appendChild(main.firstElementChild.cloneNode(true));
    };
    batch();
    addEventListener('scroll', () => {
      if (scrollY + innerHeight >= document.body.scrollHeight - 80) batch();
    });
    </script>"""


def product(n):
    payload = {"@type": "Product", "sku": str(n), "name": f"Товар №{n}",
               "description": f"Проверка описания №{n}",
               "offers": {"price": 200+n, "priceCurrency": "RUB"}}
    return ('<!doctype html><meta charset="utf-8"><script type="application/ld+json">'
            + json.dumps(payload, ensure_ascii=False) + "</script>"
            + f"<h1>Товар №{n}</h1><dl><dt>Тип</dt><dd>Маска</dd></dl>"
            + f"<h3>Состав</h3><p>Aqua, Glycerin, Panthenol, Пример {n}</p>")


def main():
    seen = []
    def route(request):
        path = urlsplit(request.request.url).path
        if path.startswith("/search/"):
            html = listing()
        elif path.startswith("/product/"):
            sku = int(jobs._parse_sku(request.request.url))
            seen.append(sku)
            html = product(sku)
        else:
            request.abort()
            return
        request.fulfill(content_type="text/html; charset=utf-8", body=html)

    @contextmanager
    def isolated(*args, **kwargs):
        with session("headless") as (page, _):
            page.context.set_offline(True)
            page.route("**/*", route)
            yield page, None

    with TemporaryDirectory() as temp, patch.object(jobs, "session", isolated):
        start = time.monotonic()
        part = jobs.collect("контроль", limit=100, root=Path(temp), cancelled=lambda: len(seen) >= 37)
        print("Pause", part["status"],part["found"],part["processed"],flush=True)
        assert (part["status"],part["found"],part["processed"]) == ("stopped",100,37)
        final = jobs.collect(resume=part["run"], root=Path(temp))
        print("Resume",final["status"],final["processed"],round(time.monotonic()-start,1),"s")
        assert final["status"]=="ok" and seen==list(range(1,101)),seen
        rows = json.loads(Path(final["files"]["json"]).read_text(encoding="utf-8"))
        assert [r["sku"] for r in rows] == [str(i) for i in range(1,101)]
        workbook = load_workbook(final["files"]["xlsx"],read_only=True)
        try:
            sheet = workbook.active
            assert sheet.max_row == 101
            for i, row in enumerate(sheet.iter_rows(min_row=2,values_only=True),1):
                assert row[0] == i and row[2] == i+200 and row[6].endswith(f"Пример {i}")
        finally:
            workbook.close()
        print("100 unique IDs, 100 requests, order + prices + compositions in XLSX verified")


if __name__ == "__main__":
    main()
