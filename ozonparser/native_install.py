"""Per-user Windows registration. No daemon, localhost port, login data or elevation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import winreg

from .output import save_json

HOST = "local.ozonparser.excel"
FIREFOX_ID = "ozonparser@xtr1me.local"
REGISTRY = {
    "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{HOST}",
    "firefox": rf"Software\Mozilla\NativeMessagingHosts\{HOST}",
}


def unpacked_id(directory: Path) -> str:
    """Chromium uses the UTF-16LE absolute path for unpacked extensions on Windows."""
    directory = directory.resolve()
    name = str(directory)
    if directory.drive.endswith(":"):
        name = directory.drive.upper() + name[len(directory.drive):]
    digest = hashlib.sha256(name.encode("utf-16le")).hexdigest()[:32]
    return digest.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))


def definitions(base: Path) -> dict:
    common = {
        "name": HOST, "description": "OzonParser Excel",
        "path": str(base / "OzonParserExcel.exe"), "type": "stdio",
    }
    extension_id = unpacked_id(base / "extension")
    return {
        "chrome": {**common, "allowed_origins": [f"chrome-extension://{extension_id}/"]},
        "firefox": {**common, "allowed_extensions": [FIREFOX_ID]},
    }


def current(key):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, "")[0]
    except FileNotFoundError:
        return None


def update(base: Path, *, remove=False):
    base = base.resolve()
    manifests = base / ".private" / "native"
    files = {browser: manifests / (browser + ".json") for browser in REGISTRY}
    if remove:
        for browser, key in REGISTRY.items():
            value = current(key)
            if value and Path(value) == files[browser]:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                                    winreg.KEY_READ | winreg.KEY_SET_VALUE) as handle:
                    winreg.DeleteValue(handle, "")
                    empty = winreg.QueryInfoKey(handle)[:2] == (0, 0)
                if empty:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        return
    if not (base / "OzonParserExcel.exe").is_file() or not (base / "extension" / "manifest.json").is_file():
        raise ValueError("Распакуйте полный архив Windows вместе с папкой extension.")
    if not manifests.resolve().is_relative_to(base):
        raise ValueError("Папка настроек должна находиться внутри папки приложения.")
    manifests.mkdir(parents=True, exist_ok=True)
    for browser, data in definitions(base).items():
        save_json(files[browser], data)
    for browser, key in REGISTRY.items():
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, "", 0, winreg.REG_SZ, str(files[browser]))
        if current(key) != str(files[browser]):
            raise OSError("Не удалось проверить настройки " + browser)


def main(argv):
    if argv not in (["--register"], ["--unregister"]):
        return 2
    remove = argv == ["--unregister"]
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        update(base, remove=remove)
    except (ValueError, OSError) as exc:
        print("Ошибка настройки.", exc)
        return 1
    print("Связь с Excel отключена." if remove else
          "Готово. В меню OzonParser выберите подборку и нажмите «Открыть в Excel».")
    return 0
