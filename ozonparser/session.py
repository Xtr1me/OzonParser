"""A single Playwright lifecycle per run. Never close tabs selected by the user."""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError, sync_playwright


STORE_URL = "https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm"
EXT_ID = STORE_URL.rsplit("/", 1)[-1]
ASSETS = Path(__file__).resolve().parents[1]
ROOT = Path(sys.executable).parent if getattr(sys, "frozen", False) else ASSETS
MODES = ("chrome", "headless", "profile", "extension")


def extension_detected() -> bool:
    """Check only the Playwright extension directory in standard Chrome locations."""
    chrome = Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/User Data"
    return any((path / "Extensions" / EXT_ID).is_dir()
               for path in (chrome / "Default", *chrome.glob("Profile *")))


def selected_search(url: str) -> bool:
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc.lower() in {"www.ozon.ru", "ozon.ru"}
            and (parsed.path in {"/search", "/category"} or parsed.path.startswith(("/search/", "/category/"))))


@contextmanager
def session(mode: str, *, current=False):
    """Provide one working tab and, optionally, the explicitly shared search tab."""
    if mode not in MODES or (current and mode != "extension"):
        raise ValueError("Для текущей выдачи нужен режим расширения Chrome.")
    with sync_playwright() as pw:
        browser = context = work = None
        try:
            if mode == "extension":
                browser = pw.chromium.connect_over_cdp(
                    "extension://chrome", timeout=120000, no_defaults=True,
                    headers={"x-playwright-extension-client-name": "OzonParser",
                             "x-playwright-extension-tab-group-title": "OzonParser",
                             "x-playwright-extension-close-tabs-on-disconnect": "false"},
                )
                if not browser.contexts:
                    raise RuntimeError("В Chrome не выбран профиль. Повторите подключение.")
                context = browser.contexts[0]
            elif mode == "profile":
                data = ROOT / ".private" / "chrome"
                data.mkdir(exist_ok=True, parents=True)
                context = pw.chromium.launch_persistent_context(
                    str(data), channel="chrome", headless=False, locale="ru-RU",
                    accept_downloads=False, no_viewport=True,
                )
            else:
                browser = pw.chromium.launch(channel="chrome", headless=mode == "headless")
                context = browser.new_context(locale="ru-RU", accept_downloads=False)
            shared = None
            if current:
                selected = [p for p in context.pages if selected_search(p.url)]
                if len(selected) != 1:
                    raise RuntimeError("В расширении выберите одну вкладку с поиском или категорией Ozon.")
                shared = selected[0]
            if mode == "profile" and context.pages:
                work = context.pages[0]
            else:
                work = context.new_page()
            if work is not None:
                work.set_default_timeout(12000)
            yield work, shared
        finally:
            # With an extension only our own tab is closed. Leaving sync_playwright
            # disconnects the client without issuing Browser.close on personal Chrome.
            if mode == "extension":
                if work is not None:
                    with suppress(BrowserError):
                        work.close()
            elif context is not None:
                with suppress(BrowserError):
                    context.close()
            if mode != "extension" and browser is not None:
                with suppress(BrowserError):
                    browser.close()


def prepare_profile(progress):
    """The user controls the dedicated window. Never ask for or export credentials."""
    with session("profile") as (page, _):
        progress("Выберите регион или войдите вручную. Когда закончите, закройте окно этого профиля.")
        try:
            page.goto("https://www.ozon.ru/", wait_until="domcontentloaded", timeout=30000)
            if not page.is_closed():
                page.wait_for_event("close", timeout=0)
        except BrowserError:
            if not page.is_closed():
                raise
    return {"status": "ok", "message": "Отдельный профиль закрыт."}
