"""Prepare the two Mozilla uploads and generate Firefox's GitHub update manifest."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import tempfile
import zipfile

from tools.build_firefox import FIREFOX_ID, FIREFOX_VERSION, ROOT, SHARED, build

REPO = "https://github.com/Xtr1me/OzonParser"
FEED = ROOT / "updates" / "firefox.json"
SIGNATURES = {"META-INF/manifest.mf", "META-INF/mozilla.sf", "META-INF/mozilla.rsa",
              "META-INF/cose.manifest", "META-INF/cose.sig"}


def prepare():
    unsigned = build()
    source = unsigned.with_name(f"OzonParser-firefox-{FIREFOX_VERSION}-source.zip")
    guide = f"""OzonParser {FIREFOX_VERSION} for Firefox

Build environment
Built on Windows x64 with CPython 3.12. The script also runs on Ubuntu 24.04
with the default Python 3.12. It uses only the standard library, offline.
If needed, install python3 on Ubuntu (sudo apt install python3) or Python
3.12 from https://www.python.org/downloads/ on Windows.

Build instructions
Extract the archive preserving directories and line endings. From the
directory containing this README run one command.

Linux or macOS with Python 3.12
    python3 tools/build_firefox.py

Windows with Python 3.12
    py -3.12 tools/build_firefox.py

The result is dist/{unsigned.name}. Compare all extracted files before
signing. ZIP timestamps and compression may vary. The Python script adapts
the shared manifest for Firefox, sets the Firefox version, background
scripts, extension ID, compatibility and update URL. It copies JavaScript,
HTML, CSS and PNGs unchanged. No npm dependencies or third-party libraries.

Product data is stored locally. JSON, CSV and XLSX downloads work in the
extension. Only the optional requests to open or append an Excel workbook
need a separately installed local Windows native messaging companion.
Firefox checks for updates using the static update URL in the manifest.
"""
    with zipfile.ZipFile(source, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", guide)
        for path in ["tools/build_firefox.py", "extension/manifest.json",
                     *(f"extension/{name}" for name in SHARED)]:
            z.write(ROOT / path, path)
    return unsigned, source


def update_document(xpi):
    """Match the build and require signature files. Firefox verifies the actual signature."""
    content = Path(xpi).read_bytes()
    with tempfile.TemporaryDirectory() as work:
        unsigned = build(Path(work) / "expected.zip")
        with zipfile.ZipFile(unsigned) as expected, zipfile.ZipFile(BytesIO(content)) as signed:
            entries = signed.namelist()
            if len(entries) != len(set(entries)) or set(entries) != set(expected.namelist()) | SIGNATURES:
                raise ValueError("Unexpected XPI contents or missing Mozilla signature files")
            if any(not signed.getinfo(name).file_size for name in SIGNATURES):
                raise ValueError("Empty signature file")
            for name in expected.namelist():
                actual, original = signed.read(name), expected.read(name)
                if name == "manifest.json":
                    manifest = json.loads(actual)
                    if manifest != json.loads(original):
                        raise ValueError("Signed manifest does not match this build")
                elif actual != original:
                    raise ValueError(f"Different file in XPI: {name}")
    version = manifest["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Expected a stable three-component version")
    gecko = manifest["browser_specific_settings"]["gecko"]
    entry = {
        "version": version,
        "update_link": f"{REPO}/releases/download/v{version}/OzonParser-firefox-{version}.xpi",
        "update_hash": "sha256:" + hashlib.sha256(content).hexdigest(),
        "applications": {"gecko": {"strict_min_version": gecko["strict_min_version"]}},
    }
    return {"addons": {FIREFOX_ID: {"updates": [entry]}}}


def write_feed(xpi, path=FEED):
    doc = update_document(xpi)
    if path.exists():
        current = json.loads(path.read_text(encoding="utf-8"))
        if current == doc:
            return path
        prev = current["addons"][FIREFOX_ID]["updates"]
        if any(tuple(map(int, row["version"].split("."))) >= tuple(map(int, FIREFOX_VERSION.split(".")))
               for row in prev):
            raise ValueError("Refusing to replace an existing release or downgrade")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signed", type=Path, help="Generate updates/firefox.json for a tested XPI")
    args = parser.parse_args()
    if args.signed:
        print(write_feed(args.signed))
    else:
        print(*prepare(), sep="\n")
