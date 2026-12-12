"""Collections created from real extension formats, both single objects and lists."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from ozonparser.jobs import import_json


class MultiImportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def jsonfile(self, name, data):
        file = self.root / (name + ".json")
        file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")
        return file

    def card(self, i):
        return {"sku": str(i), "rank": 1, "url": f"https://www.ozon.ru/product/mask-{i}/",
                "title": f"Маска {i}", "price": 100+i, "composition": "Aqua, Glycerin, Panthenol"}

    def test_select_five_and_append_hundred(self):
        paths = [self.jsonfile(f"карточка ({i})", [self.card(i)]) for i in range(1,6)]
        first = import_json(paths,root=self.root)
        self.assertEqual((first["source_files"],first["added"],first["rows"]),(5,5,5))
        large = self.jsonfile("большой", [self.card(i) for i in range(6,106)])
        second = import_json([large,paths[0]],root=self.root,append=first["run"])
        self.assertEqual(first["files"],second["files"])
        self.assertEqual((second["added"],second["duplicates"],second["rows"]),(100,1,105))
        data = json.loads(Path(second["files"]["json"]).read_text(encoding="utf-8"))
        self.assertEqual([x["rank"] for x in data],list(range(1,106)))
        wb = load_workbook(second["files"]["xlsx"])
        self.assertEqual(wb.active.max_row,106)
        self.assertEqual(wb.active["L106"].value,"105")
        self.assertEqual(wb.active["G2"].value,"Aqua, Glycerin, Panthenol")
        wb.close()
        copies = list((self.root / first["run"] / "versions").glob("*/products.json"))
        self.assertEqual(len(json.loads(copies[0].read_text(encoding="utf-8"))),5)
        self.assertEqual(len(json.loads(large.read_text(encoding="utf-8-sig"))),100)

    def test_same_sku_fills_missing_fields(self):
        sparse = self.jsonfile("поиск", [{"sku":"325","price":150}])
        full = self.jsonfile("карточка", self.card(325))
        result = import_json(sparse,root=self.root)
        result = import_json(full,root=self.root,append=result["run"])
        self.assertEqual((result["duplicates"],result["enriched"],result["rows"]),(1,1,1))
        row = json.loads(Path(result["files"]["json"]).read_text(encoding="utf-8"))[0]
        self.assertEqual((row["price"],row["title"]),(150,"Маска 325"))
        path = Path(result["files"]["xlsx"])
        version = path.stat().st_mtime_ns
        same = import_json([sparse,full],root=self.root,append=result["run"])
        self.assertEqual((same["added"],same["duplicates"],same["enriched"]),(0,2,0))
        self.assertEqual(path.stat().st_mtime_ns,version)

    def test_adding_characteristics_does_not_change_existing_values(self):
        source = self.jsonfile("первый", [{**self.card(1), "characteristics": {"Тип": "Крем"}},
                                        {**self.card(2), "characteristics": {}}])
        first = import_json(source, root=self.root)
        self.assertEqual(first["characteristics"], 1)
        extra = self.jsonfile("дособрано", [{"sku": "2", "characteristics": {"Тип": "Маска"},
                                            "price": 555, "composition": "Другой текст"},
                                           {"sku": "1", "characteristics": {"Тип": "Лосьон", "Вес": "50 г"}}])
        after = import_json(extra, root=self.root, append=first["run"])
        self.assertEqual((after["rows"], after["characteristics"], after["compositions"]), (2, 2, 2))
        book = load_workbook(after["files"]["xlsx"])
        self.assertEqual(book.active["I2"].value, "Тип — Крем\nВес — 50 г")
        self.assertEqual(book.active["I3"].value, "Тип — Маска")
        self.assertEqual(book.active["C3"].value, 102)
        self.assertEqual(book.active["G3"].value, self.card(2)["composition"])
        book.close()

    def test_retry_keeps_price_if_new_card_has_none(self):
        broken = self.jsonfile("ошибка", [{**self.card(99), "composition": None,
                                             "status": "error", "error": "Ошибка загрузки"}])
        fixed = self.jsonfile("карточка", {**self.card(99), "price": None})
        first = import_json(broken,root=self.root)
        retry = import_json(fixed,root=self.root,append=first["run"])
        self.assertEqual((retry["rows"],retry["with_errors"],retry["enriched"]),(1,0,1))
        row = json.loads(Path(retry["files"]["json"]).read_text(encoding="utf-8"))[0]
        self.assertEqual(row["price"],199)
        self.assertIn("Panthenol",row["composition"])

    def test_bad_file_leaves_all_data_unchanged(self):
        first = import_json(self.jsonfile("a",self.card(1)),root=self.root)
        folder = self.root / first["run"]
        snapshot = {p:p.read_bytes() for p in folder.iterdir() if p.suffix in (".xlsx",".json",".csv")}
        file = self.jsonfile("b",self.card(2))
        bad = self.jsonfile("сломанный",{"sku":"777","url":"https://www.ozon.ru/product/other-555/"})
        with self.assertRaisesRegex(ValueError,"сломанный"):
            import_json([file,bad],root=self.root,append=first["run"])
        for p, original in snapshot.items():
            self.assertEqual(p.read_bytes(),original)

    def test_rollback_if_output_is_locked(self):
        first = import_json(self.jsonfile("a",self.card(1)),root=self.root)
        paths = [Path(p) for p in first["files"].values()]
        snapshot = [p.read_bytes() for p in paths]
        replace = Path.replace
        def fail_csv(temp, target):
            if target == paths[1]:
                raise PermissionError("locked")
            return replace(temp,target)
        with patch.object(Path,"replace",fail_csv), self.assertRaises(PermissionError):
            import_json(self.jsonfile("b",self.card(2)),root=self.root,append=first["run"])
        self.assertEqual(snapshot,[p.read_bytes() for p in paths])

    def test_invalid_append_target(self):
        run = self.root / "other"
        run.mkdir()
        (run/"state.json").write_text("{}",encoding="utf-8")
        with self.assertRaises(ValueError):
            import_json(self.jsonfile("a",self.card(1)),root=self.root,append="other")
