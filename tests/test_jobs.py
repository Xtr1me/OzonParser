"""Local-only coverage of live-path handoffs, including a simulated site restriction."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from ozonparser import browser, jobs
from ozonparser.session import selected_search


class JobTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_domains_and_mismatch(self):
        self.assertTrue(selected_search("https://www.ozon.ru/search/?text=Test"))
        for href in ("https://ozon.ru/category/uhod-za-volosami-6584/?text=test",
                     "https://www.ozon.ru/category/uhod-za-volosami-6584/"):
            self.assertTrue(selected_search(href))
            self.assertEqual(browser._search_url(href),href)
        for href in ("https://ozon.ru/category123/", "https://ozon.ru.evil.org/category/test/",
                     "https://www.ozon.ru/product/mask-123/"):
            self.assertFalse(selected_search(href))
        for bad in ["https://ozon.ru.invalid/search/", "https://ozon.ru@evil.org/search/",
                    "http://ozon.ru/search/", "https://example.com/product/1/"]:
            self.assertFalse(selected_search(bad))
            with self.assertRaises(browser.PageError):
                browser._search_url(bad)
        with self.assertRaises(browser.PageError):
            browser._product_url("https://www.ozon.ru/product/card-8765/", "876")
        with self.assertRaises(ValueError):
            jobs.folder_for("../outside", self.root)

    def test_import_sku_order_idempotence_and_safe_cells(self):
        original = [{"sku": "1200", "title": "=1+2", "price": 690, "composition": "x"*34000},
                    {"sku": "1200", "title": "duplicate"},
                    {"sku": "3400", "title": "Второй", "price": 420}]
        p = self.root / "source.json"
        p.write_text(json.dumps(original), encoding="utf-8")
        result = jobs.import_json(p, root=self.root)
        self.assertEqual((result["duplicates"], result["rows"]), (1, 2))
        with open(result["files"]["csv"], encoding="utf-8-sig", newline="") as stream:
            csvrows = list(csv.reader(stream, delimiter=";"))
        self.assertEqual(csvrows[1][1], "'=1+2")
        workbook = load_workbook(result["files"]["xlsx"])
        self.assertEqual(workbook.active["B2"].data_type, "s")
        self.assertEqual(workbook.active["C2"].value, 690)
        self.assertEqual(workbook.active["L3"].value, "3400")
        self.assertTrue(workbook.active["G2"].value.endswith("[полный текст в JSON]"))
        workbook.close()
        rows = json.loads(Path(result["files"]["json"]).read_text(encoding="utf-8"))
        self.assertEqual(len(rows[0]["composition"]), 34000)
        self.assertIsNone(rows[0]["collected_at"])

    def test_access_does_not_create_empty_spreadsheet(self):
        with patch("ozonparser.jobs.session") as session, patch.object(
            browser, "search", side_effect=browser.AccessRequired("HTTP 403")
        ):
            session.return_value.__enter__.return_value = (None, None)
            result = jobs.collect("крем", root=self.root)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["files"])
        self.assertTrue((self.root / result["run"] / "state.json").exists())

    def test_checkpoint_and_resume_after_access(self):
        with patch("ozonparser.jobs.session") as session, patch.object(browser, "product") as product:
            session.return_value.__enter__.return_value = (None, None)
            product.side_effect = [{"sku": "15", "title": "Маска"}, browser.AccessRequired("403")]
            partial = jobs.collect(skus=["15", "15", "18", "19"], root=self.root)
            self.assertEqual((partial["status"], partial["processed"]), ("blocked", 1))
            self.assertTrue(Path(partial["files"]["xlsx"]).is_file())
            product.reset_mock()
            product.side_effect = lambda page, url, sku, **kw: {"sku": sku, "title": sku}
            result = jobs.collect(resume=partial["run"], root=self.root)
            self.assertEqual([x.args[2] for x in product.call_args_list], ["18", "19"])
            self.assertEqual((result["status"], result["processed"]), ("ok", 3))

    def test_error_rows_remain_in_order_and_are_retryable(self):
        with patch("ozonparser.jobs.session") as session, patch.object(browser, "product") as product:
            from unittest.mock import Mock
            session.return_value.__enter__.return_value = (Mock(is_closed=lambda: False), None)
            product.side_effect = [browser.PageError("404"), {"sku":"32","title":"OK"}]
            part = jobs.collect(skus=["31","32"], root=self.root)
            self.assertEqual((part["status"],part["with_errors"]),("partial",1))
            product.side_effect = [{"sku":"31","title":"OK"}]
            final = jobs.collect(resume=part["run"], root=self.root)
            rows = json.loads(Path(final["files"]["json"]).read_text(encoding="utf-8"))
            self.assertEqual([r["sku"] for r in rows],["31","32"])
            self.assertEqual(final["with_errors"],0)
