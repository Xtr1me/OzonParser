"""Write snapshots atomically. Use explicit string cells for untrusted seller text."""
from __future__ import annotations

import csv
import json
import re
import shutil
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

COLUMNS = [
    ("rank", "№", 7), ("title", "Название", 46), ("price", "Цена, ₽", 14),
    ("price_card", "С картой, ₽", 16), ("price_regular", "Без карты, ₽", 17),
    ("brand", "Бренд", 20), ("composition", "Состав", 70),
    ("description", "Описание", 60), ("characteristics", "Характеристики", 46),
    ("rating", "Рейтинг", 11), ("reviews", "Отзывы", 13), ("sku", "Артикул", 18),
    ("url", "Ссылка", 28), ("status", "Состояние", 19), ("issues", "Проверить", 46),
    ("composition_source", "Источник состава", 24), ("collected_at", "Дата сбора", 27)
]
_SAFE_URL = re.compile(r"https://(?:www\.)?ozon\.ru/product/[^/?#\s]+/?$")
_ILLEGAL = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\ufffe\uffff]")


@contextmanager
def staging_file(target: Path):
    tmp = target.with_name("." + target.stem + "-" + uuid4().hex + target.suffix)
    try:
        yield tmp
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, data):
    with staging_file(path) as temp:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
                        encoding="utf-8")


def display(row, key):
    value = row.get(key)
    if isinstance(value, dict):
        return "\n".join(f"{k} — {v}" for k, v in value.items())
    if isinstance(value, list):
        return " ".join(map(str, value))
    if key == "status":
        return {"ok": "Обработан", "listing": "Из выдачи", "error": "Ошибка",
                "import": "Из файла", "demo": "Пример"}.get(value, value)
    if key == "composition_source":
        return {"description": "Карточка", "json_ld": "Данные карточки",
                "characteristics": "Характеристики"}.get(value, value)
    return value


def save_csv(path, rows):
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    with staging_file(path) as tmp, tmp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow([label for _, label, _ in COLUMNS])
        for row in rows:
            writer.writerow([safe(display(row, key)) for key, *_ in COLUMNS])


def save_xlsx(path, rows):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo

    book = Workbook()
    sheet = book.active
    sheet.title = "Товары"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "C2"
    sheet.row_dimensions[1].height = 30
    for i, (_, label, width) in enumerate(COLUMNS, 1):
        col = get_column_letter(i)
        sheet.column_dimensions[col].width = width
        cell = sheet.cell(1, i, label)
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
        cell.fill = PatternFill("solid", fgColor="173653")
        cell.alignment = Alignment(vertical="center")
    for n, row in enumerate(rows, 2):
        sheet.row_dimensions[n].height = 88 if row.get("composition") or row.get("description") else 48
        for i, (key, _, _) in enumerate(COLUMNS, 1):
            v = display(row, key)
            cell = sheet.cell(n, i)
            link = False
            if isinstance(v, str):
                text = _ILLEGAL.sub("", v)
                if len(text) > 32767:
                    text = text[:32724] + "… [полный текст в JSON]"
                if key == "url" and _SAFE_URL.fullmatch(text) and len(text) < 2000:
                    cell.hyperlink = text
                    text = "Открыть на Ozon"
                    link = True
                cell.value = text
                cell.data_type = "s"
            else:
                cell.value = v
            if key.startswith("price"):
                cell.number_format = '#,##0.##" ₽"' if isinstance(v,float) and not v.is_integer() else '#,##0" ₽"'
            if key == "sku":
                cell.number_format = "@"
            if key == "reviews":
                cell.number_format = "#,##0"
            cell.font = Font(name="Calibri", size=11, color="0066BD" if link else "19364D",
                             underline="single" if link else None, bold=key == "price")
            fill = "F0F6FA" if n % 2 else "FFFFFF"
            if (key == "issues" and v) or (key == "status" and v == "Ошибка"):
                fill = "FFF0D6"
            cell.fill = PatternFill("solid", fgColor=fill)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    if rows:
        t = Table(displayName="OzonProducts", ref=sheet.dimensions)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=False)
        sheet.add_table(t)
    with staging_file(path) as tmp:
        book.save(tmp)
    book.close()


def export(folder: Path, rows: list[dict]):
    if not rows:
        return {}
    files = {}
    for ext, write in (("json", save_json), ("csv", save_csv), ("xlsx", save_xlsx)):
        path = folder / ("products." + ext)
        try:
            write(path, rows)
        except PermissionError:
            # A user may already be viewing the previous version in Excel.
            path = folder / ("products-" + uuid4().hex[:6] + "." + ext)
            write(path, rows)
        files[ext] = str(path)
    return files


def publish_import(folder: Path, rows: list[dict], report: dict, coverage: dict):
    """Render a full set before replacing files. Keep the prior export for recovery."""
    with TemporaryDirectory(prefix=".prepare-", dir=folder) as temp:
        work = Path(temp)
        save_xlsx(work / "products.xlsx", rows)
        save_csv(work / "products.csv", rows)
        save_json(work / "products.json", rows)
        report["files"] = {ext: str(folder / f"products.{ext}") for ext in ("json", "csv", "xlsx")}
        save_json(work / "summary.json", {**report, "coverage": coverage})
        names = ("products.xlsx", "products.csv", "products.json", "summary.json")
        previous = [name for name in names if (folder / name).is_file()]
        backup = work / "previous"
        if previous:
            if any((folder / name).resolve().parent != folder for name in previous):
                raise ValueError("Файлы подборки должны находиться в папке результата.")
            history = folder / "versions"
            if history.resolve().parent != folder:
                raise ValueError("Проверьте папку предыдущих версий.")
            history.mkdir(exist_ok=True)
            backup = history / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
            backup.mkdir()
            for name in previous:
                shutil.copy2(folder / name, backup / name)
        replaced = []
        try:
            # An open workbook is the most common reason for a failed update.
            for name in names:
                (work / name).replace(folder / name)
                replaced.append(name)
        except OSError as exc:
            for name in reversed(replaced):
                if name in previous:
                    shutil.copy2(backup / name, folder / name)
                else:
                    (folder / name).replace(work / name)
            if isinstance(exc, PermissionError):
                raise PermissionError("Закройте файлы подборки в Excel и повторите добавление.") from exc
            raise
