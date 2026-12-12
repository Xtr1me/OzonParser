"""Offline Firefox smoke scenarios in disposable WebDriver profiles."""
from __future__ import annotations

import argparse
from collections import Counter
import http.client
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from urllib.parse import unquote, urlsplit
import zipfile
from pathlib import Path
import re
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

from openpyxl import load_workbook
from ozonparser import __version__ as HOST_VERSION
from tools.build_firefox import build, FIREFOX_ID, ROOT


def check(driver, package, temp, native=False, batch_recovery=None):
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
        if batch_recovery:
            prefs.update({"network.dns.disablePrefetch": True, "network.prefetch-next": False,
                          "network.http.speculative-parallel-limit": 0, "extensions.update.enabled": False})
        firefox = {"args": ["-headless"], "prefs": prefs}
        info = request("POST", "/session", {"capabilities": {"alwaysMatch": {
            "browserName": "firefox", "moz:firefoxOptions": firefox}}})
        session = "/session/" + info["sessionId"]
        print("Firefox", info["capabilities"]["browserVersion"], "temporary profile")

        def call(path, body):
            return request("POST", session + path, body)

        if batch_recovery:
            return check_batch(call, wait, package, temp, batch_recovery)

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
                        if (!reply.ok || reply.version!==""" + json.dumps(HOST_VERSION) + """) throw Error('Host');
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



_BATCH_COUNT = 50
# Synthetic identifiers keep the offline fixture independent of real products.
_TEMPORARY_SKU = "9050010007"
_BLOCKED_SKU = "905001019"
_LAZY_SKU = "905001037"
_BLOCKED_INDEX = 18


def batch_ids():
    ids = [str(9050020000 + index) for index in range(_BATCH_COUNT)]
    ids[6], ids[_BLOCKED_INDEX], ids[36] = _TEMPORARY_SKU, _BLOCKED_SKU, _LAZY_SKU
    return ids


def batch_listing(ids):
    return """<!doctype html><meta charset="utf-8"><title>Контрольная выдача Firefox</title>
    <main data-widget="searchResultsV2"></main>
    <aside><a href="https://www.ozon.ru/product/recommendation-777/">Рекомендованный товар</a></aside>
    <script>
    const ids = __IDS__;
    const grid = document.querySelector('main');
    let position = 0;
    let limit = 48;
    function nextScreen() {
      if (position >= limit) return;
      const end = Math.min(position + 24, limit);
      for (; position < end; position++) {
        const card = document.createElement('article');
        card.style.height = '110px';
        card.innerHTML = '<a href="https://www.ozon.ru/product/fixture-' + ids[position] +
          '/">Крем №' + (position + 1) + '</a><div>' + (700 + position) + ' ₽</div>';
        grid.append(card);
      }
      grid.append(grid.firstElementChild.cloneNode(true));
      if (position === 48) {
        const loadMore = document.createElement('button');
        loadMore.textContent = 'Показать ещё';
        loadMore.onclick = () => { loadMore.remove(); limit = ids.length; nextScreen(); };
        grid.after(loadMore);
      }
    }
    nextScreen();
    addEventListener('scroll', () => {
      if (scrollY + innerHeight >= document.documentElement.scrollHeight - 80) nextScreen();
    });
    </script>""".replace("__IDS__", json.dumps(ids))


def batch_product(sku, position):
    url = f"https://www.ozon.ru/product/fixture-{sku}/"
    page = (f'<!doctype html><meta charset="utf-8"><link rel="canonical" href="{url}">'
            f'<h1>Крем №{position + 1}</h1><div data-widget="webPrice">{700 + position} ₽</div>'
            '<dl><dt>Тип кожи</dt><dd>Сухая</dd></dl>')
    composition = f"<h3>Состав</h3><p>Aqua, Glycerin, Panthenol, Пример {sku}</p>"
    if sku != _LAZY_SKU:
        return page + composition
    return page + """<div style="height:2000px"></div><section id="section-description">Описание</section>
    <div style="height:500px"></div>
    <script>
    const section = document.querySelector('section');
    addEventListener('scroll', function reveal() {
      if (section.getBoundingClientRect().top >= innerHeight) return;
      removeEventListener('scroll', reveal);
      setTimeout(() => { section.innerHTML = __COMPOSITION__; }, 100);
    });
    </script>""".replace("__COMPOSITION__", json.dumps(composition))


_BATCH_SCRIPT = """
(async () => {
  const local = __ADDRESS__;
  const expected = __IDS__;
  const blockedSku = __BLOCKED__;
  const temporary = __TEMPORARY__;
  const lastBeforeBlock = __INDEX__ + 1;
  const recovery = __RECOVERY__;
  const el = key => document.getElementById(key);
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const assert = (ok, explanation) => { if (!ok) throw Error(explanation); };
  const enabled = id => Boolean(el(id) && !el(id).hidden && !el(id).disabled);
  const report = result => browser.tabs.create({
    url: local + '/_batch/result/' + encodeURIComponent(result), active: false
  });
  const ask = async (action, extra = {}) => {
    const reply = await browser.runtime.sendMessage({action, ...extra});
    assert(reply?.ok, action + ': ' + reply?.note);
    return reply;
  };
  const active = s => s.collections.find(c => c.id === s.activeId);
  let checkpoint = '';
  async function waitFor(name, probe, timeout = 75000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) {
      const value = await probe();
      if (value) return value;
      await sleep(100);
    }
    const s = await ask('state');
    const selected = active(s);
    throw Error(name + ': ' + JSON.stringify({
      step:s.job?.step, errors:s.job?.errors, status:s.job?.status, attempted:s.job?.attempted, offset:s.job?.offset,
      target:s.job?.target, count:selected?.count, pending:selected?.pendingCount,
      note:s.job?.note, message:el('message').textContent
    }));
  }
  async function checkBlocked(s) {
    const selected = active(s);
    assert(s.job?.status === 'blocked', 'Контрольный 403 должен остановить сбор.');
    assert(s.job.target === expected.length && s.job.attempted === lastBeforeBlock,
      'Неверная граница прохода перед 403.');
    assert(selected?.count === lastBeforeBlock && selected.pendingCount === expected.length - lastBeforeBlock + 1,
      'Очередь должна включать карточку с 403 и оставшийся хвост.');
    const {results} = await ask('export', {id:s.activeId});
    assert(results.length === lastBeforeBlock, 'Число сохранённых строк после 403.');
    const error = results.find(row => row.sku === blockedSku);
    assert(error?.status === 'error' && /огранич|403/i.test(error.error) && !error.composition,
      'Запись с 403 должна сохраниться как ошибка.');
    const fixed = results.find(row => row.sku === temporary);
    assert(fixed?.composition?.includes(temporary) && fixed.status !== 'error',
      'Временный 503 должен восстановиться на повторной попытке.');
  }
  try {
    await waitFor('Инициализация меню', () => enabled('new'));
    checkpoint = sessionStorage.getItem('batchBlocked') || '';
    if (!checkpoint) {
      await waitFor('Открытая выдача', () => enabled('start') && !el('batch').hidden);
      el('count').value = String(expected.length);
      el('visible').checked = true;
      el('start').click();
      const stopped = await waitFor('Первый проход', async () => {
        const s = await ask('state');
        if (s.job?.status === 'blocked') return s;
        assert(!['done', 'error', 'stopped'].includes(s.job?.status), s.job?.note || 'Сбор закончился без 403.');
        return null;
      });
      await checkBlocked(stopped);
      await waitFor('Действия после остановки', () => enabled('retry') && enabled('resume'));
      sessionStorage.setItem('batchBlocked', stopped.activeId);
      location.reload();
      return;
    }

    const stopped = await waitFor('Подборка после открытия меню', async () => {
      const s = await ask('state');
      return s.activeId === checkpoint && s.job?.status === 'blocked' ? s : null;
    });
    await checkBlocked(stopped);
    await waitFor('Действия после повторного открытия', () => enabled('retry') && enabled('resume'));
    const releaseTab = await browser.tabs.create({url:local + '/_batch/release', active:false});
    await waitFor('Снятие ограничения фикстуры', async () => (await browser.tabs.get(releaseTab.id)).status === 'complete');
    await browser.tabs.remove(releaseTab.id);
    el(recovery).click();

    const final = await waitFor('Автоматическое продолжение до 50', async () => {
      const s = await ask('state');
      const selected = active(s);
      return s.job?.status === 'done' && selected?.count === expected.length && selected.pendingCount === 0 ? s : null;
    }, 90000);
    const selected = active(final);
    assert(final.activeId === checkpoint && final.collections.length === 1,
      'При продолжении должна сохраниться та же подборка.');
    assert(selected.compositions === expected.length && selected.characteristicsCount === expected.length &&
      selected.errors === 0, 'У всех 50 карточек должны быть составы и характеристики без ошибок.');
    assert(final.job.kind === 'batch' && final.job.offset + final.job.attempted === final.job.target &&
      final.job.target === expected.length, 'Неверный сквозной прогресс завершённого сбора.');
    const {results} = await ask('export', {id:final.activeId});
    assert(results.length === expected.length && new Set(results.map(row => row.sku)).size === expected.length,
      'Экспорт должен содержать 50 уникальных карточек.');
    const bySku = new Map(results.map(row => [row.sku, row]));
    assert(expected.every((sku, index) => {
      const row = bySku.get(sku);
      return row && row.price === 700 + index && row.composition?.includes(sku) &&
        row.characteristics?.['Тип кожи'] === 'Сухая' && row.status !== 'error' && !row.error;
    }), 'Потеряны цена, состав или характеристики конкретного артикула.');
    assert(results.every((row, index) => row.rank === index + 1), 'Нарушена сквозная нумерация.');
    await report('ok');
  } catch (error) {
    await report('failed: ' + String(error).slice(0, 900));
  }
})();
"""


def check_batch(call, wait, package, temp, recovery):
    ids = batch_ids()
    position_by_sku = {sku: position for position, sku in enumerate(ids)}
    visits = []
    release_at = None
    reports = []
    lock = threading.Lock()

    class BatchFixture(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            nonlocal release_at
            path = urlsplit(self.path).path
            status = 200
            if path == "/search/":
                content = batch_listing(ids)
            elif path == "/product/substitute-9999999999/":
                content = "<h1>Другой вариант</h1><h3>Состав</h3><p>Wrong product</p>"
            elif path == "/_batch/release":
                with lock:
                    if release_at is None:
                        release_at = len(visits)
                content = "<h1>Локальная фикстура разблокирована</h1>"
            elif path.startswith("/_batch/result/"):
                reports.append(unquote(path[len("/_batch/result/"):]))
                content = "<h1>Проверка завершена</h1>"
            else:
                match = re.fullmatch(r"/product/(?:fixture-)?(\d+)/?", path)
                sku = match[1] if match else None
                if sku not in position_by_sku:
                    self.send_error(404)
                    return
                with lock:
                    visits.append(sku)
                    if len(visits) % 10 == 0:
                        print("Local test requests", len(visits), flush=True)
                    first_temporary = sku == _TEMPORARY_SKU and visits.count(sku) == 1
                    still_blocked = sku == _BLOCKED_SKU and release_at is None
                if sku == ids[2] and visits.count(sku) == 1:
                    # Firefox has landed on an Ozon product, but a different SKU.
                    self.send_response(302)
                    self.send_header("Location", "/product/substitute-9999999999/")
                    self.end_headers()
                    return
                if first_temporary:
                    status, content = 503, "<h1>Сервис временно недоступен</h1>"
                elif still_blocked:
                    status, content = 403, "<h1>Доступ ограничен</h1>"
                else:
                    content = batch_product(sku, position_by_sku[sku])
            body = content.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), BatchFixture) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        replacements = {
            "__ADDRESS__": address, "__IDS__": ids, "__BLOCKED__": _BLOCKED_SKU,
            "__TEMPORARY__": _TEMPORARY_SKU, "__INDEX__": _BLOCKED_INDEX, "__RECOVERY__": recovery,
        }
        script = _BATCH_SCRIPT
        for marker, value in replacements.items():
            script = script.replace(marker, json.dumps(value))
        launch = ("""browser.runtime.onInstalled.addListener(async () => {
          const tab = await browser.tabs.create({url: __SEARCH__});
          await browser.tabs.create({windowId: tab.windowId, active: false,
            url: browser.runtime.getURL("popup.html")});
        });""".replace("__SEARCH__", json.dumps(address + "/search/?text=firefox-fixture")))
        harness = temp / "batch-fixture.xpi"
        try:
            with zipfile.ZipFile(package) as original, zipfile.ZipFile(harness, "w", zipfile.ZIP_DEFLATED) as fixture:
                for name in original.namelist():
                    raw = original.read(name)
                    if name == "manifest.json":
                        manifest = json.loads(raw)
                        manifest["host_permissions"].append("http://127.0.0.1/*")
                        manifest["background"]["scripts"].append("launch.js")
                        manifest["browser_specific_settings"]["gecko"].pop("update_url", None)
                        raw = json.dumps(manifest)
                    elif name == "worker.js":
                        navigation = b"webext.tabs.update(tabId, {url: item.url})"
                        assert raw.count(navigation) == 1, "The fixture must reroute exactly one navigation"
                        local_navigation = ("webext.tabs.update(tabId, {url: " + json.dumps(address) +
                                            " + new URL(item.url).pathname})").encode()
                        raw = raw.replace(navigation, local_navigation)
                        timer = b"const pause = ms => new Promise(resolve => setTimeout(resolve, ms));"
                        assert raw.count(timer) == 1, "The fixture must change only the polling interval"
                        raw = raw.replace(timer, timer.replace(b", ms)", b", Math.min(ms, 45))"))
                    elif name == "routes.js":
                        parser = b"new URL(value)"
                        assert raw.count(parser) == 1
                        normalized = ("new URL(String(value).replace(" + json.dumps(address + "/") +
                                      ', "https://www.ozon.ru/"))').encode()
                        raw = raw.replace(parser, normalized)
                    elif name == "popup.html":
                        raw = raw.replace(b"</head>", b'<script src="fixture.js" defer></script></head>')
                    fixture.writestr(name, raw)
                fixture.writestr("launch.js", launch)
                fixture.writestr("fixture.js", script)
            assert call("/moz/addon/install", {"path": str(harness), "temporary": True}) == FIREFOX_ID
            wait(lambda: reports, timeout=190)
        finally:
            server.shutdown()

    assert reports == ["ok"], (reports, visits, release_at)
    assert release_at is not None, "403 was not released explicitly"
    before = visits[:release_at]
    assert list(dict.fromkeys(before)) == ids[:_BLOCKED_INDEX + 1], before
    assert before.count(_BLOCKED_SKU) == 1, "403 was retried without an explicit user action"
    counts = Counter(visits)
    assert set(counts) == set(ids), counts
    assert counts[_TEMPORARY_SKU] == 2 and counts[_BLOCKED_SKU] == 2 and counts[_LAZY_SKU] == 1, counts
    assert counts[ids[2]] == 2, counts
    assert all(count == 1 for sku, count in counts.items() if sku not in (ids[2], _TEMPORARY_SKU, _BLOCKED_SKU)), counts
    print("OK: 50 unique Firefox products, SKU redirect, 503 retry, 403 persisted queue, "
          f"{recovery} continued automatically, 50 complete exports")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--driver", type=Path, default=shutil.which("geckodriver") or
                        ROOT / ".private/firefox-test/geckodriver.exe")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--native", action="store_true")
    mode.add_argument("--batch-recovery", choices=("retry", "resume"),
                      help="test a 50-card run, opening recovery with the selected popup button")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        temp = Path(work)
        check(args.driver, build(temp / "ozonparser.xpi"), temp, args.native, args.batch_recovery)


if __name__ == "__main__":
    main()
