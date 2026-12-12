"""Navigate public Ozon pages and extract rendered results."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import cache
from time import monotonic
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from .quality import has_detail
from .session import ASSETS, selected_search


class AccessRequired(RuntimeError):
    """The site requires sign-in or has restricted access."""


class PageError(RuntimeError):
    """The page failed to load or showed unexpected content."""


_HOME = "https://www.ozon.ru"
_HOSTS = {"www.ozon.ru", "ozon.ru"}
_PRODUCT_MISSING = re.compile(
    r"^(?:404(?:\s|$)|(?:этот\s+)?товар\s+не\s+найден|страница\s+не\s+найдена)",
    re.IGNORECASE,
)
_PRODUCT_PATH = re.compile(r"^/product/((?:[^/]*-)?(\d+))(?=/|$)")


@cache
def _extractor() -> str:
    path = ASSETS / "extension" / "extract.js"
    source = path.read_text(encoding="utf-8-sig")
    return f"({source})"


def _read(page: Page, action: str, **args) -> dict:
    try:
        result = page.evaluate(_extractor(), {"action": action, **args})
    except PlaywrightError as error:
        raise PageError("Не удалось прочитать страницу Ozon.") from error
    if result.get("gate"):
        raise AccessRequired(f"Ozon: {result['gate']}.")
    return result


def _check_path(page: Page, path: str) -> None:
    try:
        actual = urlsplit(page.url)
    except ValueError as error:
        raise PageError("Неверный адрес страницы Ozon.") from error
    matches_path = (selected_search(page.url) if path == "/search" else
                    actual.path == path.rstrip("/") or actual.path.startswith(path.rstrip("/") + "/"))
    if actual.hostname not in _HOSTS or actual.scheme != "https" or not matches_path:
        _read(page, "access")
        raise PageError("Ozon перенаправил на другую страницу.")


def _navigate(page: Page, url: str, path: str) -> None:
    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
    except PlaywrightError as error:
        try:
            _read(page, "access")
        except PageError:
            pass
        raise PageError("Не удалось открыть страницу Ozon.") from error
    if response and response.status in {401, 403, 429}:
        raise AccessRequired(f"Ozon ограничил доступ (HTTP {response.status}).")
    if response and response.status >= 400:
        _read(page, "access")
        raise PageError(f"Ozon вернул HTTP {response.status}.")
    _check_path(page, path)


def _pause(page: Page, milliseconds: int = 250) -> None:
    try:
        page.wait_for_timeout(milliseconds)
    except PlaywrightError as error:
        raise PageError("Страница Ozon недоступна.") from error


def _wait_ready(page: Page, action: str, seconds: float = 10) -> None:
    deadline = monotonic() + seconds
    while not _read(page, action)["ready"]:
        if monotonic() >= deadline:
            raise PageError("Страница Ozon не загрузила ожидаемые данные.")
        _pause(page)


def _search_url(query: str) -> str:
    query = query.strip()
    if not query:
        raise PageError("Пустой поисковый запрос.")
    if query.startswith(("https://", "http://")):
        try:
            parsed = urlsplit(query)
        except ValueError as error:
            raise PageError("Неверная ссылка на поиск Ozon.") from error
        if selected_search(query):
            return parsed._replace(fragment="").geturl()
        raise PageError("Ссылка должна вести на поиск или категорию Ozon.")
    return f"{_HOME}/search/?{urlencode({'text': query})}"


def search(
    page: Page,
    query: str,
    limit: int,
    *,
    on_progress: Callable[[int], None] | None = None,
) -> list[dict]:
    """Collect unique products in their order of appearance in the results."""
    if limit <= 0:
        return []
    if query:
        _navigate(page, _search_url(query), "/search")
    else:
        _check_path(page, "/search")
    _wait_ready(page, "readySearch")
    records: dict[str, dict] = {}
    visited = {page.url}
    empty_pages = 0
    misses = 0

    def scan() -> None:
        snapshot = _read(page, "search", limit=limit + len(records))
        for item in snapshot["items"]:
            previous = records.get(item["sku"])
            if previous is not None:
                for key in ("title", "price"):
                    if previous[key] is None:
                        previous[key] = item[key]
                continue
            if len(records) == limit:
                return
            records[item["sku"]] = {**item, "rank": len(records) + 1}
            if on_progress is not None:
                on_progress(len(records))

    scan()
    while len(records) < limit:
        before = len(records)
        if misses < 2:
            _read(page, "scrollSearch")
        else:
            if not query:
                # Do not navigate or click pagination links in a user's shared tab.
                break
            next_page = _read(page, "pagination")["next"]
            if not next_page:
                break
            if isinstance(next_page, str):
                if next_page in visited:
                    break
                visited.add(next_page)
                _navigate(page, next_page, "/search")
                visited.add(page.url)
                _wait_ready(page, "readySearch", seconds=5)
                scan()
                if len(records) > before:
                    misses = 0
                    empty_pages = 0
                else:
                    empty_pages += 1
                    if empty_pages >= 2:
                        break
                continue
        deadline = monotonic() + (4 if misses >= 2 else 1.8)
        while len(records) == before and monotonic() < deadline:
            _pause(page, 350)
            _check_path(page, "/search")
            scan()
        if len(records) > before:
            misses = 0
            empty_pages = 0
        elif misses >= 2:
            break
        else:
            misses += 1
    return list(records.values())


def _product_url(url: str, sku: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise PageError("Неверная ссылка на товар Ozon.") from error
    match = _PRODUCT_PATH.match(parsed.path)
    if parsed.scheme != "https" or parsed.netloc.lower() not in _HOSTS or not match:
        raise PageError("Ссылка должна вести на карточку товара Ozon.")
    if match[2] != sku:
        raise PageError(f"SKU в ссылке {match[2]}, ожидался {sku}.")
    return f"{_HOME}/product/{match[1]}/"


def _product_data(page: Page, sku: str) -> dict:
    _check_path(page, "/product/")
    data = _read(page, "product", sku=sku)
    data["characteristics"] = {k: v for k, v in data.get("characteristics", {}).items()
                               if k.strip() and has_detail(v)}
    if data.get("wrongSku"):
        raise PageError(f"Ozon показал SKU {data['wrongSku']}, ожидался {sku}.")
    if _PRODUCT_MISSING.match(data.get("title") or ""):
        raise PageError(f"Ozon не нашёл товар SKU {sku}.")
    return data


def product(page: Page, url: str, sku: str, *, need_composition: bool = True,
            check: Callable[[], None] = lambda: None) -> dict:
    """Collect the requested product and load its description when available."""
    url = _product_url(url, sku)
    _navigate(page, url, "/product/")
    _wait_ready(page, "readyProduct")
    data = _product_data(page, sku)

    def wait_for(field, timeout):
        properties = field == "characteristics"
        action = "openCharacteristics" if properties else "openDescription"
        target = "characteristics" if properties else "description"
        deadline = monotonic() + timeout
        next_scroll, attempts = 0.0, 0
        opened = False
        while not data.get(field) and monotonic() < deadline:
            check()
            if monotonic() >= next_scroll:
                if not opened and attempts % 2 == 0:
                    opened = _read(page, action, sku=sku)["opened"]
                    if opened:
                        next_scroll = monotonic() + 1.8
                if monotonic() >= next_scroll:
                    _read(page, "scrollProduct", sku=sku, target=target)
                    attempts += 1
                    if attempts == 7:
                        opened = False
                    next_scroll = monotonic() + 1
            _pause(page, 450)
            latest = _product_data(page, sku)
            data["characteristics"].update(latest["characteristics"])
            if properties and data.get("composition"):
                latest.pop("composition", None)
                latest.pop("composition_source", None)
            data.update({key: value for key, value in latest.items()
                         if key != "characteristics" and value not in (None, "")})

    # The two widgets can appear in either order. Never discard an earlier field on scroll.
    if need_composition:
        wait_for("composition", 19)
    elif not data.get("characteristics"):
        wait_for("description", 5)
    wait_for("characteristics", 5.5)
    if not data["title"]:
        raise PageError(f"В карточке Ozon отсутствует название товара SKU {sku}.")
    data["url"] = data["url"] or url
    return data
