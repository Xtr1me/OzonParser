"""One local Excel export per browser native messaging process."""
from __future__ import annotations

import json
import os
import re
import stat
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from . import __version__


MAX_MESSAGE = 32 * 1024 * 1024
RUN_NAME = re.compile(r"[0-9]{8}-[0-9]{6}-import-[a-f0-9]{6}")
MARKER = ".native-excel.json"


class RequestError(ValueError):
    """An error whose message is safe to show in the popup."""


def checked_path(path):
    """Reject existing reparse points along the path and multiply linked files."""
    path = path.absolute()
    if os.name == "nt" and not re.fullmatch(r"[a-zA-Z]:", path.drive):
        raise RequestError("Нужна локальная папка программы на диске Windows.")
    for component in (*reversed(path.parents), path):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
            raise RequestError("В папке программы обнаружена файловая ссылка. Операция отменена.")
    return path


def validate(message):
    if not isinstance(message, dict):
        raise RequestError("Ожидается объект JSON.")
    action = message.get("action")
    if action == "ping" and set(message) == {"action"}:
        return
    if action not in ("open", "append"):
        raise RequestError("Неизвестная команда Excel.")
    keys = {"action", "collectionId", "rows"}
    if action == "append":
        keys.add("run")
    if set(message) != keys:
        raise RequestError("Проверьте параметры команды Excel.")
    try:
        ident = message["collectionId"]
        if not isinstance(ident, str) or str(UUID(ident)) != ident.lower():
            raise ValueError
    except ValueError:
        raise RequestError("Неверный идентификатор подборки.") from None
    rows = message["rows"]
    if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
        raise RequestError("Нужен непустой список карточек.")
    if action == "append" and (not isinstance(message["run"], str) or not RUN_NAME.fullmatch(message["run"])):
        raise RequestError("Неверное имя подборки Excel.")


def bound_folder(root, run, ident):
    folder = checked_path(root / run)
    marker = checked_path(folder / MARKER)
    try:
        owner = json.loads(marker.read_text(encoding="utf-8")) if marker.stat().st_size <= 1024 else None
    except (OSError, ValueError):
        owner = None
    if owner != {"collectionId": ident, "run": run}:
        raise RequestError("Эта книга не привязана к выбранной подборке. Создайте новую книгу.")
    for name in ("products.xlsx", "products.json", "products.csv", "summary.json", ".lock", "versions"):
        checked_path(folder / name)
    return folder


def installed_excel():
    """Only machine-level installation records and standard Office install locations."""
    if os.name != "nt":
        return None
    import winreg

    current = r"SOFTWARE\Microsoft\Windows\CurrentVersion"
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        flags = winreg.KEY_READ | view
        candidates = []
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, current + r"\App Paths\excel.exe", 0, flags) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if isinstance(value, str):
                    candidates.append(Path(value.strip('"')))
        except OSError:
            pass
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, current, 0, flags) as key:
                program_files, _ = winreg.QueryValueEx(key, "ProgramFilesDir")
            if isinstance(program_files, str):
                office = Path(program_files) / "Microsoft Office"
                candidates.extend(office / sub / "EXCEL.EXE" for sub in ("root/Office16", "Office16", "Office15", "Office14"))
        except OSError:
            pass
        for path in candidates:
            if path.name.casefold() != "excel.exe" or not path.is_absolute():
                continue
            try:
                if checked_path(path).is_file():
                    return path
            except (OSError, RequestError):
                continue
    return None


def open_excel(workbook):
    excel = installed_excel()
    if not excel:
        return False, "Excel не найден."
    try:
        # Chrome closes its native host's job at disconnect. Never hand the child
        # Chrome's stdin/stdout pipes or fall back to a process in that same job.
        # A separate instance also allows two exports named products.xlsx to coexist.
        subprocess.Popen([str(excel), "/x", str(workbook)], cwd=excel.parent, shell=False,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
    except OSError:
        return False, "Windows не смогла запустить отдельный процесс Excel."
    return True, "Книга передана в Excel."


def handle(message, root=None):
    validate(message)
    if message["action"] == "ping":
        return {"ok": True, "version": __version__}
    from . import jobs

    root = checked_path(root if root is not None else jobs.RESULTS)
    ident = message["collectionId"].lower()
    run = message.get("run")
    if run:
        bound_folder(root, run, ident)
    # jobs.import_json accepts local files. Keep the temporary payload private to
    # this invocation, using a fixed filename independent of the collection data.
    with TemporaryDirectory(prefix="ozon-excel-") as temp:
        source = Path(temp) / "Подборка Ozon.json"
        source.write_text(json.dumps(message["rows"], ensure_ascii=False, allow_nan=False), encoding="utf-8")
        report = jobs.import_json(source, root=root, append=run)
    generated = report["run"]
    if not isinstance(generated, str) or not RUN_NAME.fullmatch(generated) or (run and generated != run):
        raise RequestError("Имя сохранённой книги не совпало с выбранной подборкой.")
    run = generated
    folder = checked_path(root / run)
    workbook = checked_path(folder / "products.xlsx")
    if not workbook.is_file():
        raise RequestError("В папке результата не найдена книга Excel.")
    if message["action"] == "open":
        with checked_path(folder / MARKER).open("x", encoding="utf-8") as marker:
            json.dump({"collectionId": ident, "run": run}, marker)
    opened, note = open_excel(workbook)
    if not opened:
        note += f" Книга сохранена в results\\{run}\\products.xlsx."
    return {"ok": True, "run": run, "rows": report["rows"], "opened": opened, "note": note}


def read_message(stream):
    header = stream.read(4)
    if len(header) != 4:
        raise RequestError("Не получен заголовок сообщения.")
    length, = struct.unpack("<I", header)
    if not 0 < length <= MAX_MESSAGE:
        raise RequestError("Сообщение должно занимать от 1 байта до 32 МиБ.")
    payload = stream.read(length)
    if len(payload) != length:
        raise RequestError("Сообщение получено не полностью.")
    return json.loads(payload.decode("utf-8"))


def serve(incoming, outgoing, root=None):
    try:
        reply = handle(read_message(incoming), root)
    except RequestError as exc:
        reply = {"ok": False, "note": str(exc)}
    except PermissionError:
        reply = {"ok": False, "note": "Закройте книгу в Excel и проверьте доступ к папке результатов."}
    except (ValueError, TypeError, RecursionError, OverflowError):
        reply = {"ok": False, "note": "Проверьте формат JSON и данные карточек Ozon."}
    except RuntimeError:
        reply = {"ok": False, "note": "Не удалось обновить подборку. Дождитесь окончания других операций и повторите."}
    except Exception:
        reply = {"ok": False, "note": "Не удалось сохранить книгу Excel. Проверьте установку и папку результатов."}
    payload = json.dumps(reply, ensure_ascii=False).encode("utf-8")
    outgoing.write(struct.pack("<I", len(payload)) + payload)
    outgoing.flush()


def main():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    serve(sys.stdin.buffer, sys.stdout.buffer)
