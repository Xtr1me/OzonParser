"""Offline test of the Chrome popup, export signal, linked workbook and XLSX contents."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook
from playwright.sync_api import expect, sync_playwright
from ozonparser import __version__ as HOST_VERSION
from tools.collections_check import HOME, ROOT, browser, active


def run(download, native=False, from_json=None):
    rows = json.loads(from_json.read_text(encoding="utf-8-sig")) if from_json else [
        {"sku": str(9501000000+i), "price": 499+i, "title": f"Учебная маска {i}",
         "composition": f"Aqua, Glycerin, Пример {i}", "characteristics": {"Объём": "350 мл"},
         "url": f"https://www.ozon.ru/product/mask-{9501000000+i}/"} for i in range(5)]
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".private" / "pw-browsers"))
    with TemporaryDirectory() as prof, sync_playwright() as pw, browser(pw, prof) as (popup, open_at, _):
        open_at(HOME)
        with popup.expect_file_chooser() as picker:
            popup.locator("#import-button").click()
        picker.value.set_files({"name":"products.json","mimeType":"application/json",
                                "buffer":json.dumps(rows,ensure_ascii=False).encode()})
        selected, _, _ = active(popup, len(rows))
        with popup.expect_download() as save:
            popup.locator("#xlsx").click()
        assert save.value.suggested_filename.endswith(".xlsx")
        save.value.save_as(download)
        book = load_workbook(download)
        sheet = book.active
        assert sheet.max_row == len(rows)+1 and sheet.max_column == 17 and sheet.freeze_panes == "C2"
        for n,r in enumerate(rows,2):
            assert [sheet.cell(n,c).value for c in (2,3,7,12)] == [r.get(k) for k in ("title","price","composition","sku")]
            if r.get("url"):
                assert sheet.cell(n,13).hyperlink.target.split("?")[0].rstrip("/") == r["url"].split("?")[0].rstrip("/")
        print("Chrome verified XLSX, rows:", len(rows), "columns:",sheet.max_column)
        book.close()
        if native:
            response = popup.evaluate("""() => (globalThis.browser ?? chrome).runtime.sendNativeMessage(
                'local.ozonparser.excel',{action:'ping'})""")
            assert response.get("ok") and response.get("version") == HOST_VERSION, response
            print("Chrome host version",response["version"])
        # Use a fake reply for the two actions that would launch a visible Excel window.
        worker = popup.context.service_workers[0]
        worker.evaluate("""() => {
          globalThis.calls = [];
          webext.runtime.sendNativeMessage = async (host, data) => {
            calls.push([host,data.action,data.collectionId,data.rows.length,data.run ?? null]);
            return {ok:true,opened:true,run:'20261201-130502-import-abcdef',note:'Готово'};
          };
        }""")
        popup.locator("#open-excel").click()
        expect(popup.locator("#append-excel")).to_be_visible()
        popup.reload()
        expect(popup.locator("#append-excel")).to_be_visible()
        popup.locator("#append-excel").click()
        popup.locator("#cancel-append-excel").click()
        assert worker.evaluate("calls.length")==1
        popup.locator("#append-excel").click()
        popup.locator("#confirm-append-excel").click()
        expect(popup.locator("#message")).to_have_text("Готово")
        assert worker.evaluate("calls")==[
            ["local.ozonparser.excel","open",selected,len(rows),None],
            ["local.ozonparser.excel","append",selected,len(rows),"20261201-130502-import-abcdef"]]
        popup.locator("#new").click()
        active(popup,0)
        expect(popup.locator("#append-excel")).to_be_hidden()
        print("OK: open, reload, cancel, append with confirmation, workbook scoped to collection")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--native",action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory() as work:
        run(Path(work)/"export.xlsx", options.native)
