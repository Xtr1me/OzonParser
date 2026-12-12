'use strict';

importScripts('routes.js', 'collections.js');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
let running;
let lastJob;
let initialized = false;

class Restricted extends Error {}
class PageFailure extends Error {}

async function context(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const page = ozonPage(tab.url);
  if (!page || page.kind === 'restricted') return page;
  await chrome.scripting.executeScript({target: {tabId}, files: ['extract.js']});
  return page;
}

async function read(tabId, parameters) {
  const [result] = await chrome.scripting.executeScript({
    target: {tabId},
    func: args => globalThis.extractOzonPage(args),
    args: [parameters],
  });
  const data = result?.result;
  if (!data) throw new PageFailure('Вкладка Ozon изменилась.');
  if (data.gate) throw new Restricted('Ozon: ' + data.gate + '.');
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
  const data = await read(tabId, {action: 'product', sku: page.sku});
  if (!data.title || data.wrongSku) throw new PageFailure('Дождитесь загрузки нужной карточки Ozon.');
  return [{...data, rank: 1, collected_at: new Date().toISOString()}];
}

async function updateJob(job, values = {}) {
  Object.assign(job, values);
  lastJob = job;
  await chrome.storage.session.set({job});
}

async function waitForProductTab(tabId, job) {
  const deadline = Date.now() + 14000;
  while (!job.stop && Date.now() < deadline) {
    const tab = await chrome.tabs.get(tabId);
    if (!tab.pendingUrl && tab.status === 'complete') {
      const page = ozonPage(tab.url);
      if (page?.kind === 'restricted') throw new Restricted('Ozon открыл страницу входа или проверки.');
      if (page?.kind !== 'product') throw new PageFailure('Ozon перенаправил с карточки.');
      return page;
    }
    await pause(350);
  }
  if (!job.stop) throw new PageFailure('Вкладка товара загружается слишком долго.');
  return null;
}

async function fullProduct(tabId, item, job) {
  const page = await waitForProductTab(tabId, job);
  if (!page) return null;
  if (page.sku !== item.sku) throw new PageFailure('Ozon открыл другой артикул.');
  await context(tabId);
  // Read the live DOM as the page renders and use its own description action if present.
  const deadline = Date.now() + (job.visible ? 8500 : 5500);
  let latest;
  let opened = false;
  let attempts = 0;
  while (!job.stop && Date.now() < deadline) {
    const data = await read(tabId, {action: 'product', sku: item.sku});
    if (data.wrongSku) throw new PageFailure('Ozon открыл карточку с другим SKU.');
    if (data.title) {
      latest = {...latest, ...Object.fromEntries(Object.entries(data).filter(([, value]) => value != null)),
        characteristics: {...latest?.characteristics, ...data.characteristics}};
      if (data.composition_source === 'description') break;
      // Some product pages add the description after navigating to its anchor.
      if (!opened) opened = (await read(tabId, {action: 'openDescription'})).opened;
      if ((!opened || attempts >= 3) && attempts % 2 === 0) {
        await read(tabId, {action: 'scrollProduct'});
      }
      attempts++;
    }
    await pause(500);
  }
  if (job.stop) return null;
  if (!latest) throw new PageFailure('Карточка не загрузилась.');
  return {...item, ...latest, price: latest.price ?? item.price, collected_at: new Date().toISOString()};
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
  for (let misses = 0; !job.stop && selected.length < requested && Date.now() < deadline && misses < 4;) {
    const active = await chrome.tabs.get(source.id);
    const here = ozonPage(active.url)?.kind === 'search' ? new URL(active.url) : null;
    if (!here || here.pathname.replace(/\/$/, '') !== start.pathname.replace(/\/$/, '') ||
        here.searchParams.get('text') !== start.searchParams.get('text')) {
      throw new PageFailure('Вкладка выдачи изменилась.');
    }
    await updateJob(job, {discovering: true, target: selected.length});
    const {position} = await read(source.id, {action: 'scrollSearch'});
    await pause(900);
    const size = selected.length;
    scan((await read(source.id, {action: 'search'})).items);
    const key = position?.slice(1).join(':');
    misses = selected.length === size && previousPosition === key ? misses + 1 : 0;
    previousPosition = key;
  }
  await updateJob(job, {discovering: false, target: selected.length});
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
    const tab = await chrome.tabs.create({url: 'about:blank', active: false, windowId: job.windowId});
    return tab.id;
  }
  const win = await chrome.windows.create({url: 'about:blank', type: 'normal', focused: false,
    width: 1060, height: 800});
  const [tab] = await chrome.tabs.query({windowId: win.id, active: true});
  if (!tab) throw new PageFailure('Не удалось открыть рабочее окно.');
  return tab.id;
}

function onWorkPage(tab, sku) {
  const page = ozonPage(tab.pendingUrl || tab.url);
  return page?.kind === 'product' && page.sku === sku;
}

async function closeWorkTab(id, sku) {
  if (id == null) return;
  try {
    const tab = await chrome.tabs.get(id);
    // Leave the tab alone if the user has navigated away from our product.
    if (onWorkPage(tab, sku) || (!sku && tab.url === 'about:blank')) await chrome.tabs.remove(id);
  } catch { /* The user already closed this tab. */ }
}

async function collect(job, list, source, skipped) {
  let tabId;
  let status = 'done';
  let note = '';
  try {
    if (source) {
      const requested = job.target;
      list = await discover(job, source, requested, list, skipped);
      if (!list.length) note = 'Новых товаров не найдено. Попробуйте другую выдачу.';
      else if (list.length < requested) note = 'Доступно новых товаров — ' + list.length + ' из ' + requested + '.';
    }
    for (const item of list) {
      if (job.stop) break;
      if (tabId == null) {
        tabId = await openWorkTab(job);
      } else {
        const previous = await chrome.tabs.get(tabId).catch(() => null);
        if (!previous || !onWorkPage(previous, job.workSku)) {
          throw new PageFailure('Рабочая вкладка закрыта или изменилась. Собранные товары сохранены.');
        }
      }
      if (job.stop) break;
      await updateJob(job, {tabId, workSku: item.sku});
      let row;
      let problem;
      try {
        await chrome.tabs.update(tabId, {url: item.url});
        row = await fullProduct(tabId, item, job);
        if (!row) break;
      } catch (error) {
        if (job.stop) break;
        try { await chrome.tabs.get(tabId); }
        catch { throw new PageFailure('Рабочая вкладка закрыта. Собранные товары сохранены.'); }
        problem = error;
        row = {...item, status: 'error', error: reason(error)};
      }
      // A single manually entered SKU should never create an empty failed row.
      if (problem && !source) throw problem;
      const change = await library.merge(job.collectionId, [row]);
      if (!source) note = mergeNote(change, row);
      await updateJob(job, {attempted: job.attempted + 1, errors: job.errors + Number(!!problem)});
      if (problem instanceof Restricted) throw problem;
    }
    if (job.stop) {
      status = 'stopped';
      note = 'Сбор остановлен. Уже добавленные товары сохранены.';
    }
  } catch (error) {
    status = error instanceof Restricted ? 'blocked' : 'error';
    note = reason(error);
  } finally {
    await closeWorkTab(tabId, job.workSku);
    try { await updateJob(job, {status, note, tabId: null, discovering: false}); }
    finally { running = null; }
  }
}

// Only short-lived progress is kept in session. Completed rows reside in IndexedDB.
async function restore() {
  if (initialized) return;
  const {job} = await chrome.storage.session.get('job');
  if (Array.isArray(job?.results)) {
    // Migrate a 0.2.0 job if the browser preserved its old session.
    if (job.results.length) await library.merge(null, job.results);
    await chrome.storage.session.remove('job');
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
  if (lastJob) await chrome.storage.session.remove('job');
  lastJob = null;
}

function mergeNote(change, card) {
  let text = card ? (change.added ? 'Карточка добавлена.' :
    change.enriched ? 'Карточка дополнена.' : 'Товар уже есть в подборке.') :
    'Добавлено — ' + change.added + '. Совпадений — ' + change.duplicates + '. Дополнено — ' + change.enriched + '.';
  if (card && !card.composition && change.added) {
    text += ' Состав не найден. Прокрутите до состава и добавьте карточку ещё раз.';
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
  const count = single ? 1 : Number(message.count);
  if (!Number.isSafeInteger(count) || count < 1 || count > 100) throw new PageFailure('Введите число от 1 до 100.');
  const source = single ? null : await chrome.tabs.get(message.tabId);
  const items = single ? [manualItem(message.value)] : await capture(source.id, 'search');
  if (!items.length) throw new PageFailure('В выдаче нет карточек.');
  const append = single || message.append;
  const skipped = !single && append && active?.count
    ? (await library.rows(active.id)).map(row => row.sku) : [];
  const keep = active && (append || !active.count);
  const query = source ? new URL(source.url).searchParams.get('text') : '';
  const collectionId = keep ? active.id : await library.create(query || '');
  const job = {
    collectionId, status: 'running', target: count, attempted: 0, errors: 0, note: '',
    tabId: null, windowId: source?.windowId, visible: message.visible === true,
    discovering: !!source, stop: false,
  };
  await updateJob(job);
  running = job;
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
    default:
      throw new PageFailure('Неизвестная команда.');
  }
  return snapshot();
}

// Serialise short commands from simultaneous popups. Long jobs run independently
// so the user can stop them and export completed rows at any time.
let queue = Promise.resolve();
chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || !message?.action) return false;
  const result = queue.then(() => handle(message));
  queue = result.catch(() => {});
  result.then(value => respond({ok: true, ...value}), error => respond({ok: false, note: reason(error)}));
  return true;
});
