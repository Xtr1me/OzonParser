"""Build the unsigned Firefox package from the same local scripts as Chrome."""
from pathlib import Path
import json
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIREFOX_ID = "ozonparser@xtr1me.local"
SHARED = ("collections.js", "extract.js", "popup.css", "popup.html", "popup.js",
          "routes.js", "worker.js", "xlsx.js")


def firefox_manifest(chrome):
    return {**chrome, "background": {"scripts": ["routes.js", "collections.js", "worker.js"]},
            "browser_specific_settings": {"gecko": {
                "id": FIREFOX_ID, "strict_min_version": "140.0",
                "data_collection_permissions": {"required": ["none"]},
            }, "gecko_android": {"strict_min_version": "142.0"}}}


def build(target=None):
    source = ROOT / "extension"
    manifest = firefox_manifest(json.loads((source / "manifest.json").read_text(encoding="utf-8")))
    target = target or ROOT / "dist" / f"OzonParser-firefox-{manifest['version']}-unsigned.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        for name in SHARED:
            z.write(source / name, name)
    return target


if __name__ == "__main__":
    print(build())
