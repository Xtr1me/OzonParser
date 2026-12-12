"""Resumable, single-browser product collection. Local workspaces have no agent dependency."""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import Error as BrowserError

from . import browser
from .output import export, publish_import, save_json
from .quality import has_characteristics, has_detail, issues, summary
from .session import ASSETS, ROOT, MODES, session, selected_search

RESULTS = ROOT / "results"
PRESETS = ("cosmetics", "general", "quick")
FIXTURES = ASSETS / "tests" / "fixtures"
LIMIT = 500


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def folder_for(name, root=None):
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise ValueError("Неверное имя запуска.")
    parent = (root or RESULTS).resolve()
    child = (parent / name).resolve()
    if child.parent != parent:
        raise ValueError("Выберите запуск в папке results.")
    return child


def start_folder(label, root=None):
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + label + "-" + uuid4().hex[:6]
    folder = folder_for(run_id, root)
    folder.mkdir(parents=True)
    return folder


def _parse_sku(value):
    text = str(value).strip()
    if re.fullmatch(r"[0-9]{1,20}", text):
        return text
    parts = urlsplit(text)
    if parts.scheme == "https" and parts.netloc.lower() in {"ozon.ru", "www.ozon.ru"}:
        match = re.fullmatch(r"/product/(?:[^/]*-)?([0-9]{1,20})/?", parts.path)
        if match:
            return match[1]
    raise ValueError("Ожидается числовой артикул или ссылка на товар ozon.ru/product/.")


def _from_skus(values, limit):
    skus = dict.fromkeys(_parse_sku(v) for v in values)
    return [{"rank": i, "sku": sku, "url": f"https://www.ozon.ru/product/{sku}/"}
            for i, sku in enumerate(list(skus)[:limit], 1)]


def _annotate(data, preset, status):
    item = dict(data)
    item["status"] = status
    item["issues"] = issues(item, need_composition=preset == "cosmetics")
    item["collected_at"] = now()
    return item


def _report(folder, rows, status, message, **counts):
    coverage = summary(rows)
    report = {
        "run": folder.name,
        "status": status, "message": message,
        **counts,
        "rows": len(rows),
        "prices": coverage["filled"]["price"],
        "compositions": coverage["filled"]["composition"],
        "characteristics": coverage["filled"]["characteristics"],
        "descriptions": coverage["filled"]["description"],
        "warnings": sum(bool(item.get("issues")) for item in rows),
        "with_errors": sum(item["status"] == "error" for item in rows),
    }
    if status == "imported":
        publish_import(folder, rows, report, coverage)
    else:
        report["files"] = export(folder, rows)
        save_json(folder / "summary.json", {**report, "coverage": coverage})
    return report


def _read_items(path):
    """Validate all inputs before changing an existing collection."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} — ошибка JSON в строке {exc.lineno}, столбце {exc.colno}.") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path.name} — требуется файл UTF-8.") from exc
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path.name} — ожидается карточка или непустой список товаров.")
    for i, original in enumerate(data, 1):
        try:
            if not isinstance(original, dict):
                raise ValueError("Ожидается объект с полями товара.")
            row = dict(original)
            sku = _parse_sku(row.get("sku") or row.get("url") or "")
            if row.get("url") and _parse_sku(row["url"]) != sku:
                raise ValueError("Артикул и ссылка относятся к разным товарам.")
            url = browser._product_url(row.get("url") or f"https://www.ozon.ru/product/{sku}/", sku)
        except (ValueError, browser.PageError) as exc:
            raise ValueError(f"{path.name}, позиция {i} — {exc}") from exc
        row.update(sku=sku, title=row.get("title") or row.get("name"), url=url)
        yield row


def collection_info(folder):
    """Only import jobs own a mutable collection. Search jobs keep a separate resume state."""
    if not folder or (folder / "state.json").exists():
        return None
    data_path = folder / "products.json"
    summary_path = folder / "summary.json"
    if not all(p.is_file() and p.resolve().parent == folder for p in (data_path, summary_path)):
        return None
    report = json.loads(summary_path.read_text(encoding="utf-8"))
    return report if isinstance(report, dict) and report.get("status") == "imported" else None


def _merge_item(previous, incoming):
    """Keep the original order and non-empty fields. Upgrade failed records on success."""
    failed = previous.get("status") == "error" or previous.get("error")
    if failed and not incoming.get("error") and incoming.get("status") != "error":
        values = {k: v for k, v in incoming.items()
                  if k not in {"rank", "source_rank"} and v not in (None, "", [], {})}
        return {**previous, **values, "status": "import", "error": None}
    row = dict(previous)
    for key, value in incoming.items():
        if key in {"rank", "issues", "status", "error", "collected_at", "source_rank"}:
            continue
        if key == "characteristics":
            old = row.get(key)
            if not has_characteristics(old) and has_characteristics(value):
                row[key] = value
            elif isinstance(old, dict) and isinstance(value, dict):
                additions = {k: v for k, v in value.items() if not has_detail(old.get(k)) and has_detail(v)}
                row[key] = {**old, **additions}
            continue
        if row.get(key) in (None, "", [], {}) and value not in (None, "", [], {}):
            row[key] = value
    return row


def import_json(source, *, preset="cosmetics", root=None, append=None):
    """Merge a filename or a sequence of files. Append only on explicit request."""
    sources = [source] if isinstance(source, (str, Path)) else list(source)
    if not sources:
        raise ValueError("Не выбраны файлы JSON.")
    incoming = [row for filename in sources for row in _read_items(Path(filename))]
    folder = folder_for(append, root) if append else start_folder("import", root)
    if not folder.is_dir():
        raise ValueError("Выбранная подборка не найдена.")
    with _lock(folder):
        previous = collection_info(folder) if append else None
        if append and not previous:
            raise ValueError("Выберите ранее импортированную подборку или откройте её products.json вместе с новыми файлами.")
        by_id = {}
        if previous:
            preset = previous.get("preset") or preset
            for row in _read_items(folder / "products.json"):
                by_id[row["sku"]] = row
        before = len(by_id)
        enriched = set()
        for row in incoming:
            sku = row["sku"]
            if sku in by_id:
                merged = _merge_item(by_id[sku], row)
                if merged != by_id[sku]:
                    enriched.add(sku)
                    by_id[sku] = merged
            else:
                by_id[sku] = row
        added = len(by_id) - before
        duplicates = len(incoming) - added
        info = dict(incoming=len(incoming), source_files=len(sources), added=added,
                    duplicates=duplicates, enriched=len(enriched), preset=preset)
        if previous and not added and not enriched:
            return {**previous, **info, "message": "Все выбранные товары уже есть в подборке. Файлы не изменились."}
        rows = []
        for rank, row in enumerate(by_id.values(), 1):
            if row.get("rank") and row["rank"] != rank:
                row.setdefault("source_rank", row["rank"])
            row["rank"] = rank
            item = _annotate(row, preset, "import")
            item["collected_at"] = row.get("collected_at") or None
            if row.get("status") == "error" or row.get("error"):
                item["status"] = "error"
                item["issues"].insert(0, str(row.get("error") or "Ошибка при сборе в расширении."))
            rows.append(item)
        msg = f"Файлов — {len(sources)}. Добавлено товаров — {added}."
        if duplicates:
            msg += f" Совпадений по артикулу — {duplicates}."
        if enriched:
            msg += f" Дополнено карточек — {len(enriched)}."
        return _report(folder, rows, "imported", msg, **info)


def _demo_route(route):
    # No internet requests. Exercise the same search and product code with fixed HTML.
    parts = urlsplit(route.request.url)
    mapping = {"4299786396": "masil.html", "1234567890": "product-card.html"}
    if selected_search(route.request.url):
        name = "search.html"
    elif parts.path.startswith("/product/"):
        name = mapping.get(_parse_sku(route.request.url))
    else:
        name = None
    if not name or parts.hostname != "www.ozon.ru":
        route.abort()
        return
    route.fulfill(content_type="text/html; charset=utf-8", body=(FIXTURES / name).read_bytes())


class Stopped(Exception):
    pass


@contextmanager
def _lock(folder):
    # Windows releases the file lock even on a hard shutdown.
    import msvcrt
    with (folder / ".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Этот сбор уже запущен. Дождитесь его завершения.") from exc
        yield


def collect(query="", *, limit=50, mode=None, preset="cosmetics", current=False,
            skus=(), demo=False, resume=None, root=None, progress=lambda s: None,
            cancelled=lambda: False):
    """Run one job. Each success is checkpointed, errors remain retryable."""
    if resume:
        folder = folder_for(resume, root)
        if not (folder / "state.json").is_file():
            raise ValueError("Не найден запуск для продолжения.")
    else:
        if demo:
            query, limit, mode, current, skus = "демонстрация", 2, "headless", False, ()
        if not 1 <= limit <= LIMIT or preset not in PRESETS:
            raise ValueError(f"Количество товаров должно быть от 1 до {LIMIT}.")
        if sum((bool(str(query).strip()), bool(current), bool(skus))) != 1:
            raise ValueError("Выберите один источник — запрос, открытую выдачу или артикулы.")
        if query:
            browser._search_url(query)
        listings = _from_skus(skus, limit) if skus else []
        if current and mode not in (None, "extension"):
            raise ValueError("Для текущей вкладки требуется расширение.")
        mode = mode or ("extension" if current else "chrome")
        state = {"query": str(query).strip(), "current": current, "demo": demo, "limit": limit,
                 "preset": preset, "mode": mode, "listings": listings, "done": {}}
        folder = start_folder("demo" if demo else "run", root)
        save_json(folder / "state.json", state)

    with _lock(folder):
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        demo = state["demo"]
        opt = "headless" if demo else (mode or state["mode"])
        if opt not in MODES:
            raise ValueError("Неизвестный режим браузера.")
        if state["current"] and not state["listings"] and opt != "extension":
            raise ValueError("Для чтения открытой выдачи нужен режим расширения.")
        state["mode"] = opt
        listings, done = state["listings"], state["done"]
        preset = state["preset"]
        limit = state["limit"]
        stop = folder / "stop"
        stop.unlink(missing_ok=True)

        def check():
            if cancelled() or stop.is_file():
                raise Stopped

        def found(n):
            check()
            if n == 1 or n % 10 == 0:
                progress(f"Найдено уникальных товаров — {n} из {limit}")

        def pending(item):
            return done.get(item["sku"], {}).get("status") in {None, "error"}

        def run():
            nonlocal listings
            if listings and not any(pending(item) for item in listings):
                return
            check()
            if opt == "extension":
                progress("В Chrome подтвердите подключение и выберите вкладку Ozon.")
            with session(opt, current=state["current"] and not listings) as (page, shared):
                if demo:
                    page.route("**/*", _demo_route)
                if not listings:
                    progress("Получаю выдачу…")
                    listings = browser.search(shared or page, state["query"], limit, on_progress=found)
                    state["listings"] = listings
                    save_json(folder / "state.json", state)
                for i, listing in enumerate(listings, 1):
                    if not pending(listing):
                        continue
                    check()
                    sku = listing["sku"]
                    progress(f"Товар {i} из {len(listings)} · {sku}")
                    if preset == "quick":
                        row = _annotate(listing, preset, "listing")
                    else:
                        try:
                            detail = browser.product(page, listing["url"], sku,
                                                     need_composition=preset == "cosmetics", check=check)
                            if detail["sku"] != sku:
                                raise browser.PageError("Артикул в карточке не совпал с выдачей.")
                            merged = {**listing, **{k: v for k, v in detail.items() if v is not None}}
                            row = _annotate(merged, preset, "demo" if demo else "ok")
                        except browser.PageError as exc:
                            if page.is_closed():
                                raise Stopped from exc
                            row = _annotate(listing, preset, "error")
                            row["issues"].insert(0, str(exc))
                    done[sku] = row
                    save_json(folder / "state.json", state)

        progress(f"Запуск {folder.name}")
        status, message = "ok", "Сбор завершён."
        try:
            run()
            if not listings:
                status, message = "empty", "Поиск не нашёл товаров."
            elif any(pending(item) for item in listings):
                status, message = "partial", "Часть карточек не загрузилась. Сбор можно продолжить."
            elif demo:
                status, message = "demo", "Офлайн-проверка. Показаны примеры, цены неактуальны."
            elif len(listings) < limit and (state["query"] or state["current"]):
                status, message = "short", f"Получено {len(listings)} из {limit} запрошенных товаров."
        except browser.AccessRequired as exc:
            status = "blocked"
            message = f"{exc} Сбор остановлен. Проверьте Ozon в Chrome и продолжите после восстановления доступа."
        except (Stopped, KeyboardInterrupt):
            status, message = "stopped", "Сбор остановлен. Уже обработанные карточки сохранены."
        except BrowserError as exc:
            status = "browser_error"
            message = ("Не удалось подключиться к расширению. Проверьте установку и выбор вкладки."
                       if opt == "extension" else
                       "Chrome недоступен. Проверьте его установку и закройте другие окна профиля парсера.")
            progress(str(exc).splitlines()[0][:130].split("://")[0])
        except (browser.PageError, RuntimeError) as exc:
            status, message = "error", str(exc)
        rows = [done[item["sku"]] for item in listings if item["sku"] in done]
        save_json(folder / "state.json", state)
        return _report(folder, rows, status, message, preset=preset, found=len(listings), requested=limit,
                       processed=sum(row["status"] != "error" for row in rows))
