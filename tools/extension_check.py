"""Exercise an unpacked MV3 extension in an isolated Chrome for Testing, using local fixtures."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from playwright.sync_api import sync_playwright
from ozonparser.jobs import _demo_route
from ozonparser.session import ROOT


def main():
    directory = ROOT / "extension"
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    with TemporaryDirectory() as profile, sync_playwright() as pw:
        with pw.chromium.launch_persistent_context(
            profile, headless=True, channel="chromium", locale="ru-RU", offline=True,
            args=[f"--disable-extensions-except={directory}", f"--load-extension={directory}"]
        ) as context:
            context.route(re.compile("^https?://"), _demo_route)
            worker = (context.service_workers or [context.wait_for_event("serviceworker", timeout=10000)])[0]
            print("Worker:",worker.url.rsplit("/", 1)[-1])
            page = context.pages[0]
            category = ("https://www.ozon.ru/category/uhod-za-volosami-6584/"
                        "?category_was_predicted=true&deny_category_prediction=true&from_global=true&text=маска+для+волос")
            page.goto(category)
            tab = worker.evaluate("async () => (await chrome.tabs.query({active:true})).find(t => t.url?.includes('ozon.ru/category/')).id")
            popup = context.new_page()
            popup.on("pageerror", lambda exc: print("Popup error:", exc))
            page.bring_to_front()
            popup.goto(worker.url.rsplit("/",1)[0]+"/popup.html")
            popup.locator("#count").wait_for(state="visible",timeout=5000)
            assert popup.locator("#start").is_visible() and popup.locator("#capture").is_visible()
            print("Category popup:", popup.locator("#version").inner_text(), popup.locator("#start").inner_text())
            def send(action, **args):
                result = popup.evaluate("m => chrome.runtime.sendMessage(m)",dict(action=action,**args))
                assert result["ok"], result
                return result
            entries = send("capture", tabId=tab, kind="search")["results"]
            assert len(entries)==2 and entries[1]["price"]==840, entries
            def batch(via_ui=False):
                if via_ui:
                    popup.locator("#count").fill("2")
                    popup.locator("#start").click()
                    popup.locator("#progress").wait_for(state="visible",timeout=5000)
                    job = send("state")["job"]
                else:
                    job = send("start", tabId=tab, count=2)["job"]
                deadline = monotonic()+30
                while job["status"]=="running" and monotonic()<deadline:
                    popup.wait_for_timeout(250)
                    job = send("state")["job"]
                return {**job, "results": send("export",id=job["collectionId"])["results"]}
            page.evaluate("""() => {
                const list = document.querySelector('main');
                const later = list.querySelectorAll('article')[1];
                later.remove();
                document.body.style.minHeight = '3500px';
                addEventListener('scroll', () => list.append(later), {once:true});
            }""")
            assert len(send("capture", tabId=tab, kind="search")["results"]) == 1
            job = batch(via_ui=True)
            print("Job:",job["status"],job["attempted"],job["errors"],job.get("note"))
            assert job["status"]=="done" and job["errors"]==0 and len(job["results"])==2, [
                r.get("error") for r in job["results"]]
            assert len(job["results"][0]["composition"])==1809
            assert len(context.pages)==2 and "/category/" in page.url
            popup.reload()
            popup.locator("#save").wait_for(state="visible",timeout=4000)
            with popup.expect_download(timeout=6000) as pending:
                popup.locator("#save").click()
            data = json.loads(pending.value.path().read_text(encoding="utf-8"))
            assert [r["sku"] for r in data] == ["4299786396", "1234567890"]
            with popup.expect_download(timeout=6000) as table:
                popup.locator("#csv").click()
            csv = table.value.path().read_text(encoding="utf-8-sig")
            assert "4299786396" in csv and "1234567890" in csv and "Состав" in csv
            print("OK: lazy load, batch, JSON, CSV, original tab preserved.")
            context.route(re.compile("^https://www[.]ozon[.]ru/product/[^/]+-1234567890/"),
                          lambda route: route.fulfill(status=403,content_type="text/html",body="<h1>Access denied</h1>"))
            blocked = batch()
            assert blocked["status"] == "blocked" and blocked["errors"] == 1, (
                blocked["status"], blocked["errors"], blocked.get("note"))
            assert blocked["results"][0]["price"] == 1920
            assert blocked["results"][1]["status"] == "error"
            print("OK: stopped on 403 with first card available, error logged on second.")
            for url, action in [("https://ozon.ru/search/?text=mask","search"),
                                ("https://www.ozon.ru/category/uhod-za-volosami-6584/","search"),
                                ("https://www.ozon.ru/product/test-4299786396/","product")]:
                page.goto(url.replace("https://ozon.ru/","https://www.ozon.ru/"))
                page.bring_to_front()
                popup.reload()
                popup.locator("#capture").wait_for(state="visible",timeout=4000)
                assert popup.locator("#count").is_visible() == (action == "search")
                if action == "product":
                    assert popup.locator("#capture").inner_text() == "Скачать карточку отдельно (JSON)"
            print("OK: popup controls on /search/, /category/ and /product/.")


if __name__ == "__main__":
    main()
