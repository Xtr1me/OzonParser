"""Temporary Firefox installation and XLSX smoke test in a disposable WebDriver profile."""
from __future__ import annotations

import argparse
import http.client
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from urllib.parse import unquote
import zipfile
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

from openpyxl import load_workbook
from tools.build_firefox import build, FIREFOX_ID, ROOT


def check(driver, package, temp, native=False):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    result = temp / "files"
    result.mkdir()
    process = subprocess.Popen([str(driver), "--host", "127.0.0.1", "--port", str(port)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def request(method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=50)
        try:
            conn.request(method, path, None if body is None else json.dumps(body),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            data = json.loads(response.read())["value"]
            if response.status >= 400:
                raise RuntimeError(path, str(data)[:500])
            return data
        finally:
            conn.close()

    def wait(fn, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                value = fn()
                if value:
                    return value
            except ConnectionRefusedError:
                pass
            time.sleep(.15)
        raise TimeoutError("Firefox did not reach the expected state")

    session = None
    try:
        wait(lambda: request("GET", "/status")["ready"])
        prefs = {"browser.download.folderList": 2, "browser.download.dir": str(result),
                 "browser.download.useDownloadDir": True,
                 "browser.helperApps.neverAsk.saveToDisk": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 "network.captive-portal-service.enabled": False, "network.connectivity-service.enabled": False,
                 "network.proxy.no_proxies_on": "127.0.0.1, localhost", "network.proxy.type": 1, "network.proxy.http": "127.0.0.1", "network.proxy.http_port": 1,
                 "network.proxy.ssl": "127.0.0.1", "network.proxy.ssl_port": 1}
        firefox = {"args": ["-headless"], "prefs": prefs}
        info = request("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "moz:firefoxOptions": firefox}}})
        session = "/session/" + info["sessionId"]
        print("Firefox", info["capabilities"]["browserVersion"], "temporary profile")

        def call(path, body):
            return request("POST", session + path, body)

        addon = call("/moz/addon/install", {"path": str(package), "temporary": True})
        assert addon == FIREFOX_ID
        # WebDriver doesn't navigate to moz-extension URLs. Confirm the original
        # installs, then let an extra test-only startup script open the actual UI.
        call("/moz/addon/uninstall", {"id": addon})
        reports = []

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith('/result/'):
                    reports.append(unquote(self.path[len('/result/'):]))
                page = ('<html lang="ru"><meta charset="utf-8"><h1>Учебная маска</h1>'
                        '<dl><dt>Тип волос</dt><dd>Сухие</dd></dl>'
                        '<h3>Состав</h3><p>Aqua, Glycerin</p></html>').encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.end_headers()
                self.wfile.write(page)

        # Only the temporary fixture can access this machine-local origin.
        # Neither the startup script nor the extra permission goes into the ZIP.
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            address = f"http://127.0.0.1:{server.server_port}"
            harness = temp / "fixture.xpi"
            with zipfile.ZipFile(package) as original, zipfile.ZipFile(harness, "w") as fixture:
                for name in original.namelist():
                    raw = original.read(name)
                    if name == "manifest.json":
                        manifest = json.loads(raw)
                        manifest["host_permissions"].append("http://127.0.0.1/*")
                        manifest["background"]["scripts"].append("launch.js")
                        raw = json.dumps(manifest)
                    if name == "worker.js":
                        original_url = b"webext.tabs.update(tabId, {url: item.url})"
                        assert raw.count(original_url) == 1
                        raw = raw.replace(original_url, ('webext.tabs.update(tabId, {url: "' +
                            address + '" + new URL(item.url).pathname})').encode())
                    if name == "routes.js":
                        raw = raw.replace(b"new URL(value)", ('new URL(String(value).replace("' +
                            address + '/product/","https://www.ozon.ru/product/"))').encode())
                    if name == "popup.html":
                        raw = raw.replace(b"</head>", b'<script src="fixture.js" defer></script></head>')
                    fixture.writestr(name, raw)
                fixture.writestr("launch.js", """
                browser.runtime.onInstalled.addListener(() => browser.tabs.create({
                  url:browser.runtime.getURL("popup.html")}));
                """)
                fixture.writestr("fixture.js", """
                (async () => {
                  const local = """ + json.dumps(address) + """;
                  const ping = """ + json.dumps(native) + """;
                  const report = result => browser.tabs.create({url:local+'/result/'+encodeURIComponent(result)});
                  const el = key => document.getElementById(key);
                  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
                  const ready = async fn => {
                    for (let i=0;i<80;i++) {
                      if (await fn()) return;
                      await sleep(100);
                    }
                    throw Error('timeout '+el('message').textContent+' '+el('progress').innerText);
                  };
                  try {
                    await ready(() => !el('new').disabled);
                    if (sessionStorage.getItem('reload')) {
                      await ready(() => el('total-count').textContent === '5');
                      el('new').click();
                      await ready(() => el('collection').options.length===2 && el('total-count').textContent==='0');
                      if (ping) {
                        const reply = await browser.runtime.sendNativeMessage('local.ozonparser.excel',{action:'ping'});
                        if (!reply.ok || reply.version!==browser.runtime.getManifest().version) throw Error('Host');
                      }
                      await report('ok');
                      return;
                    }
                    if (!await browser.permissions.contains({origins:['http://127.0.0.1/*']})) {
                      throw Error('local fixture permission missing '+JSON.stringify(await browser.permissions.getAll()));
                    }
                    const tab=await browser.tabs.create({url:local+'/product/', active:false});
                    await ready(async () => {
                      const details=await browser.tabs.get(tab.id);
                      return details.status==='complete' && details.url===local+'/product/';
                    });
                    const target={tabId:tab.id};
                    await browser.scripting.executeScript({target,files:['extract.js']});
                    const [read]=await browser.scripting.executeScript({target,func:()=>
                      globalThis.extractOzonPage({action:'product',sku:'123'})});
                    if(read.error) throw Error(String(read.error));
                    const row = read.result;
                    if(row.title!=='Учебная маска'||row.composition!=='Aqua, Glycerin'||
                       row.characteristics['Тип волос']!=='Сухие') throw Error('extraction');
                    const rows=Array.from({length:5},(_,i)=>({...row, sku:String(9050010000+i),
                      price:150+i,characteristics:i?row.characteristics:{}}));
                    const dt = new DataTransfer();
                    dt.items.add(new File([JSON.stringify(rows)], 'test.json',{type:'application/json'}));
                    el('import-files').files=dt.files;
                    el('import-files').dispatchEvent(new Event('change'));
                    await ready(() => el('total-count').textContent==='5' && !el('xlsx').disabled);
                    if(el('total-characteristics').textContent!=='4'||
                       !el('retry-characteristics').textContent.endsWith('· 1')) throw Error('counters');
                    el('retry-characteristics').click();
                    await ready(() => el('total-characteristics').textContent==='5' && !el('new').disabled);
                    const status = await browser.runtime.sendMessage({action:'state'});
                    if (status.job?.found !== 1 || status.job?.attempted !== 1) throw Error('retry');
                    el('xlsx').click();
                    await ready(() => !el('xlsx').disabled);
                    await sleep(900);
                    sessionStorage.setItem('reload','1');
                    location.reload();
                  } catch(e) { await report('failed: '+String(e).slice(0,280)); }
                })();
                """)
            assert call("/moz/addon/install", {"path": str(harness), "temporary": True}) == FIREFOX_ID
            wait(lambda: reports, timeout=32)
            server.shutdown()
        assert reports[0] == "ok", reports
        path = wait(lambda: next(iter(result.glob("*.xlsx")), None))
        book = load_workbook(path)
        assert book.active.max_row == 6 and book.active["L6"].value == "9050010004"
        assert book.active["C6"].value == 154 and book.active["G2"].value == "Aqua, Glycerin"
        assert book.active["I2"].value == "Тип волос — Сухие"
        book.close()
        print("OK: install, extraction, import, persistence, counters, retry, XLSX and second collection")
        if native:
            print("OK: Firefox native host returned the expected version")
    finally:
        try:
            if session:
                request("DELETE", session)
        finally:
            process.terminate()
            process.wait(12)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--driver", type=Path, default=shutil.which("geckodriver") or
                        ROOT / ".private/firefox-test/geckodriver.exe")
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        temp = Path(work)
        check(args.driver, build(temp / "ozonparser.xpi"), temp, args.native)


if __name__ == "__main__":
    main()
