"""JavaScript, который читает конспекты, выдачу поисковиков и книги. Страницу теста читает page_js.py."""

PAGE_TEXT_JS = "() => (document.body ? document.body.innerText : '')"

# PDF, встроенный в страницу сайта через просмотрщик PDF.js (так делают учебные порталы): на странице
# нарисованы только ближайшие листы, поэтому текст берём у самого просмотрщика — сразу со всех страниц.
PDF_VIEWER_TEXT_JS = r"""async (limit) => {
  const app = window.PDFViewerApplication; if (!app) return null;
  for (let i = 0; i < 20 && !app.pdfDocument; i++) await new Promise(r => setTimeout(r, 250));
  const doc = app.pdfDocument; if (!doc) return null;
  let out = '';
  for (let n = 1; n <= doc.numPages && out.length < limit; n++) {
    const c = await (await doc.getPage(n)).getTextContent();
    out += c.items.map(i => (i.str || '') + (i.hasEOL ? '\n' : '')).join('') + '\n';
  }
  return {pages: doc.numPages, text: out};
}"""

# Описание страницы и её заголовок: там часто автор произведения («…по сказу П.П. Бажова…»).
DESCRIPTION_JS = """() => {
  const m = document.querySelector('meta[name=description],meta[property="og:description"]');
  return (m && m.content || '') + ' ' + ((document.querySelector('h1') || {}).innerText || '');
}"""

# Выдача поисковика: сайты по порядку, блок с ответом ИИ и начало страницы (по нему видна капча).
# Классы у поисковиков часто меняются, поэтому строка выдачи — это заголовок со ссылкой и всё вокруг него
# до следующего такого заголовка. Проверено на Google и Bing 2026-12-28.
RESULTS_JS = r"""(sel) => {
  const box = document.querySelector(sel), hits = [];
  const linkOf = h => h.closest('a[href]') || h.querySelector('a[href]');
  const heads = box ? [...box.querySelectorAll('h2, h3')].filter(linkOf) : [];
  for (const head of heads.slice(0, 12)) {
    let block = head;
    while (block.parentElement && block.parentElement !== box
           && heads.filter(h => block.parentElement.contains(h)).length === 1) block = block.parentElement;
    const link = linkOf(head), lines = (block.innerText || block.textContent || '').split('\n').map(s => s.trim());
    if (lines.some(s => /^(Реклама|Промо|Ad|Sponsored)$/i.test(s))) continue;
    const own = new Set((link.innerText || '').split('\n').map(s => s.trim()));   // заголовок и адрес
    const isAddress = s => /^https?:\/\/|^[\w.-]+\.[a-zа-яё]{2,}( ›.*)?$/i.test(s);
    const isService = s => /^(Результаты поиска|Web results|PDF|· Файл PDF|Подробнее)$|^Не найдено:/i.test(s);
    hits.push({title: head.innerText || head.textContent || '', link: link.href, address: lines.find(s => /^https?:/.test(s)) || '',
               text: lines.filter(s => s && !own.has(s) && !isAddress(s) && !isService(s)).join(' ').replace(/Подробнее$/, '').slice(0, 600)});
  }
  let ai = document.querySelector('.cht_ans_root');   // Bing
  if (!ai) {   // Google и Яндекс: блок узнаём по подписи
    const label = [...document.querySelectorAll('h1, h2, h3, strong, span, div')].find(e => !e.children.length
      && /^(Обзор от ИИ|AI Overview|Ответ Алисы|Ответ Нейро|Алиса AI)$/i.test(e.textContent.trim()));
    ai = label;
    while (ai && ai !== document.body && (ai.innerText || '').length < 150) ai = ai.parentElement;
    if (ai === document.body || (ai && heads.some(h => ai.contains(h)))) ai = null;
  }
  const aiText = ai ? (ai.innerText || '').split('\n').map(s => s.trim())
    .filter(s => s && !/^\+\d+$|^(Обзор от ИИ|AI Overview|Нравится|Не нравится|Показать больше)$/i.test(s)).join(' ') : '';
  return {hits, ai: aiText.slice(0, 600), page: (document.body ? document.body.innerText : '').slice(0, 3000)};
}"""

# Страница «поиск по картинке»: весь текст и заголовки сайтов, где есть такая картинка.
IMAGE_RESULTS_JS = r"""() => {
    const titles = [...document.querySelectorAll(
      '[class*="CbirSites"] [class*="Title"], [class*="CbirSites"] a, [class*="CbirObjectResponse"] [class*="Title"], [class*="cbir-sites"] a')]
      .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()).filter(t => t.length > 8);
    return {text: document.body ? document.body.innerText : '', titles: [...new Set(titles)].slice(0, 8)};
}"""

# Ссылки из выдачи, где может быть текст произведения.
BOOK_LINKS_JS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('#search a[href^="http"], #search-result a[href^="http"], #b_results a[href^="http"]')) {
    const h = a.href;
    if (/google\.|yandex\.|ya\.ru|bing\.|youtube|youtu\.be|vk\.com|ok\.ru|rutube|dzen\.ru|webcache|translate/.test(h)) continue;
    if (!(a.innerText || '').trim()) continue;
    if (!out.includes(h)) out.push(h);
    if (out.length >= 6) break;
  }
  return out;
}
"""

# Главный текст страницы без меню и списков ссылок.
MAIN_TEXT_JS = r"""
() => {
  let best = document.body, bestLen = 0;
  for (const el of document.querySelectorAll('article, main, [class*=text], [class*=content], [class*=entry], [id*=text], [id*=content], .book, .chapter, body')) {
    const len = (el.innerText || '').length;
    // самый «плотный» текстовый блок: много текста, мало ссылок
    const links = [...el.querySelectorAll('a')].reduce((s, a) => s + (a.innerText || '').length, 0);
    const score = len - 3 * links;
    if (score > bestLen) { best = el; bestLen = score; }
  }
  return (best.innerText || '').slice(0, 300000);
}
"""

# Сборка произведения, разбитого по страницам: оглавление → тома → части → главы (Викитека и др.),
# либо цепочка «Следующая глава →». Страницы скачиваются fetch'ем изнутри вкладки сайта, по 8 параллельно,
# порядок глав сохраняется. Возвращает весь текст.
BOOK_CHAPTERS_JS = r"""
async ([budgetMs, maxChars, maxDepth]) => {
  const t0 = Date.now(), origin = location.origin, start = location.href.split('#')[0];
  const seen = new Set([start]); let total = 0, pages = 0;
  let active = 0; const waiting = [];
  const limit = fn => new Promise(res => {
    const run = async () => { active++; try { res(await fn()); } catch (e) { res(''); }
                              finally { active--; if (waiting.length) waiting.shift()(); } };
    active < 8 ? run() : waiting.push(run);
  });
  const CH = /^(глава|часть|том|книга|эпилог|пролог|chapter|part|book|действие|явление|песнь|раздел|послесловие)\b|^[IVXLC]+\.?$|^\d{1,3}\.?$/i;
  const NEXT = /^(далее|дальше|следующ|вперёд|вперед|next)|[→»]$/i;
  const BAD = /[?&](action|oldid|diff|printable)=|\/(Обсуждение|Служебная|Special|Участник|Категория|Файл|Шаблон|Портал|Викитека|Wikisource|Talk|User|File)[:_]/i;
  const path = u => { try { return decodeURIComponent(new URL(u).pathname).replace(/\/$/, ''); } catch (e) { return ''; } };
  const links = (doc, base) => {
    const kids = [], bp = path(base); let next = null;
    // книга «/text/69/index.html» — главы в папке «/text/69/»; книга «/fiction/slug» — главы под «/fiction/slug/»
    const home = /\.[a-z]{2,5}$/i.test(bp) ? bp.replace(/\/[^\/]*$/, '') : bp;
    for (const a of doc.querySelectorAll('a[href]')) {
      let u; try { u = new URL(a.getAttribute('href'), base); } catch (e) { continue; }
      u.hash = ''; const h = u.href;
      if (u.origin !== origin || h === base || BAD.test(decodeURIComponent(h))) continue;
      const txt = (a.textContent || '').trim();
      if (!next && NEXT.test(txt) && txt.length < 40 && !seen.has(h)) next = h;
      if (seen.has(h)) continue;
      if (path(h).startsWith(bp + '/') || (CH.test(txt) && txt.length < 60 && path(h).startsWith(home + '/'))) {
        seen.add(h); kids.push(h);
      }
    }
    return {kids, next};
  };
  const mainText = doc => {
    const root = doc.querySelector('#mw-content-text .mw-parser-output, article, .chapter, .book, main, #content') || doc.body;
    if (!root) return '';
    root.querySelectorAll('script,style,nav,header,footer,.navbox,.mw-editsection,.ws-noexport,.reference,sup,form')
        .forEach(e => e.remove());
    return (root.textContent || '').replace(/[ \t\u00a0]+/g, ' ').replace(/\n\s*\n+/g, '\n').trim();
  };
  const get = url => limit(async () => {
    if (Date.now() - t0 > budgetMs || total > maxChars) return '';
    const r = await fetch(url, {credentials: 'omit'}); return r.ok ? await r.text() : '';
  });
  const crawl = async (url, depth, html, chain) => {
    if (Date.now() - t0 > budgetMs || total > maxChars) return '';
    html = html || await get(url);
    if (!html) return '';
    pages++;
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const {kids, next} = depth < maxDepth ? links(doc, url) : {kids: [], next: null};
    let own = mainText(doc);
    if (own.length > 150000) { total += own.length; return own; }   // вся книга на одной странице
    if (kids.length >= 3 && own.length < 20000) own = '';   // оглавление — сам список глав не нужен
    total += own.length;
    if (kids.length >= 3) {
      const sub = await Promise.all(kids.slice(0, 800).map(k => crawl(k, depth + 1, null, 0)));
      return [own, ...sub].filter(Boolean).join('\n');
    }
    if (next && chain < 400 && own.length > 1500) {            // цепочка «следующая глава»
      seen.add(next);
      const rest = await crawl(next, depth, null, chain + 1);
      return [own, rest].filter(Boolean).join('\n');
    }
    return own;
  };
  const text = await crawl(start, 0, document.documentElement.outerHTML, 0);
  return {text: text.slice(0, maxChars), pages, seconds: Math.round((Date.now() - t0) / 1000)};
}
"""

# Викитека: первая ссылка из поиска или сама страница, если поиск сразу её открыл.
WIKISOURCE_RESULT_JS = """() => [...document.querySelectorAll('.mw-search-result-heading a')].slice(0, 1).map(a => a.href)
  .concat(document.querySelector('#firstHeading') && !/search/i.test(location.href) ? [location.href] : [])"""

# Викитека: ссылки страницы-развилки вместе с названиями.
WIKISOURCE_LINKS_JS = """() => [...document.querySelectorAll('#mw-content-text a[href*="/wiki/"]')]
  .map(a => [a.href, (a.title || a.textContent || '')])"""
