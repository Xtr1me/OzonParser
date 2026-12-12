"""Offline checks for the native binary protocol and the import-to-Excel boundary."""
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from openpyxl import load_workbook
from ozonparser import __version__, native_excel as host


def frame(message):
    data = json.dumps(message, ensure_ascii=False).encode("utf-8")
    return struct.pack("<I", len(data)) + data


@unittest.skipUnless(os.name == "nt", "Windows Excel launch flags")
class ExcelLaunchTests(unittest.TestCase):
    def test_isolated_launch_and_failure(self):
        executable = Path(r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE")
        workbook = Path(r"C:\OzonParser\results\sample\products.xlsx")
        with patch.object(host, "installed_excel", return_value=executable), patch.object(host.subprocess, "Popen") as start:
            self.assertTrue(host.open_excel(workbook)[0])
            self.assertEqual(start.call_args.args[0], [str(executable), "/x", str(workbook)])
            self.assertFalse(start.call_args.kwargs["shell"])
            self.assertTrue(start.call_args.kwargs["creationflags"] & host.subprocess.CREATE_BREAKAWAY_FROM_JOB)
            for name in ("stdin", "stdout", "stderr"):
                self.assertEqual(start.call_args.kwargs[name], host.subprocess.DEVNULL)
            start.side_effect = PermissionError("test")
            self.assertFalse(host.open_excel(workbook)[0])
            self.assertEqual(start.call_count, 2)


class NativeExcelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "results"
        self.collection = str(uuid4())
        self.launch = self.enterContext(patch.object(host, "open_excel", return_value=(True, "Открыто.")))

    def send(self, data):
        source, out = io.BytesIO(data), io.BytesIO()
        host.serve(source, out, self.root)
        packet = out.getvalue()
        self.assertEqual(struct.unpack("<I", packet[:4])[0], len(packet) - 4)
        return json.loads(packet[4:].decode("utf-8"))

    def request(self, action, rows, **extra):
        return self.send(frame({"action": action, "collectionId": self.collection, "rows": rows, **extra}))

    def test_ping_reads_one_frame_without_files(self):
        reply = self.send(frame({"action": "ping"}) + frame({"action": "open"}))
        self.assertEqual(reply, {"ok": True, "version": __version__})
        self.assertFalse(self.root.exists())
        self.launch.assert_not_called()

    def test_invalid_framing_and_commands(self):
        invalid = [b"", b"\x01", struct.pack("<I", 0), struct.pack("<I", host.MAX_MESSAGE + 1),
                   struct.pack("<I", 5) + b"ab", struct.pack("<I", 1) + b"\xff",
                   struct.pack("<I", 1) + b"{", frame({"action": "ping", "rows": []}),
                   frame({"action": "exec"}), frame({"action": "open", "collectionId": ".", "rows": [{}]}),
                   frame({"action": "open", "collectionId": self.collection, "rows": [],
                          "path": str(self.root / "other.xlsx")})]
        for data in invalid:
            with self.subTest(data=data[:30]):
                self.assertFalse(self.send(data)["ok"])
        self.assertFalse(self.root.exists())
        self.launch.assert_not_called()

    def test_real_workbook_append_preserves_data_and_versions(self):
        first = self.request("open", [{"sku": "42", "price": 149, "title": "=пример"}])
        self.assertTrue(first["ok"], first)
        run = first["run"]
        self.assertTrue(first["opened"])
        folder = self.root / run
        self.launch.assert_called_once_with(folder / "products.xlsx")
        again = self.request("open", [{"sku": "42"}])
        self.assertNotEqual(run, again["run"])
        result = self.request("append", [{"sku": "42", "price": 300, "composition": "Aqua, Glycerin"},
                                         {"sku": "3", "title": "Шампунь"}], run=run)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["run"], result["rows"]), (run, 2))
        self.launch.assert_called_with(folder / "products.xlsx")
        workbook = load_workbook(folder / "products.xlsx", read_only=True)
        try:
            self.assertEqual(workbook.active["B2"].data_type, "s")
            self.assertEqual(workbook.active["C2"].value, 149)
            self.assertEqual(workbook.active["G2"].value, "Aqua, Glycerin")
            self.assertEqual(workbook.active["L3"].value, "3")
        finally:
            workbook.close()
        older, = (folder / "versions").glob("*/products.json")
        self.assertEqual([r["sku"] for r in json.loads(older.read_text(encoding="utf-8"))], ["42"])

    def test_result_survives_excel_launch_failure(self):
        self.launch.return_value = (False, "Excel не найден.")
        result = self.request("open", [{"sku": "11"}])
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["opened"])
        self.assertIn(result["run"], result["note"])
        self.assertTrue((self.root / result["run"] / "products.xlsx").is_file())

    def test_append_requires_matching_marker_and_generated_run(self):
        first = self.request("open", [{"sku": "1"}])
        self.assertTrue(first["ok"], first)
        run = first["run"]
        other_id = str(uuid4())
        for wrong in ("../" + run, str(self.root / run), run + ":extra", "existing"):
            reply = self.request("append", [{"sku": "2"}], run=wrong)
            self.assertFalse(reply["ok"])
        reply = self.request("append", [{"sku": "2"}], collectionId=other_id, run=run)
        self.assertFalse(reply["ok"])
        (self.root / run / host.MARKER).unlink()
        reply = self.request("append", [{"sku": "2"}], run=run)
        self.assertFalse(reply["ok"])
        original = json.loads((self.root / run / "products.json").read_text(encoding="utf-8"))
        self.assertEqual([r["sku"] for r in original], ["1"])
        self.launch.assert_called_once()

    def test_rejects_linked_output_before_append(self):
        first = self.request("open", [{"sku": "1"}])
        self.assertTrue(first["ok"], first)
        csv = self.root / first["run"] / "products.csv"
        link = self.root.parent / "outside.csv"
        os.link(csv, link)
        previous = link.read_bytes()
        reply = self.request("append", [{"sku": "2"}], run=first["run"])
        self.assertFalse(reply["ok"])
        self.assertEqual(link.read_bytes(), previous)
        self.assertFalse((csv.parent / "versions").exists())
        self.launch.assert_called_once()

    def test_rejects_symlink_or_junction_at_results_root(self):
        other = self.root.parent / "other"
        other.mkdir()
        try:
            self.root.symlink_to(other, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("Создание символических ссылок недоступно.")
            import _winapi
            _winapi.CreateJunction(str(other), str(self.root))
        result = self.request("open", [{"sku": "1"}])
        self.assertFalse(result["ok"])
        self.assertEqual(list(other.iterdir()), [])
        self.launch.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows workbook locking")
    def test_open_excel_file_blocks_replacement(self):
        first = self.request("open", [{"sku": "1"}])
        self.assertTrue(first["ok"], first)
        folder = self.root / first["run"]
        with (folder / "products.xlsx").open("rb") as held:
            previous = held.read()
            reply = self.request("append", [{"sku": "2"}], run=first["run"])
        self.assertFalse(reply["ok"])
        self.assertIn("Закройте книгу", reply["note"])
        self.assertEqual((folder / "products.xlsx").read_bytes(), previous)
        self.launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
