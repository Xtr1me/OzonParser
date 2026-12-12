"""Небольшие офлайн-проверки полноты выгрузки товаров."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping
from decimal import Decimal
from typing import Any


_EMPTY_TEXT = {
    "",
    "-",
    "—",
    "нет",
    "нет данных",
    "нет данных о составе",
    "не указано",
    "неизвестно",
    "отсутствует",
    "n/a",
    "na",
    "none",
    "null",
}
_COMPOSITION_MISSING = _EMPTY_TEXT | {
    "состав не указан",
    "нет состава",
    "состав отсутствует",
}
_PRICE_KEYS = ("price_card", "price", "price_regular")
_FILL_FIELDS = {
    "sku": ("sku",),
    "url": ("url",),
    "title": ("title", "name"),
    "rank": ("rank",),
    "price": _PRICE_KEYS,
    "price_card": ("price_card",),
    "price_regular": ("price_regular",),
    "rating": ("rating",),
    "reviews": ("reviews",),
    "brand": ("brand",),
    "composition": ("composition",),
    "description": ("description",),
}
_PRICE_NUMBER = re.compile(r"[+-]?\d[\d\s\u00a0\u202f.,]*")
_COMPONENT_SEPARATOR = re.compile(r"[,;•·\n\r]")


def _clean_text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def _is_present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().casefold() not in _EMPTY_TEXT
    if isinstance(value, Mapping):
        return bool(value)
    if isinstance(value, (list, tuple, set)):
        return bool(value)
    return True


def _first_text(row: Mapping[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = row.get(key)
        text = _clean_text(value)
        if text and text.casefold() not in _EMPTY_TEXT:
            return text
    return ""


def has_detail(value: Any) -> bool:
    # A named property can legitimately have the value "Нет".
    return _is_present(value) or _clean_text(value).casefold() == "нет"


def has_characteristics(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any(_clean_text(key) and has_detail(item) for key, item in value.items())
    return isinstance(value, (str, list)) and has_detail(value)


def _positive_price(value: Any) -> bool:
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        match = _PRICE_NUMBER.search(value)
        if match is None:
            return False
        normalized = re.sub(r"[\s\u00a0\u202f]", "", match.group(0))
        comma = normalized.rfind(",")
        dot = normalized.rfind(".")
        if comma >= 0 and dot >= 0:
            decimal_mark = "," if comma > dot else "."
            grouping_mark = "." if decimal_mark == "," else ","
            normalized = normalized.replace(grouping_mark, "")
            if decimal_mark == ",":
                normalized = normalized.replace(",", ".")
        elif comma >= 0:
            normalized = normalized.replace(",", ".")
        if normalized.count(".") > 1:
            pieces = normalized.split(".")
            if all(len(piece) == 3 for piece in pieces[1:]):
                normalized = "".join(pieces)
            else:
                return False
        try:
            number = Decimal(normalized)
        except Exception:
            return False
    else:
        try:
            number = Decimal(str(value))
        except Exception:
            return False
    return number.is_finite() and number > 0


def _composition_warning(value: Any) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return "Нет данных о составе."
    if not isinstance(value, str):
        return "Состав сохранён в неожиданном формате."

    text = " ".join(value.split())
    if text.casefold() in _COMPOSITION_MISSING:
        return "Нет данных о составе."
    if re.search(r"(?:\.{2,}|…|[,;])\s*$", text):
        return "Состав выглядит неполным: строка обрывается на многоточии или разделителе."

    components = [part.strip() for part in _COMPONENT_SEPARATOR.split(text) if part.strip()]
    if len(text) > 160 and len(components) < 3:
        return "Состав выглядит подозрительно: в длинной строке почти нет разделителей."
    if len(text) < 24 or len(components) < 3:
        return "Состав выглядит неполным: он слишком короткий или содержит мало компонентов."
    return None


def issues(row: dict, *, need_composition: bool = True) -> list[str]:
    """Вернуть замечания о полноте данных, без оценки свойств косметики."""
    if not isinstance(row, Mapping):
        return ["Ожидалась запись товара в виде словаря."]

    found: list[str] = []
    if not _first_text(row, ("title", "name")):
        found.append("Нет данных о названии товара.")

    prices = [row.get(key) for key in _PRICE_KEYS]
    if not any(_positive_price(value) for value in prices):
        if any(_is_present(value) for value in prices):
            found.append("Цена указана, но не распознана.")
        else:
            found.append("Нет данных о цене.")

    if need_composition:
        composition_warning = _composition_warning(row.get("composition"))
        if composition_warning:
            found.append(composition_warning)
    return found


def _sku_key(value: Any) -> str:
    key = _clean_text(value).casefold()
    return "" if key in _EMPTY_TEXT else key


def _composition_key(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    if value.strip().casefold() in _COMPOSITION_MISSING:
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        char for char in normalized
        if unicodedata.category(char)[0] in {"L", "N"}
    )


def summary(rows: list[dict]) -> dict:
    """Сводка заполнения и совпадений; сами совпадения не считаются ошибками."""
    filled = {
        field: sum(
            any(_is_present(row.get(key)) for key in keys)
            for row in rows
            if isinstance(row, Mapping)
        )
        for field, keys in _FILL_FIELDS.items()
    }
    filled["characteristics"] = sum(has_characteristics(row.get("characteristics"))
                                     for row in rows if isinstance(row, Mapping))

    sku_counts: Counter[str] = Counter()
    composition_skus: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        sku = _sku_key(row.get("sku"))
        if sku:
            sku_counts[sku] += 1
        composition = _composition_key(row.get("composition"))
        if composition and sku:
            composition_skus[composition].add(sku)

    duplicate_sku_groups = sum(count > 1 for count in sku_counts.values())
    duplicate_sku_rows = sum(count for count in sku_counts.values() if count > 1)
    same_composition_groups = sum(
        len(skus) > 1 for skus in composition_skus.values()
    )

    return {
        "records": len(rows),
        "filled": filled,
        "duplicate_sku_groups": duplicate_sku_groups,
        "duplicate_sku_rows": duplicate_sku_rows,
        "same_composition_different_sku_groups": same_composition_groups,
    }
