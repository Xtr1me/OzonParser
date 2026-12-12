'use strict';

const api = globalThis.browser ?? chrome;
const sitePermissions = {origins: ['https://www.ozon.ru/*', 'https://ozon.ru/*']};
const $ = id => document.getElementById(id);
let source;
let siteGranted = false;
let state = null;
let legacyRows = null;
let busy = false;
let generation = 0;
let pollTimer;
class UserError extends Error {}

function csv(rows) {
  const columns = {rank: '№', title: 'Название', price: 'Цена, ₽', price_card: 'С картой, ₽',
    price_regular: 'Без карты, ₽', composition: 'Состав', description: 'Описание',
    characteristics: 'Характеристики', brand: 'Бренд', rating: 'Рейтинг', reviews: 'Отзывы',
    sku: 'Артикул', url: 'Ссылка', collected_at: 'Время', error: 'Ошибка'};
  const cell = value => {
    let text = (value && typeof value === 'object')
      ? Object.entries(value).map(([k, v]) => k + ' — ' + v).join('\n') : String(value ?? '');
    if (/^\s*[=+\-@]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  };
  return '\uFEFF' + [Object.values(columns), ...rows.map(row => Object.keys(columns).map(k => row[k]))]
    .map(values => values.map(cell).join(';')).join('\r\n') + '\r\n';
}

function exportName(count, ext) {
  const name = (active()?.name || 'карточки').replace(/[^\p{L}\p{M}\p{N} _.-]/gu, '_').slice(0, 70);
  const now = new Date();
  const stamp = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString().slice(0, 19).replace('T', '_').replaceAll(':', '-');
  return 'ozon-' + name + '_' + count + '_' + stamp + '.' + ext;
}

async function download(results, filename) {
  let blob;
  if (filename.endsWith('.xlsx')) {
    try { blob = await globalThis.ozonWorkbook(results); }
    catch { throw new UserError('Не удалось создать XLSX. Сохраните подборку в JSON или CSV.'); }
  } else {
    const toCSV = filename.endsWith('.csv');
    blob = new Blob([toCSV ? csv(results) : JSON.stringify(results, null, 2) + '\n'],
      {type: (toCSV ? 'text/csv' : 'application/json') + ';charset=utf-8'});
  }
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function ask(action, extra = {}) {
  let response;
  try { response = await api.runtime.sendMessage({action, ...extra}); }
  catch { throw new UserError('Связь с расширением прервалась. Закройте и снова откройте это окно.'); }
  if (!response?.ok) throw new UserError(response?.note || 'Расширение не смогло выполнить действие.');
  return response;
}

function message(text, isError = false) {
  $('message').hidden = !text;
  $('message').textContent = text;
  $('message').dataset.error = String(isError);
  if (text) $('message').scrollIntoView({block: 'nearest'});
}

function showError(error) {
  message(error instanceof UserError ? error.message : 'Не удалось выполнить действие. Повторите попытку.', true);
}

function active() {
  return state?.collections?.find(c => c.id === state.activeId);
}

function isRunning() {
  return state?.job?.status === 'running';
}

function closeEditor() {
  $('editor').hidden = true;
  $('manage').setAttribute('aria-expanded', 'false');
  $('confirmation').hidden = true;
  $('rename-form').hidden = false;
}

function confirmAppend(show) {
  $('excel-confirmation').hidden = !show;
  $('append-excel').setAttribute('aria-expanded', String(show));
  if (show) {
    closeEditor();
    message('');
    $('cancel-append-excel').focus();
  }
}

function confirmDiscard(show) {
  $('discard-confirm').hidden = !show;
  $('discard').setAttribute('aria-expanded', String(show));
  if (show) $('cancel-discard').focus();
}

function topUp() {
  const count = active()?.count ?? 0;
  const target = $('count').valueAsNumber;
  const available = !!count && !active()?.pendingCount && Number.isInteger(target) && target > count && target <= 100;
  $('top-up').hidden = !available;
  if (available) $('top-up').textContent = 'Добрать до ' + target + ' · ещё ' + (target - count);
}

function controls() {
  const count = active()?.count ?? legacyRows?.length ?? 0;
  const locked = !state || busy || isRunning() || legacyRows !== null;
  for (const id of ['new', 'import-files', 'import-button', 'name', 'confirm-remove', 'discard', 'confirm-discard']) $(id).disabled = locked;
  for (const id of ['add-card', 'new-card', 'start', 'append', 'retry', 'retry-characteristics',
                    'resume', 'top-up', 'add-item', 'item', 'count', 'visible']) $(id).disabled = locked || !siteGranted;
  $('grant-site').disabled = busy || isRunning();
  $('collection').disabled = $('manage').disabled = locked || !active();
  $('rename-form').querySelectorAll('button').forEach(button => { button.disabled = locked; });
  $('capture').disabled = !source || busy || isRunning();
  $('new-card').hidden = !count;
  $('add-card').textContent = count ? 'Добавить карточку' : 'Начать с этой карточки';
  $('append').hidden = !count || !!active()?.pendingCount;
  topUp();
  $('start').textContent = count || active()?.pendingCount ? 'Собрать в новую' : 'Собрать карточки';
  $('save').disabled = $('csv').disabled = $('xlsx').disabled = busy || !count;
  $('open-excel').disabled = $('append-excel').disabled = locked || !count;
  $('append-excel').hidden = !active()?.excelRun;
  $('stop').disabled = busy;
}

function render(next) {
  if (state?.activeId !== next.activeId || next.job?.status === 'running') {
    closeEditor();
    confirmAppend(false);
    confirmDiscard(false);
  }
  state = next;
  const legacy = !Array.isArray(next.collections);
  legacyRows = legacy ? (next.job?.results || []) : null;
  const selected = active();
  const select = $('collection');
  const options = (next.collections || []).map(c => new Option(c.name + ' · ' + c.count, c.id));
  if (!options.length) options.push(new Option(legacy ? 'Предыдущий сбор' : 'Первая подборка', ''));
  select.replaceChildren(...options);
  select.value = next.activeId ?? '';
  const count = selected?.count ?? legacyRows?.length ?? 0;
  const compositions = selected?.compositions ?? legacyRows?.filter(row => row?.composition).length ?? 0;
  const characteristics = selected?.characteristicsCount ?? (count ? null : 0);
  $('total-count').textContent = count;
  $('total-compositions').textContent = compositions;
  $('characteristics-stat').hidden = characteristics === null;
  $('total-characteristics').textContent = characteristics ?? '';
  $('error-stat').hidden = !selected?.errors;
  $('error-stat').textContent = selected?.errors ? 'С ошибками — ' + selected.errors : '';
  const missing = count - compositions;
  $('retry').hidden = !selected || missing <= 0;
  $('retry').textContent = 'Дособрать составы · ' + missing;
  const missingCharacteristics = characteristics === null ? 0 : count - characteristics;
  $('retry-characteristics').hidden = !selected || missingCharacteristics <= 0;
  $('retry-characteristics').textContent = 'Дособрать характеристики · ' + missingCharacteristics;
  const left = selected?.pendingCount;
  $('pending').hidden = isRunning() || !left;
  if (left) {
    $('resume').textContent = 'Продолжить сбор · ещё ' + left;
    $('resume-hint').textContent = 'В очереди ' + left + ' из ' + selected.batchTotal + '. ' +
      (selected.paused ? 'Вы остановили сбор вручную.' : (missing || missingCharacteristics)
        ? 'После успешного дособора очередь продолжится автоматически.' : '');
  }
  $('batch-hint').textContent = left ? 'В этой подборке есть незавершённый сбор.' : count
    ? '«Добавить ещё» пропускает повторы.'
    : 'Карточки из выдачи попадут в эту подборку.';
  const job = next.job;
  const visible = job && (legacy || isRunning() || job.collectionId === next.activeId);
  $('progress').hidden = !visible;
  if (visible) {
    const retryCharacteristics = job.kind === 'retry' && job.targetField === 'characteristics';
    $('progress-title').textContent = retryCharacteristics ? 'Поиск характеристик'
      : job.kind === 'retry' ? 'Повторный поиск составов'
      : job.kind === 'single' ? 'Сбор карточки' : 'Сбор карточек';
    const attempted = (job.offset || 0) + (job.attempted || 0);
    const target = job.target || 0;
    const processed = 'Обработано карточек — ' + attempted + (job.discovering ? '' : ' из ' + target) + '.';
    const foundLabel = retryCharacteristics ? 'Карточек с характеристиками за проход' : 'Составов найдено за проход';
    const found = Number.isInteger(job.found) ? foundLabel + ' — ' + job.found + '.' : '';
    const text = [processed, found, job.errors ? 'С ошибками — ' + job.errors + '.' : ''].filter(Boolean).join(' ');
    if ($('summary').textContent !== text) $('summary').textContent = text;
    const step = isRunning() ? job.step || (job.discovering ? 'Ищу товары в выдаче…' : '') : '';
    $('job-step').hidden = !step;
    $('job-step').textContent = step;
    $('window-hint').hidden = !isRunning() || !job.visible;
    $('job-note').hidden = !job.note;
    $('job-note').textContent = job.note || '';
    $('meter').hidden = !isRunning();
    $('meter').max = Math.max(1, target);
    if (job.discovering || !target) $('meter').removeAttribute('value');
    else $('meter').value = attempted;
  }
  $('stop').hidden = !isRunning();
  if (legacy) message(legacyRows.length
    ? 'Доступен предыдущий сбор. Сохраните JSON, затем обновите расширение.'
    : 'Чтобы работать с подборками, обновите расширение и снова откройте окно.');
  controls();
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (!busy && isRunning()) pollTimer = setTimeout(refresh, 800);
}

async function refresh() {
  const token = generation;
  try {
    const next = await ask('state');
    if (token === generation) render(next);
  } catch (error) {
    if (token === generation) showError(error);
  } finally { schedulePoll(); }
}

async function perform(operation) {
  if (busy) return;
  confirmAppend(false);
  generation++;
  clearTimeout(pollTimer);
  busy = true;
  controls();
  message('');
  try { await operation(); }
  catch (error) { showError(error); }
  finally { busy = false; controls(); schedulePoll(); }
}

async function change(action, extra, fallback) {
  const next = await ask(action, extra);
  render(next);
  if (legacyRows === null) message(next.note || fallback || '');
}

function id() { return state?.activeId ?? null; }

$('new').addEventListener('click', () => perform(() => change('new', {}, 'Создана пустая подборка.')));
$('collection').addEventListener('change', () => {
  const selected = $('collection').value;
  $('collection').value = id() ?? '';
  void perform(() => change('select', {id: selected}));
});
$('manage').addEventListener('click', () => {
  confirmAppend(false);
  if (!$('editor').hidden) { closeEditor(); return; }
  $('editor').hidden = false;
  $('manage').setAttribute('aria-expanded', 'true');
  $('name').value = active()?.name || '';
  $('name').focus();
  $('name').select();
});
$('rename-form').addEventListener('submit', event => {
  event.preventDefault();
  void perform(async () => {
    const name = $('name').value.trim();
    if (!name) throw new UserError('Введите название подборки.');
    await change('rename', {id: id(), name}, 'Название сохранено.');
    closeEditor();
  });
});
$('remove').addEventListener('click', () => {
  $('confirmation').hidden = false;
  $('rename-form').hidden = true;
  $('cancel-remove').focus();
});
$('cancel-remove').addEventListener('click', () => {
  $('confirmation').hidden = true;
  $('rename-form').hidden = false;
  $('name').focus();
});
$('confirm-remove').addEventListener('click', () => perform(() => change('remove', {id: id()}, 'Подборка удалена.')));

for (const [button, fresh] of [['add-card', false], ['new-card', true]]) {
  $(button).addEventListener('click', () => perform(() => {
    message('Загружаю описание и ищу состав…');
    return change('addCard', {id: id(), tabId: source.id, fresh}, 'Карточка сохранена в подборке.');
  }));
}

function startBatch(append, toTotal = false) {
  if (!$('count').reportValidity()) return;
  const count = $('count').valueAsNumber;
  void perform(() => change('start', {tabId: source.id, count, toTotal,
    id: id(), append, visible: $('visible').checked}));
}
$('batch').addEventListener('submit', event => { event.preventDefault(); startBatch(false); });
$('append').addEventListener('click', () => startBatch(true));
$('count').addEventListener('input', topUp);
$('top-up').addEventListener('click', () => startBatch(true, true));
$('resume').addEventListener('click', () => perform(() => change('resume', {id: id()})));
$('discard').addEventListener('click', () => confirmDiscard(true));
$('cancel-discard').addEventListener('click', () => confirmDiscard(false));
$('confirm-discard').addEventListener('click', () => perform(async () => {
  confirmDiscard(false);
  await change('discardBatch', {id: id()});
}));
$('retry').addEventListener('click', () => perform(() => change('retry', {id: id()})));
$('retry-characteristics').addEventListener('click', () => perform(() =>
  change('retry', {id: id(), targetField: 'characteristics'})));
$('visible').addEventListener('change', () => { $('visible-hint').hidden = !$('visible').checked; });
$('stop').addEventListener('click', () => perform(async () => {
  if (legacyRows !== null) { await ask('stop'); await refresh(); }
  else await change('stop', {}, 'Остановка запрошена.');
}));

$('item-form').addEventListener('submit', event => {
  event.preventDefault();
  void perform(async () => {
    const value = $('item').value.trim();
    if (!value) throw new UserError('Введите артикул или ссылку на товар Ozon.');
    await change('addItem', {id: id(), value}, 'Запрос на добавление принят.');
    $('item').value = '';
  });
});
$('capture').addEventListener('click', () => perform(async () => {
  if (source.kind === 'product') message('Загружаю описание и ищу состав…');
  const {results} = await ask('capture', {tabId: source.id, kind: source.kind});
  await download(results, source.kind === 'search' ? 'ozon-выдача.json' : 'ozon-карточка.json');
  message('Записей в скачанном JSON — ' + results.length + '.');
}));

function openExcel(append) {
  return perform(async () => {
    message(append ? 'Дополняю книгу…' : 'Создаю книгу Excel…');
    const result = await ask('excel', {id: id(), append});
    const note = result.note || (result.opened ? 'Книга открыта в Excel.' : 'Книга сохранена.');
    try { render(await ask('state')); }
    catch { throw new UserError(note + ' Откройте меню заново, чтобы обновить данные подборки.'); }
    message(note);
  });
}
$('open-excel').addEventListener('click', () => openExcel(false));
$('append-excel').addEventListener('click', () => confirmAppend($('excel-confirmation').hidden));
$('confirm-append-excel').addEventListener('click', () => openExcel(true));
$('cancel-append-excel').addEventListener('click', () => {
  confirmAppend(false);
  $('append-excel').focus();
});

for (const [button, ext] of [['xlsx', 'xlsx'], ['save', 'json'], ['csv', 'csv']]) {
  $(button).addEventListener('click', () => perform(async () => {
    if (ext === 'xlsx') message('Готовлю файл XLSX…');
    const results = legacyRows ?? (await ask('export', {id: id()})).results;
    if (!results?.length) throw new UserError('В подборке пока нет товаров.');
    await download(results, exportName(results.length, ext));
    message('Записей в скачанном файле — ' + results.length + '.');
  }));
}

async function importRows(files) {
  const rows = [];
  for (const [index, file] of files.entries()) {
    let data;
    try { data = JSON.parse((await file.text()).replace(/^\uFEFF/, '')); }
    catch { throw new UserError('Не удалось прочитать файл №' + (index + 1) + '. Нужен JSON в кодировке UTF-8.'); }
    const items = Array.isArray(data) ? data : (data?.results ?? data?.products ?? data?.items ?? [data]);
    if (!Array.isArray(items) || items.some(row => !row || Array.isArray(row) || typeof row !== 'object')) {
      throw new UserError('В файле №' + (index + 1) + ' ожидаются карточка или список карточек.');
    }
    for (const item of items) rows.push(item);
  }
  if (!rows.length) throw new UserError('В выбранных файлах нет карточек.');
  return rows;
}
$('import-button').addEventListener('click', () => $('import-files').click());
$('import-files').addEventListener('change', () => {
  const files = Array.from($('import-files').files);
  $('import-files').value = '';
  if (!files.length) return;
  void perform(async () => {
    const rows = await importRows(files);
    await change('import', {id: id(), rows}, 'Импорт завершён. Прочитано записей — ' + rows.length + '.');
  });
});

async function identifyPage() {
  source = null;
  $('actions').hidden = true;
  try { siteGranted = !api.permissions?.contains || await api.permissions.contains(sitePermissions); }
  catch { siteGranted = false; }
  $('grant-site').hidden = siteGranted;
  $('manual').hidden = !siteGranted;
  if (!siteGranted) {
    $('page-note').textContent = 'Для сбора карточек нужен доступ к Ozon';
    controls();
    return;
  }
  let tab;
  try { [tab] = await api.tabs.query({active: true, currentWindow: true}); } catch {}
  const kind = ozonPage(tab?.url)?.kind;
  if (kind === 'product' || kind === 'search') {
    source = {id: tab.id, kind};
    $('actions').hidden = false;
    $('product').hidden = kind !== 'product';
    $('batch').hidden = kind !== 'search';
    $('page-note').textContent = kind === 'product' ? 'Открытая карточка' : 'Открытая выдача';
    $('capture').textContent = kind === 'product' ? 'Скачать карточку отдельно (JSON)' : 'Скачать видимую выдачу (JSON)';
    $('capture').title = 'Скачать JSON открытой страницы';
  } else {
    $('page-note').textContent = 'Откройте выдачу или карточку на Ozon';
    $('manual').open = true;
  }
  controls();
}

$('grant-site').addEventListener('click', () => perform(async () => {
  try { await api.permissions.request(sitePermissions); }
  catch { throw new UserError('Разрешите расширению доступ к ozon.ru в настройках браузера.'); }
  await identifyPage();
  if (!siteGranted) throw new UserError('Доступ к Ozon не предоставлен. Можно работать с сохранёнными подборками.');
}));

$('version').textContent = api.runtime.getManifest().version;
controls();
void identifyPage();
void refresh();
