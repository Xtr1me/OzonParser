'use strict';

// Firefox lists these classic background scripts in its generated manifest.
if (typeof importScripts === 'function') importScripts('routes.js', 'collections.js');
const webext = globalThis.browser ?? globalThis.chrome;
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
let running;
let lastJob;
let initialized = false;

class Restricted extends Error {}
class PageFailure extends Error {}
class HiddenWindow extends PageFailure {}
class ChangedTab extends PageFailure {}
class DifferentProduct extends PageFailure {}
class Unavailable extends PageFailure {}

async function context(tabId) {
  const tab = await webext.tabs.get(tabId);
  const page = ozonPage(tab.url);
  if (!page || page.kind === 'restricted') return page;
  await webext.scripting.executeScript({target: {tabId}, files: ['extract.js']});
  return page;
}

async function read(tabId, parameters) {
  const [result] = await webext.scripting.executeScript({
    target: {tabId},
    func: args => {
      const data = globalThis.extractOzonPage(args);
      if (args.action === 'product') data.pageVisible = !document.hidden;
      return data;
    },
    args: [parameters],
  });
  if (result?.error) throw new PageFailure('Не удалось прочитать загружаемую страницу Ozon.');
  const data = result?.result;
  if (!data) throw new PageFailure('Вкладка Ozon изменилась.');
  if (data.gate) throw new Restricted('Ozon: ' + data.gate + '.');
  if (data.serverError) throw new PageFailure('Временная ошибка Ozon (HTTP ' + data.serverError + ').');
  return data;
}

async function capture(tabId, expectedKind, count) {
  const page = await context(tabId);
  if (page?.kind === 'restricted') throw new Restricted('Ozon открыл страницу входа или проверки.');
  if (page?.kind !== expectedKind) throw new PageFailure('Откройте выдачу или карточку на Ozon.');
  if (expectedKind === 'search') {
    const data = await read(tabId, {action: 'search', limit: count});
    if (data.items.length === 0 && !data.empty) throw new PageFailure('Дождитесь загрузки выдачи Ozon.');
    return data.items.map((item, index) => ({...item, rank: index + 1}));
  }
  const data = await loadDetails(tabId, page.sku);
  if (!data.title || data.wrongSku) throw new PageFailure('Дождитесь загрузки нужной карточки Ozon.');
  return [{...data, rank: 1, collected_at: new Date().toISOString()}];
}

async function updateJob(job, values = {}) {
  Object.assign(job, values);
  lastJob = job;
  await webext.storage.session.set({job});
}

async function waitForProductTab(tabId, job, previousDocument) {
  const deadline = Date.now() + 22000;
  let changedSince;
  while (!job.stop && Date.now() < deadline) {
    const tab = await webext.tabs.get(tabId);
    if (!tab.pendingUrl && tab.url && tab.url !== 'about:blank') {
      const page = ozonPage(tab.url);
      if (page?.kind === 'restricted') throw new Restricted('Ozon открыл страницу входа или проверки.');
      // Firefox may report the previous, already complete page after tabs.update.
      // Check the actual document as well as the URL in the tab strip.
      if (page?.kind === 'product' && page.sku === job.workSku) {
        changedSince = null;
        const [ready] = await webext.scripting.executeScript({target: {tabId},
          func: () => document.readyState !== 'loading' && {url: location.href, started: performance.timeOrigin},
        }).catch(() => []);
        if (ready?.result && ready.result.started !== previousDocument &&
            onWorkPage(ready.result, job.workSku)) return page;
      } else if (tab.status === 'complete') {
        changedSince ??= Date.now();
        if (Date.now() - changedSince >= 2000) {
          await checkWorkTab(tabId, job.workSku);
        }
      }
    }
    await pause(300);
  }
  if (!job.stop) throw new PageFailure('Вкладка товара загружается слишком долго.');
  return null;
}

async function setStep(job, step) {
  if (job && job.step !== step) await updateJob(job, {step});
}

async function loadDetails(tabId, sku, job = null) {
  // The title, ingredients and specifications can hydrate independently.
  const detailed = job?.visible ?? true;
  let properties = job?.targetField === 'characteristics';
  const wantBoth = detailed && job?.kind !== 'retry';
  let deadline = Date.now() + (properties ? 14000 : detailed ? 19000 : 4000);
  const latest = {characteristics: Object.create(null)};
  let hiddenSince;
  let mismatchSince;
  let lastScroll = 0;
  let opened = false;
  let retriedAnchor = false;
  let attempts = 0;
  while (!job?.stop) {
    const {pageVisible, wrongSku, characteristics, ...data} = await read(tabId, {action: 'product', sku});
    if (wrongSku || (data.sku && data.sku !== sku)) {
      mismatchSince ??= Date.now();
      if (Date.now() - mismatchSince >= 2000) throw new PageFailure('Ozon открыл карточку с другим артикулом.');
      await pause(300);
      continue;
    }
    mismatchSince = null;
    if (/^(?:404(?:\s|$)|(?:этот\s+)?товар\s+не\s+найден|страница\s+не\s+найдена)/i.test(data.title ?? '')) {
      throw new Unavailable('Карточка недоступна на Ozon.');
    }
    if (/^(?:50[0234](?:\s|$)|bad gateway|service unavailable|gateway timeout|сервис временно недоступен|временная ошибка сервера)/i.test(data.title ?? '')) {
      throw new PageFailure('Временная ошибка загрузки карточки Ozon.');
    }
    for (const [name, value] of Object.entries(characteristics || {})) {
      if (name.trim() && library.hasDetail(value)) latest.characteristics[name] = value;
    }
    const keepComposition = properties && library.hasComposition(latest.composition);
    for (const [field, value] of Object.entries(data)) {
      if (keepComposition && (field === 'composition' || field === 'composition_source')) continue;
      if (value != null && value !== '') latest[field] = value;
    }
    const now = Date.now();
    if (detailed && job && !pageVisible) {
      hiddenSince ??= now;
      await setStep(job, 'Откройте рабочее окно с товаром. Сбор приостановлен.');
      if (now - hiddenSince > 60000) {
        throw new HiddenWindow('Окно товара скрыто. Разверните окно при следующем запуске.');
      }
      await pause(750);
      continue;
    }
    if (hiddenSince) {
      deadline += now - hiddenSince;
      hiddenSince = null;
    }
    const hasProperties = library.hasCharacteristics(latest.characteristics);
    if (latest.title && !properties && (library.hasComposition(latest.composition) || now >= deadline)) {
      if (!wantBoth || hasProperties) break;
      // Only cards with a missing block get an additional scroll and wait.
      properties = true;
      deadline = now + 5500;
      lastScroll = attempts = 0;
      opened = retriedAnchor = false;
    }
    if ((properties && latest.title && hasProperties) || now >= deadline) break;
    if (latest.title && detailed) {
      await setStep(job, properties ? 'Жду загрузки характеристик…' : 'Ищу состав в описании и характеристиках…');
      if (now - lastScroll >= 950) {
        lastScroll = now;
        if (!opened && attempts % 2 === 0) {
          opened = (await read(tabId, {action: properties ? 'openCharacteristics' : 'openDescription', sku})).opened;
          if (opened) {
            // Give the browser time for the site's own scrolling and lazy widgets.
            lastScroll += 900;
            await pause(450);
            continue;
          }
        }
        const viewport = await read(tabId, {action: 'scrollProduct', sku, target: properties ? 'characteristics' : 'description'});
        attempts++;
        // Retry the section link once after the page has hydrated.
        if (!retriedAnchor && (viewport.bottom || attempts >= 7)) {
          retriedAnchor = true;
          opened = false;
        }
      }
    } else if (latest.title && !detailed && attempts === 0) {
      // The optional quick mode still collects ingredients already on the page.
      attempts++;
      await read(tabId, {action: 'scrollProduct', sku});
    }
    await pause(450);
  }
  if (job?.stop) return null;
  if (!latest.title) throw new PageFailure('Карточка не загрузилась.');
  if (!library.hasComposition(latest.composition)) {
    latest.composition = null;
    latest.composition_source = null;
  }
  return latest;
}

async function fullProduct(tabId, item, job, previousDocument) {
  const page = await waitForProductTab(tabId, job, previousDocument);
  if (!page) return null;
  const current = await context(tabId);
  if (current?.kind === 'restricted') throw new Restricted('Ozon открыл страницу входа или проверки.');
  if (current?.sku !== item.sku) await checkWorkTab(tabId, item.sku);
  const latest = await loadDetails(tabId, item.sku, job);
  if (!latest) return null;
  const time = new Date().toISOString();
  const row = {...item, ...latest, price: latest.price ?? item.price, collected_at: time};
  if (latest.composition) row.composition_collected_at = time;
  return row;
}

// The requested count is the number of NEW products. A whole visible screen
// can already belong to this collection, so track scrolling progress separately.
async function discover(job, source, requested, items, skipped) {
  const seen = new Set(skipped);
  const selected = [];
  function scan(list) {
    for (const item of list) {
      if (selected.length >= requested) break;
      if (seen.has(item.sku)) continue;
      seen.add(item.sku);
      selected.push(item);
    }
  }
  scan(items);
  const start = new URL(source.url);
  const deadline = Date.now() + 90000;
  let previousPosition;
  let triedAt = -1;
  for (let misses = 0; !job.stop && selected.length < requested && Date.now() < deadline && misses < 4;) {
    const active = await webext.tabs.get(source.id);
    const here = ozonPage(active.url)?.kind === 'search' ? new URL(active.url) : null;
    if (!here || here.pathname.replace(/\/$/, '') !== start.pathname.replace(/\/$/, '') ||
        here.searchParams.get('text') !== start.searchParams.get('text')) {
      throw new PageFailure('Вкладка выдачи изменилась.');
    }
    await updateJob(job, {discovering: true, target: selected.length,
      step: 'В выдаче найдено ' + selected.length + ' из ' + requested + ' новых товаров…'});
    // Some lists pause at 48 and require an explicit load-more button.
    // Only click the listing control once per plateau. Never follow unrelated links.
    if (misses >= 2 && triedAt !== selected.length) {
      triedAt = selected.length;
      const {opened} = await read(source.id, {action: 'loadMore'});
      if (opened) misses = 0;
    }
    const {position} = await read(source.id, {action: 'scrollSearch'});
    await pause(1000);
    if (job.stop) break;
    const size = selected.length;
    scan((await read(source.id, {action: 'search'})).items);
    const key = position?.slice(1).join(':');
    misses = selected.length === size && previousPosition === key ? misses + 1 : 0;
    previousPosition = key;
  }
  await updateJob(job, {discovering: false, target: selected.length, step: ''});
  return selected;
}

function reason(error) {
  if (error instanceof Restricted || error instanceof PageFailure || error instanceof CollectionError) {
    return error.message;
  }
  if (error?.name === 'QuotaExceededError') return 'Недостаточно места. Выгрузите и удалите ненужные подборки.';
  return 'Не удалось выполнить действие. Проверьте вкладку Ozon и доступ расширения к сайту.';
}

async function openWorkTab(job) {
  if (!job.visible) {
    const tab = await webext.tabs.create({url: 'about:blank', active: false, windowId: job.windowId});
    return tab.id;
  }
  const win = await webext.windows.create({url: 'about:blank', type: 'normal', focused: true,
    width: 1140, height: 860});
  const [tab] = await webext.tabs.query({windowId: win.id, active: true});
  if (!tab) throw new PageFailure('Не удалось открыть рабочее окно.');
  return tab.id;
}

function onWorkPage(tab, sku) {
  const page = ozonPage(tab.pendingUrl || tab.url);
  return page?.kind === 'product' && page.sku === sku;
}

function hasTarget(row, targetField) {
  return targetField === 'characteristics' ? library.hasCharacteristics(row.characteristics)
    : library.hasComposition(row.composition);
}

async function closeWorkTab(id, sku) {
  if (id == null) return;
  try {
    const tab = await webext.tabs.get(id);
    // Leave the tab alone if the user has navigated away from our product.
    if (onWorkPage(tab, sku) || (!sku && tab.url === 'about:blank')) await webext.tabs.remove(id);
  } catch { /* The user already closed this tab. */ }
}

// Never overwrite or close a tab after it changes to a different product.
// A variant redirect must not abort the remaining items. Gates still pause the queue.
async function checkWorkTab(tabId, sku) {
  const tab = await webext.tabs.get(tabId).catch(() => null);
  if (!tab) throw new ChangedTab('Рабочая вкладка закрыта.');
  if (onWorkPage(tab, sku)) return;
  const page = ozonPage(tab.pendingUrl || tab.url);
  if (page?.kind === 'restricted') throw new Restricted('Ozon открыл страницу входа или проверки.');
  if (page?.kind !== 'product') throw new ChangedTab('Рабочая вкладка изменилась.');
  await context(tabId);
  await read(tabId, {action: 'readyProduct'});
  throw new DifferentProduct('Вместо ' + sku + ' открыт артикул ' + page.sku + '.');
}

async function fetchCard(tabId, item, job) {
  let previousDocument;
  for (let attempt = 0; !job.stop; attempt++) {
    try {
      await webext.tabs.update(tabId, {url: item.url});
      return await fullProduct(tabId, item, job, previousDocument);
    } catch (error) {
      if (job.stop) return null;
      if (error instanceof Restricted || error instanceof HiddenWindow ||
          error instanceof ChangedTab || error instanceof DifferentProduct ||
          error instanceof Unavailable || error instanceof CollectionError) throw error;
      await checkWorkTab(tabId, item.sku);
      if (attempt) throw error;
      await setStep(job, 'Повторяю загрузку товара ' + item.sku + '…');
      await pause(1500);
      if (job.stop) return null;
      await checkWorkTab(tabId, item.sku);
      // A retry has the same URL as the old (possibly 5xx) document. Firefox
      // can report that document as complete until the new navigation commits.
      const [old] = await webext.scripting.executeScript({target: {tabId},
        func: () => performance.timeOrigin}).catch(() => []);
      previousDocument = old?.result;
    }
  }
  return null;
}

async function collect(job, list, source, skipped) {
  let tabId;
  let status = 'done';
  let note = '';
  try {
    if (source) {
      const requested = job.target;
      list = await discover(job, source, requested, list, skipped);
      if (list.length && !job.stop) await library.setBatch(job.collectionId, list, job.visible);
      if (!list.length) note = 'Новых товаров не найдено. Попробуйте другую выдачу.';
      else if (list.length < requested) note = 'Доступно новых товаров — ' + list.length + ' из ' + requested + '.';
    }
    for (const item of list) {
      if (job.stop) break;
      if (tabId != null) {
        try { await checkWorkTab(tabId, job.workSku); }
        catch (error) {
          if (!(error instanceof DifferentProduct)) throw error;
          tabId = null;
        }
      }
      if (tabId == null) tabId = await openWorkTab(job);
      if (job.stop) break;
      const position = job.offset + job.attempted + 1;
      await updateJob(job, {tabId, workSku: item.sku,
        step: 'Загружаю карточку ' + position + ' из ' + job.target + ' · ' + item.sku + '…'});
      let row;
      let problem;
      try {
        try {
          row = await fetchCard(tabId, item, job);
        } catch (error) {
          if (!(error instanceof DifferentProduct) || job.stop) throw error;
          tabId = await openWorkTab(job);
          await updateJob(job, {tabId, step: 'Проверяю исходный артикул ' + item.sku + ' в новой вкладке…'});
          row = await fetchCard(tabId, {...item, url: 'https://www.ozon.ru/product/' + item.sku + '/'}, job);
        }
        if (!row) break;
      } catch (error) {
        if (job.stop) break;
        if (error instanceof HiddenWindow || error instanceof ChangedTab || error instanceof CollectionError) throw error;
        if (error instanceof DifferentProduct) tabId = null;
        problem = error;
        row = {...item, status: 'error', error: reason(error)};
      }
      // Do not turn a saved product into a failed row on a retry.
      if (problem && job.kind === 'single') throw problem;
      const found = hasTarget(row, job.targetField);
      if (job.kind !== 'retry' || !problem) {
        const change = await library.merge(job.collectionId, [row], {
          fillOnly: job.kind === 'retry',
          finishError: job.kind === 'batch' && !(problem instanceof Restricted),
        });
        if (job.kind === 'single') note = mergeNote(change, row);
      }
      await updateJob(job, {attempted: job.attempted + 1, errors: job.errors + Number(!!problem),
        found: job.found + Number(found)});
      if (problem instanceof Restricted) throw problem;
    }
    if (!job.stop && job.kind !== 'single' && job.found < job.attempted) {
      const label = job.targetField === 'characteristics' ? 'Без характеристик — ' : 'Без состава — ';
      note = [note, label + (job.attempted - job.found) +
        '. Можно повторить поиск только для пропусков.'].filter(Boolean).join(' ');
    }
  } catch (error) {
    status = error instanceof Restricted ? 'blocked' : 'error';
    note = (job.workSku ? 'Артикул ' + job.workSku + '. ' : '') + reason(error);
    if (status === 'blocked') note += ' Проверьте доступ к Ozon. Затем продолжите сбор вручную.';
  } finally {
    // Leave a challenge open for the user. Do not retry or continue on a gate.
    if (status !== 'blocked') await closeWorkTab(tabId, job.workSku);
  }
  if (job.kind === 'retry' && status === 'done' && !job.errors && job.continueBatch) {
    const batch = await library.getBatch(job.collectionId);
    if (batch && !batch.paused && !job.stop) return resume(job.collectionId, batch);
  }
  if (job.stop) {
    status = 'stopped';
    note = 'Сбор остановлен. Уже добавленные товары сохранены.';
    await library.pauseBatch(job.collectionId);
  }
  await updateJob(job, {status, note, step: '', tabId: null, discovering: false});
  running = null;
}

// Only short-lived progress is kept in session. Completed rows reside in IndexedDB.
async function restore() {
  if (initialized) return;
  const {job} = await webext.storage.session.get('job');
  if (Array.isArray(job?.results)) {
    // Migrate a 0.2.0 job if the browser preserved its old session.
    if (job.results.length) await library.merge(null, job.results);
    await webext.storage.session.remove('job');
  } else if (job?.status === 'running') {
    await closeWorkTab(job.tabId, job.workSku);
    await updateJob(job, {status: 'error', tabId: null, discovering: false,
      note: 'Сбор прерван. Уже добавленные товары сохранены.'});
  } else {
    lastJob = job ?? null;
  }
  initialized = true;
}

async function snapshot(note = '') {
  const state = await library.state();
  const job = state.activeId === lastJob?.collectionId ? lastJob : null;
  return {...state, job, note};
}

async function clearProgress() {
  if (lastJob) await webext.storage.session.remove('job');
  lastJob = null;
}

// Only send the selected collection. Arbitrary paths and commands are never forwarded.
async function openExcel(active, append) {
  if (!active?.count) throw new PageFailure('В подборке пока нет товаров.');
  if (append && !active.excelRun) throw new PageFailure('Сначала нажмите «Открыть в Excel».');
  const rows = await library.rows(active.id);
  const request = {action: append ? 'append' : 'open', collectionId: active.id, rows};
  if (append) request.run = active.excelRun;
  if (new TextEncoder().encode(JSON.stringify(request)).length > 32 * 1024 * 1024) {
    throw new PageFailure('Подборка больше 32 МБ. Используйте «Скачать XLSX».');
  }
  let reply;
  try {
    reply = await webext.runtime.sendNativeMessage('local.ozonparser.excel', request);
  } catch {
    throw new PageFailure('Нет связи с программой. В папке версии Windows запустите Connect-Excel.cmd. Без неё доступно «Скачать XLSX».');
  }
  if (!reply?.ok) throw new PageFailure(reply?.note || 'Не удалось создать таблицу. Используйте «Скачать XLSX».');
  if (!/^\d{8}-\d{6}-import-[a-f0-9]{6}$/.test(reply.run) || (append && reply.run !== active.excelRun)) {
    throw new PageFailure('Не удалось подтвердить номер созданной таблицы.');
  }
  await library.rememberWorkbook(active.id, reply.run);
  return {note: reply.note, run: reply.run, opened: reply.opened, rows: reply.rows};
}

function mergeNote(change, card) {
  let text = card ? (change.added ? 'Карточка добавлена.' :
    change.enriched ? 'Карточка дополнена.' : 'Товар уже есть в подборке.') :
    'Добавлено — ' + change.added + '. Совпадений — ' + change.duplicates + '. Дополнено — ' + change.enriched + '.';
  if (card && !library.hasComposition(card.composition) && change.added) {
    text += ' Состав не найден. Нажмите «Дособрать составы» или проверьте раздел «Состав» в карточке.';
  }
  return text;
}

function manualItem(raw) {
  const value = String(raw ?? '').trim();
  const page = ozonPage(value);
  const sku = page?.kind === 'product' ? page.sku : value;
  if (!/^[0-9]{1,20}$/.test(sku)) throw new PageFailure('Введите артикул или полную ссылку ozon.ru/product/…');
  const slug = page ? new URL(value).pathname.split('/')[2] : sku;
  return {sku, url: 'https://www.ozon.ru/product/' + slug + '/'};
}

async function start(message, active) {
  const single = message.action === 'addItem';
  const limit = single ? 1 : Number(message.count);
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) throw new PageFailure('Введите число от 1 до 100.');
  const count = !single && message.toTotal && message.append ? limit - (active?.count ?? 0) : limit;
  if (count < 1) throw new PageFailure('В подборке уже достаточно товаров.');
  const source = single ? null : await webext.tabs.get(message.tabId);
  const items = single ? [manualItem(message.value)] : await capture(source.id, 'search');
  if (!items.length) throw new PageFailure('В выдаче нет карточек.');
  const append = single || message.append;
  const skipped = !single && append && active?.count
    ? (await library.rows(active.id)).map(row => row.sku) : [];
  if (!single && append && active?.pendingCount) {
    throw new PageFailure('Сначала завершите начатый сбор в этой подборке.');
  }
  const keep = active && (append || (!active.count && !active.pendingCount));
  const query = source ? new URL(source.url).searchParams.get('text') : '';
  const collectionId = keep ? active.id : await library.create(query || '');
  return begin({kind: single ? 'single' : 'batch', collectionId, target: count,
    visible: single || message.visible !== false}, items, source, skipped);
}

async function retry(active, targetField = 'composition') {
  if (!active) throw new PageFailure('Выберите подборку для повторного поиска.');
  if (!['composition', 'characteristics'].includes(targetField)) throw new PageFailure('Неизвестное поле.');
  const missing = (await library.rows(active.id)).filter(row => !hasTarget(row, targetField))
    .map(({sku, url, price}) => ({sku, url, price}));
  if (!missing.length) return snapshot(targetField === 'characteristics'
    ? 'У всех товаров уже есть характеристики.' : 'У всех товаров уже есть состав.');
  return begin({kind: 'retry', targetField, collectionId: active.id, target: missing.length,
    continueBatch: !!active.pendingCount && !active.paused, visible: true}, missing);
}

async function resume(collectionId, batch) {
  if (!batch?.items.length) throw new PageFailure('В этой подборке нет незавершённого сбора.');
  if (batch.paused) await library.pauseBatch(collectionId, false);
  return begin({kind: 'batch', collectionId, target: batch.total,
    offset: batch.total - batch.items.length, visible: batch.visible}, batch.items);
}

async function begin(options, items, source = null, skipped = []) {
  const job = {
    offset: 0, ...options, status: 'running', attempted: 0, found: 0, errors: 0, note: '', step: '',
    tabId: null, windowId: source?.windowId,
    discovering: !!source, stop: false,
  };
  running = job;
  try { await updateJob(job); }
  catch (error) { running = null; throw error; }
  void collect(job, items, source, skipped).catch(error => {
    running = null;
    lastJob = {...job, status: 'error', note: reason(error)};
  });
  return snapshot();
}

async function handle(message) {
  await restore();
  const {action, id} = message;
  if (action === 'state') return snapshot();
  if (action === 'export') return {results: await library.rows(id)};
  if (action === 'capture') return {results: await capture(message.tabId, message.kind)};
  if (action === 'stop') {
    if (running) running.stop = true;
    return snapshot();
  }
  if (running) throw new PageFailure('Сбор ещё идёт. Дождитесь окончания или остановите его.');
  const {activeId, collections} = await library.state();
  if (action !== 'select' && id !== undefined && id !== activeId) {
    throw new PageFailure('Выбранная подборка изменилась. Откройте расширение заново.');
  }
  const active = collections.find(c => c.id === activeId);
  switch (action) {
    case 'excel':
      if (id !== activeId) throw new PageFailure('Выберите подборку ещё раз.');
      return openExcel(active, message.append === true);
    case 'new':
      await library.create();
      break;
    case 'select':
      await library.select(id);
      break;
    case 'rename':
      await library.rename(id, message.name);
      break;
    case 'remove':
      await library.remove(id);
      if (lastJob?.collectionId === id) await clearProgress();
      break;
    case 'addCard':
    case 'import': {
      const card = action === 'addCard';
      const rows = card ? await capture(message.tabId, 'product') : message.rows;
      const change = await library.merge(card && message.fresh ? null : activeId, rows);
      await clearProgress();
      return snapshot(mergeNote(change, card ? rows[0] : null));
    }
    case 'start':
    case 'addItem':
      return start(message, active);
    case 'retry':
      return retry(active, message.targetField);
    case 'resume':
      return resume(activeId, await library.getBatch(activeId));
    case 'discardBatch':
      await library.setBatch(activeId, null);
      await clearProgress();
      return snapshot('Очередь очищена. Товары в подборке сохранены.');
    default:
      throw new PageFailure('Неизвестная команда.');
  }
  return snapshot();
}

// Serialise short commands from simultaneous popups. Long jobs run independently
// so the user can stop them and export completed rows at any time.
let queue = Promise.resolve();
webext.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== webext.runtime.id || !message?.action) return false;
  if (message.action === 'excel' && sender.url !== webext.runtime.getURL('popup.html')) {
    respond({ok: false, note: 'Откройте Excel из меню расширения.'});
    return false;
  }
  const result = queue.then(() => handle(message));
  queue = result.catch(() => {});
  result.then(value => respond({ok: true, ...value}), error => respond({ok: false, note: reason(error)}));
  return true;
});
