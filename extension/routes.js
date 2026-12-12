'use strict';

// Ozon may replace a search URL with a predicted category while retaining filters.
function ozonPage(value) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || !['ozon.ru','www.ozon.ru'].includes(url.host) ||
        url.username || url.password) return null;
    if (/^\/(?:search|category)(?:\/|$)/.test(url.pathname)) return {kind: 'search'};
    const product = url.pathname.match(/^\/product\/([^/]*-)?(\d+)(?:\/|$)/);
    if (product) return {kind: 'product', sku: product[2]};
    if (/^\/(?:captcha|challenge|login|sign-?in|auth)(?:\/|$)/i.test(url.pathname)) return {kind: 'restricted'};
  } catch {}
  return null;
}
