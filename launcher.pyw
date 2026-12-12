"""Windows entry point. The optional self-test never visits the live marketplace."""
import sys
import tkinter as tk
from pathlib import Path
from tempfile import TemporaryDirectory

from ozonparser import desktop, jobs
from ozonparser.output import save_json


def self_test():
    from openpyxl import load_workbook
    test_dir = jobs.ROOT / ".private"
    test_dir.mkdir(exist_ok=True)
    summary = test_dir / "desktop-test.json"
    try:
        root = tk.Tk()
        root.withdraw()
        app = desktop.Launcher(root)
        root.update_idletasks()
        size = [root.winfo_reqwidth(),root.winfo_reqheight()]
        root.destroy()
        with TemporaryDirectory() as temp:
            report = jobs.collect(demo=True, root=Path(temp))
            if report["status"] != "demo":
                raise RuntimeError(report["message"])
            book = load_workbook(report["files"]["xlsx"], read_only=True)
            valid = book.active.max_row == 3 and book.active["C2"].value == 1920
            book.close()
            if not valid:
                raise RuntimeError("Неполная тестовая книга")
            cards = [Path(temp) / f"card-{i}.json" for i in range(3)]
            for i, card in enumerate(cards, 1):
                save_json(card, [{"sku": str(i), "title": f"Товар {i}", "price": i * 10}])
            first = jobs.import_json(cards[:2], root=Path(temp))
            second = jobs.import_json(cards[1:], root=Path(temp), append=first["run"])
            book = load_workbook(second["files"]["xlsx"], read_only=True)
            valid = (first["files"] == second["files"] and second["duplicates"] == 1
                     and book.active.max_row == 4 and book.active["L4"].value == "3")
            book.close()
            if not valid:
                raise RuntimeError("Не удалось дополнить тестовую подборку")
            save_json(summary, {"status": "ok", "form": size, "rows": report["rows"],
                                "compositions": report["compositions"], "xlsx_verified": True,
                                "imported": second["rows"], "duplicates": second["duplicates"]})
            return 0
    except Exception as exc:
        save_json(summary, {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:700]})
        return 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    desktop.main()
