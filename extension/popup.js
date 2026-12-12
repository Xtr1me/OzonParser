'use strict';

const $ = id => document.getElementById(id);
let source;
let currentJob;
let busy = false;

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

function download(results, filename) {
  const toCSV = filename.endsWith('.csv');
  const blob = new Blob([toCSV ? csv(results) : JSON.stringify(results, null, 2) + '\n'],
    {type: (toCSV ? 'text/csv' : 'application/json') + ';charset=utf-8'});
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
  const response = await chrome.runtime.sendMessage({action, ...extra});
  if (!response?.ok) throw new Error(response?.note ?? 'Не удалось прочитать вкладку Ozon.');
  return response;
}

function message(text) {
  $('message').hidden = !text;
  $('message').textContent = text;
}

function refreshButtons() {
  $('capture').disabled = busy;
  $('start').disabled = busy || currentJob?.status === 'running';
}

function render(job) {
  currentJob = job;
  $('progress').hidden = !job;
  refreshButtons();
  if (!job) return;
  const running = job.status === 'running';
  const titles = [];
  if (job.note) titles.push(job.note);
  titles.push(running && job.discovering ? 'Подгружаю выдачу. Найдено ' + job.target + '.'
    : 'Собрано ' + (job.results.length - job.errors) + ' из ' + job.target + '.');
  if (job.errors) titles.push('Ошибок: ' + job.errors + '.');
  const summary = titles.join(' ');
  if ($('summary').textContent !== summary) $('summary').textContent = summary;
  $('meter').hidden = !running;
  $('meter').value = job.attempted;
  $('meter').max = job.target;
  $('stop').hidden = !running;
  $('save').disabled = !job.results.length;
  $('csv').disabled = !job.results.length;
}

$('capture').addEventListener('click', async () => {
  busy = true;
  refreshButtons();
  message('');
  try {
    const {results} = await ask('capture', {tabId: source.id, kind: source.kind});
    download(results, source.kind === 'search' ? 'ozon-выдача.json' : 'ozon-карточка.json');
    message('Записей в JSON: ' + results.length + '.');
  } catch (error) {
    message(error.message);
  } finally {
    busy = false;
    refreshButtons();
  }
});

$('batch').addEventListener('submit', async event => {
  event.preventDefault();
  busy = true;
  refreshButtons();
  message('');
  try {
    const {job} = await ask('start', {tabId: source.id, count: $('count').valueAsNumber});
    render(job);
  } catch (error) {
    message(error.message);
  } finally {
    busy = false;
    refreshButtons();
  }
});

$('stop').addEventListener('click', async () => {
  try { await ask('stop'); }
  catch (error) { message(error.message); }
});
$('save').addEventListener('click', () => {
  if (currentJob?.results.length) download(currentJob.results, 'ozon-карточки.json');
});
$('csv').addEventListener('click', () => {
  if (currentJob?.results.length) download(currentJob.results, 'ozon-карточки.csv');
});

async function initialize() {
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    const kind = ozonPage(tab?.url)?.kind;
    if (kind === 'search' || kind === 'product') {
      source = {id: tab.id, kind};
      $('actions').hidden = false;
      $('batch').hidden = kind !== 'search';
      $('page-note').textContent = kind === 'search'
        ? 'Можно сохранить видимые товары или собрать карточки. Для сбора выдача прокрутится автоматически.'
        : 'Сохраняются данные открытой карточки.';
      $('capture').textContent = kind === 'search' ? 'Сохранить выдачу' : 'Сохранить карточку';
    } else {
      $('page-note').textContent = 'Откройте поиск, категорию или карточку товара на Ozon.';
    }
    const {job} = await ask('state');
    render(job);
    setInterval(async () => {
      try { render((await ask('state')).job); } catch {}
    }, 850);
  } catch {
    $('page-note').textContent = 'Не удалось проверить открытую вкладку.';
  }
}

$('version').textContent = chrome.runtime.getManifest().version;
void initialize();
