"""Independent, opt-in trial of the standard Windows build. Never store browser HTML."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "tools" / "obscura" / "obscura.exe"


class PageSummary(HTMLParser):
    def __init__(self):
        super().__init__()
        self.product_ids = set()
        self.title = ""
        self.in_title = self.script = False
        self.visible = []
        self.products = 0

    def handle_starttag(self, tag, attrs):
        attrib = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "a":
            href = attrib.get("href") or ""
            match = re.match(r"^/product/(?:[^/]*-)?(\d+)(?:/|$)", urlsplit(href).path)
            if match:
                self.product_ids.add(match[1])
        if tag in {"script", "style"}:
            self.script = True
        if tag == "script" and attrib.get("type") == "application/ld+json":
            self.products += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in {"script", "style"}:
            self.script = False

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if not self.script:
            self.visible.append(data.strip())


def check(name, url, *, web=False):
    started = time.monotonic()
    args = [str(BINARY), "fetch", url, "--timeout", "20", "--dump", "html"]
    if web:
        args += ["--obey-robots"]
    try:
        proc = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=38,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"source": name, "status": "timeout"}
    html = proc.stdout.decode("utf-8", "replace")
    errors = proc.stderr.decode("utf-8", "replace")
    parsed = PageSummary()
    parsed.feed(html)
    plain = " ".join(parsed.visible)
    status = "unconfirmed"
    if proc.returncode and re.search(r"robot[s]?\.txt|disallowed by robots", errors, re.I):
        status = "robots"
    elif re.search(r"доступ ограничен|похоже,?\s*нет соединения|captcha|проверка безопасности|access denied|подтвердите,? что вы", plain[:1200], re.I) or re.search(r"\b(?:403|429)\b", errors):
        status = "blocked"
    elif proc.returncode:
        status = "failed"
    elif name == "fixture" and parsed.product_ids and "Проба JS" in plain:
        status = "ok"
    elif name == "search" and parsed.product_ids:
        status = "links"
    elif name == "product" and "Состав" in plain and parsed.products:
        status = "fields"
    if web and proc.returncode:
        print("Диагностика", re.sub(r"https?://\S+", "[URL]", errors.strip().splitlines()[-1] if errors.strip() else "")[:260])
    return dict(source=name, status=status, elapsed=round(time.monotonic()-started, 2),
                code=proc.returncode, bytes=len(proc.stdout), product_links=len(parsed.product_ids),
                ld_blocks=parsed.products, composition_label="Состав" in plain,
                heading=parsed.title.strip()[:90], javascript="Проба JS" in plain)


def local_fixture():
    data = (ROOT / "tests" / "fixtures" / "masil.html").read_text(encoding="utf-8")
    body = """<a href="/product/4299786396/">MASIL</a>
    <script>document.body.appendChild(document.createTextNode('Проба JS'))</script>"""
    return "data:text/html;charset=utf-8," + quote(data.replace("</body>", body + "</body>"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Также проверить публичный поиск Ozon")
    args = parser.parse_args()
    if not BINARY.is_file():
        parser.error("Нужна стандартная сборка Obscura в tools/obscura")
    print("SHA256 exe",hashlib.sha256(BINARY.read_bytes()).hexdigest())
    print(json.dumps(check("fixture", local_fixture()),ensure_ascii=False))
    if args.live:
        url = "https://www.ozon.ru/search/?text=" + quote("маска для волос")
        result = check("search", url, web=True)
        print(json.dumps(result,ensure_ascii=False))
        if result["status"] == "links":
            print(json.dumps(check("product","https://www.ozon.ru/product/4299786396/", web=True),ensure_ascii=False))
