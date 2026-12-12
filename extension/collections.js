'use strict';

class CollectionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'CollectionError';
  }
}

const library = (() => {
  const database = 'ozon-parser-collections';
  const settingsKey = 'library';
  const defaultSettings = {activeId: null, nextNumber: 1, nextOrder: 1};
  const collectionStores = ['collections', 'settings'];
  const allStores = [...collectionStores, 'rows'];
  const skuPattern = /^[0-9]{1,20}$/;
  const productPath = /^\/product\/([^/]+)\/?$/;
  const missingComposition = /^(?:[-—]|нет|нет данных(?: о составе)?|не указано|неизвестно|отсутствует|n\/?a|none|null|состав не указан|нет состава|состав отсутствует)$/iu;
  const systemFields = new Set(['sku', 'rank', 'source_rank', 'status', 'error', 'issues', 'collected_at']);
  let connection;

  function open() {
    if (connection) return connection;
    const pending = new Promise((resolve, reject) => {
      const request = indexedDB.open(database, 1);
      let blocked = false;
      request.onupgradeneeded = () => {
        const db = request.result;
        db.createObjectStore('settings');
        const collections = db.createObjectStore('collections', {keyPath: 'id'});
        collections.createIndex('name', 'name');
        const rows = db.createObjectStore('rows', {keyPath: ['collectionId', 'row.rank']});
        rows.createIndex('sku', ['collectionId', 'row.sku'], {unique: true});
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => {
        blocked = true;
        reject(new CollectionError('Хранилище подборок занято. Откройте расширение снова.'));
      };
      request.onsuccess = () => {
        const db = request.result;
        if (blocked) {
          db.close();
          return;
        }
        db.onversionchange = () => {
          db.close();
          if (connection === pending) connection = null;
        };
        db.onclose = () => {
          if (connection === pending) connection = null;
        };
        resolve(db);
      };
    });
    connection = pending;
    pending.catch(() => {
      if (connection === pending) connection = null;
    });
    return pending;
  }

  function result(request) {
    return new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  async function transact(stores, mode, action) {
    let tx;
    let done;
    try {
      const db = await open();
      tx = db.transaction(stores, mode);
      done = new Promise((resolve, reject) => {
        tx.oncomplete = resolve;
        tx.onabort = () => reject(tx.error);
      });
      // Read a request's error separately from the transaction's abort.
      done.catch(() => {});
      const value = await action(name => tx.objectStore(name));
      await done;
      return value;
    } catch (error) {
      if (tx) {
        try { tx.abort(); } catch {}
        await done.catch(() => {});
      }
      if (error instanceof CollectionError) throw error;
      if (error?.name === 'QuotaExceededError') {
        throw new CollectionError('В хранилище браузера недостаточно места для подборок.');
      }
      throw new CollectionError('Не удалось открыть или сохранить подборки в браузере.');
    }
  }

  const getSettings = async store => (await result(store.get(settingsKey))) ?? {...defaultSettings};
  const putSettings = (store, value) => result(store.put(value, settingsKey));
  const orderCollections = records => records.sort((a, b) => a.order - b.order);
  const rowsRange = id => IDBKeyRange.bound([id, 1], [id, Number.MAX_SAFE_INTEGER]);

  function checkId(id) {
    if (typeof id !== 'string' || !id) throw new CollectionError('Выберите подборку.');
  }

  async function findCollection(store, id) {
    const record = await result(store.get(id));
    if (!record) throw new CollectionError('Подборка не найдена.');
    return record;
  }

  const nameLimit = 64;
  const shorten = (name, limit = nameLimit) => Array.from(name).slice(0, limit).join('').trimEnd();

  function cleanName(value) {
    if (typeof value !== 'string') throw new CollectionError('Введите название подборки.');
    return shorten(value.trim().replace(/\s+/g, ' '));
  }

  async function availableName(index, name) {
    let candidate = name;
    for (let number = 2; await result(index.getKey(candidate)) !== undefined; number++) {
      const suffix = ' (' + number + ')';
      candidate = shorten(name, nameLimit - suffix.length) + suffix;
    }
    return candidate;
  }

  async function createCollection(store, name) {
    const collections = store('collections');
    const settings = await getSettings(store('settings'));
    const names = collections.index('name');
    if (name) {
      name = await availableName(names, name);
    } else {
      do {
        name = 'Подборка ' + settings.nextNumber++;
      } while (await result(names.getKey(name)) !== undefined);
    }
    const id = crypto.randomUUID();
    const record = {id, name, order: settings.nextOrder++, count: 0, compositions: 0,
      characteristicsCount: 0, errors: 0};
    await result(collections.add(record));
    await putSettings(store('settings'), {...settings, activeId: id});
    return record;
  }

  const isRecord = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const own = (value, key) => Object.hasOwn(value, key) ? value[key] : undefined;
  const present = value => {
    if (typeof value === 'string') return value.trim().length > 0;
    if (Array.isArray(value)) return value.length !== 0;
    if (isRecord(value)) return Object.keys(value).length !== 0;
    return value !== undefined && value !== null;
  };
  const hasComposition = value => present(value) &&
    (typeof value !== 'string' || !missingComposition.test(value.trim()));
  const hasDetail = value => present(value) &&
    (typeof value !== 'string' || !/^(?:[-—]|нет данных(?: о составе)?|не указано|неизвестно|отсутствует|n\/?a|none|null)$/iu.test(value.trim()));
  const hasCharacteristics = value => isRecord(value)
    ? Object.entries(value).some(([key, text]) => key.trim() && hasDetail(text))
    : (typeof value === 'string' || Array.isArray(value)) && hasDetail(value);
  const filled = (key, value) => key === 'composition' ? hasComposition(value) :
    key === 'characteristics' ? hasCharacteristics(value) : present(value);
  const failed = row => row.status === 'error' || Boolean(row.error);

  function cleanProductUrl(value) {
    if (typeof value !== 'string' || !/^https:\/\//i.test(value)) return null;
    const page = ozonPage(value);
    if (page?.kind !== 'product' || !skuPattern.test(page.sku)) return null;
    const path = new URL(value).pathname.match(productPath);
    if (!path) return null;
    return {sku: page.sku, url: 'https://www.ozon.ru/product/' + path[1] + '/'};
  }

  function inputRows(source) {
    const rows = Array.isArray(source) ? source : [source];
    if (!rows.length) throw new CollectionError('Ожидается карточка или непустой список товаров.');
    return Array.from(rows, (original, index) => {
      const prefix = 'Позиция ' + (index + 1) + '. ';
      if (!isRecord(original)) throw new CollectionError(prefix + 'Ожидается объект с полями товара.');
      let row;
      try {
        row = JSON.parse(JSON.stringify(original, (_, value) => {
          if (typeof value === 'number' && !Number.isFinite(value)) throw new TypeError();
          return value;
        }));
        if (!isRecord(row)) throw new TypeError();
      } catch {
        throw new CollectionError(prefix + 'Некорректные данные JSON.');
      }
      const rawSku = typeof row.sku === 'string' ? row.sku.trim() : row.sku;
      const skuText = Number.isSafeInteger(rawSku) ? String(rawSku) : rawSku;
      const skuUrl = cleanProductUrl(skuText);
      const explicitSku = typeof skuText === 'string' && skuPattern.test(skuText) ? skuText : skuUrl?.sku;
      if (present(rawSku) && !explicitSku) {
        throw new CollectionError(prefix + 'Ожидается числовой артикул или ссылка на товар Ozon.');
      }
      const rawUrl = typeof row.url === 'string' ? row.url.trim() : row.url;
      const linked = cleanProductUrl(rawUrl);
      if (present(rawUrl) && !linked) throw new CollectionError(prefix + 'Неверная ссылка на товар Ozon.');
      if (linked && explicitSku && linked.sku !== explicitSku) {
        throw new CollectionError(prefix + 'Артикул и ссылка относятся к разным товарам.');
      }
      const sku = explicitSku ?? linked?.sku;
      if (!sku) throw new CollectionError(prefix + 'Укажите артикул или ссылку на товар Ozon.');
      row.sku = sku;
      row.url = linked?.url ?? skuUrl?.url ?? 'https://www.ozon.ru/product/' + sku + '/';
      row.title = present(row.title) ? row.title : present(row.name) ? row.name : null;
      if (failed(row)) row.status = 'error';
      return row;
    });
  }

  function enrich(previous, incoming, fillOnly) {
    const recovered = failed(previous) && !failed(incoming);
    const replace = recovered && !fillOnly;
    const updated = Object.assign(Object.create(null), previous);
    let changed = recovered;
    for (const [key, value] of Object.entries(incoming)) {
      if (systemFields.has(key) || !filled(key, value)) continue;
      if (key === 'composition_collected_at' && hasComposition(previous.composition) && !replace) continue;
      const old = own(updated, key);
      if (key === 'characteristics' && isRecord(old) && isRecord(value)) {
        const fields = Object.assign(Object.create(null), old);
        const additions = Object.entries(value).filter(([name, text]) => hasDetail(text) &&
          (replace || !hasDetail(own(fields, name))) && text !== own(fields, name));
        if (additions.length) {
          for (const [name, text] of additions) fields[name] = text;
          updated[key] = fields;
          changed = true;
        }
      } else if (replace || !filled(key, old)) {
        updated[key] = value;
        changed = true;
      }
    }
    if (recovered) {
      updated.status = incoming.status || 'import';
      updated.error = null;
      if (present(incoming.issues)) updated.issues = incoming.issues;
      else delete updated.issues;
      if (present(incoming.collected_at) && (replace || !present(previous.collected_at))) {
        updated.collected_at = incoming.collected_at;
      }
    } else if (failed(previous) && failed(incoming) && !present(previous.error) && present(incoming.error)) {
      updated.error = incoming.error;
      changed = true;
    }
    if (!hasComposition(previous.composition) && hasComposition(updated.composition)) {
      if (Array.isArray(updated.issues)) {
        updated.issues = updated.issues.filter(issue => issue !== 'Нет данных о составе.');
      }
      if (present(incoming.composition_source)) updated.composition_source = incoming.composition_source;
    }
    return changed ? updated : previous;
  }

  // Populate the new counter once for pre-0.3.2 collections. Rows and ranks stay intact.
  async function ensureCounts(store, collection) {
    if (Number.isInteger(collection.characteristicsCount)) return;
    const entries = await result(store('rows').getAll(rowsRange(collection.id)));
    collection.characteristicsCount = entries.filter(({row}) => hasCharacteristics(row.characteristics)).length;
    await result(store('collections').put(collection));
  }

  async function state() {
    return transact(allStores, 'readwrite', async store => {
      const settings = await getSettings(store('settings'));
      const records = orderCollections(await result(store('collections').getAll()));
      for (const record of records) await ensureCounts(store, record);
      const collections = records.map(({id, name, count, compositions, characteristicsCount, errors, excelRun, batch}) =>
        ({id, name, count, compositions, characteristicsCount, errors, excelRun,
          pendingCount: batch?.items.length ?? 0, batchTotal: batch?.total ?? 0, paused: !!batch?.paused}));
      return {activeId: settings.activeId, collections};
    });
  }

  async function create(name = '') {
    const cleaned = cleanName(name);
    return transact(collectionStores, 'readwrite', async store =>
      (await createCollection(store, cleaned)).id);
  }

  async function select(id) {
    checkId(id);
    return transact(collectionStores, 'readwrite', async store => {
      await findCollection(store('collections'), id);
      const settings = await getSettings(store('settings'));
      await putSettings(store('settings'), {...settings, activeId: id});
    });
  }

  async function rename(id, name) {
    checkId(id);
    const cleaned = cleanName(name);
    if (!cleaned) throw new CollectionError('Введите название подборки.');
    return transact(['collections'], 'readwrite', async store => {
      const collections = store('collections');
      const collection = await findCollection(collections, id);
      if (collection.name === cleaned) return;
      if (await result(collections.index('name').getKey(cleaned)) !== undefined) {
        throw new CollectionError('Подборка с таким названием уже есть.');
      }
      await result(collections.put({...collection, name: cleaned}));
    });
  }

  async function remove(id) {
    checkId(id);
    return transact(allStores, 'readwrite', async store => {
      const collections = store('collections');
      await findCollection(collections, id);
      await result(collections.delete(id));
      await result(store('rows').delete(rowsRange(id)));
      const settings = await getSettings(store('settings'));
      if (settings.activeId === id) {
        const [next] = orderCollections(await result(collections.getAll()));
        await putSettings(store('settings'), {...settings, activeId: next?.id ?? null});
      }
    });
  }

  async function rows(id) {
    checkId(id);
    return transact(['collections', 'rows'], 'readonly', async store => {
      await findCollection(store('collections'), id);
      const values = await result(store('rows').getAll(rowsRange(id)));
      return values.map(value => value.row);
    });
  }

  // Keep the remaining search results with their collection, separate from the
  // short-lived progress of a retry, an import or a manual single-card addition.
  async function getBatch(id) {
    checkId(id);
    return transact(['collections'], 'readonly', async store =>
      (await findCollection(store('collections'), id)).batch);
  }

  async function setBatch(id, items, visible) {
    checkId(id);
    const queue = items && inputRows(items);
    return transact(['collections'], 'readwrite', async store => {
      const collections = store('collections');
      const record = await findCollection(collections, id);
      if (queue) {
        if (record.batch) throw new CollectionError('Сначала завершите начатый сбор в этой подборке.');
        record.batch = {items: queue, total: queue.length, visible, paused: false};
      } else {
        delete record.batch;
      }
      await result(collections.put(record));
    });
  }

  async function pauseBatch(id, paused = true) {
    checkId(id);
    return transact(['collections'], 'readwrite', async store => {
      const collections = store('collections');
      const record = await findCollection(collections, id);
      if (!record.batch) return;
      record.batch.paused = paused;
      await result(collections.put(record));
    });
  }

  async function merge(id, source, {fillOnly = false, finishError = false} = {}) {
    if (id !== null) checkId(id);
    const imported = inputRows(source);
    return transact(allStores, 'readwrite', async store => {
      const collections = store('collections');
      const collection = id === null ? await createCollection(store, '') : await findCollection(collections, id);
      await ensureCounts(store, collection);
      const entries = store('rows');
      const bySku = entries.index('sku');
      let added = 0;
      const enriched = new Set();
      for (const next of imported) {
        const previous = (await result(bySku.get([collection.id, next.sku])))?.row;
        if (!previous) {
          const rank = ++collection.count;
          const row = {...next, rank};
          if (!present(row.source_rank) && Number.isSafeInteger(next.rank) && next.rank > 0 && next.rank !== rank) {
            row.source_rank = next.rank;
          }
          await result(entries.add({collectionId: collection.id, row}));
          collection.compositions += Number(hasComposition(row.composition));
          collection.characteristicsCount += Number(hasCharacteristics(row.characteristics));
          collection.errors += Number(failed(row));
          added++;
        } else {
          const row = enrich(previous, next, fillOnly);
          if (row === previous) continue;
          await result(entries.put({collectionId: collection.id, row}));
          collection.compositions += Number(hasComposition(row.composition)) - Number(hasComposition(previous.composition));
          collection.characteristicsCount += Number(hasCharacteristics(row.characteristics)) -
            Number(hasCharacteristics(previous.characteristics));
          collection.errors += Number(failed(row)) - Number(failed(previous));
          enriched.add(row.sku);
        }
      }
      // Commit the row and its checkpoint atomically. A gated card is recorded
      // for export but stays first in line until it really loads.
      const batch = collection.batch;
      let advanced = false;
      if (batch) {
        const finished = new Set(imported.filter(row => finishError || !failed(row)).map(row => row.sku));
        const pending = batch.items.filter(item => !finished.has(item.sku));
        advanced = pending.length !== batch.items.length;
        if (!pending.length) delete collection.batch;
        else batch.items = pending;
      }
      if (added || enriched.size || advanced) await result(collections.put(collection));
      return {id: collection.id, added, duplicates: imported.length - added, enriched: enriched.size};
    });
  }

  async function rememberWorkbook(id, run) {
    checkId(id);
    await transact(['collections'], 'readwrite', async store => {
      const collections = store('collections');
      const record = await findCollection(collections, id);
      await result(collections.put({...record, excelRun: run}));
    });
  }

  return {state, create, select, remove, rename, rows, merge, rememberWorkbook,
    getBatch, setBatch, pauseBatch,
    hasComposition, hasCharacteristics, hasDetail};
})();
