function extractOzonPage({action, sku, limit = Infinity}) {
  const productWidgets = '[data-widget*="characteristic" i], [data-widget*="description" i], [data-widget*="richContent" i]';
  const recommendation = /(recommend|recom|similar|related|cross.?sell|up.?sell|personal|recent|viewed|смотрели|рекоменд|похож|покупают вместе|вам могут понравиться)/i;
  const headings = 'h1,h2,h3,h4,h5,h6,[role="heading"]';
  const compositionName = /^(?:(?:полный\s+)?состав(?:\s*(?:\/\s*inci|\(inci\)))?|inci)\s*:?$/i;
  const nextSection = /^(?:описание|способ применения|применение|меры предосторожности|характеристики|комплектация|условия хранения|показания|противопоказания|похожие товары)\s*(?::|$)/i;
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
  const properties = schema => {
    const result = Object.create(null);
    const set = (key, value) => {
      const label = inline(key).replace(/\s*:\s*$/, '');
      const string = clean(Array.isArray(value) ? value.join(', ') : value);
      if (label && string && !result[label] && label.length < 150) result[label] = string;
    };
    for (const term of document.querySelectorAll('dt')) {
      const value = term.nextElementSibling;
      if (value?.matches('dd') && showing(term) && !inRecommendations(term)) set(read(term), read(value));
    }
    for (const row of document.querySelectorAll('table tr,[role=row]')) {
      if (!showing(row) || !row.closest(productWidgets) || inRecommendations(row)) continue;
      const cells = row.querySelectorAll(':scope > th,:scope > td,:scope > [role=cell],:scope > [role=rowheader]');
      if (cells.length === 2) set(read(cells[0]), read(cells[1]));
    }
    for (const item of [schema?.additionalProperty].flat()) {
      if (item?.name && ['string', 'number'].includes(typeof item.value)) set(item.name, item.value);
    }
    return result;
  };
  const afterLabel = label => {
    const lines = [];
    let node = label;
    // A heading can be wrapped separately from its text.
    for (let depth = 0; !node.nextElementSibling && depth < 3; depth++) {
      const parent = node.parentElement;
      if (!parent || parent.matches('main,body') || read(parent) !== read(node)) break;
      node = parent;
    }
    for (let part = node.nextElementSibling; part; part = part.nextElementSibling) {
      const text = read(part);
      if (part.matches(headings) || part.querySelector(headings) ||
          nextSection.test(inline(text)) || compositionName.test(inline(text))) break;
      if (showing(part)) lines.push(text);
    }
    return clean(lines.join('\n'));
  };
  const inci = value => {
    let result = clean(value);
    const marker = /(?:полный состав\s*(?::|\n)|состав\s*\/\s*inci\s*:|inci\s*:)/ig;
    const last = Array.from(result.matchAll(marker)).at(-1);
    if (last) result = result.slice(last.index + last[0].length).trim();
    return result.replace(/^["'“”]+|["'“”]+$/g, '') || null;
  };
  const compositionFromDOM = () => {
    const candidates = new Set(document.querySelectorAll(headings + ',p,strong,b,summary'));
    for (const area of document.querySelectorAll(productWidgets)) {
      if (!showing(area) || inRecommendations(area)) continue;
      for (const node of area.querySelectorAll('div,span')) candidates.add(node);
    }
    const compositions = [];
    for (const node of candidates) {
      if (!showing(node) || inRecommendations(node) || node.closest('dl,dt,dd,table,button,a')) continue;
      const text = read(node);
      const first = text.split('\n')[0] ?? '';
      if (compositionName.test(text)) {
        const value = inci(afterLabel(node));
        if (value) compositions.push(value);
      } else {
        const label = first.match(/^(?:(?:полный\s+)?состав(?:\s*(?:\/\s*inci|\(inci\)))?|inci)\s*:\s*/i);
        if (!label || node.children.length > 1 || node.querySelector(headings)) continue;
        const lines = text.slice(label[0].length).split('\n');
        const end = lines.findIndex(line => nextSection.test(line));
        const value = inci(lines.slice(0, end === -1 ? undefined : end).join('\n'));
        if (value) compositions.push(value);
      }
    }
    return compositions.sort((first, second) => second.length - first.length)[0] ?? null;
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
    const characteristics = properties(schema);
    const fallbackComposition = Object.entries(characteristics).find(([key]) => compositionName.test(key))?.[1];
    const descriptionComposition = compositionFromDOM();
    const schemaComposition = typeof schema?.ingredients === 'string' ? schema.ingredients : null;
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
      composition: inci(source),
      description: clean(schema?.description || itemValue('description') || read(description)) || null,
      characteristics,
      composition_source: descriptionComposition ? 'description' : fallbackComposition ? 'characteristics' : schemaComposition ? 'json_ld' : null,
    };
  };

  const gate = access();
  if (gate) return {gate};
  if (action === 'readySearch') return {ready: searchAnchors().length > 0 || emptyResults()};
  if (action === 'readyProduct') return {ready: !!document.querySelector('[data-widget="webProductHeading"],h1,[role=heading][aria-level="1"]') || schemaProducts().length > 0};
  if (action === 'search') return {items: searchData(), empty: emptyResults()};
  if (action === 'product') return productData();
  if (action === 'scrollSearch') {
    searchAnchors().at(-1)?.scrollIntoView({block: 'end', behavior: 'instant'});
    window.scrollBy(0, Math.floor(window.innerHeight * 0.8));
    return {position: [location.href, window.scrollY, document.documentElement.scrollHeight]};
  }
  if (action === 'pagination') {
    const next = pagination();
    if (next && !next.url) next.node.click();
    return {next: next && (next.url ?? true)};
  }
  if (action === 'openDescription') {
    const link = [...document.querySelectorAll('a,button,[role=button],[role=link]')].find(node => {
      if (!showing(node) || inRecommendations(node) || !/^перейти к описанию$/i.test(inline(read(node)))) return false;
      if (!node.matches('a[href]')) return true;
      const url = new URL(node.href);
      return url.origin === location.origin && url.pathname === location.pathname;
    });
    link?.click();
    return {opened: !!link};
  }
  if (action === 'scrollProduct') {
    const target = [...document.querySelectorAll(productWidgets)].reverse().find(node => showing(node) && !inRecommendations(node));
    if (target) target.scrollIntoView({block: 'center', behavior: 'instant'});
    else window.scrollBy(0, window.innerHeight * 1.5);
  }
  return {};
}
