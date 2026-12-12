"""Verify the standalone browser writer with Python's ZIP and Excel readers."""
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from openpyxl import load_workbook


_SCRIPT = Path(__file__).resolve().parents[1] / "extension" / "xlsx.js"
_NODE = shutil.which("node")
_GENERATE = """
const fs = require('node:fs');
const vm = require('node:vm');
if (process.argv[2] === 'store') globalThis.CompressionStream = undefined;
if (process.argv[2] === 'no-raw') globalThis.CompressionStream = class {constructor() {throw Error();}};
vm.runInThisContext(fs.readFileSync(process.argv[1], 'utf8'));
globalThis.ozonWorkbook(JSON.parse(fs.readFileSync(0, 'utf8'))).then(async blob => {
  if (blob.type !== 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') {
    throw new Error('Invalid XLSX type');
  }
  process.stdout.write(Buffer.from(await blob.arrayBuffer()));
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


@unittest.skipUnless(_NODE, "Node.js is needed to exercise the browser writer")
class BrowserXlsxTests(unittest.TestCase):
    def generate(self, rows, mode="native"):
        run = subprocess.run(
            [_NODE, "-e", _GENERATE, str(_SCRIPT), mode],
            input=json.dumps(rows, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", errors="replace"))
        return run.stdout

    def test_cells_filters_styles_and_ozon_hyperlinks(self):
        sku = "00123456789012345678"
        url = f"https://www.ozon.ru/product/maska-{sku}/"
        formula = '=HYPERLINK("https://example.test/","Вредная ссылка")'
        data = self.generate([
            {
                "rank": 1, "title": formula, "price": "1\u202f234,56 ₽",
                "price_card": 1120, "price_regular": "1399 руб.", "brand": "<бренд>&\"",
                "composition": "Aqua,\nГлицерин.", "description": "Свойства\t& \x03 <уход>",
                "characteristics": {"Объём": "350 мл", "Назначение": "Для волос"},
                "rating": "4,8", "reviews": "1\u00a0234", "sku": sku, "url": url,
                "status": "error", "issues": ["Проверить цену", "Переснять описание"],
                "composition_source": "json_ld", "collected_at": "2026-12-12T18:00:00Z",
            },
            {
                "rank": 2, "title": "Маска 2", "price": "+1+2", "sku": "42",
                "url": "https://ozon.ru.example.test/product/fake-42/", "status": "listing",
            },
            {
                "rank": 3, "sku": "43", "url": "https://www.ozon.ru/product/wrong-44/",
                "status": "error", "error": "Карточка недоступна.",
            },
            {"rank": 4, "sku": "44", "url": "https://www.ozon.ru/product/track-44/?identity=1"},
        ])
        with ZipFile(BytesIO(data)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn(archive.getinfo("xl/worksheets/sheet1.xml").compress_type, (ZIP_DEFLATED, ZIP_STORED))
            sheet_xml = archive.read("xl/worksheets/sheet1.xml")
            self.assertNotIn(b"<f>", sheet_xml)
            self.assertIn(b't="inlineStr"', sheet_xml)

        with BytesIO(data) as stream:
            workbook = load_workbook(stream)
            self.addCleanup(workbook.close)
            self.assertEqual(workbook.sheetnames, ["Товары"])
            sheet = workbook.active
            self.assertEqual(sheet.freeze_panes, "C2")
            self.assertEqual(sheet.auto_filter.ref, "A1:Q5")
            self.assertEqual(list(next(sheet.values)), [
                "№", "Название", "Цена, ₽", "С картой, ₽", "Без карты, ₽", "Бренд", "Состав",
                "Описание", "Характеристики", "Рейтинг", "Отзывы", "Артикул", "Ссылка",
                "Состояние", "Проверить", "Источник состава", "Дата сбора",
            ])
            self.assertEqual(sheet["B2"].value, formula)
            self.assertEqual(sheet["B2"].data_type, "s")
            self.assertEqual(sheet["C2"].value, 1234.56)
            self.assertEqual(sheet["D2"].value, 1120)
            self.assertEqual(sheet["E2"].value, 1399)
            self.assertIn("₽", sheet["C2"].number_format)
            self.assertTrue(sheet["C2"].font.bold)
            self.assertEqual(sheet["F2"].value, "<бренд>&\"")
            self.assertEqual(sheet["H2"].value, "Свойства\t&  <уход>")
            self.assertEqual(sheet["I2"].value, "Объём — 350 мл\nНазначение — Для волос")
            self.assertTrue(sheet["I2"].alignment.wrap_text)
            self.assertEqual((sheet["J2"].value, sheet["K2"].value), (4.8, 1234))
            self.assertEqual((sheet["L2"].value, sheet["L2"].data_type, sheet["L2"].number_format), (sku, "s", "@"))
            self.assertEqual(sheet["M2"].value, "Открыть на Ozon")
            self.assertEqual(sheet["M2"].hyperlink.target, url)
            self.assertEqual(sheet["N2"].value, "Ошибка")
            self.assertEqual(sheet["N2"].fill.fgColor.rgb, "FFFFF0D6")
            self.assertEqual(sheet["O2"].value, "Проверить цену Переснять описание")
            self.assertEqual(sheet["P2"].value, "Данные карточки")
            self.assertEqual(sheet["C3"].value, "+1+2")
            self.assertEqual(sheet["O4"].value, "Карточка недоступна.")
            for address in ("M3", "M4", "M5"):
                self.assertIsNone(sheet[address].hyperlink)

    def test_fallback_zip_long_utf16_text_and_empty_table(self):
        long = "🧪" * 32767 + "<лишнее>"
        for mode in ("store", "no-raw"):
            with self.subTest(mode=mode):
                data = self.generate([{"sku": 42, "composition": long, "description": "Строка\n" * 300}], mode)
                with ZipFile(BytesIO(data)) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertTrue(all(info.compress_type == ZIP_STORED for info in archive.infolist()))
                workbook = load_workbook(BytesIO(data))
                try:
                    sheet = workbook.active
                    text = sheet["G2"].value
                    self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 32767)
                    self.assertTrue(text.endswith("… [полный текст в JSON]"))
                    self.assertNotIn("�", text)
                    self.assertEqual(sheet["H2"].value.count("\n"), 253)
                    self.assertEqual(sheet["L2"].value, "42")
                finally:
                    workbook.close()

        workbook = load_workbook(BytesIO(self.generate([])))
        try:
            self.assertEqual(workbook.active.max_row, 1)
            self.assertEqual(workbook.active.max_column, 17)
            self.assertEqual(workbook.active.auto_filter.ref, "A1:Q1")
        finally:
            workbook.close()


if __name__ == "__main__":
    unittest.main()
