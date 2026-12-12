'use strict';

(() => {
  const xlsxType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  const ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
  const documentRels = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  const packageRels = 'http://schemas.openxmlformats.org/package/2006/relationships';
  const xml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
  const utf8 = new TextEncoder();
  const columns = [
    ['rank', '№', 7], ['title', 'Название', 46], ['price', 'Цена, ₽', 14],
    ['price_card', 'С картой, ₽', 16], ['price_regular', 'Без карты, ₽', 17],
    ['brand', 'Бренд', 20], ['composition', 'Состав', 70], ['description', 'Описание', 60],
    ['characteristics', 'Характеристики', 46], ['rating', 'Рейтинг', 11], ['reviews', 'Отзывы', 13],
    ['sku', 'Артикул', 18], ['url', 'Ссылка', 28], ['status', 'Состояние', 19],
    ['issues', 'Проверить', 46], ['composition_source', 'Источник состава', 24], ['collected_at', 'Дата сбора', 27],
  ];
  const statuses = new Map([
    ['ok', 'Обработан'], ['listing', 'Из выдачи'], ['error', 'Ошибка'],
    ['import', 'Из файла'], ['demo', 'Пример'],
  ]);
  const sources = new Map([
    ['description', 'Карточка'], ['json_ld', 'Данные карточки'], ['characteristics', 'Характеристики'],
  ]);
  const entities = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;'};
  const escaped = value => value.replace(/[&<>"']/g, char => entities[char]);
  const textLimit = 32767;
  const lineBreakLimit = 253;
  const textSuffix = '… [полный текст в JSON]';
  const illegalXml = /[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]/gu;

  function cellText(value) {
    let text = value.replace(illegalXml, '').replace(/\r\n?/g, '\n');
    if (text.length > textLimit) {
      text = text.slice(0, textLimit - textSuffix.length).replace(/[\uD800-\uDBFF]$/, '') + textSuffix;
    }
    let lineBreaks = 0;
    text = text.replace(/\n/g, () => ++lineBreaks <= lineBreakLimit ? '\n' : ' ');
    // An underscore starting an OOXML escape has to be escaped itself.
    return escaped(text.replace(/_x(?=[0-9a-f]{4}_)/gi, match => '_x005F_' + match.slice(1)));
  }

  const scalar = value => value == null ? '' :
    typeof value === 'object' ? (JSON.stringify(value) ?? '') : String(value);

  function display(row, key) {
    const value = row[key];
    if (value == null) return '';
    if (Array.isArray(value)) return value.map(scalar).join(' ');
    if (typeof value === 'object') {
      return Object.entries(value).map(([label, fact]) => label + ' — ' + scalar(fact)).join('\n');
    }
    if (key === 'status') return statuses.get(value) ?? scalar(value);
    if (key === 'composition_source') return sources.get(value) ?? scalar(value);
    return scalar(value);
  }

  function numeric(value, kind) {
    if (typeof value === 'string') {
      const match = value.trim().match(/^(\d{1,3}(?:[ \u00A0\u202F]\d{3})+|\d+)([.,]\d+)?\s*(₽|руб\.?)?$/iu);
      if (!match || (match[3] && kind !== 'price')) return null;
      const integer = match[1].replace(/[ \u00A0\u202F]/g, '');
      value = Number(integer + (match[2] ?? '').replace(',', '.'));
    }
    if (!Number.isFinite(value) || value < 0) return null;
    if (kind === 'price' || kind === 'rating') return value;
    return Number.isSafeInteger(value) ? value : null;
  }

  function productHref(value, sku) {
    if (typeof value !== 'string' || value.length >= 2000 || /[\x00-\x20\x7F]/.test(value)) return null;
    const match = value.match(/^https:\/\/(?:www\.)?ozon\.ru\/product\/(?:[^/?#\\\s]*-)?(\d{1,20})\/?$/i);
    if (!match || (sku != null && sku !== '' && String(sku) !== match[1])) return null;
    try {
      return new URL(value).href;
    } catch {
      return null;
    }
  }

  const styleVariants = [
    ['text', 0, 0], ['price', 3, 164], ['priceDecimal', 3, 165],
    ['otherPrice', 0, 164], ['otherPriceDecimal', 0, 165], ['count', 0, 3],
    ['sku', 0, 49], ['link', 2, 0], ['warning', 0, 0, 5],
  ];
  const variantIndex = new Map(styleVariants.map(([id], index) => [id, 2 + index * 2]));
  const xf = (font, format, fill, alignment, style = false) =>
    `<xf numFmtId="${format}" fontId="${font}" fillId="${fill}" borderId="0"${style ? ' xfId="0"' : ''}${alignment ? ' applyAlignment="1"' : ''}${format ? ' applyNumberFormat="1"' : ''}${font ? ' applyFont="1"' : ''}${fill ? ' applyFill="1"' : ''}>${alignment}</xf>`;
  const normal = xf(0, 0, 0, '');
  const header = xf(1, 0, 4, '<alignment vertical="center" wrapText="1"/>', true);
  const wrapped = '<alignment vertical="top" wrapText="1"/>';
  const bodyXfs = styleVariants.flatMap(([, font, number, fixed]) =>
    [xf(font, number, fixed ?? 2, wrapped, true), xf(font, number, fixed ?? 3, wrapped, true)]);
  const font = (color, decoration = '') =>
    `<font>${decoration}<sz val="11"/><color rgb="${color}"/><name val="Calibri"/><family val="2"/></font>`;
  const colors = ['FFFFFFFF', 'FFF0F6FA', 'FF173653', 'FFFFF0D6'];
  const styles = xml + `<styleSheet xmlns="${ns}">
<numFmts count="2"><numFmt numFmtId="164" formatCode="#,##0 &quot;₽&quot;"/>
<numFmt numFmtId="165" formatCode="#,##0.00 &quot;₽&quot;"/></numFmts>
<fonts count="4">${font('FF19364D')}${font('FFFFFFFF', '<b/>')}${font('FF0066BD', '<u/>')}${font('FF19364D', '<b/>')}</fonts>
<fills count="6"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>${colors.map(rgb =>
    `<fill><patternFill patternType="solid"><fgColor rgb="${rgb}"/><bgColor indexed="64"/></patternFill></fill>`).join('')}</fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1">${normal}</cellStyleXfs>
<cellXfs count="${2 + bodyXfs.length}">${xf(0, 0, 0, '', true)}${header}${bodyXfs.join('')}</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>`;

  const stringCell = (reference, style, value) =>
    `<c r="${reference}" s="${style}" t="inlineStr"><is><t xml:space="preserve">${cellText(value)}</t></is></c>`;
  const colName = index => String.fromCharCode(65 + index);

  function bodyCell(row, key, reference, rowNumber, links) {
    let value = display(row, key);
    if (key === 'issues' && !value) value = scalar(row.error);
    let kind = 'text';
    let number = null;
    if (key === 'price' || key === 'price_card' || key === 'price_regular') {
      number = numeric(row[key], 'price');
      kind = key === 'price' ? 'price' : 'otherPrice';
      if (number !== null && !Number.isInteger(number)) kind += 'Decimal';
    } else if (key === 'rating' || key === 'reviews' || key === 'rank') {
      number = numeric(row[key], key);
      if (key === 'reviews') kind = 'count';
    } else if (key === 'sku') {
      kind = 'sku';
    } else if (key === 'url') {
      const href = productHref(row.url, row.sku);
      if (href) {
        kind = 'link';
        links.push({reference, href, id: 'rId' + (links.length + 1)});
        value = 'Открыть на Ozon';
      }
    } else if ((key === 'issues' && value) || (key === 'status' && value === 'Ошибка')) {
      kind = 'warning';
    }
    const style = variantIndex.get(kind) + rowNumber % 2;
    if (number !== null) return `<c r="${reference}" s="${style}"><v>${number}</v></c>`;
    return value ? stringCell(reference, style, value) : `<c r="${reference}" s="${style}"/>`;
  }

  function worksheets(rows) {
    const lastColumn = colName(columns.length - 1);
    const ref = `A1:${lastColumn}${rows.length + 1}`;
    const links = [];
    const data = [
      '<row r="1" ht="30" customHeight="1">' + columns.map(([, label], index) =>
        stringCell(colName(index) + '1', 1, label)).join('') + '</row>',
    ];
    rows.forEach((row, index) => {
      if (!row || typeof row !== 'object' || Array.isArray(row)) throw new TypeError('Ожидается запись о товаре.');
      const number = index + 2;
      const height = row.composition || row.description ? 88 : 48;
      const cells = columns.map(([key], col) => bodyCell(row, key, colName(col) + number, number, links));
      data.push(`<row r="${number}" ht="${height}" customHeight="1">${cells.join('')}</row>`);
    });
    const hyperlinks = links.length ? '<hyperlinks>' + links.map(({reference, id}) =>
      `<hyperlink ref="${reference}" r:id="${id}"/>`).join('') + '</hyperlinks>' : '';
    const sheet = xml + `<worksheet xmlns="${ns}" xmlns:r="${documentRels}">
<dimension ref="${ref}"/>
<sheetViews><sheetView showGridLines="0" workbookViewId="0">
<pane xSplit="2" ySplit="1" topLeftCell="C2" activePane="bottomRight" state="frozen"/>
<selection pane="topRight" activeCell="C1" sqref="C1"/>
<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>
<selection pane="bottomRight" activeCell="C2" sqref="C2"/>
</sheetView></sheetViews><sheetFormatPr defaultRowHeight="15"/>
<cols>${columns.map(([, , width], index) => `<col min="${index + 1}" max="${index + 1}" width="${width}" customWidth="1"/>`).join('')}</cols>
<sheetData>${data.join('')}</sheetData><autoFilter ref="${ref}"/>${hyperlinks}
</worksheet>`;
    const parts = [['xl/worksheets/sheet1.xml', sheet]];
    if (links.length) {
      const entries = links.map(({id, href}) =>
        `<Relationship Id="${id}" Type="${documentRels}/hyperlink" Target="${escaped(href)}" TargetMode="External"/>`);
      parts.push(['xl/worksheets/_rels/sheet1.xml.rels', relationshipFile(entries)]);
    }
    return parts;
  }

  const relationshipFile = entries =>
    xml + `<Relationships xmlns="${packageRels}">${entries.join('')}</Relationships>`;
  const workbookParts = [
    ['[Content_Types].xml', xml + `<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>`],
    ['_rels/.rels', relationshipFile([
      `<Relationship Id="rId1" Type="${documentRels}/officeDocument" Target="xl/workbook.xml"/>`,
    ])],
    ['xl/workbook.xml', xml + `<workbook xmlns="${ns}" xmlns:r="${documentRels}">
<bookViews><workbookView activeTab="0"/></bookViews><sheets><sheet name="Товары" sheetId="1" r:id="rId1"/></sheets>
</workbook>`],
    ['xl/_rels/workbook.xml.rels', relationshipFile([
      `<Relationship Id="rId1" Type="${documentRels}/worksheet" Target="worksheets/sheet1.xml"/>`,
      `<Relationship Id="rId2" Type="${documentRels}/styles" Target="styles.xml"/>`,
    ])],
    ['xl/styles.xml', styles],
  ];

  const crcTable = Uint32Array.from({length: 256}, (_, index) => {
    let crc = index;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xEDB88320 : 0);
    return crc;
  });
  const crc32 = bytes => {
    let crc = 0xFFFFFFFF;
    for (const byte of bytes) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 0xFF];
    return (crc ^ 0xFFFFFFFF) >>> 0;
  };

  async function compress(bytes) {
    if (bytes.length > 128 && typeof CompressionStream === 'function') {
      try {
        const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate-raw'));
        const packed = new Uint8Array(await new Response(stream).arrayBuffer());
        if (packed.length < bytes.length) return {data: packed, method: 8};
      } catch {
        // The ZIP STORE method works in browsers without raw DEFLATE support.
      }
    }
    return {data: bytes, method: 0};
  }

  const maxZipOffset = 0xFFFFFFFF;
  const utf8Flag = 0x0800;
  const dosEpoch = 0x0021; // 1980-01-01, the first DOS date allowed in a ZIP header.
  const short = (view, offset, number) => view.setUint16(offset, number, true);
  const word = (view, offset, number) => view.setUint32(offset, number, true);

  function headers(name, offset, original, packed) {
    const local = new Uint8Array(30 + name.length);
    const directory = new Uint8Array(46 + name.length);
    const a = new DataView(local.buffer);
    const b = new DataView(directory.buffer);
    const crc = crc32(original);
    word(a, 0, 0x04034B50);
    word(b, 0, 0x02014B50);
    short(b, 4, 20);
    for (const [view, start] of [[a, 4], [b, 6]]) {
      short(view, start, 20);
      short(view, start + 2, utf8Flag);
      short(view, start + 4, packed.method);
      short(view, start + 8, dosEpoch);
      word(view, start + 10, crc);
      word(view, start + 14, packed.data.length);
      word(view, start + 18, original.length);
      short(view, start + 22, name.length);
    }
    word(b, 42, offset);
    local.set(name, 30);
    directory.set(name, 46);
    return {local, directory};
  }

  async function zip(parts) {
    const entries = [];
    const central = [];
    let offset = 0;
    let centralLength = 0;
    for (const [path, content] of parts) {
      const original = utf8.encode(content);
      const packed = await compress(original);
      const {local, directory} = headers(utf8.encode(path), offset, original, packed);
      entries.push(local, packed.data);
      central.push(directory);
      offset += local.length + packed.data.length;
      centralLength += directory.length;
      if (original.length >= maxZipOffset || offset + centralLength >= maxZipOffset) {
        throw new RangeError('Таблица слишком велика для выгрузки XLSX.');
      }
    }
    const end = new Uint8Array(22);
    const view = new DataView(end.buffer);
    word(view, 0, 0x06054B50);
    short(view, 8, parts.length);
    short(view, 10, parts.length);
    word(view, 12, centralLength);
    word(view, 16, offset);
    return new Blob([...entries, ...central, end], {type: xlsxType});
  }

  globalThis.ozonWorkbook = async rows => {
    if (!Array.isArray(rows)) throw new TypeError('Ожидается список товаров.');
    if (rows.length >= 1048576) throw new RangeError('В одном листе Excel не помещаются все товары.');
    return zip([...workbookParts, ...worksheets(rows)]);
  };
})();
