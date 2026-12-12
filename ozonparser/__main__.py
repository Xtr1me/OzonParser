"""CLI for Windows users and agents. Only a summary goes to stdout."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .jobs import PRESETS, collect, import_json
from .session import MODES, STORE_URL, extension_detected


def parser():
    cli = argparse.ArgumentParser(prog="ozon", description="Сбор товаров из открытых страниц Ozon.")
    cli.add_argument("--version", action="version", version=__version__)
    sub = cli.add_subparsers(dest="action", required=True)

    def options(cmd):
        cmd.add_argument("--mode", choices=MODES, help="Окно Chrome, фоновый, отдельный профиль или расширение")
        cmd.add_argument("--preset", choices=PRESETS, default="cosmetics",
                         help="cosmetics — состав, general — описание, quick — только выдача")
        cmd.add_argument("--limit", type=int, default=50, help="От 1 до 500, по умолчанию 50")

    search = sub.add_parser("search", help="Поиск по тексту или ссылке на выдачу")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--current", action="store_true", help="Взять открытую выдачу из расширения")
    options(search)
    items = sub.add_parser("items", help="Список артикулов или прямых ссылок на товары")
    items.add_argument("skus", nargs="+")
    options(items)
    items.set_defaults(limit=500)
    restart = sub.add_parser("resume", help="Продолжить прерванный сбор или повторить ошибки")
    restart.add_argument("run", help="Имя папки внутри results")
    restart.add_argument("--mode", choices=MODES)
    file = sub.add_parser("import", help="Собрать один Excel, CSV и JSON из одного или нескольких файлов")
    file.add_argument("source", nargs="+", type=Path)
    file.add_argument("--append", metavar="RUN", help="Добавить в существующую подборку по имени папки импорта")
    file.add_argument("--preset", choices=PRESETS, default="cosmetics")
    sub.add_parser("demo", help="Два товара с диска в Chrome. Сетевой доступ к Ozon не нужен")
    sub.add_parser("doctor", help="Диагностика локальной установки")
    sub.add_parser("profile", help="Открыть отдельный профиль Chrome для входа вручную")
    sub.add_parser("gui", help="Открыть окно программы")
    return cli


def doctor():
    from importlib.metadata import version
    from .browser import _extractor
    from .session import ROOT
    return dict(status="ready", project=str(ROOT), python=sys.version.split()[0],
                playwright=version("playwright"), openpyxl=version("openpyxl"),
                extractor=bool(_extractor()), extension_detected=extension_detected(),
                extension_store=STORE_URL)


def execute(args, progress):
    if args.action == "doctor":
        return doctor()
    if args.action == "profile":
        from .session import prepare_profile
        return prepare_profile(progress)
    if args.action == "demo":
        return collect(demo=True, progress=progress)
    if args.action == "import":
        return import_json(args.source, preset=args.preset, append=args.append)
    if args.action == "resume":
        return collect(resume=args.run, mode=args.mode, progress=progress)
    if args.action == "items" and args.preset == "quick":
        raise ValueError("Для артикулов используйте cosmetics или general.")
    return collect(getattr(args, "query", ""), current=getattr(args, "current", False),
                   skus=getattr(args, "skus", ()), limit=args.limit, mode=args.mode,
                   preset=args.preset, progress=progress)


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.action == "gui":
        from .desktop import main as gui
        gui()
        return 0
    try:
        result = execute(args, lambda text: print(text, file=sys.stderr, flush=True))
    except (OSError, ValueError, RuntimeError) as exc:
        result = {"status": "error", "message": str(exc)}
    except Exception as exc:
        result = {"status": "error", "message": f"Не удалось выполнить операцию ({type(exc).__name__})."}
    print(json.dumps(result, ensure_ascii=False))
    return {"ok": 0, "demo": 0, "imported": 0, "ready": 0, "short": 3, "partial": 3,
            "empty": 3, "blocked": 4, "stopped": 5}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
