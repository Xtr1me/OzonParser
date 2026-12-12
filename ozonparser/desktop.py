"""Windows launcher. Only the Tk thread interacts with widgets."""
from __future__ import annotations

import json
import os
import re
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import filedialog, ttk

from . import jobs
from . import __version__
from .session import prepare_profile, STORE_URL


SOURCES = ("Текст или ссылка на выдачу", "Открытая выдача Ozon", "Список артикулов")
PRESETS = {"Косметика · состав": "cosmetics", "Другие товары": "general",
           "Быстрый · только выдача": "quick"}
MODES = {"Гостевое окно Chrome": "chrome", "Отдельный профиль Chrome": "profile",
         "Playwright Extension": "extension"}
HINTS = {"chrome": "Откроется окно Chrome с временным профилем.",
         "profile": "Chrome запомнит регион и вход в отдельном профиле парсера.",
         "extension": "В Playwright Extension подтвердите подключение и выберите вкладку Ozon."}


def collect_options(source, value, limit_text, preset, mode):
    try:
        limit = int(limit_text)
    except ValueError:
        limit = 0
    if not 1 <= limit <= jobs.LIMIT:
        raise ValueError(f"Введите целое число товаров от 1 до {jobs.LIMIT}.")
    options = dict(limit=limit, preset=PRESETS[preset], mode=MODES[mode])
    value = value.strip()
    if source == SOURCES[1]:
        options.update(current=True, mode="extension")
    elif source == SOURCES[2]:
        if not value:
            raise ValueError("Введите артикулы через пробел или запятую.")
        if options["preset"] == "quick":
            raise ValueError("Для артикулов выберите «Косметика» или «Другие товары».")
        skus = [s for s in re.split(r"[\s,;]+", value) if s]
        if not skus:
            raise ValueError("Введите хотя бы один артикул.")
        options["skus"] = skus
    else:
        if not value:
            raise ValueError("Введите поисковый запрос или ссылку на выдачу Ozon.")
        options["query"] = value
    return options


def error_text(exc):
    if isinstance(exc, json.JSONDecodeError):
        return f"Не удалось прочитать JSON. Проверьте строку {exc.lineno}, столбец {exc.colno}."
    if isinstance(exc, UnicodeDecodeError):
        return "Не удалось прочитать файл. Сохраните JSON в кодировке UTF-8."
    if isinstance(exc, PermissionError):
        if str(exc).startswith("Закройте файлы подборки"):
            return str(exc)
        return "Нет доступа к файлу. Закройте его в других программах и проверьте права на папку."
    return str(exc).strip() or f"Ошибка выполнения ({type(exc).__name__})."


def result_paths(run_id):
    folder = jobs.folder_for(run_id)
    summary = folder / "summary.json"
    excel = None
    if summary.is_file() and summary.resolve().parent == folder:
        report = json.loads(summary.read_text(encoding="utf-8"))
        raw = (report.get("files") or {}).get("xlsx")
        if raw:
            # Only open our workbook inside this specific run, even after moving the project.
            name = Path(raw).name
            if re.fullmatch(r"products(?:-[0-9a-f]{6})?\.xlsx", name):
                path = (folder / name).resolve()
                if path.parent == folder and path.is_file() and path.suffix == ".xlsx":
                    excel = path
    return folder, excel


class Launcher:
    def __init__(self, root):
        self.root = root
        self.events = Queue()
        self.stop_event = Event()
        self.job = None
        self.closing = False
        self.source = tk.StringVar(root, SOURCES[0])
        self.query = tk.StringVar(root)
        self.skus = tk.StringVar(root)
        self.limit = tk.StringVar(root, "50")
        self.preset = tk.StringVar(root, next(iter(PRESETS)))
        self.mode = tk.StringVar(root, next(iter(MODES)))
        self.hint = tk.StringVar(root)
        self.status = tk.StringVar(root, "Готов к запуску.")
        self.run_id = tk.StringVar(root)
        self.choice = tk.StringVar(root)
        self.history_ids = {}
        self.import_hint = tk.StringVar(root)
        root.title(f"Парсер Ozon · {__version__}")
        root.option_add("*Font", "{Segoe UI} 10")
        style = ttk.Style(root)
        style.theme_use("clam")
        bg, ink, blue = "#f6f8fb", "#182b42", "#175bc7"
        root.configure(background=bg)
        style.configure(".", font=("Segoe UI", 10), background=bg, foreground=ink)
        style.configure("Title.TLabel", font=("Segoe UI", 19, "bold"))
        style.configure("Section.TLabel", font=("Segoe UI", 11, "bold"))
        style.configure("Hint.TLabel", foreground="#485e75")
        style.configure("TButton", padding=(9, 4))
        style.configure("Accent.TButton", background=blue, foreground="#ffffff")
        style.map("Accent.TButton", background=[("disabled", "#dce3ed"), ("pressed", "#12428d"),
                                               ("active", "#144fae")],
                  foreground=[("disabled", "#516176"), ("!disabled", "#ffffff")])
        style.configure("Horizontal.TProgressbar", background=blue)

        body = ttk.Frame(root, padding=("14p", "10p"))
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="Парсер Ozon", style="Title.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        self.connect = ttk.Button(body, text="Профиль Chrome", command=self.start_profile)
        self.connect.grid(row=0, column=1, sticky="e", pady=(0, 10))

        def field(row, caption, widget):
            label = ttk.Label(body, text=caption)
            label.grid(row=row, column=0, sticky="w", padx=(0, 15), pady=3)
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            return label

        def combo(variable, choices):
            return ttk.Combobox(body, textvariable=variable, values=tuple(choices),
                                state="readonly", width=33)

        source_box = combo(self.source, SOURCES)
        field(1, "Источник", source_box)
        self.entry = ttk.Entry(body, textvariable=self.query)
        self.entry_label = field(2, "Запрос или ссылка", self.entry)
        details = ttk.Frame(body)
        details.columnconfigure(0, weight=1)
        ttk.Combobox(details, textvariable=self.preset, values=tuple(PRESETS), width=23,
                     state="readonly").grid(row=0, column=0, sticky="ew")
        ttk.Label(details, text="Товаров").grid(row=0, column=1, padx=(12, 6))
        ttk.Spinbox(details, textvariable=self.limit, from_=1, to=jobs.LIMIT,
                    width=5).grid(row=0, column=2)
        field(3, "Набор данных", details)
        self.mode_box = combo(self.mode, MODES)
        field(4, "Браузер", self.mode_box)
        hint = ttk.Label(body, textvariable=self.hint, style="Hint.TLabel", wraplength=420)
        hint.grid(row=5, column=1, sticky="ew", pady=(0, 6))
        self.mode_box.bind("<<ComboboxSelected>>", self._source_change)
        source_box.bind("<<ComboboxSelected>>", self._source_change)
        self._source_change()

        actions = ttk.Frame(body)
        actions.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 8))
        self.start = ttk.Button(actions, text="Начать сбор", style="Accent.TButton", command=self.start_new)
        self.demo = ttk.Button(actions, text="Проверить на примере",
                               command=lambda: self.start_collect(demo=True))
        for i, button in enumerate((self.start, self.demo)):
            button.grid(row=0, column=i, padx=(0, 7))
        ttk.Separator(body).grid(row=7, column=0, columnspan=2, sticky="ew", pady=5)

        ttk.Label(body, text="Ход работы", style="Section.TLabel").grid(row=8, column=0, sticky="w")
        self.cancel = ttk.Button(body, text="Остановить", command=self.request_stop, state="disabled")
        self.cancel.grid(row=8, column=1, sticky="e")
        self.bar = ttk.Progressbar(body, mode="indeterminate", length=240)
        self.bar.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(4, 6))
        status_label = ttk.Label(body, textvariable=self.status, wraplength=455, anchor="nw", justify="left")
        status_label.grid(row=10, column=0, columnspan=2, sticky="new", pady=(0, 9))
        body.rowconfigure(10, weight=1)
        status_label.bind("<Configure>", lambda event: status_label.configure(wraplength=max(1, event.width)))

        ttk.Separator(body).grid(row=11, column=0, columnspan=2, sticky="ew", pady=(2, 8))
        self.history = combo(self.choice, ())
        field(12, "Выбранная подборка", self.history)
        self.history.bind("<<ComboboxSelected>>", self._select_run)
        imports = ttk.Frame(body)
        imports.grid(row=13, column=0, columnspan=2, sticky="w", pady=(6, 2))
        self.load = ttk.Button(imports, text="Открыть JSON…", command=self.start_import)
        self.add = ttk.Button(imports, text="Добавить JSON…", command=lambda: self.start_import(append=True))
        self.load.grid(row=0, column=0, padx=(0, 7))
        self.add.grid(row=0, column=1, padx=(0, 7))
        ttk.Label(body, textvariable=self.import_hint, style="Hint.TLabel", wraplength=500,
                  justify="left").grid(row=14, column=0, columnspan=2, sticky="w", pady=(1, 2))
        files = ttk.Frame(body)
        files.grid(row=15, column=0, columnspan=2, sticky="w", pady=(5, 0))
        self.resume = ttk.Button(files, text="Продолжить сбор",
                                 command=lambda: self.start_collect(resume=self.run_id.get()))
        self.excel = ttk.Button(files, text="Открыть Excel", command=lambda: self.open_result(True))
        self.folder = ttk.Button(files, text="Папка результата", command=lambda: self.open_result(False))
        for i, button in enumerate((self.resume, self.excel, self.folder)):
            button.grid(row=0, column=i, padx=(0, 7))
        self.refresh_runs()
        self.entry.focus_set()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth() + 38, root.winfo_reqheight() + 49)

    def _source_change(self, event=None):
        source = self.source.get()
        current = source == SOURCES[1]
        if current:
            self.mode.set("Playwright Extension")
        self.mode_box.configure(state="disabled" if current else "readonly")
        self.connect.configure(text="Playwright в магазине" if MODES[self.mode.get()] == "extension"
                               else "Настроить профиль")
        self.entry_label.configure(text="Артикулы" if source == SOURCES[2] else "Запрос или ссылка")
        self.entry.configure(textvariable=self.skus if source == SOURCES[2] else self.query,
                             state="disabled" if current else "normal")
        text = HINTS[MODES[self.mode.get()]]
        if current:
            text = "В Playwright Extension выберите вкладку с поиском или категорией Ozon."
        elif source == SOURCES[2]:
            text = "Введите артикулы через пробел или запятую. " + text
        self.hint.set(text)

    def refresh_runs(self, preferred=""):
        names = []
        if jobs.RESULTS.is_dir():
            for path in jobs.RESULTS.iterdir():
                if (re.fullmatch(r"[a-z0-9_-]+", path.name) and path.is_dir()
                        and path.resolve() == jobs.RESULTS.resolve() / path.name
                        and any((path / file).is_file() for file in ("state.json", "summary.json"))):
                    names.append((path.stat().st_mtime_ns, path.name))
        values = [name for _, name in sorted(names, reverse=True)]
        self.history_ids = {}
        for name in values:
            path = jobs.folder_for(name)
            label = name
            try:
                report = json.loads((path / "summary.json").read_text(encoding="utf-8"))
                day = name[6:8] + "." + name[4:6] + " " + name[9:11] + ":" + name[11:13] + ":" + name[13:15]
                kind = {"imported": "Импорт", "demo": "Пример"}.get(report.get("status"), "Сбор")
                label = f"{day} · {kind} · {report.get('rows', 0)} шт. · {name[-6:]}"
            except (OSError, ValueError, AttributeError):
                pass
            self.history_ids[label] = name
        self.history.configure(values=tuple(self.history_ids))
        chosen = preferred if preferred in values else next(iter(values), "")
        self.choice.set(next((label for label, name in self.history_ids.items() if name == chosen), ""))
        self._select_run()

    def _select_run(self, event=None):
        self.run_id.set(self.history_ids.get(self.choice.get(), ""))
        self._result_buttons()

    def _result_buttons(self):
        folder = excel = collection = None
        if self.run_id.get():
            try:
                folder = jobs.folder_for(self.run_id.get())
                _, excel = result_paths(self.run_id.get())
                collection = jobs.collection_info(folder)
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        resumable = folder and (folder / "state.json").is_file()
        self.resume.configure(state="normal" if resumable and not self.job else "disabled")
        self.add.configure(state="normal" if collection and not self.job else "disabled")
        self.import_hint.set(
            "«Открыть» создаёт новую подборку. «Добавить» обновляет выбранную. "
            "Выберите файлы с Ctrl или Shift. Закройте Excel перед добавлением." if collection else
            "Выберите один или несколько JSON с Ctrl или Shift. "
            "Чтобы добавить товары, выберите подборку «Импорт».")
        self.excel.configure(state="normal" if excel and self.job != "import" else "disabled")
        self.folder.configure(state="normal" if folder and folder.is_dir() else "disabled")

    def open_result(self, workbook):
        try:
            folder = jobs.folder_for(self.run_id.get())
            target = result_paths(self.run_id.get())[1] if workbook else folder
            if not target or not target.exists():
                raise ValueError("Файл или папка результата больше не доступны.")
            os.startfile(str(target))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self.status.set(error_text(exc))

    def start_new(self):
        try:
            text = self.skus.get() if self.source.get() == SOURCES[2] else self.query.get()
            options = collect_options(self.source.get(), text, self.limit.get(),
                                      self.preset.get(), self.mode.get())
        except ValueError as exc:
            self.status.set(str(exc))
            return
        self.start_collect(**options)

    def start_collect(self, **options):
        self._start(jobs.collect, dict(options, cancelled=self.stop_event.is_set,
                                      progress=lambda value: self.events.put(("progress", value))), True)

    def start_profile(self):
        if MODES[self.mode.get()] == "extension":
            import webbrowser
            webbrowser.open(STORE_URL)
            return
        self.mode.set("Отдельный профиль Chrome")
        self._source_change()
        self._start(prepare_profile, {"progress":lambda s: self.events.put(("progress",s))}, False)

    def start_import(self, append=False):
        target = self.run_id.get() if append else None
        if append and not target:
            self.status.set("Выберите подборку для добавления.")
            return
        filenames = filedialog.askopenfilenames(parent=self.root,
            title=("Добавить файлы в выбранную подборку" if append else "Создать подборку из одного или нескольких JSON"),
            filetypes=[("Данные JSON", "*.json"), ("Все файлы", "*.*")])
        if filenames:
            self._start(jobs.import_json, dict(source=filenames, preset=PRESETS[self.preset.get()], append=target), False)

    def _start(self, function, options, cancellable):
        if self.job:
            return
        self.stop_event.clear()
        self.job = "collect" if cancellable else ("profile" if function is prepare_profile else "import")
        self.history.configure(state="disabled")
        for button in (self.start, self.demo, self.load, self.add, self.resume, self.connect):
            button.configure(state="disabled")
        self.cancel.configure(state="normal" if cancellable else "disabled")
        self.status.set("Запускаю сбор…" if cancellable else "Читаю JSON и создаю файлы…")
        self._result_buttons()
        if self.job == "profile":
            self.status.set("Открываю отдельный профиль Chrome…")
        self.bar.start(14)

        def work():
            try:
                self.events.put(("done", function(**options)))
            except Exception as exc:
                self.events.put(("error", error_text(exc)))

        Thread(target=work, name="ozon-worker", daemon=True).start()
        self.root.after(70, self.poll)

    def request_stop(self):
        self.stop_event.set()
        self.cancel.configure(state="disabled")
        self.status.set("Останавливаю сбор. Ожидаю завершения текущей операции…")

    def poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                self.root.after(70, self.poll)
                return
            if kind == "progress":
                if not self.stop_event.is_set():
                    self.status.set(value)
                continue
            self.job = None
            self.history.configure(state="readonly")
            self.bar.stop()
            self.cancel.configure(state="disabled")
            for button in (self.start, self.demo, self.load, self.connect):
                button.configure(state="normal")
            if self.closing:
                self.root.destroy()
                return
            if kind == "done" and "run" not in value:
                self.status.set(value["message"])
                self._result_buttons()
            elif kind == "done":
                count, filled = value["rows"], value["compositions"]
                text = f"{value['message']} Товаров — {count}."
                if count and value.get("preset") == "cosmetics":
                    text += f" Составы — {filled} из {count}."
                if count and "characteristics" in value and value.get("preset") != "quick":
                    text += f" Характеристики — {value['characteristics']} из {count}."
                if count and value.get("preset") == "cosmetics" and filled < count:
                    text += " В Chrome нажмите «Дособрать составы»."
                elif count and value.get("preset") != "quick" and value.get("characteristics", count) < count:
                    text += " В Chrome нажмите «Дособрать характеристики»."
                self.status.set(text)
                self.refresh_runs(value["run"])
            else:
                self.status.set(value)
                self.refresh_runs(self.run_id.get())
            return

    def close(self):
        if self.job:
            self.closing = True
            if self.job == "collect":
                self.request_stop()
            elif self.job == "profile":
                self.status.set("Закройте окно отдельного профиля Chrome для выхода.")
            else:
                self.status.set("Завершаю импорт перед закрытием окна…")
        else:
            self.root.destroy()


def main():
    if os.name == "nt":
        from ctypes import windll
        windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    Launcher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
