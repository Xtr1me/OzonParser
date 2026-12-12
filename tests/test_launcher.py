"""Click the real Tk controls with an isolated results folder and a fake file dialog."""
import json
from pathlib import Path
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from ozonparser import desktop, jobs


class LauncherTest(unittest.TestCase):
    def test_select_and_append(self):
        with tempfile.TemporaryDirectory() as t, patch.object(jobs, "RESULTS", Path(t) / "results"):
            files = []
            for n in range(1,6):
                path = Path(t) / f"озон карточка ({n}).json"
                path.write_text(json.dumps([{"sku":str(n),"rank":1,"title":f"Товар {n}","price":n*50}]),encoding="utf-8")
                files.append(str(path))
            root = tk.Tk()
            root.withdraw()
            try:
                app = desktop.Launcher(root)
                self.assertIn("disabled", app.add.state())
                def select(button, filenames):
                    with patch.object(desktop.filedialog,"askopenfilenames",return_value=tuple(filenames)) as pick:
                        button.invoke()
                        pick.assert_called_once()
                    end = time.monotonic()+8
                    while app.job and time.monotonic() < end:
                        root.update()
                        time.sleep(.01)
                    self.assertIsNone(app.job)
                    self.assertTrue(app.run_id.get(), app.status.get())
                    return app.run_id.get()

                run = select(app.load, files[:2])
                self.assertIn("2 шт.",app.choice.get())
                self.assertNotIn("disabled",app.add.state())
                self.assertEqual(select(app.add,files[2:]),run)
                self.assertIn("5 шт.",app.choice.get())
                self.assertIn("Составы — 0 из 5.", app.status.get())
                self.assertIn("Характеристики — 0 из 5.", app.status.get())
                self.assertIn("Дособрать составы", app.status.get())
                self.assertEqual(len(app.history_ids),1)
                self.assertEqual(select(app.add,files),run)
                self.assertIn("уже есть",app.status.get())
                folder, workbook = desktop.result_paths(run)
                self.assertTrue(workbook.is_file())
                data = json.loads((folder/"products.json").read_text(encoding="utf-8"))
                self.assertEqual([x["rank"] for x in data],[1,2,3,4,5])
                self.assertNotEqual(select(app.load,files),run)
                self.assertEqual(len(app.history_ids),2)
                app.choice.set(next(label for label,ident in app.history_ids.items() if ident==run))
                app._select_run()
                self.assertEqual(app.run_id.get(),run)
            finally:
                root.destroy()
