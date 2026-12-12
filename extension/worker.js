'use strict';

importScripts('routes.js');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
let running;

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
  if (page?.kind !== expectedKind) throw new Error('Откройте выдачу или карточку на Ozon.');
  if (expectedKind === 'search') {
    const data = await read(tabId, {action: 'search', limit: count});
    if (data.items.length === 0 && !data.empty) throw new Error('Дождитесь загрузки выдачи Ozon.');
    return data.items.map((item, index) => ({...item, rank: index + 1}));
  }
  const data = await read(tabId, {action: 'product', sku: page.sku});
  if (!data.title || data.wrongSku) throw new Error('Дождитесь загрузки нужной карточки Ozon.');
  return [{...data, rank: 1, collected_at: new Date().toISOString()}];
}

async function updateJob(job, values = {}) {
  Object.assign(job, values);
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
  await context(tabId);
  // Read the live DOM as the page renders and use its own description action if present.
  const deadline = Date.now() + 4500;
  let latest;
  let opened = false;
  while (!job.stop && Date.now() < deadline) {
    const data = await read(tabId, {action: 'product', sku: item.sku});
    if (data.wrongSku) throw new PageFailure('Ozon открыл карточку с другим SKU.');
    if (data.title) {
      latest = data;
      if (data.composition_source === 'description') break;
      if (!opened) {
        opened = (await read(tabId, {action: 'openDescription'})).opened;
        if (!opened) await read(tabId, {action: 'scrollProduct'});
      }
    }
    await pause(500);
  }
  if (job.stop) return null;
  if (!latest) throw new PageFailure('Карточка не загрузилась.');
  return {...item, ...latest, price: latest.price ?? item.price, collected_at: new Date().toISOString()};
}

// Scroll only the selected list. Never follow pagination links in the user's tab.
async function extendListing(job, items, source, requested) {
  const found = new Map(items.map(item => [item.sku, item]));
  const start = new URL(source.url);
  const deadline = Date.now() + 90000;
  for (let misses = 0; !job.stop && found.size < requested && Date.now() < deadline && misses < 4;) {
    const active = await chrome.tabs.get(source.id);
    const here = ozonPage(active.url)?.kind === 'search' ? new URL(active.url) : null;
    if (!here || here.pathname.replace(/\/$/, '') !== start.pathname.replace(/\/$/, '') ||
        here.searchParams.get('text') !== start.searchParams.get('text')) {
      throw new PageFailure('Вкладка выдачи изменилась.');
    }
    const previous = found.size;
    await updateJob(job, {discovering: true, target: previous});
    await read(source.id, {action: 'scrollSearch'});
    await pause(900);
    const {items: next} = await read(source.id, {action: 'search', limit: requested + previous});
    for (const item of next) {
      if (found.size >= requested) break;
      if (!found.has(item.sku)) found.set(item.sku, {...item, rank: found.size + 1});
    }
    misses = previous === found.size ? misses + 1 : 0;
  }
  await updateJob(job, {discovering: false, target: found.size});
  return [...found.values()];
}

async function collect(job, items, source, requested) {
  let tabId;
  let status = 'done';
  let note = '';
  try {
    if (items.length < requested) {
      items = await extendListing(job, items, source, requested);
      if (items.length < requested) note = 'Из ' + requested + ' запрошенных в выдаче доступно ' + items.length + '.';
    }
    for (const item of items) {
      if (job.stop) break;
      try {
        if (tabId === undefined) {
          const tab = await chrome.tabs.create({url: 'about:blank', active: false, windowId: job.windowId});
          tabId = tab.id;
          await updateJob(job, {tabId});
        }
        await chrome.tabs.update(tabId, {url: item.url});
        const data = await fullProduct(tabId, item, job);
        if (!data) break;
        job.results.push(data);
      } catch (error) {
        const reason = error instanceof Restricted || error instanceof PageFailure
          ? error.message : 'Не удалось прочитать карточку.';
        job.results.push({...item, status: 'error', error: reason});
        job.errors++;
        if (error instanceof Restricted) {
          job.attempted++;
          throw error;
        }
        if (tabId !== undefined) {
          try { await chrome.tabs.get(tabId); }
          catch { throw new Error('Рабочая вкладка закрыта.'); }
        } else {
          throw new Error('Не удалось создать рабочую вкладку.');
        }
      }
      await updateJob(job, {attempted: job.attempted + 1});
    }
    if (job.stop) {
      status = 'stopped';
      note = 'Сбор остановлен.';
    }
  } catch (error) {
    status = error instanceof Restricted ? 'blocked' : 'error';
    note = error instanceof Restricted || error instanceof PageFailure ? error.message : 'Сбор прерван. Можно сохранить собранные карточки.';
  } finally {
    if (tabId !== undefined) {
      try { await chrome.tabs.remove(tabId); } catch {}
    }
    await updateJob(job, {status, note, tabId: null, discovering: false});
    running = null;
  }
}

async function jobState() {
  const {job} = await chrome.storage.session.get('job');
  if (job?.status === 'running' && !running) {
    if (job.tabId != null) {
      try { await chrome.tabs.remove(job.tabId); } catch {}
    }
    await updateJob(job, {status: 'error', tabId: null, note: 'Сбор прерван. Можно сохранить собранные карточки.'});
  }
  return job ?? null;
}

async function handle(message) {
  if (message.action === 'capture') {
    return {results: await capture(message.tabId, message.kind)};
  }
  if (message.action === 'state') return {job: await jobState()};
  if (message.action === 'stop') {
    if (running) running.stop = true;
    return {};
  }
  if (message.action === 'start') {
    if (running) throw new Error('Сбор карточек уже идёт.');
    const count = Number(message.count);
    if (!Number.isSafeInteger(count) || count < 1 || count > 100) throw new Error('Введите число от 1 до 100.');
    const items = await capture(message.tabId, 'search', count);
    if (!items.length) throw new Error('В выдаче нет карточек.');
    const sourceTab = await chrome.tabs.get(message.tabId);
    if (running) throw new Error('Сбор карточек уже идёт.');
    const job = {
      status: 'running', target: items.length, results: [], attempted: 0,
      errors: 0, note: '', tabId: null, windowId: sourceTab.windowId, stop: false,
    };
    running = job;
    try {
      await updateJob(job);
    } catch (error) {
      running = null;
      throw error;
    }
    void collect(job, items, sourceTab, count);
    return {job};
  }
  throw new Error('Неизвестная команда.');
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || !message?.action) return false;
  handle(message).then(result => respond({ok: true, ...result}), error => {
    const note = error instanceof Restricted || error.message?.startsWith('Ozon') ||
      /^(?:Откройте|Дождитесь|Введите|В выдаче|Сбор|Неизвестная)/.test(error.message ?? '')
      ? error.message : 'Не удалось прочитать вкладку Ozon.';
    respond({ok: false, note});
  });
  return true;
});
