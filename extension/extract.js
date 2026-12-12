function extractOzonPage({action, sku, limit = Infinity, target = 'description'}) {
  const productWidgets = '[data-widget*="characteristic" i], [data-widget*="description" i], [data-widget*="richContent" i]';
  const recommendation = /(recommend|recom|similar|related|cross.?sell|up.?sell|personal|recent|viewed|смотрели|рекоменд|похож|покупают вместе|вам могут понравиться)/i;
  const headings = 'h1,h2,h3,h4,h5,h6,[role="heading"]';
  const compositionLabel = String.raw`(?:полный\s+состав\s+)?(?:полный\s+)?состав(?:\s+(?:товара|продукта|ингредиентов))?(?:\s*(?:\/\s*inci|\(\s*inci\s*\)))?|inci(?:\s*\(\s*состав\s*\))?|ingredients`;
  const compositionName = new RegExp('^(?:' + compositionLabel + ')\\s*[:：]?$', 'iu');
  const compositionPrefix = new RegExp('^(' + compositionLabel + ')\\s*[:：–—]\\s*', 'iu');
  const sectionLabel = 'описание(?: товара)?|о товаре|способ(?:ы)? применения|рекомендации по применению|применение|' +
    'меры предосторожности|характеристики|комплектация|условия хранения|срок годности|показания|противопоказания|' +
    'пищевая ценность|дополнительная информация|похожие товары';
  const nextSection = new RegExp('^(?:' + sectionLabel + ')\\s*(?:[:：–—]|$)', 'iu');
  const inlineSections = new RegExp('(?<=[.!?;])\\s+(?=(?:' + compositionLabel + '|' + sectionLabel + ')\\s*[:：])', 'iu');
  const clean = value => String(value ?? '').replace(/[\u00A0\u202F]/g, ' ')
    .split(/\r?\n/).map(line => line.replace(/[ \t]+/g, ' ').trim()).filter(Boolean).join('\n');
  const inline = value => clean(value).replace(/\n/g, ' ');
  const read = node => clean(node?.innerText ?? node?.textContent);
  const showing = node => node && node.getClientRects().length > 0 &&
    !node.closest('[hidden], [aria-hidden=true]') && getComputedStyle(node).visibility !== 'hidden';
  const oid = value => {
    try {
      const url = new URL(value, 'https://www.ozon.ru');
      if (!['ozon.ru', 'www.ozon.ru'].includes(url.hostname) || url.protocol !== 'https:') return null;
      const match = url.pathname.match(/^\/product\/([^/]*-)?(\d+)(?:\/|$)/);
      return match && {sku: match[2], url: 'https://www.ozon.ru' + match[0].replace(/\/?$/, '/')};
    } catch { return null; }
  };
  const inRecommendations = node => {
    for (let ancestor = node; ancestor && ancestor !== document.body; ancestor = ancestor.parentElement) {
      if (['aside', 'footer', 'header', 'nav'].includes(ancestor.localName)) return true;
      if (recommendation.test([ancestor.getAttribute('data-widget'), ancestor.getAttribute('aria-label'), ancestor.id].join(' '))) return true;
      if (ancestor.matches('section,[role=region]') &&
          recommendation.test(read(ancestor.querySelector(':scope > h2,:scope > h3,:scope > header h2')))) return true;
    }
    return false;
  };
  const numeric = value => {
    if (typeof value === 'number') return Number.isFinite(value) && value >= 0 ? value : null;
    const match = String(value ?? '').match(/\d+(?:[ \u00A0\u202F]\d{3})*(?:[.,]\d+)?/);
    const number = match ? Number(match[0].replace(/[ \u00A0\u202F]/g, '').replace(',', '.')) : null;
    return Number.isFinite(number) ? number : null;
  };
  const money = /(\d+(?:[ \u00A0\u202F]\d{3})*(?:[.,]\d{1,2})?)\s*(?:₽|руб\.?)/gi;
  const priceMatches = value => [...value.matchAll(money)];
  const strikethrough = (node, root) => {
    for (let parent = node; parent && parent !== root; parent = parent.parentElement) {
      if (parent.matches('s,del,strike') || getComputedStyle(parent).textDecorationLine?.includes('line-through')) return true;
    }
    return false;
  };
  const pricedNodes = root => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let textNode = walker.nextNode(); textNode; textNode = walker.nextNode()) {
      const node = textNode.parentElement;
      const text = textNode.nodeValue;
      if (node.matches('script,style,template') || !/\d/.test(text)) continue;
      if (!showing(node) || strikethrough(node, root)) continue;
      const matches = priceMatches(text);
      if (matches.length) nodes.push({node, price: numeric(matches[0][1])});
      else if (node.firstChild === textNode && !node.children.length) {
        const parent = node.parentElement;
        const split = parent !== root && read(parent).match(/^\s*(\d+(?: \d{3})*(?:[.,]\d{1,2})?)\s*₽\s*$/);
        if (split) nodes.push({node, price: numeric(split[1])});
      }
    }
    return nodes;
  };
  const access = () => {
    const status = performance.getEntriesByType('navigation')[0]?.responseStatus;
    if ([401, 403, 429].includes(status)) return 'доступ ограничен (HTTP ' + status + ')';
    if (/^\/(?:captcha|challenge|login|sign-?in|auth)(?:\/|$)/i.test(location.pathname)) return 'страница проверки или входа';
    const blocked = /(?:доступ (?:ограничен|запрещ[её]н)|access denied|too many requests|подтвердите,? что вы (?:человек|не робот)|проверяем,? что вы не робот|проверка безопасности|доступ к сайту ограничен|captcha|капча|превышено количество запросов|слишком много запросов)/i;
    if (blocked.test(document.title) || [...document.querySelectorAll('h1,h2')].some(node => showing(node) && blocked.test(inline(read(node))))) {
      return 'страница проверки или ограничения доступа';
    }
    const body = document.body?.innerText ?? '';
    const disconnected = /^похоже,?\s*нет соединения[.!\s]*$/i;
    if (disconnected.test(document.title.trim()) || disconnected.test(inline(read(document.querySelector('h1')))) ||
        (/похоже,?\s*нет соединения/i.test(body.slice(0, 1000)) &&
         /выключите vpn|перезагрузите роутер|подключитесь к другой сети/i.test(body))) {
      return 'страница ограничения доступа';
    }
    if (body.length < 2500 && /(?:доступ ограничен|access denied|проверьте,? что вы не робот|вы не робот|вы не бот|too many requests)/i.test(body)) {
      return 'страница проверки или ограничения доступа';
    }
    if ([...document.querySelectorAll('iframe[src*="captcha" i], iframe[title*="captcha" i]')].some(node =>
      showing(node) && node.clientWidth > 200 && node.clientHeight > 70)) return 'капча';
    const login = [...document.querySelectorAll('form, [role=dialog], [aria-modal=true]')].find(node => {
      if (!showing(node)) return false;
      const input = node.querySelector('input[type=tel],input[autocomplete=tel],input[type=password],input[autocomplete=one-time-code]');
      return showing(input) && /вход|войти|номер телефона|код из смс|авторизац|sign in/i.test(inline(read(node)));
    });
    if (login && (login.closest('[role=dialog],[aria-modal=true]') ||
      [...document.querySelectorAll('h1,[role=heading][aria-level="1"]')].some(node => showing(node) &&
        /^(?:вход|вход в ozon|войдите в ozon|авторизация|sign in)(?:\s|$)/i.test(inline(read(node)))) ||
      (body.length < 2400 && !document.querySelector('a[href*="/product/"], [data-widget="webProductHeading"]')))) {
      return 'требуется вход в Ozon';
    }
    return null;
  };

  const searchRoots = () => {
    const roots = [...document.querySelectorAll('[data-widget*="searchResults" i], [data-widget*="tileGrid" i], [data-widget="catalogResults"], #searchResults, [role="feed"]')]
      .filter(node => showing(node) && !inRecommendations(node) && node.querySelector('a[href*="/product/"]'));
    return roots.length ? roots : [document.querySelector('main') ?? document.querySelector('#layoutPage') ?? document.body];
  };
  const searchAnchors = () => {
    const roots = searchRoots();
    return [...document.querySelectorAll('a[href*="/product/"]')].filter(anchor =>
      roots.some(root => root?.contains(anchor)) && showing(anchor) && !inRecommendations(anchor) && oid(anchor.href));
  };
  const emptyResults = () => {
    const pattern = /ничего не нашлось|ничего не найдено|не нашли товары|по вашему запросу .*не найдено|товары не найдены|попробуйте изменить запрос/i;
    return [...document.querySelectorAll('h1,h2,h3,[data-widget*="searchResults" i],[role="status"]')].some(node =>
      showing(node) && !inRecommendations(node) && pattern.test(inline(read(node)).slice(0, 500)));
  };
  const anchorTitle = anchor => {
    const usable = text => !!text && /\p{L}/u.test(text) && !priceMatches(text).length &&
      !/^(?:в корзину|купить|реклама|распродажа|подробнее|скидка|хит|новинка|спонсорский товар|[−–-]?\d+\s*%|\d[\d ]* отзыв\w*)$/i.test(text);
    const heading = anchor.querySelector('h2,h3,[itemprop=name],[data-testid*="title" i]');
    const candidates = [
      {title: inline(read(heading)), priority: 2},
      {title: inline(read(anchor)), priority: 1},
      ...[...anchor.querySelectorAll('span')].filter(showing).map(node => ({title: inline(read(node)), priority: 1})),
      ...read(anchor).split('\n').map(title => ({title, priority: 1})),
      {title: inline(anchor.getAttribute('aria-label') || anchor.querySelector('img')?.alt), priority: 0},
    ];
    return candidates.filter(({title}) => usable(title))
      .map(({title, priority}) => ({title, weight: priority * 1000 + title.length}))
      .sort((a, b) => b.weight - a.weight)[0] ?? {title: null, weight: 0};
  };
  const searchData = () => {
    const products = new Map();
    for (const anchor of searchAnchors()) {
      const link = oid(anchor.href);
      const {title, weight} = anchorTitle(anchor);
      if (!products.has(link.sku)) products.set(link.sku, {...link, title: null, price: null, anchor, titleWeight: 0});
      const item = products.get(link.sku);
      if (weight > item.titleWeight) Object.assign(item, {title, titleWeight: weight, anchor});
    }
    return Array.from(products.values()).slice(0, limit).map(({anchor, titleWeight, ...item}) => {
      let card = anchor;
      for (let level = 0; level < 7; level++) {
        const parent = card.parentElement;
        if (!parent || parent.matches('body,main') ||
            (parent.matches('[data-widget*="searchResults" i],[data-widget*="tileGrid" i]') &&
             !parent.matches('article,li,[data-product-id],[data-index]'))) break;
        if ([...parent.querySelectorAll('a[href*="/product/"]')].some(node => {
          const link = oid(node.href);
          return link && link.sku !== item.sku;
        })) break;
        card = parent;
        if (card.matches('article,li,[data-widget*="tile" i],[data-product-id],[data-index]')) break;
      }
      item.price = pricedNodes(card)[0]?.price ?? null;
      return item;
    });
  };
  const pagination = () => {
    const path = new URL(location.href);
    const currentPage = Number(path.searchParams.get('page') ?? 1);
    let next;
    const lastResult = searchAnchors().at(-1);
    for (const node of document.querySelectorAll('a[href],button,[role=button]')) {
      if (node.closest('[data-widget*="filter" i], [data-widget*="sort" i]')) continue;
      if (!showing(node) || inRecommendations(node) || node.matches(':disabled,[aria-disabled=true]')) continue;
      const text = inline(node.getAttribute('aria-label') || read(node));
      const load = /^(?:показать (?:ещ[её]|больше)(?: товаров)?|загрузить (?:ещ[её]|больше))$/i.test(text);
      const forward = /^(?:дальше|следующая страница|впер[её]д|следующие товары|далее|следующая)$/i.test(text) || node.rel === 'next';
      if (load && !node.matches('a[href]') && (!lastResult ||
          lastResult.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) return {node, url: null};
      if (!node.matches('a[href]')) {
        if (forward) next ??= {node, url: null};
        continue;
      }
      const url = new URL(node.href);
      if (url.origin !== path.origin || !/^\/(?:search|category)(?:\/|$)/.test(url.pathname) ||
          url.pathname.replace(/\/$/, '') !== path.pathname.replace(/\/$/, '') ||
          url.searchParams.get('text') !== path.searchParams.get('text')) continue;
      const n = Number(url.searchParams.get('page'));
      if (forward || n === currentPage + 1) next ??= {node, url: url.href};
    }
    return next ?? null;
  };

  const schemaProducts = () => {
    const products = [];
    const visit = value => {
      if (Array.isArray(value)) return value.forEach(visit);
      if (!value || typeof value !== 'object') return;
      if ([value['@type']].flat().some(type => /(?:^|\/)Product$/.test(type ?? ''))) products.push(value);
      for (const key of ['@graph', 'mainEntity', 'itemListElement', 'item']) visit(value[key]);
    };
    for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
      try { visit(JSON.parse(script.textContent)); } catch {}
    }
    return products;
  };
  const definitionValues = term => {
    const direct = [];
    for (let value = term.nextElementSibling; value?.matches('dd'); value = value.nextElementSibling) {
      direct.push(value);
    }
    if (direct.length) return direct;
    const list = term.closest('dl');
    const group = term.parentElement;
    const adjacent = group?.nextElementSibling;
    if (!list || group === list || !adjacent || group.querySelectorAll('dt,dd').length !== 1 ||
        adjacent.matches('dt') || adjacent.querySelector('dt')) return [];
    const wrapped = adjacent.matches('dd') ? [adjacent] : [...adjacent.querySelectorAll('dd')];
    return wrapped.filter(value => value.closest('dl') === list);
  };
  const properties = schema => {
    const result = Object.create(null);
    const set = (key, value) => {
      const label = inline(key).replace(/\s*:\s*$/, '');
      const string = clean(Array.isArray(value) ? value.join(', ') : value);
      if (label && string && !result[label] && label.length < 150) result[label] = string;
    };
    for (const term of document.querySelectorAll('dt')) {
      if (!renderedDetails(term)) continue;
      const values = definitionValues(term).filter(renderedDetails).map(read).filter(Boolean);
      if (values.length) set(read(term), values);
    }
    const rowSelector = 'table tr,[role="row"],[data-characteristic-row],[data-testid*="characteristic-row" i]';
    const cellSelector = ':scope > th,:scope > td,:scope > [role="cell"],:scope > [role="gridcell"],' +
      ':scope > [role="rowheader"],:scope > [data-characteristic-label],:scope > [data-characteristic-value]';
    for (const row of document.querySelectorAll(rowSelector)) {
      if (!renderedDetails(row) || row.closest('thead')) continue;
      const region = row.closest('section,article,[role="region"],[data-widget]');
      const heading = region?.querySelector(':scope > h2,:scope > h3,:scope > [role="heading"]');
      const caption = row.closest('table')?.caption;
      if (!row.closest(characteristicsWidgets) && !characteristicsName.test(inline(read(heading) || read(caption)))) continue;
      const cells = [...row.querySelectorAll(cellSelector)].filter(renderedDetails);
      if (cells.length === 2 && !cells[1].matches('th,[role="rowheader"],[data-characteristic-label]')) {
        set(read(cells[0]), read(cells[1]));
      }
    }
    for (const item of [schema?.additionalProperty].flat()) {
      if (item?.name && ['string', 'number'].includes(typeof item.value)) set(item.name, item.value);
    }
    return result;
  };
  const reviewsSection = /^(?:отзывы(?: о товаре| покупателей)?|вопросы(?: о товаре| покупателей| и ответы)?|ответы на вопросы|фото покупателей|customer reviews|questions and answers)(?:\s*[:(]?\s*[\d ]+\)?)?\s*$/iu;
  const detailExclusion = /reviews?|feedback|questions?|customer.?photos|comments?|отзыв|вопрос/i;
  const detailWidgets = '[data-widget*="description" i], [data-widget*="richContent" i], [itemprop="description"], ' +
    '#description, #section-description, [id^="section-description-"], [data-section="description"], [data-testid*="product-description" i]';
  const compositionWidgets = '[itemprop="ingredients"], [data-widget*="composition" i], #composition, [data-section="composition"]';
  const descriptionName = /^(?:описание(?: товара)?|о товаре|product description)$/iu;
  const characteristicsName = /^(?:все\s+)?характеристики(?: товара)?\s*:?$/iu;
  const characteristicsWidgets = '[data-widget*="characteristic" i], #characteristics, #section-characteristics, ' +
    '[id^="section-characteristics-"], [data-section="characteristics"], [data-testid*="product-characteristics" i]';
  const liveProduct = oid(location.href);
  const detailSku = sku ?? liveProduct?.sku;
  const controls = 'a,button,[role="button"],[role="link"],[role="tab"]';
  const detailNodes = new WeakMap();
  const inProductDetails = node => {
    if (!node || node === document.body) return true;
    if (detailNodes.has(node)) return detailNodes.get(node);
    const markers = [node.getAttribute('data-widget'), node.id, node.getAttribute('aria-label')].join(' ');
    const foreign = ['data-product-id', 'data-product-sku', 'data-sku'].some(attr => {
      const value = node.getAttribute(attr);
      return detailSku && /^\d+$/.test(value ?? '') && value !== detailSku;
    });
    const section = node.matches('div,section,article,[role="region"],[data-widget]') &&
      read(node.querySelector(':scope > h2,:scope > h3,:scope > [role="heading"],:scope > header h2,:scope > header h3'));
    const valid = !foreign && !node.matches('aside,footer,nav,[role="banner"],[role="complementary"],[itemprop="review"]') &&
      !recommendation.test(markers) && !detailExclusion.test(markers.replace(/preview/ig, '')) &&
      !(section && (reviewsSection.test(inline(section)) || recommendation.test(section))) &&
      inProductDetails(node.parentElement);
    detailNodes.set(node, valid);
    return valid;
  };
  const renderedDetails = node => showing(node) && inProductDetails(node);
  const detailLocations = (widgets, name) => [...document.querySelectorAll(widgets + ',' + headings)].filter(node =>
    renderedDetails(node) && !node.matches(controls + ',meta') &&
    (node.matches(widgets) || name.test(inline(read(node)))));
  const descriptionLocations = () => detailLocations(detailWidgets, descriptionName);
  const characteristicsLocations = () => detailLocations(characteristicsWidgets, characteristicsName)
    .filter(node => !node.closest('[data-widget*="shortCharacteristic" i]'));
  const visitDetail = (node, block = 'start') => node.scrollIntoView({block, behavior: 'instant'});
  const validDetailControl = node => {
    if (!renderedDetails(node) || node.matches(':disabled,[aria-disabled=true],[download],[target="_blank"]') ||
        node.closest('[data-widget*="advert" i],[data-widget*="banner" i],[aria-label="Реклама" i]')) return false;
    if (node.matches('button') && node.form && node.type === 'submit') return false;
    const link = node.closest('a[href]');
    if (!link) return true;
    if (link.matches('[download],[target="_blank"]')) return false;
    const url = new URL(link.href);
    return url.origin === location.origin && url.pathname.replace(/\/$/, '') === location.pathname.replace(/\/$/, '') &&
      url.search === location.search && link.getAttribute('href').includes('#');
  };
  const openDescription = () => {
    const targets = descriptionLocations();
    const inDescription = node => !!node.closest(detailWidgets) || targets.some(target =>
      target.matches(headings) && target.parentElement?.contains(node) &&
      !target.parentElement.matches('body,main') && (target.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING));
    const mode = node => {
      const label = inline(node.getAttribute('aria-label') || read(node));
      const pointsToDescription = /^(?:section-)?description(?:-|$)/i.test(node.getAttribute('aria-controls') ?? '');
      if (/^(?:перейти к описанию(?: товара)?|смотреть описание(?: товара)?|вс[её] описание)$/iu.test(label) ||
          (descriptionName.test(label) && (node.matches('[role="tab"]') || pointsToDescription) &&
            node.getAttribute('aria-selected') !== 'true' && node.getAttribute('aria-expanded') !== 'true')) return 'jump';
      if (inDescription(node) && /^(?:показать полностью|читать полностью|развернуть описание|показать вс[её] описание)$/iu.test(label) &&
          node.getAttribute('aria-expanded') !== 'true') return 'expand';
      return null;
    };
    const available = [...document.querySelectorAll(controls)].filter(validDetailControl);
    const clicked = available.find(node => mode(node) === 'expand') ?? available.find(node => mode(node) === 'jump');
    if (clicked) {
      clicked.click();
      return true;
    }
    const accordion = [...document.querySelectorAll('details:not([open]) > summary')].find(node =>
      renderedDetails(node) && (descriptionName.test(inline(read(node))) || compositionName.test(inline(read(node)))));
    if (accordion) {
      accordion.click();
      return true;
    }
    const anchor = targets[0];
    if (!anchor || anchor.getBoundingClientRect().top < window.innerHeight * 0.75) return false;
    visitDetail(anchor);
    return true;
  };
  const openCharacteristics = () => {
    if (!liveProduct || liveProduct.sku !== detailSku) return false;
    const matchingControl = node => {
      if (!validDetailControl(node) || node.getAttribute('aria-expanded') === 'true' ||
          node.getAttribute('aria-selected') === 'true') return false;
      const label = inline(node.getAttribute('aria-label') || read(node));
      const reference = node.getAttribute('aria-controls') ?? '';
      const namedTarget = /^(?:section-)?characteristics(?:-|$)/i.test(reference);
      return /^(?:(?:все |(?:посмотреть|смотреть|показать) (?:все )?)характеристики(?: товара)?|перейти (?:к|ко всем) характеристикам(?: товара)?)$/iu.test(label) ||
        (characteristicsName.test(label) && (namedTarget || node.matches('[role="tab"]'))) ||
        (node.closest(characteristicsWidgets) && /^(?:показать полностью|развернуть характеристики)$/iu.test(label));
    };
    const control = [...document.querySelectorAll(controls)].find(matchingControl) ??
      [...document.querySelectorAll('details:not([open]) > summary')].find(node =>
        validDetailControl(node) && characteristicsName.test(inline(read(node))));
    if (control) {
      const rect = control.getBoundingClientRect();
      if (rect.top < 0 || rect.bottom > window.innerHeight) visitDetail(control, 'center');
      control.click();
      return true;
    }
    const anchor = characteristicsLocations()[0];
    if (!anchor) return false;
    const rect = anchor.getBoundingClientRect();
    if (rect.bottom > 0 && rect.top < window.innerHeight * 0.75) return false;
    visitDetail(anchor);
    return true;
  };
  const scrollProduct = () => {
    const viewport = window.innerHeight;
    const characteristics = target === 'characteristics';
    if (!characteristics || (liveProduct && liveProduct.sku === detailSku)) {
      const locate = characteristics ? characteristicsLocations : descriptionLocations;
      const locations = locate().map(node => ({node, rect: node.getBoundingClientRect()}));
      const atTarget = locations.some(({rect}) => rect.top < viewport && rect.bottom > 0);
      const next = !atTarget && locations.find(({rect}) => rect.top >= viewport)?.node;
      if (next) visitDetail(next);
      else window.scrollBy({top: Math.max(100, Math.floor(viewport * 0.8)), behavior: 'instant'});
    }
    const height = document.scrollingElement?.scrollHeight ?? document.documentElement.scrollHeight;
    const position = window.scrollY;
    return {position, height, bottom: Math.ceil(position + viewport) >= height - 2, visible: document.visibilityState === 'visible'};
  };

  const missingComposition = /^(?:нет(?: данных(?: о составе)?| состава)?|не указано?|состав (?:не указан|отсутствует)|отсутствует|n\/?a|none|null|[.\s…—-]+)[.!]?$/iu;
  const compositionText = value => {
    const text = clean(value).replace(/^["'“”«]+|["'“”»]+$/g, '').trim();
    return text && !missingComposition.test(text) ? text : null;
  };
  const compositionParts = text => text.split(/[,;•\n]/).map(inline).filter(Boolean);
  const inlineList = text => {
    const promotion = /(?:^|[\s,.;])(?:подходит|подойд[её]т|помогает|гарантирует|обеспечивает|дарит|предназначен[ао]?)(?=\s|[,.!?:]|$)/iu;
    return !promotion.test(text) && compositionParts(text).every(part => part.split(/\s+/).length <= 12);
  };
  const unrelatedHeading = text => reviewsSection.test(text) || recommendation.test(text);
  const isBoundary = text => nextSection.test(text) || unrelatedHeading(text);
  const compositionTokens = root => {
    const tokens = [];
    let line = '';
    const flush = () => {
      const text = inline(line);
      if (text) tokens.push({text});
      line = '';
    };
    const visit = node => {
      if (node.nodeType === Node.TEXT_NODE) {
        const text = node.nodeValue.replace(/\s+/g, ' ');
        line += text;
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE || node.matches('script,style,template,svg,meta')) return;
      if (!inProductDetails(node)) {
        flush();
        tokens.push({boundary: true});
        return;
      }
      const style = getComputedStyle(node);
      if (style.display !== 'contents' && !showing(node)) return;
      if (node.matches('br')) {
        flush();
        return;
      }
      if (node.matches(controls + ',dd,dt,table')) {
        flush();
        return;
      }
      const semantic = node.matches(headings);
      const shortLabel = (semantic || node.matches('b,strong,span,p,div,summary')) &&
        (node.textContent?.length ?? 0) <= 120 ? inline(read(node)) : '';
      const named = compositionName.test(shortLabel) || nextSection.test(shortLabel);
      if (semantic || named) {
        flush();
        const level = Number(node.getAttribute('aria-level')) || Number(node.localName[1]) || (semantic ? 2 : 0);
        const text = semantic ? inline(read(node)) : shortLabel;
        if (text) tokens.push({text, level});
        return;
      }
      const block = !/^inline/.test(style.display) && style.display !== 'contents';
      if (block) flush();
      const raw = node.childElementCount === 0 && node.textContent;
      if (raw && /^(?:pre|break-spaces)/.test(style.whiteSpace)) {
        flush();
        for (const text of clean(raw).split('\n')) if (text) tokens.push({text});
      } else {
        for (const child of node.childNodes) visit(child);
      }
      if (block) flush();
    };
    visit(root);
    flush();
    return tokens;
  };
  const compositionsFromTokens = tokens => {
    const found = [];
    let current;
    const finish = () => {
      if (!current) return;
      const value = compositionText(current.lines.join('\n'));
      if (value && (!current.inline || inlineList(value))) found.push({value, priority: current.priority});
      current = null;
    };
    const parts = tokens.flatMap(token => token.text
      ? token.text.split(inlineSections).map((text, index) => ({text, level: index ? 0 : token.level}))
      : [token]);
    let unrelatedLevel = 0;
    for (const {text, level = 0, boundary} of parts) {
      if (boundary) {
        finish();
        continue;
      }
      if (unrelatedHeading(text) && level) {
        finish();
        unrelatedLevel = level;
        continue;
      }
      if (unrelatedLevel) {
        if (!level || level > unrelatedLevel) continue;
        unrelatedLevel = 0;
      }
      const prefix = text.match(compositionPrefix);
      const label = prefix?.[1] || (compositionName.test(text) ? text : null);
      if (label) {
        finish();
        const value = prefix && text.slice(prefix[0].length).trim();
        current = {level, lines: value ? [value] : [], inline: !!value && !level, priority: /(?:полный|inci)/iu.test(label) ? 2 : 1};
      } else if (current) {
        if (isBoundary(text) || (level && (!current.level || level <= current.level))) finish();
        else current.lines.push(text);
      }
    }
    finish();
    return found;
  };
  const compositionFromDOM = () => {
    const descriptions = descriptionLocations().filter(node => node.matches(detailWidgets));
    const roots = new Set(descriptions.filter(node => !descriptions.some(parent => parent !== node && parent.contains(node))));
    for (const node of document.querySelectorAll(headings + ',p,b,strong,summary')) {
      const preview = (node.textContent ?? '').trim().replace(/\s+/g, ' ');
      if ((!compositionName.test(preview) && !compositionPrefix.test(preview) && !preview.split(inlineSections).slice(1).some(text => compositionPrefix.test(text))) ||
          !renderedDetails(node) || node.closest('dl,dt,dd,table,' + controls) ||
          descriptions.some(root => root.contains(node))) continue;
      let branch = node;
      for (let depth = 0; depth < 5; depth++) {
        const parent = branch.parentElement;
        if (!parent || parent.matches('body,main,section,article') || read(parent) !== read(branch)) break;
        branch = parent;
      }
      roots.add(branch.parentElement ?? branch);
    }
    const candidates = [...roots].flatMap(root => compositionsFromTokens(compositionTokens(root)));
    for (const node of document.querySelectorAll(compositionWidgets)) {
      if (!renderedDetails(node) || node.matches(controls)) continue;
      const tokens = compositionTokens(node);
      const explicit = compositionsFromTokens(tokens);
      if (explicit.length) candidates.push(...explicit);
      else if (node.matches('[itemprop="ingredients"]')) {
        const value = compositionText(tokens.map(token => token.text).filter(Boolean).join('\n'));
        if (value) candidates.push({value, priority: 2});
      }
    }
    return candidates.sort((a, b) => b.priority - a.priority || b.value.length - a.value.length)[0]?.value ?? null;
  };
  const compositionFromSchemaDescription = value => {
    if (typeof value !== 'string') return null;
    const tokens = clean(value).split('\n').filter(Boolean).map(text => ({text}));
    const candidates = compositionsFromTokens(tokens);
    return candidates.sort((a, b) => b.priority - a.priority || b.value.length - a.value.length)
      .find(({value}) => compositionParts(value).length > 1 && inlineList(value))?.value ?? null;
  };
  const productPrices = () => {
    const roots = [...document.querySelectorAll('[data-widget*="webPrice" i], [data-widget="price"], [itemprop=offers]')]
      .filter(node => showing(node) && !inRecommendations(node));
    let regular = null, card = null, common = null;
    for (const root of roots) for (const {node, price} of pricedNodes(root)) {
      let kind;
      for (let part = node, depth = 0; part && depth < 4; part = part.parentElement, depth++) {
        const text = inline(read(part));
        if (priceMatches(text).length !== 1 || text.length > 135) break;
        if (/без\s+(?:ozon\s+|озон\s+)?карт[ыой]|обычная\s+цена|с другой картой/i.test(text)) kind = 'regular';
        else if (/(?:c|с|по)\s+(?:(?:ozon|озон)\s*[-–]?\s*карт\w*|карт[еой]+\s*(?:ozon|озон))/i.test(text)) kind = 'card';
        if (kind || part === root) break;
      }
      if (kind === 'regular') regular ??= price;
      else if (kind === 'card') card ??= price;
      else common ??= price;
    }
    return {regular, card, common};
  };
  const productData = () => {
    const products = schemaProducts();
    const identify = item => [
      /^\d+$/.test(String(item.sku ?? '')) ? String(item.sku) : null,
      oid(item.url)?.sku,
      ...[item.offers].flat().map(offer => oid(offer?.url)?.sku)
    ].filter(Boolean);
    const expected = products.find(item => identify(item).includes(sku));
    const schema = expected ?? products.find(item => identify(item).length === 0);
    const canonical = oid(document.querySelector('link[rel=canonical]')?.href);
    const landed = oid(location.href);
    const id = (landed?.sku !== sku && landed?.sku) ||
      (canonical?.sku !== sku && canonical?.sku) ||
      (expected && identify(expected).find(id => id !== sku)) ||
      (!expected && products.length === 1 && identify(products[0])[0]);
    if (id) return {wrongSku: id};
    const productSchema = expected ?? (products.length === 1 ? schema : null);
    const characteristics = properties(productSchema);
    const fallbackComposition = compositionText(Object.entries(characteristics).find(([key]) => compositionName.test(key))?.[1]);
    const descriptionComposition = compositionFromDOM();
    const schemaIngredients = typeof productSchema?.ingredients === 'string' ? compositionText(productSchema.ingredients) : null;
    const schemaComposition = schemaIngredients || compositionFromSchemaDescription(productSchema?.description);
    const source = descriptionComposition || fallbackComposition || schemaComposition;
    const description = [...document.querySelectorAll('[itemprop=description], [data-widget*="webDescription" i]')].find(node =>
      showing(node) && !inRecommendations(node));
    const title = [...document.querySelectorAll('h1,[role=heading][aria-level="1"]')].find(node => showing(node) && !inRecommendations(node));
    const price = productPrices();
    const offers = [schema?.offers].flat().filter(offer => offer && (!offer.priceCurrency || offer.priceCurrency === 'RUB'));
    const schemaPrice = numeric(offers.find(offer => offer.price != null)?.price);
    const info = [...document.querySelectorAll('[data-widget*="review" i], [data-widget*="webSingleProductScore" i], [itemprop=aggregateRating]')].filter(node =>
      showing(node) && !inRecommendations(node));
    const snippets = info.map(node => inline(read(node))).filter(text => text.length < 180);
    const reviews = snippets.map(text => text.match(/(\d+(?: \d{3})*)\s+отзыв/i)).find(Boolean);
    const rating = snippets.map(text => text.match(/(?:^|\s)([1-5][.,]\d{1,2})(?:\s|$)/)).find(Boolean);
    const itemValue = key => {
      const node = document.querySelector('[itemprop="' + key + '"]');
      return node?.getAttribute('content') || read(node);
    };
    return {
      sku,
      url: canonical?.url ?? landed?.url,
      title: inline(read(title) || schema?.name || itemValue('name')) || null,
      price: price.regular ?? price.card ?? price.common ?? schemaPrice ?? numeric(itemValue('price')),
      price_card: price.card,
      price_regular: price.regular,
      rating: numeric(schema?.aggregateRating?.ratingValue ?? (itemValue('ratingValue') || rating?.[1])),
      reviews: numeric(schema?.aggregateRating?.reviewCount ?? (itemValue('reviewCount') || reviews?.[1])),
      brand: inline(schema?.brand?.name || (typeof schema?.brand === 'string' ? schema.brand : '') ||
        Object.entries(characteristics).find(([key]) => /^(?:бренд|торговая марка)$/i.test(key))?.[1] || itemValue('brand')) || null,
      composition: source,
      description: clean(schema?.description || itemValue('description') || read(description)) || null,
      characteristics,
      composition_source: descriptionComposition ? 'description' : fallbackComposition ? 'characteristics' : schemaComposition ? 'json_ld' : null,
    };
  };

  const gate = access();
  if (gate) return {gate};
  if (action === 'product') {
    const status = performance.getEntriesByType('navigation')[0]?.responseStatus;
    if (status >= 500 && status < 600) return {serverError: status};
  }
  if (action === 'readySearch') return {ready: searchAnchors().length > 0 || emptyResults()};
  if (action === 'readyProduct') return {ready: !!document.querySelector('[data-widget="webProductHeading"],h1,[role=heading][aria-level="1"]') || schemaProducts().length > 0};
  if (action === 'search') return {items: searchData(), empty: emptyResults()};
  if (action === 'product') return productData();
  if (action === 'scrollSearch') {
    searchAnchors().at(-1)?.scrollIntoView({block: 'end', behavior: 'instant'});
    window.scrollBy(0, Math.floor(window.innerHeight * 0.8));
    return {position: [location.href, window.scrollY, document.documentElement.scrollHeight]};
  }
  if (action === 'loadMore') {
    const next = pagination();
    const button = next?.node;
    const label = inline(button?.getAttribute('aria-label') || read(button));
    if (button && !next.url && !button.closest('form, [role=dialog], a[href]') &&
        /^(?:показать (?:ещ[её]|больше)(?: товаров)?|загрузить (?:ещ[её]|больше))$/i.test(label)) {
      button.click();
      return {opened: true};
    }
    return {opened: false};
  }
  if (action === 'pagination') {
    const next = pagination();
    if (next && !next.url) next.node.click();
    return {next: next && (next.url ?? true)};
  }
  if (action === 'openDescription') return {opened: openDescription()};
  if (action === 'openCharacteristics') return {opened: openCharacteristics()};
  if (action === 'scrollProduct') return scrollProduct();
  return {};
}
