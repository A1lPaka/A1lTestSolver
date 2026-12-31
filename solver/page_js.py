"""JavaScript, который запускается на странице теста."""
import re

# ---------- Распознавание вопросов на странице (делает код, а не модель) ----------
# JS запускается в каждом фрейме вкладки с тестом. Находит вопросы, определяет их тип,
# помечает нужные элементы атрибутом data-qa и возвращает описание.
# Формула картинкой: сайт сам пишет её словами в alt («тангенс A = 5»), без этого в условии дыра.
FORMULA_ALT_JS = r"""
  const formulaAlt = e => {
    if (!e || e.tagName !== 'IMG') return '';
    // «f левая круглая скобка x правая круглая скобка» → «f(x)»
    const alt = (e.getAttribute('alt') || '').replace(/\u00ad/g, '').replace(/\s+/g, ' ')
      .replace(/([A-Za-z']) левая круглая скобка ?/g, '$1(').replace(/левая круглая скобка ?/g, '(').replace(/ ?правая круглая скобка/g, ')')
      .replace(/ ?левая квадратная скобка ?/g, '[').replace(/ ?правая квадратная скобка/g, ']').trim();
    const isFormula = /(^|[\s_-])(tex|latex|formula|math|mathjax)([\s_-]|$)/i.test(e.getAttribute('class') || '')
      || /latex|formula|codecogs/i.test((e.getAttribute('src') || '').slice(0, 300));
    return isFormula && !/^(формула|formula|картинка|рисунок|image|img|latex|tex)?\W*\d*$/i.test(alt) ? alt : '';
  };
"""
# Выделение без классов: фон/цвет/жирность отличаются от остальных вариантов.
# Обычный вид запоминаем, пока ничего не отмечено: когда отмечена половина, по большинству уже не понять, где отметка.
_STYLE_DIFFERS_JS = r"""
  const plainLooks = window.__qaPlainLooks = window.__qaPlainLooks || new WeakMap();
  const styleDiffers = el => {
    const p = el.parentElement; if (!p || el.matches(':hover')) return false;
    const op = k => parseFloat(getComputedStyle(k).opacity);
    // совсем прозрачный сосед — не вариант, а спрятанный блок сайта (место для сообщения об ошибке)
    const all = [...p.children].filter(k => k.tagName === el.tagName && op(k) > 0.05);
    // после ответа остальные варианты стали блеклыми (opacity), а выбранный — нет
    if (all.length >= 2 && all.some(k => op(k) < 0.7) && op(el) >= 0.9) return true;
    if (all.length < 3) return false;
    const st = k => { const s = getComputedStyle(k); return s.backgroundColor + '|' + s.color + '|' + s.fontWeight + '|' + s.textDecorationLine; };
    const ss = all.map(st);
    if (ss.every(s => s === ss[0])) { if (!plainLooks.has(p)) plainLooks.set(p, ss[0]); return false; }
    if (ss.includes(plainLooks.get(p))) return st(el) !== plainLooks.get(p);
    if (ss[0] !== ss[1] && ss.every((s, i) => s === ss[i % 2])) return false;   // полосатые строки
    const counts = new Map(); ss.forEach(s => counts.set(s, (counts.get(s) || 0) + 1));
    const [top, n] = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
    return n > all.length / 2 && st(el) !== top;
  };
"""
_ANALYZE_JS = r"""
(prefix) => {
""" + FORMULA_ALT_JS + _STYLE_DIFFERS_JS + r"""
  const NAV_RE = new RegExp('^(далее|дальше|вперед|вперёд|следующ|сохранить и (далее|дальше|продолж|перейти)|ответить|подтверд|продолж(?!и\\s)|принять|проверить$|next|continue'
    // «К следующим заданиям», «На вторую страницу», «Ещё задание», «Вторая таблица», «Вопросы дальше»
    + '|к следующ|на (следующ|втор|трет)\\S* (страниц|лист)|(ещё|еще|втор\\S*|трет\\S*) (задани|вопрос|таблиц|страниц|лист|част)|вопросы дальше)', 'i');
  const ANSWER_BTN_RE = /^(отправить|подтвердить|принять|сохранить) ответ$/i;
  const FINAL_RE = /^(заверш|закончить|отправ|узнать[,\s]+(?!ответ|правильн|больше|подробн)|показать результат|результат\w*\s*$|сдать|finish|submit)/i;
  // текст кнопки — короткий; длинный вариант ответа может начинаться так же («Результат был неопределённым»)
  const btnText = (re, t) => re.test(t) && t.split(/\s+/).length <= 3;
  const SKIP_RE = /^(начать|приступить|назад|пропустить|вернуться|start|back|skip)/i;
  const MULTI_RE = /несколько (вариант|ответ|правильн|верн)|все правильн|все верн|выберите все|отметьте все|укажите все|multiple|all that apply|правильные ответы|за исключением (двух|трёх|трех|нескольких)|(выделите|выберите|отметьте|укажите|найдите|зачеркните|подчеркните) (их|два|три|2|3|все|понятия|слова|термины|элементы|услуги|примеры)|выпадающие/i;
  const STATE_CLS = /(^|[\s_-])(active|selected|checked|chosen|picked|sel|marked|highlighted|highlight|hilite|correct|incorrect|wrong|right|success|error|danger|fail|failed)([\s_-]|$)/i;
  // классы, которые сайт вешает ПОСЛЕ ответа (верно / неверно / заблокирован) — не часть «вида» варианта
  const AFTER_CLS = /^(.{1,2}|disabled|inactive|dim|dimmed|muted|locked|answered|done|true|false|ok|bad|valid|invalid)$/i;
  const REG_RE = /поиск|search|e-?mail|почт|телефон|phone|парол|password|логин|login|^имя|фамил|^name$|^username|отчеств|город|школ|captcha|капч|коммент|comment|сообщени|message|отзыв|review|подписк|subscribe|промокод|coupon|написать/i;
  const UP_RE = /↑|▲|⬆|(^|[\s_-])up([\s_-]|$)|вверх|выше/i;
  const DOWN_RE = /↓|▼|⬇|(^|[\s_-])down([\s_-]|$)|вниз|ниже/i;
  // + поле «Выберите из списка» (WebAsk и др.): это выпадающий список, а не ввод текста
  const DD_SEL = '[role=combobox],[aria-haspopup=listbox],[class*="select__control"],.dropdown-toggle,.nice-select,.chosen-single,.select2-selection,.v-select,.el-select,'
    + 'input[placeholder*="ыберите"],input[placeholder*="Select" i],input[placeholder*="Choose" i]';
  const TXT_SEL = 'input:not([type]),input[type=text],input[type=number],input[type=tel],input[type=date],input[type=month],input[type=time],input[type=datetime-local],textarea,[contenteditable=""],[contenteditable=true],input[type=range],[role=slider]';
  const isSlider = el => el.matches('input[type=range],[role=slider]');
  const ZONE_SEL = '[class*=drop],[class*=slot],[class*=zone],[class*=basket],[class*=bucket],[data-drop],[data-droppable]'
    + (window.__qaSlotSel ? ',' + window.__qaSlotSel : '');   // места, найденные по виду (см. emptySlots)
  // Шапка/меню/подвал и «мусор» новостных сайтов: комментарии, реакции, репосты, карусели, реклама
  const SITE_UI = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[role=search],[role=complementary],'
    + '[class*=comment],[id*=comment],[class*=reaction],[class*=share],[class*=social],[class*=swiper],[class*=slick],'
    + '[class*=carousel],[class*=advert],[id*=adfox],[class*=adfox],[class*=subscribe],[data-qa-vote]';
  // Контейнер теста: если вопросы найдены внутри него — всё вне его не считается
  const QUIZ_RE = /(^|[\s_-])(quiz|quizz|test|tests|testing|question|questions|vopros|poll|survey|exam|viktorin|victorin|opros|answers?)([\s_-]|$)/i;
  const RATING_SEL = '[class*=rating],[class*=Rating],[class*=stars],[class*=vote],[class*=feedback]';
  // Оценка страницы («Оценить на 1 из 10», звёзды): много вариантов с одинаковым началом
  const looksLikeRating = texts => texts.length >= 5 && (texts.every(t => /оцен|rate|звезд|star/i.test(t)) || (() => {
    let p = texts[0];
    for (const t of texts) while (p && !t.startsWith(p)) p = p.slice(0, -1);
    return p.trim().length >= 6;
  })());

  // \u00ad — невидимый перенос: с ним «вы-сота» читается как слово «вы»
  const clean = s => (s == null ? '' : String(s)).replace(/\u00ad/g, '').replace(/\s+/g, ' ').trim();
  const cls = el => (el && el.getAttribute && el.getAttribute('class')) || '';
  const visible = el => {
    if (!el || el.nodeType !== 1 || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05;
  };
  const pointer = el => getComputedStyle(el).cursor === 'pointer';
  const textOf = el => {
    if (!el) return '';
    // формула или степень: обычный innerText теряет их («e⁻²ˣ» → «e 2 x», «10³» → «103»)
    const hasFormula = el.querySelector && (el.querySelector('math,sup,sub') || clean(el.innerText) && [...el.querySelectorAll('img')].some(formulaAlt));
    const t = hasFormula ? textExcept(el, []) : clean(el.innerText);
    if (t) return t;
    const img = el.querySelector && el.querySelector('img[alt]');
    return clean(el.getAttribute('aria-label')) || (img ? clean(img.alt) : '') || clean(el.getAttribute('title'));
  };
  const selCustom = el => el.getAttribute('aria-checked') === 'true' || el.getAttribute('aria-selected') === 'true'
    || el.getAttribute('aria-pressed') === 'true' || STATE_CLS.test(cls(el)) || !!el.querySelector('input:checked')
    || styleDiffers(el);
  const isReg = el => ['placeholder', 'aria-label', 'name', 'id', 'autocomplete']
    .some(a => { const v = el.getAttribute(a); return v && REG_RE.test(v.trim()); });

  document.querySelectorAll('[data-qa]').forEach(e => e.removeAttribute('data-qa'));
  document.querySelectorAll('[data-qa-g]').forEach(e => e.removeAttribute('data-qa-g'));
  // «👍 30  👎 4» под тестом — оценка страницы, а не варианты ответа: помечаем весь блок, он входит в SITE_UI
  document.querySelectorAll('[data-qa-vote]').forEach(e => e.removeAttribute('data-qa-vote'));
  const onlyVotes = el => !/\p{L}{2}/u.test((el.innerText || '').replace(/(не )?нравится|(dis)?likes?/gi, '')) && !el.querySelector('input,select,textarea');
  for (const el of document.querySelectorAll('[class*=dislike],[id*=dislike],[onclick*=dislike],[class*=thumbs-down],[class*=thumbs-o-down]')) {
    if (!onlyVotes(el)) continue;
    let box = el;
    while (box.parentElement && box.parentElement !== document.body && onlyVotes(box.parentElement)) box = box.parentElement;
    box.setAttribute('data-qa-vote', '');
  }
  let seq = 0;
  const tag = el => { let v = el.getAttribute('data-qa'); if (!v) { v = prefix + (seq++); el.setAttribute('data-qa', v); } return v; };
  const taken = new Set();
  const inTaken = el => { for (let a = el; a; a = a.parentElement) if (taken.has(a)) return true; return false; };
  const groups = [];
  // Служебные подписи у ссылок: «Автор: Алексенко С.О.  Источник: учебник», «Теги: …» — не варианты ответа
  const META_RE = /(автор|авторы|источник|тег|теги|тэги|категори\w*|рубрик\w*|опубликован\w*|дата|просмотр\w*|рейтинг|создан\w*|составител\w*|учител\w*|author|source|tags?|category)\s*[:：]\s*$/i;
  const META_SEL = '[class*=author],[class*=breadcrumb],[rel=author],[itemprop=author],[class*=byline],[class*=tags],[class*=source],[class*=meta-]';
  const labelBefore = el => {
    let s = '';
    for (let a = el; a && a !== document.body && s.length < 30; a = a.parentElement) {
      for (let p = a.previousSibling; p && s.length < 30; p = p.previousSibling)
        s = clean(p.textContent || '') + ' ' + s;
      if (clean(s)) break;
    }
    return clean(s).slice(-40);
  };
  const isMetaGroup = els => els.some(e => e.closest(META_SEL) || META_RE.test(labelBefore(e)));
  const addGroup = g => {
    if (g.custom && isMetaGroup(g.els)) return;
    g.gid = prefix + 'g' + groups.length;
    g.els.forEach(e => { taken.add(e); e.setAttribute('data-qa-g', g.gid); });
    groups.push(g);
  };
  // Формула MathML одной строкой: «∫_0^∞ x^2 e^(−2x) dx», «lim_(x→0) (1−cos 2x)/(x^2)»
  const mathText = m => {
    const tex = m.querySelector('annotation[encoding*="tex" i]');
    if (tex && clean(tex.textContent)) return clean(tex.textContent);
    const wrap = t => /^[\p{L}\p{N}∞.,]+$/u.test(t) && t.length <= 3 || /^\(.*\)$/.test(t) ? t : '(' + t + ')';
    const go = e => {
      const k = [...e.children], tag = e.localName;
      if (tag === 'annotation' || tag === 'annotation-xml') return '';
      if (!k.length) {
        const t = e.textContent.replace(/[\u2061-\u2064\u200b]/g, '').trim();
        return tag === 'mi' && t.length > 1 ? t + ' ' : t;   // cos 2x
      }
      const a = k.map(go), g = i => (a[i] || '').trim();
      const base = t => /^[\p{L}\p{N}∫∑∏().]+$/u.test(t) ? t : '(' + t + ')';
      switch (tag) {
        case 'mfrac': return wrap(g(0)) + '/' + wrap(g(1));
        case 'msup': return base(g(0)) + '^' + wrap(g(1)) + ' ';
        case 'msub': case 'munder': return g(0) + '_' + wrap(g(1)) + ' ';
        case 'mover': return g(0);
        case 'msubsup': case 'munderover': return g(0) + '_' + wrap(g(1)) + '^' + wrap(g(2)) + ' ';
        case 'msqrt': return '√(' + a.join('').trim() + ')';
        case 'mroot': return '(' + g(0) + ')^(1/' + g(1) + ')';
        case 'mtr': return a.map(x => x.trim()).join(', ');
        case 'mtable': return a.join('; ');
        default: return a.join('');
      }
    };
    return clean(go(m)).replace(/\s+([)\]^_,;/])/g, '$1');
  };
  const SUPS = {'0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵','6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','−':'⁻','n':'ⁿ'};
  const SUBS = {'0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅','6':'₆','7':'₇','8':'₈','9':'₉'};
  // Текст узла: формула — целиком и один раз, верхний / нижний индекс — знаком (\u0001 = без пробела перед ним)
  const nodeText = (n, seen) => {
    if (n.nodeType === 1) return visible(n) ? formulaAlt(n) : '';
    const p = n.parentElement;
    const kt = p.closest('.katex'), m = kt ? kt.querySelector('math') : p.closest('math');
    if (m) {
      if (seen.has(m)) return '';
      seen.add(m);
      return mathText(m);
    }
    const t = clean(n.nodeValue), e = t && p.closest('sup,sub');
    if (!e) return t;
    const map = e.localName === 'sup' ? SUPS : SUBS;
    return '\u0001' + ([...t].every(c => map[c]) ? [...t].map(c => map[c]).join('') : (e.localName === 'sup' ? '^' : '_') + (t.length > 1 ? '(' + t + ')' : t));
  };
  const glue = parts => clean(parts.join(' ').replace(/\s*\u0001/g, ''));
  // формулу KaTeX / MathJax рисуют отдельно, а её текст прячут — видимость смотрим у всей формулы
  const shown = p => visible(p.closest('.katex,mjx-container,math') || p);
  const textExcept = (root, ex) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    const parts = [], seen = new Set(); let n;
    while ((n = w.nextNode())) {
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION|SELECT)$/.test(p.tagName)) continue;
      if (ex.some(e => e.contains(n))) continue;
      const t = nodeText(n, seen); if (t) parts.push(t);
    }
    return glue(parts);
  };
  const uncut = new Map();   // обрезанный текст → он же целиком: модели нужно и начало длинного вопроса
  const whole = t => uncut.get(t) || t;
  // Нумерованные утверждения, номера которых надо вписать в поле: это условие, а не варианты. Номера рисует браузер,
  // в тексте их нет, поэтому дописываем сами
  const statements = new Set(), numbered = new Set();
  const itemNumber = p => { const li = p.closest('li');
    if (!li || !statements.has(li.parentElement) || numbered.has(li)) return '';
    numbered.add(li);
    return [...li.parentElement.children].indexOf(li) + (li.parentElement.start || 1) + ') '; };
  const textBefore = (root, first) => {
    numbered.clear();
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    const parts = [], seen = new Set(); let n;
    while ((n = w.nextNode())) {
      if (first.contains(n) || !(first.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING)) break;
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|OPTION|SELECT)$/.test(p.tagName)) continue;
      if (p.closest('[data-qa-g]') || !shown(p)) continue;
      const t = nodeText(n, seen); if (t) parts.push(itemNumber(p) + t);
    }
    const s = glue(parts);
    if (s.length <= 350 || numbered.size && s.length <= 1500) return s;
    const cut = '…' + s.slice(-350);
    uncut.set(cut, s);
    return cut;
  };
  // Текст сразу ПОСЛЕ поля-пропуска (до следующего поля): «с помощью ___ идентификации» — без него
  // модель не видит, к какому слову подбирать падеж
  const textAfterField = (root, el, next) => {
    if (!root || !el) return '';
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n, s = '';
    w.currentNode = el;
    while ((n = w.nextNode()) && s.length < 70) {
      if (el.contains(n)) continue;
      if (next && (next.contains(n) || (next.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING))) break;
      const p = n.parentElement;
      if (!p || /^(SCRIPT|STYLE|OPTION|SELECT|BUTTON)$/.test(p.tagName) || p.closest('[data-qa-g]') && !p.closest('[data-qa-g]').contains(el)) break;
      if (!p.getClientRects().length) continue;   // скрытый текст (подсказка «Ответьте на вопрос…» с display:none)
      s += ' ' + n.nodeValue;
    }
    s = clean(s);
    return s.length > 60 ? s.slice(0, 60).replace(/\s+\S*$/, '') + '…' : s;
  };
  const lca = els => { let a = els[0]; while (a && !els.every(e => a.contains(e))) a = a.parentElement; return a || document.body; };
  // Объединяет элементы, которые стоят рядом (общий ближайший предок без чужих вопросов)
  const cluster = (items, getEl, maxLen) => {
    const out = [], left = new Set(items);
    for (const it of items) {
      if (!left.has(it)) continue;
      left.delete(it);
      const grp = [it];
      for (let a = getEl(it).parentElement; a && a !== document.body; a = a.parentElement) {
        if (a.querySelector('[data-qa-g]') || (a.innerText || '').length > maxLen) break;
        const inside = [...left].filter(o => a.contains(getEl(o)));
        if (inside.length) { inside.forEach(o => { left.delete(o); grp.push(o); }); break; }
      }
      out.push(grp);
    }
    return out;
  };
  // Подпись строки (поля ввода, списка, места для перетаскивания): текст вокруг без самого элемента
  const rowLabel = (el, siblings, ex) => {
    let row = el;
    while (row.parentElement && row.parentElement !== document.body
           && !siblings.some(s => s !== el && row.parentElement.contains(s))
           && (row.parentElement.innerText || '').length < 400) row = row.parentElement;
    const t = textExcept(row, ex);
    return t.length > 150 ? t.slice(0, 150) + '…' : t;
  };

  // 1. Обычные radio / checkbox
  const byName = new Map(), loose = [];
  for (const inp of document.querySelectorAll('input[type=radio],input[type=checkbox]')) {
    if (inp.disabled || inp.closest(SITE_UI)) continue;
    const lab = (inp.labels && inp.labels[0]) || inp.closest('label');
    const par = inp.parentElement;
    const parOk = par && par.querySelectorAll('input').length === 1 && visible(par);
    const el = lab && visible(lab) ? lab : parOk ? par : visible(inp) ? inp : null;
    if (!el) continue;
    let text = lab ? textOf(lab) : '';
    if (!text && parOk) text = textExcept(par, []);
    if (!text && inp.nextSibling) text = clean(inp.nextSibling.textContent);
    const aria = clean(inp.getAttribute('aria-label'));
    if (!text && (!aria || /^(вариант|ответ|option|answer|choice)?\s*(ответа\s*)?№?\s*\S{1,2}$/i.test(aria))) {
      // подпись пустая или «Вариант А»: сам текст — в соседних ячейках той же строки
      let row = inp;
      for (let k = 0; k < 4 && row.parentElement && row.parentElement.querySelectorAll('input').length === 1; k++) row = row.parentElement;
      const t = textExcept(row, []), mark = aria.split(' ').pop();
      text = mark && t.startsWith(mark + ' ') ? t.slice(mark.length).trim() : t;
    }
    if (!text && !aria) {
      const td = inp.closest('td,th'), tr = td && td.parentElement, tb = td && td.closest('table'), head = tb && tb.rows[0];
      if (tr && tr.querySelectorAll('input').length > 1 && head !== tr && head.cells[td.cellIndex] && !head.querySelector('input')) {
        const r = textExcept(tr.cells[0], []), c = textExcept(head.cells[td.cellIndex], []);
        if (r && c) text = r + ': ' + c;
      }
    }
    if (!text) text = aria;
    const o = {el, inp, text, multi: inp.type === 'checkbox'};
    if (inp.name) { const k = inp.type + '|' + inp.name; if (!byName.has(k)) byName.set(k, []); byName.get(k).push(o); }
    else loose.push(o);
  }
  for (const opts of byName.values()) {
    if (opts.length > 1) addGroup({kind: opts[0].multi ? 'multi' : 'single', opts, els: opts.map(o => o.el)});
    else loose.push(opts[0]);
  }
  for (const opts of cluster(loose, o => o.el, 3000))
    addGroup({kind: opts.every(o => !o.multi) ? 'single' : 'multi', opts, els: opts.map(o => o.el)});

  // 2. ARIA radio / checkbox
  const ariaBy = new Map(), ariaLoose = [];
  for (const el of document.querySelectorAll('[role=radio],[role=checkbox],[role=menuitemradio],[role=menuitemcheckbox],[role=switch]')) {
    if (!visible(el) || inTaken(el) || el.closest(SITE_UI)) continue;
    const o = {el, text: textOf(el), multi: /checkbox|switch/.test(el.getAttribute('role'))};
    const box = el.parentElement && el.parentElement.closest('[role=radiogroup],[role=group],[role=listbox]');
    if (box) { if (!ariaBy.has(box)) ariaBy.set(box, []); ariaBy.get(box).push(o); } else ariaLoose.push(o);
  }
  for (const opts of [...ariaBy.values(), ...cluster(ariaLoose, o => o.el, 3000)])
    addGroup({kind: opts.every(o => !o.multi) ? 'single' : 'multi', aria: true, opts, els: opts.map(o => o.el)});

  const dragLike = el => el.getAttribute('draggable') === 'true' || /grab|move/.test(getComputedStyle(el).cursor)
    || /(^|[\s_-])(sortable|draggable|drag|dnd)/i.test(cls(el)) || !!el.querySelector('[draggable=true],[class*=handle]');
  const arrow = (k, re) => [...k.querySelectorAll('button,[role=button],a,span,i,svg')].find(e =>
    re.test(clean(e.textContent) + ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '') + ' ' + cls(e)));
  // 3. Самодельные варианты-кнопки (div / li / button), как на WebAsk.
  // Ищем ДО полей ввода и списков, чтобы те не «склеивались» с соседними вопросами.
  const PH_RE = /^[\s\-—–.…]*(нажмите,? чтобы выбрать|выберите|не выбрано|select an?|choose an?)/i;
  // пары, которые скрипт уже соединил (или начал): у элементов появились номера и цвета — берём исходный текст
  for (const box of document.querySelectorAll('[data-qa-pairs]')) {
    let d = null; try { d = JSON.parse(box.getAttribute('data-qa-pairs')); } catch (e) {}
    if (!d || !visible(box) || ![...d.l, ...d.r].every(t => textExcept(box, []).includes(t))) { box.removeAttribute('data-qa-pairs'); continue; }
    addGroup({kind: 'pairs', box, saved: d, els: [box]});
  }
  // кнопка-значок в углу картинки-варианта (лупа «открыть в отдельном окне», «i») — не самостоятельная кнопка
  const area = el => { const r = el.getBoundingClientRect(); return r.width * r.height; };
  const isCornerIcon = (k, card) => k.matches('button,[role=button]') && !clean(k.innerText) && area(k) < area(card) / 4
    && !!card.querySelector('img,canvas,[style*="background-image"]');
  const cornerIcons = new Set();
  // кнопки самого сайта рядом с вопросами
  const SERVICE_RE = /^(наверх|вверх|к началу( страницы)?|(версия )?для печати.*|версия для печати.*|распечатать.*|печать|поделиться|scroll to top|back to top|print)$/i;
  // ссылка на чужой сайт — реклама, а не вариант ответа
  const toOtherSite = e => { const a = e.closest('a[href]');
    return !!a && /^https?:$/.test(a.protocol) && a.hostname.replace(/^www\./, '') !== location.hostname.replace(/^www\./, ''); };
  const cands = [];
  for (const el of document.querySelectorAll('[role=button],[role=option],button,li,label,div,span,a,td,p')) {
    if (cornerIcons.has(el) || inTaken(el) || !visible(el) || el.closest(SITE_UI) || el.closest(RATING_SEL)) continue;
    if (el.matches(DD_SEL) || el.closest(DD_SEL) || dragLike(el)) continue;
    if (el.hasAttribute('data-qa-dd') || PH_RE.test(textOf(el)) && textOf(el).length <= 45) continue;   // это список, а не вариант
    if (el.tagName === 'A' && /^(https?:|\/)/i.test(el.getAttribute('href') || '') || toOtherSite(el)) continue;
    const role = el.getAttribute('role');
    const explicit = role === 'button' || role === 'option' || el.tagName === 'BUTTON' || el.hasAttribute('onclick');
    if (!explicit && !(pointer(el) && !(el.parentElement && pointer(el.parentElement)))) continue;
    const inner = [...el.querySelectorAll('input,select,textarea,button,[role=button]')];
    if (inner.length && !(explicit && inner.every(k => isCornerIcon(k, el)))) continue;
    inner.forEach(k => cornerIcons.add(k));
    const t = textOf(el);
    // ▲ ▼ ✕ и прочие значки — не варианты; но знаки сравнения и действий — варианты («8 … 11»)
    if (!t || (!/[\p{L}\p{N}]/u.test(t) && !/^[<>=+\-−–×÷*\/≠≤≥±:]{1,3}$/.test(t))) continue;
    if (t.length > 200 || btnText(NAV_RE, t) || btnText(FINAL_RE, t) || btnText(SKIP_RE, t) || ANSWER_BTN_RE.test(t) || SERVICE_RE.test(t)) continue;
    cands.push(el);
  }
  // Нажатый вариант сайт помечает каким угодно классом («wd-on»), и он перестаёт быть похож на соседей. Поэтому у того же
  // элемента с тем же текстом вид берём прежний, каким он был до нажатия
  const seenSigs = window.__qaSigs = window.__qaSigs || new WeakMap();
  const freshSig = el => el.tagName + '.' + cls(el).split(/\s+/).filter(c => c && !STATE_CLS.test(c) && !AFTER_CLS.test(c)).sort().join('.');
  const sig = el => {
    const text = clean(el.textContent), was = seenSigs.get(el);
    if (was && was.text === text) return was.sig;
    const now = freshSig(el);
    seenSigs.set(el, {text, sig: now});
    return now;
  };
  let pool = cands;
  for (let lvl = 1; lvl <= 3 && pool.length; lvl++) {
    const buckets = new Map();
    for (const el of pool) {
      let a = el, path = sig(el);
      for (let i = 0; i < lvl && a; i++) { a = a.parentElement; if (a && i < lvl - 1) path = sig(a) + '>' + path; }
      if (!a) continue;
      if (!buckets.has(a)) buckets.set(a, new Map());
      const m = buckets.get(a); if (!m.has(path)) m.set(path, []); m.get(path).push(el);
    }
    const rest = new Set(pool);
    for (const m of buckets.values()) for (const els of m.values()) {
      if (els.length < 2 || els.length > 15 || els.some(inTaken)) continue;
      const opts = els.map(e => ({el: e, text: textOf(e)}));
      if (new Set(opts.map(o => o.text)).size < 2 || looksLikeRating(opts.map(o => o.text))) continue;
      addGroup({kind: 'single', custom: true, opts, els});
      els.forEach(e => rest.delete(e));
    }
    pool = [...rest];
  }

  // 3б. Варианты-строки без курсора-руки и без кнопок (onlinetestpad «выделите понятия»):
  // ≥3 одинаковых соседних элемента с коротким текстом под заданием «выделите / найдите / выберите…»
  const INLINE = /^(B|I|EM|STRONG|U|SUP|SUB|BR|SMALL|MARK|FONT|SPAN)$/;
  const ACTION_RE = /выдел|выбер|отмет|найди|укажи|зачеркн|подчеркн|кликн|нажми|щёлкн|щелкн|определи/i;
  const plainItem = el => visible(el) && !inTaken(el) && !el.closest(SITE_UI) && !el.closest(RATING_SEL)
    && ![...el.querySelectorAll('*')].some(k => !INLINE.test(k.tagName))
    && !el.querySelector('input,select,textarea,button,a,img') && /[\p{L}\p{N}]{2}/u.test(textOf(el))
    && textOf(el).length <= 200 && !NAV_RE.test(textOf(el)) && !FINAL_RE.test(textOf(el)) && !SKIP_RE.test(textOf(el));
  // сразу под нумерованным списком поле «Ответ:» — номера верных строк вписывают туда, нажимать на строки незачем
  const hasNumberField = par => {
    if (par.tagName !== 'OL') return false;
    const field = [...document.querySelectorAll('input:not([type]),input[type=text],input[type=number],input[type=tel]')]
      .find(e => visible(e) && !e.closest(SITE_UI) && par.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING);
    if (!field) return false;
    const range = document.createRange();
    range.setStartAfter(par); range.setEndBefore(field);
    const between = clean(range.toString());
    return /^((введите|впишите|запишите|напишите|укажите)\s+)?((ваш|свой)\s+)?ответ\s*:?$/i.test(between)
      || between.length <= 120 && /цифр|номер/i.test(between);
  };
  for (const par of document.querySelectorAll('div,ul,ol,td,section,form')) {
    const n = par.childElementCount;   // дешёвые проверки — первыми (страницы бывают огромные)
    if (n < 3 || n > 40 || inTaken(par) || !visible(par) || par.closest(SITE_UI)) continue;
    const kids = [...par.children].filter(k => visible(k));
    if (kids.length < 3 || kids.length > 15 || !kids.every(plainItem)) continue;
    if (new Set(kids.map(sig)).size !== 1 || new Set(kids.map(textOf)).size !== kids.length) continue;
    if (kids.some(k => textOf(k).length > 60 && /[.!?]$/.test(textOf(k))) && kids.length < 4) continue;
    let ctx = '';
    for (let a = par, i = 0; a && a !== document.body && i < 4 && !/[\p{L}]{3}/u.test(ctx); a = a.parentElement, i++)
      ctx = textBefore(a, par);
    if (!ACTION_RE.test(ctx)) continue;
    if (hasNumberField(par)) { statements.add(par); continue; }
    addGroup({kind: 'single', custom: true, plain: true, opts: kids.map(e => ({el: e, text: textOf(e)})), els: kids});
  }


  // 4. Выпадающие списки: обычный <select> и самодельные
  const lists = [];
  for (const s of document.querySelectorAll('select')) {
    if (s.disabled || inTaken(s) || s.closest(SITE_UI)) continue;
    let el = visible(s) ? s : null;
    if (!el) { const sib = s.nextElementSibling; if (sib && visible(sib) && /select|chosen|dropdown/i.test(cls(sib))) el = sib; }
    if (!el) continue;
    lists.push({el, sel: s}); taken.add(el);
  }
  for (const d of document.querySelectorAll(DD_SEL)) {
    if (d.tagName === 'SELECT' || !visible(d) || inTaken(d) || isReg(d) || d.closest(SITE_UI)) continue;
    if (d.parentElement && d.parentElement.closest(DD_SEL)) continue;
    lists.push({el: d, sel: null}); taken.add(d);
  }
  // самодельный список без «говорящих» классов: одиночная строка-кнопка «Нажмите, чтобы выбрать», «— выберите —»
  for (const d of document.querySelectorAll('div,span,button,[role=button]')) {
    if (inTaken(d) || !visible(d) || !pointer(d) || d.closest(SITE_UI) || (d.parentElement && pointer(d.parentElement))) continue;
    const t = textOf(d);
    if (!t || !d.hasAttribute('data-qa-dd') && (t.length > 45 || !PH_RE.test(t)) || /файл|file|язык|город|дат[ау]/i.test(t) || d.querySelector('input,select,textarea,button')) continue;
    lists.push({el: d, sel: null}); taken.add(d);
  }
  lists.forEach(l => taken.delete(l.el));
  for (const rows of cluster(lists, o => o.el, 1500)) {
    // «1. В какой стране…», «2. Какой элемент…» — это отдельные вопросы, у каждого свой список пунктов
    const own = rows.length > 1 && rows.every(o => !o.sel
      && /^\W*((вопрос|задание)\s*)?\d{1,3}\s*[.)]/i.test(rowLabel(o.el, rows.map(x => x.el), [o.el])));
    for (const part of own ? rows.map(o => [o]) : [rows]) addGroup({kind: 'select', rows: part, els: part.map(o => o.el)});
  }

  // 5. Поля ввода текста
  const fields = [];
  for (const el of document.querySelectorAll(TXT_SEL)) {
    if (!visible(el) || el.disabled || (el.readOnly && !isSlider(el)) || inTaken(el) || isReg(el) || el.closest(SITE_UI)) continue;
    if (el.closest(DD_SEL)) continue;
    if (el.getAttribute('aria-hidden') === 'true' && el.tabIndex < 0) continue;   // служебное поле сайта, человеку в него не писать
    if (el.parentElement && el.parentElement.closest('[contenteditable=""],[contenteditable=true]')) continue;
    if (/^\s*(https?:\/\/|<\w)/i.test(el.value || '')) continue;   // «Скопируйте ссылку / HTML-код» — не вопрос
    fields.push({el});
  }
  // самодельный ползунок: «ручка», которую таскают мышью вдоль длинной тонкой полоски. Края и шаг видны, только если подвинуть
  const isKnob = el => {
    const bar = el.parentElement; if (!bar || textOf(el) || inTaken(el) || el.closest(SITE_UI + ',video,audio,[class*=player],[class*=scroll]')) return false;
    if (!/grab|ew-resize|col-resize/.test(getComputedStyle(el).cursor) && !/(^|[\s_-])(knob|thumb|handle|slider|ползун)/i.test(cls(el))) return false;
    const k = el.getBoundingClientRect(), b = bar.getBoundingClientRect();
    return k.width >= 6 && k.width <= 60 && k.height <= 60 && b.width >= 100 && b.width >= k.width * 3 && b.height <= 60
      && !bar.querySelector('input,select,[role=slider],a') && /absolute|relative/.test(getComputedStyle(el).position);
  };
  const knobs = new Set([...document.querySelectorAll('div,span,button,i')].filter(e => visible(e) && isKnob(e)));
  for (const el of knobs) if ([...el.parentElement.children].filter(k => knobs.has(k)).length === 1) fields.push({el, knob: true});
  fields.sort((a, b) => a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1);
  // «2. Как называется…» отдельной строкой над полем: номер вопроса. В «2. He ___ home» поле стоит в самой строке, это пропуск
  const BLOCK = /^(DIV|P|H[1-6]|LI|TD|TH|LEGEND|LABEL|DT|DD|SECTION|ARTICLE)$/;
  const headNumber = (el, prev) => {
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n, number = 0;
    w.currentNode = prev || document.body;
    while ((n = w.nextNode()) && !(el.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING)) {
      const m = /^\s*(?:(?:вопрос|задание|задача)\s*№?\s*)?(\d{1,3})\s*[.):]\s*(\S.*)?$/i.exec(n.nodeValue || '');
      if (!m || !visible(n.parentElement)) continue;
      let line = n.parentElement;
      while (line.parentElement && !BLOCK.test(line.tagName)) line = line.parentElement;
      const t = clean(line.textContent);
      if (!line.contains(el) && t.startsWith(m[1]) && /[\p{L}]{3}/u.test(t)) number = +m[1];
    }
    return number;
  };
  for (const fl of cluster(fields, o => o.el, 1500)) {
    const parts = [];
    let last = headNumber(fl[0].el, null);
    fl.forEach((o, i) => {
      let mid = '';
      const own = i ? headNumber(o.el, fl[i - 1].el) : 0, isNext = own > 0 && last > 0 && own === last + 1;
      if (own) last = own;
      if (i) { const r = document.createRange(); r.setStartAfter(fl[i - 1].el); r.setEndBefore(o.el); mid = r.toString(); }
      if (!i || isNext || /(задание|вопрос|задача)\s*№?\s*\d{1,3}\s*[.:)]/i.test(mid)) parts.push([]);
      parts[parts.length - 1].push(o);
    });
    for (const p of parts) addGroup({kind: 'text', fields: p, els: p.map(o => o.el)});
  }

  // 6. Перетаскивание: порядок (сортировка) и сопоставление (перенос в «места»)
  const dlists = [];
  // курсор «перетащить» наследуется: номер и текст внутри карточки — не отдельные карточки
  const ownDrag = el => dragLike(el) && !(el.parentElement && el.getAttribute('draggable') !== 'true'
    && !/(^|[\s_-])(sortable|draggable|drag|dnd)/i.test(cls(el)) && !el.querySelector('[draggable=true],[class*=handle]')
    && getComputedStyle(el).cursor === getComputedStyle(el.parentElement).cursor);
  for (const box of document.querySelectorAll('ul,ol,div,tbody,section')) {
    if (!visible(box) || inTaken(box) || box.closest(SITE_UI)) continue;
    const kids = [...box.children].filter(visible);
    if (kids.length < 2 || kids.length > 20) continue;
    if (kids.some(k => k.querySelector('input,select,textarea'))) continue;
    if (kids.some(k => [...k.children].filter(ownDrag).length >= 2)) continue;
    if (dragLike(box) && !kids.some(ownDrag) && [...(box.parentElement || box).children].filter(dragLike).length >= 2) continue;
    const inst = Object.keys(box).some(k => k.startsWith('Sortable')) || /(^|[\s_-])(ui-sortable|sortable)/i.test(cls(box));
    const grip = k => [...k.querySelectorAll('*')].some(e => /grab|move/.test(getComputedStyle(e).cursor)
      || /(^|[\s_-])(move|arrows?|grip|drag|sort)/i.test(cls(e)));
    const grips = () => kids.every(k => textOf(k) && grip(k)) && /сортировк|порядк|последовательн|расположите/i.test(textBefore(document.body, box).slice(-400));
    if (!inst && !kids.every(dragLike) && !grips() && !kids.every(k => arrow(k, UP_RE) || arrow(k, DOWN_RE))) continue;
    if (kids.some(k => k.querySelector('a[href]') || textOf(k).length > 200)) continue;  // ленты ссылок/новостей
    dlists.push({box, kids}); taken.add(box);
  }
  // Пустые места без говорящих имён классов: одинаковые пустые рамки рядом с карточками
  const emptySlots = d => {
    const k0 = d.kids[0].getBoundingClientRect();
    for (let a = d.box.parentElement, i = 0; a && a !== document.body && i < 6; a = a.parentElement, i++) {
      const by = new Map();
      for (const e of a.querySelectorAll('div,span,td,li,p')) {
        if (d.box.contains(e) || e.contains(d.box) || !visible(e) || textOf(e) || e.closest('button,svg') || e.querySelector('img,svg,input,button')) continue;
        const r = e.getBoundingClientRect(), c = getComputedStyle(e);
        if (r.width < Math.max(20, k0.width * 0.4) || r.height < Math.max(14, k0.height * 0.5) || r.height > k0.height * 4) continue;
        if (/^(rgba\(0, 0, 0, 0\)|transparent)$/.test(c.backgroundColor) && parseFloat(c.borderTopWidth) < 1) continue;
        const key = Math.round(r.width / 4) + 'x' + Math.round(r.height / 4) + cls(e);
        (by.get(key) || by.set(key, []).get(key)).push(e);
      }
      const area = l => { const r = l[0].getBoundingClientRect(); return r.width * r.height; };
      const best = [...by.values()].filter(l => l.length >= 2).sort((x, y) => y.length - x.length || area(y) - area(x))[0];
      if (best) return best;
      if (a.querySelector('[data-qa-g]')) break;
    }
    return [];
  };
  const MATCH_TASK_RE = /сопостав|соответств|сгруппир|в пары|распредел|match/i, ORDER_TASK_RE = /порядк|последовательн|расположите|сортир/i;
  for (const d of dlists) {   // место, помеченное раньше, остаётся местом и после заполнения
    if (d.kids.every(k => k.hasAttribute('data-droppable'))) d.skip = true;
  }
  const CODE_RE = /^([A-ZА-ЯЁ]|\d{1,2})$/;
  // «A ⇔ ▢»: для каждого места — буква, стоящая с ним в одной строке (null, если есть не у всех)
  const rowCodes = (kids, zones) => {
    if (kids.length < zones.length || !kids.every(k => CODE_RE.test(textOf(k)))) return null;
    const got = zones.map(z => {
      const r = z.getBoundingClientRect(), mid = r.top + r.height / 2;
      return kids.find(k => { const c = k.getBoundingClientRect(); return !z.contains(k) && c.top < mid && c.bottom > mid; });
    });
    return got.every(Boolean) && new Set(got).size === zones.length ? got : null;
  };
  // Остальные карточки с буквами на этой панели, в том числе уже положенные на места
  const answerTiles = (labels, zones) => {
    const used = new Set(labels.map(textOf));
    for (let a = lca([...labels, ...zones]), i = 0; a && a !== document.body && i < 5; a = a.parentElement, i++) {
      const seen = new Set(), tiles = [...a.querySelectorAll('*')].filter(e => {
        const t = textOf(e);
        if (e.childElementCount || !visible(e) || !CODE_RE.test(t) || used.has(t) || seen.has(t)) return false;
        if (![e, e.parentElement, e.parentElement.parentElement].some(x => x && x !== a && dragLike(x))) return false;
        seen.add(t); return true;
      });
      if (tiles.length >= zones.length) return tiles;
    }
    return null;
  };
  // Карточки уже лежат на местах (все или часть): места узнаём по ним, иначе вопрос не виден или в нём не все карточки
  const cursorOf = e => e ? getComputedStyle(e).cursor : '';
  const isTile = e => (e.getAttribute('draggable') === 'true' || /(^|[\s_-])draggable([\s_-]|$)/i.test(cls(e))
    || /grab|move/.test(cursorOf(e)) && !/grab|move/.test(cursorOf(e.parentElement))) && visible(e);
  const FILLED_CLS = /fill|full|empty|occupied|active|over|busy|^has-|^is-/i;
  const kindOf = e => { const c = [...e.classList].filter(x => !FILLED_CLS.test(x)).sort().join('.'), r = e.getBoundingClientRect();
    return e.tagName + '|' + (c || Math.round(r.width / 8) + 'x' + Math.round(r.height / 8)); };
  const filledPlaces = () => {
    let tiles = [...document.body.querySelectorAll('*')].filter(e => isTile(e) && !e.closest(SITE_UI) && !e.closest('[data-qa-g]')
      && textOf(e) && textOf(e).length <= 200 && !e.querySelector('a[href],input,select,textarea'));
    tiles = tiles.filter(e => !tiles.some(o => o !== e && o.contains(e)));
    if (tiles.length < 2) return null;
    const holds = (z, t) => z !== t && z.contains(t), free = e => visible(e) && !tiles.some(t => t.contains(e));
    // место — либо с говорящим именем класса, либо рамка, в которой лежит ровно одна карточка
    const named = [...document.querySelectorAll(ZONE_SEL)].filter(free), inner = named.filter(z => !named.some(o => o !== z && z.contains(o)));
    const holders = tiles.map(t => t.parentElement).filter(p => p !== document.body && textOf(p) === tiles.filter(t => holds(p, t)).map(textOf).join(' '));
    for (const [found, isNamed] of [[inner, true], [holders, false]]) {
      const first = found.find(z => tiles.some(t => holds(z, t)) && (isNamed || tiles.filter(t => holds(z, t)).length === 1));
      if (!first) continue;
      const same = [...document.querySelectorAll(first.tagName)].filter(e => free(e) && kindOf(e) === kindOf(first)
        && (isNamed || textOf(e) === tiles.filter(t => holds(e, t)).map(textOf).join(' ')));
      let root = first.parentElement;
      while (root && root !== document.body && same.filter(z => root.contains(z)).length < 2) root = root.parentElement;
      let zones = root ? same.filter(z => root.contains(z)) : [];
      if (zones.length < 2) continue;
      const loose = a => tiles.filter(t => a.contains(t) && !zones.some(z => z.contains(t)));
      let area = root;
      for (let a = root, i = 0; a && i < 6; a = a.parentElement, i++) {
        const more = same.filter(z => a.contains(z));
        // все места заняты, а выше начинаются другие, пустые: это уже соседнее задание
        if (more.length > zones.length && zones.every(z => textOf(z)) || a !== root && a.querySelector('[data-qa-g]')) break;
        zones = more; area = a;
        if (loose(a).length || a === document.body) break;
      }
      let near = '';
      for (let a = area, i = 0; a && i < 6 && near.length < 1500; a = a.parentElement, i++) near = textOf(a);
      if (!isNamed && (!MATCH_TASK_RE.test(near) || ORDER_TASK_RE.test(near))) continue;
      const labels = rowCodes(loose(area), zones);
      const items = tiles.filter(t => zones.some(z => holds(z, t)) || loose(area).includes(t) && !(labels || []).includes(t));
      const rest = loose(area).filter(t => !(labels || []).includes(t));
      if (items.length < 2 || !zones.some(z => tiles.some(t => holds(z, t)))) continue;
      return {items, zones, labels, box: rest.length ? rest[0].parentElement : zones[0], hasPool: rest.length > 0};
    }
    return null;
  };
  for (let i = 0; i < 5; i++) {
    const g = filledPlaces();
    if (!g) break;
    for (const d of dlists) if ([...g.zones, ...g.items].some(e => d.box.contains(e) || e.contains(d.box))) { d.skip = true; taken.delete(d.box); }
    addGroup({kind: 'match_drag', box: g.box, items: g.items, zones: g.zones, hasPool: g.hasPool,
      zlabels: g.labels ? g.labels.map(textOf) : null, els: [...g.items, ...g.zones]});
  }
  for (const d of dlists) {
    if (d.skip) continue;
    let zones = [];
    for (let a = d.box.parentElement, i = 0; a && a !== document.body && i < 6; a = a.parentElement, i++) {
      zones = [...a.querySelectorAll(ZONE_SEL)].filter(z => visible(z) && !d.box.contains(z) && !z.contains(d.box));
      if (zones.length || a.querySelector('[data-qa-g]')) break;
    }
    zones = zones.filter(z => !zones.some(o => o !== z && z.contains(o)));
    if (!zones.length) {
      let near = '';
      for (let a = d.box.parentElement, i = 0; a && i < 6 && near.length < 1500; a = a.parentElement, i++) near = textOf(a);
      if (MATCH_TASK_RE.test(near) && !ORDER_TASK_RE.test(near)) {
        zones = emptySlots(d);
        zones.forEach(z => z.setAttribute('data-droppable', 'qa'));
        // страница может перерисовать места после каждого броска — запоминаем их класс, если он только у них
        const c0 = zones.length ? [...zones[0].classList].filter(c => zones.every(z => z.classList.contains(c))) : [];
        const sel = c0.map(c => '.' + CSS.escape(c)).join('');
        if (sel && [...document.querySelectorAll(sel)].filter(visible).length === zones.length) window.__qaSlotSel = sel;
      }
    }
    // карточки лежат в несколько рядов: ряды с общими местами — одно задание
    if (zones.length) for (const o of dlists) {
      if (o === d || o.skip || o.used || o.box.parentElement !== d.box.parentElement || zones.some(z => z.contains(o.box) || o.box.contains(z))) continue;
      d.kids = d.kids.concat(o.kids); o.skip = true; taken.delete(o.box);
    }
    d.used = true;
    taken.delete(d.box);
    const labels = zones.length >= 2 ? rowCodes(d.kids, zones) : null, tiles = labels && answerTiles(labels, zones);
    if (tiles) {
      for (const o of dlists) if (o !== d && !o.used && (zones.some(z => o.box.contains(z) || z.contains(o.box)) || tiles.some(t => o.box.contains(t)))) {
        o.skip = true; taken.delete(o.box);
      }
      addGroup({kind: 'match_drag', box: lca(tiles), items: tiles, zones, zlabels: labels.map(textOf), els: [...tiles, ...zones]});
      continue;
    }
    if (zones.length) for (const o of dlists) if (o !== d && !o.used && rowCodes(o.kids, zones)) { o.skip = true; taken.delete(o.box); }
    if (zones.length) addGroup({kind: 'match_drag', box: d.box, items: d.kids, zones, els: [d.box, ...zones]});
    else addGroup({kind: 'order', box: d.box, items: d.kids, els: [d.box]});
  }

  // Блок вопроса и его текст; вопросы — в порядке на странице
  const firstEl = g => g.els.reduce((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_PRECEDING) ? y : x);
  // Тест внутри обычной страницы (новости, блог): оставляем только вопросы из контейнера теста
  const isQuizBox = a => QUIZ_RE.test(cls(a) + ' ' + (a.id || '')) && !/testimonial/i.test(cls(a));
  const quizBoxes = [...document.querySelectorAll('[class],[id]')].filter(e => isQuizBox(e) && visible(e) && !e.closest(SITE_UI));
  const inQuiz = g => {
    for (let a = firstEl(g); a && a !== document.body; a = a.parentElement) if (isQuizBox(a)) return true;
    // вопрос рядом с элементом теста (например, <p class="question"> над вариантами)
    for (let a = lca(g.els), i = 0; a && a !== document.body && i < 3; a = a.parentElement, i++)
      if (quizBoxes.some(q => a.contains(q))) return true;
    return false;
  };
  if (quizBoxes.length && !groups.every(inQuiz)) {
    for (let i = groups.length - 1; i >= 0; i--) if (!inQuiz(groups[i])) {
      groups[i].els.forEach(e => { e.removeAttribute('data-qa-g'); taken.delete(e); });
      groups.splice(i, 1);
    }
  }
  groups.sort((a, b) => (firstEl(a).compareDocumentPosition(firstEl(b)) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);
  // Меню теста, а не вопрос: номера «1 2 3», карточки «Вопрос 1», вкладки «Задание А». По нему открывают вопросы
  const ITEM_RE = /^(вопрос|задание|задача|карточка|часть|раздел|блок|question|task|part)\s*№?\s*(\d{1,3}|[a-zа-яё])(?![\p{L}\d])/iu;
  const itemName = t => (ITEM_RE.exec(t) || [t])[0].toLowerCase().replace(/ё/g, 'е');
  // все пункты меню рядом: отвеченный и открытый номера сайт красит иначе, и в одну группу с остальными они не попали
  const rowOf = g => [...g.els[0].parentElement.children].filter(e => e.tagName === g.els[0].tagName && visible(e)
    && (g.els.includes(e) || /^\d{1,3}$/.test(textOf(e)) || ITEM_RE.test(textOf(e))));
  const isMenu = g => {
    if (g.kind !== 'single' || !g.custom) return false;
    const texts = g.opts.map(o => o.text), box = lca(g.els);
    let near = '';
    for (let a = box, i = 0; a && a !== document.body && i < 3 && !/[\p{L}]{3}/u.test(near); a = a.parentElement, i++) near = textBefore(a, g.els[0]);
    if (/[?]\s*$/.test(near)) return false;   // «В каком задании ошибка?» — это всё-таки вопрос
    if (texts.every(t => ITEM_RE.test(t))) return new Set(texts.map(itemName)).size === texts.length;
    // одни номера подряд. Такой же вид у шкалы «от 1 до 5», поэтому нужен ещё признак: над номерами нет слов или блок так назван
    const numbers = rowOf(g).map(e => Number(textOf(e)));
    if (numbers.length < 2 || numbers[0] !== 1 || !numbers.every((n, i) => n === i + 1)) return false;
    const isNamed = [box, box.parentElement].some(e => e && /(^|[\s_-])(map|nav|navigation|pagination|pager|pages|menu|steps|numbers|palette)([\s_-]|$)/i.test(cls(e)));
    return groups.some(o => o !== g && (firstEl(g).compareDocumentPosition(firstEl(o)) & Node.DOCUMENT_POSITION_FOLLOWING))
      && (isNamed || !/[\p{L}]{3}/u.test(near));
  };
  const menuEls = [], here = new Set();
  for (const g of groups.filter(isMenu)) {
    const row = rowOf(g).filter(e => !menuEls.includes(e)), marks = row.map(freshSig);
    const rare = row.filter((e, i) => marks.filter(m => m === marks[i]).length === 1);
    if (rare.length === 1 && row.length > 2) here.add(rare[0]);   // один не такой, как все: он и открыт
    menuEls.push(...row);
    g.els.forEach(e => taken.delete(e));
    groups.splice(groups.indexOf(g), 1);
  }
  for (const list of document.querySelectorAll('[role=tablist]')) {
    const tabs = [...list.querySelectorAll('[role=tab]')].filter(e => visible(e) && !inTaken(e) && !e.closest(SITE_UI));
    const isTest = tabs.length > 1 && (tabs.every(e => ITEM_RE.test(textOf(e)) || /^\d{1,3}$/.test(textOf(e)))
      || groups.length > 0 && tabs.some(e => /вопрос|задани|задач|часть|question|task/i.test(textOf(e))));
    if (isTest) menuEls.push(...tabs.filter(e => !menuEls.includes(e)));
  }
  menuEls.forEach(e => e.setAttribute('data-qa-g', 'menu'));   // подписи меню не должны попасть в текст вопроса
  const isOpened = e => here.has(e) || e.getAttribute('aria-selected') === 'true' || /^(true|page|step)$/.test(e.getAttribute('aria-current') || '');
  // Таблица (матрица): каждая строка нашлась отдельной группой «AB = CD: Следует | AB = CD: Противоречит…»
  // с одинаковыми столбцами — склеиваем строки в один вопрос, тогда и текст вопроса берётся над таблицей
  const rowKey = g => {
    if (g.kind !== 'single' || g.opts.length < 2) return null;
    let x = null; const cols = [];
    for (const o of g.opts) {
      const m = /^(.+?)\s*[:—|]\s+(.+)$/.exec(o.text || '');
      if (!m || (x !== null && x !== m[1].trim())) return null;
      x = m[1].trim(); cols.push(m[2].trim());
    }
    return cols.join('|');
  };
  for (let i = 0; i < groups.length; i++) {
    const k = rowKey(groups[i]); if (!k) continue;
    let j = i + 1; while (j < groups.length && rowKey(groups[j]) === k) j++;
    if (j - i < 2) continue;
    const g = groups[i];
    for (let t = i + 1; t < j; t++) {
      g.opts.push(...groups[t].opts); g.els.push(...groups[t].els);
      groups[t].els.forEach(e => e.setAttribute('data-qa-g', g.gid));
    }
    groups.splice(i + 1, j - i - 1);
  }
  // «Соедините пары: клик слева, затем клик справа» — два столбца кнопок подряд, между ними нет текста.
  // Одних столбцов мало (так верстают и варианты одного вопроса) — нужно ещё задание на соответствие.
  const PAIRS_RE = /соедин|сопостав|соотнес|соответств|(^|[^а-яё])пар[ыуа]?([^а-яё]|$)|кажд|клик\S* слева|match|pair|connect/i;
  for (let i = 0; i + 1 < groups.length; i++) {
    const g = groups[i], h = groups[i + 1];
    if (![g, h].every(x => x.kind === 'single' && x.custom && !x.plain && x.opts.length >= 2)) continue;
    if (Math.abs(g.opts.length - h.opts.length) > 4) continue;
    const box = lca([...g.els, ...h.els]);
    if (box === document.body || (box.innerText || '').length > 3000) continue;
    if (/[\p{L}\p{N}]/u.test(textExcept(box, [...g.els, ...h.els]).replace(/[^\p{L}\p{N}]/gu, ''))) continue;
    let ctx = '';
    for (let a = box.parentElement, k = 0; a && k < 6 && !/[\p{L}]{3}/u.test(ctx); a = a.parentElement, k++) ctx = textBefore(a, box);
    if (!PAIRS_RE.test(ctx.slice(-220))) continue;
    g.kind = 'pairs'; g.box = box; g.lt = g.opts; g.rt = h.opts;
    g.els = [...g.els, ...h.els];
    h.els.forEach(e => e.setAttribute('data-qa-g', g.gid));
    groups.splice(i + 1, 1);
  }
  const textBetween = (root, prev, el, limit = 60) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const parts = []; let n;
    while ((n = w.nextNode())) {
      if (prev && (prev.contains(n) || !(prev.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING))) continue;
      if (el.contains(n) || !(el.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_PRECEDING)) break;
      const t = clean(n.nodeValue); if (t) parts.push(t);
    }
    const s = clean(parts.join(' '));
    return s.length > limit ? '…' + s.slice(-limit) : s;
  };
  // Граница вопроса — до чужого вопроса; поля ввода рядом (служебные / «Другое») границей не считаются
  for (const g of groups) {
    g.foreign = groups.filter(x => x !== g && (x.kind !== 'text' || g.kind === 'text'))
      .map(x => `[data-qa-g="${x.gid}"]`).join(',');
    let b = lca(g.els);
    for (;;) {
      const p = b.parentElement;
      if (!p || p === document.body || p === document.documentElement) break;
      if (g.foreign && p.querySelector(g.foreign)) break;
      if ((p.innerText || '').length > 4000) break;
      b = p;
    }
    g.block = b;
  }
  const out = [];
  for (const g of groups) {
    const b = g.block, foreign = g.foreign;
    // Поле ввода внутри карточки вопроса с вариантами — служебное поле сайта или «Другое», не вопрос
    // (признак: поле в карточке вопроса, и между вариантами и полем нет текста нового вопроса)
    if (g.kind === 'text' && groups.some(x => {
      if (x.kind === 'text' || !x.block.contains(g.els[0])) return false;
      const f = g.els[0];
      const le = x.els.reduce((p, q) => (p.compareDocumentPosition(q) & Node.DOCUMENT_POSITION_FOLLOWING) ? q : p);
      if (!(le.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
      return !/[\p{L}\p{N}]{2}/u.test(textBetween(lca([le, f]), le, f));
    })) continue;
    const first = g.els.reduce((x, y) => (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_PRECEDING) ? y : x);
    // Текст вопроса — ближайший текст над вариантами: поднимаемся от вариантов, пока он не появится
    // (иначе в вопрос попадают шапка сайта и соседние карточки)
    let text = '';
    // текст без подписей сайта («Вопрос:», «Тип ответа: …», «Введите ответ:»); пусто — сам вопрос на картинке
    const bare = s => clean(s).replace(/(Тип (ответа|вопроса)\s*:|Отвеченный ранее вопрос|Вы можете изменить (ваш|свой) ответ).*$/i, '')
      .replace(/(введите|впишите|запишите|напишите)?\s*(ваш|свой|правильный)?\s*ответ\s*:?\s*$/i, '')
      .replace(/^.*?(вопрос|задание)\s*№?\s*\d+\s*(из|\/)\s*\d+(.{0,40}?(вопрос|задание)\s*:)?/i, '').replace(/^\s*(вопрос|задание)\s*(№?\s*\d+)?\s*[:.]?\s*$/i, '').trim();
    const Q_LABEL = /(вопрос|задание)\s*(№?\s*\d+\s*)?:/i;
    // «1 ответ», «Выберите один вариант ответа» между вопросом и вариантами — подсказка сайта, сам вопрос выше
    const HINT = /^((выберите|отметьте|укажите|можно выбрать|нужно выбрать)\s+)?(только\s+)?(\d{1,2}|один или несколько|один|одно|два|две|три|четыре|несколько|все)?\s*((верн|правильн)\S*\s+)?(вариант\S*\s+)?(ответ(а|ов|ы)?|вариант(а|ов|ы)?)\s*[:.]?$/i;
    let hint = '', climbs = 0;
    if (g.kind === 'order' || g.kind === 'match_drag') {
      // ближайший текст над списком; весь блок — запасной путь (туда попадают реклама и чат сбоку)
      for (let a = lca(g.els).parentElement, k = 0; g.kind === 'order' && a && a !== document.body && k < 6 && !/[\p{L}]{3}/u.test(text); a = a.parentElement, k++) {
        if (foreign && a.querySelector(foreign)) break;
        text = textBefore(a, first);
      }
      if (!/[\p{L}]{3}/u.test(text)) text = textExcept(b, [g.box]).slice(-400);
    } else {
      // таблица «строка: столбец» — текст вопроса над всей таблицей, без шапки со столбцами
      const gridCols = (g.kind === 'single' || g.kind === 'multi') && g.opts.length >= 4
        && g.opts.every(o => /^(.+?)\s*[:—|]\s+(.+)$/.test(o.text || ''))
        ? new Set(g.opts.map(o => /^(.+?)\s*[:—|]\s+(.+)$/.exec(o.text)[2].trim())) : null;
      const strip = s => { let r = s; if (gridCols) for (const c of gridCols) r = r.split(c).join(' '); return r; };
      for (let a = gridCols ? lca(g.els).parentElement : lca(g.els), anchor = gridCols ? lca(g.els) : first;
           a && a !== document.body; a = a.parentElement) {
        if (a !== lca(g.els) && foreign && a.querySelector(foreign)) break;
        // текст ДО первой строки/варианта целиком (подпись строки «Германия» — не текст вопроса)
        if (!gridCols && a === lca(g.els) && a !== first) while (anchor.parentElement && anchor.parentElement !== a) anchor = anchor.parentElement;
        text = textBefore(a, anchor);
        // заголовок столбца таблицы («СЕРВИС», «СИТУАЦИЯ») — ещё не текст вопроса, поднимаемся выше
        const header = g.kind === 'select' && text.length < 40 && text === text.toUpperCase();
        const label = !bare(text) && !Q_LABEL.test(text);
        if (HINT.test(text)) hint = text;
        else if (/[\p{L}\p{N}]{2}/u.test(strip(text)) && !header && !label) break;
        if (hint && ++climbs > 5) break;   // вопрос на картинке: выше только шапка сайта
      }
    }
    if (!text) { text = textBefore(document.body, first); uncut.delete(text); }   // тут вся страница: целиком не нужна
    if (g.custom && !text) continue;
    const q = {type: g.kind, text};
    const cnt = /(?:вопрос|задание|question)\s*№?\s*(\d{1,3})\s*(?:из|of|\/)\s*\d{1,3}/i.exec(document.body.innerText || '');
    q.counter = cnt ? cnt[1] : '';
    if (/^(single|multi|text|select|order)$/.test(g.kind) && b && !bare(text) && Q_LABEL.test(text)) {
      // картинка любого размера (матрица, формула) между подписью «Вопрос:» и вариантами
      // (картинки выше подписи — логотип и шапка сайта: с ними в снимок попадает вся страница)
      let mark = null;
      for (let w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT), n; (n = w.nextNode());)
        if (Q_LABEL.test(n.nodeValue) && (n.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING)) mark = n;
      const pics = [...b.querySelectorAll('img,svg,canvas,math,object,mjx-container,.katex,[style*="background-image"]')].filter(im => {
        if (mark && !(mark.compareDocumentPosition(im) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
        if (!visible(im) || im.closest(SITE_UI) || g.els.some(e => e.contains(im) || im.contains(e))) return false;
        const r = im.getBoundingClientRect();
        return r.width >= 20 && r.height >= 14 && first.getBoundingClientRect().top - r.bottom < 900
          && (im.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING);
      });
      const box = pics.length ? lca([...pics, ...g.els]) : b;
      q.textimg = true;
      q.qimg = tag(box === document.body ? b : box);
      if (pics.length) q.picbox = tag(lca(pics));
      q.picsrc = pics.map(p => (p.currentSrc || p.src || p.outerHTML || '')).map(x => x.length + ':' + x.slice(-60)).join('|').slice(0, 300);
    }
    // картинка в самом вопросе (ребус, схема, график) над вариантами — модели нужен снимок
    if (b && !q.textimg) {
      // Картинка вопроса — по самой картинке, а не по словам в тексте («Правильно ли проградуирован
      // динамометр?» — без слова «рисунок»): крупная, над вариантами и рядом с ними, не логотип/аватар/реклама
      const VISUAL_RE = /ребус|зашифр|рисун|изображ|картин|схем|график|фото|диаграм|чертёж|чертеж|на карте|по карте|портрет|снимк|таблиц[аеуы] (ниже|выше)/i;
      const LOGO_RE = /logo|лого|avatar|icon|sprite|banner|counter|pixel|emoji|smile|flag-|social|share/i;
      const fr = first.getBoundingClientRect();
      const pic = [...b.querySelectorAll('img,svg,canvas,[style*="background-image"]')].find(im => {
        if (!visible(im) || g.els.some(e => e.contains(im)) || im.closest(SITE_UI)) return false;
        if (im.closest('header,nav,footer,[class*=header],[id*=header],[class*=logo],[class*=avatar],[class*=author]')) return false;
        const src = (im.getAttribute('src') || '').replace(/^data:.*/s, '') + ' ' + cls(im) + ' ' + (im.getAttribute('alt') || '');
        if (LOGO_RE.test(src)) return false;
        const r = im.getBoundingClientRect();
        if (!(im.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING)) return false;
        const big = r.width >= 100 && r.height >= 70, near = fr.top - r.bottom < 700;
        // «Найдите определитель матрицы:» — формула картинкой бывает совсем небольшой
        const formula = r.width >= 24 && r.height >= 16 && im.tagName === 'IMG'
          && /матриц|определител|уравнени|выражени|функци|интеграл|предел|производн|формул|вычисл|найдите|решите|:\s*$/i.test(text);
        return ((big || formula) && near) || (VISUAL_RE.test(text) && r.width >= 60 && r.height >= 40);
      });
      const box = pic ? lca([pic, ...g.els]) : null;   // снимок — картинка + варианты, без остальной страницы
      if (pic && box && box !== document.body && box.getBoundingClientRect().height < 3000) {
        q.qimg = tag(box);
        q.qvisual = VISUAL_RE.test(text);   // вопрос именно ПРО картинку (ребус, схема), а не иллюстрация
        const src = pic.tagName === 'IMG' ? (pic.currentSrc || pic.src || '') : '';
        if (/^https?:/i.test(src)) q.qimgsrc = src;
      }
    }
    if (g.kind === 'single' || g.kind === 'multi') {
      if (g.custom && MULTI_RE.test(text)) q.type = 'multi';
      q.custom = !!(g.custom || g.aria);
      // вариант без текста (картинка): «Картинка N», подсказка — title / имя файла картинки
      const imgOf = o => {
        let r = o.el;
        for (let k = 0; k < 3 && r; k++) {
          const im = r.querySelector && r.querySelector('img,svg,[style*="background-image"]');
          if (im) return im;
          const p = r.parentElement;
          if (!p || g.els.some(e => e !== o.el && p.contains(e))) break;
          r = p;
        }
        return null;
      };
      q.options = g.opts.map((o, i) => {
        let t = o.text, hint = '', img = '';
        if (!t) {
          const im = imgOf(o);
          t = (im ? 'Картинка ' : 'Вариант ') + (i + 1);
          if (im) {
            img = im.tagName === 'IMG' ? (im.currentSrc || im.src || '')
              : ((/url\(["']?(.*?)["']?\)/.exec(getComputedStyle(im).backgroundImage || '') || [])[1] || '');
            if (!/^https?:/i.test(img)) img = '';   // data:, blob: — по адресу не найти
          }
          if (im && im.tagName === 'IMG') {
            const f = (im.getAttribute('src') || '').split(/[?#]/)[0].split('/').pop().replace(/\.\w+$/, '');
            hint = clean(im.getAttribute('title')) || (/[a-zа-я]{4}/i.test(f) && !/^[0-9a-f_-]{12,}$/i.test(f) ? f : '');
          }
        }
        return {id: tag(o.el), iid: o.inp ? tag(o.inp) : '', text: t, hint, img,
                sel: o.inp ? o.inp.checked : selCustom(o.el)};
      });
      if (g.opts.some(o => !o.text)) { q.images = true; q.blk = tag(lca(g.els)); }
      q.answered = q.options.some(o => o.sel);
    } else if (g.kind === 'pairs') {
      q.box = tag(g.box);
      q.tag = g.saved ? g.saved.tag : g.lt[0].el.tagName;
      q.left = g.saved ? g.saved.l : g.lt.map(o => o.text);
      q.right = g.saved ? g.saved.r : g.rt.map(o => o.text);
      q.answered = !!(g.saved && g.saved.done);
    } else if (g.kind === 'text') {
      const els = g.fields.map(f => f.el);
      q.fields = g.fields.map(f => f.knob ? ({
        id: tag(f.el), slider: true, knob: true, value: '', label: (els.length > 1 ? rowLabel(f.el, els, [f.el]) : '').slice(0, 80),
      }) : isSlider(f.el) ? ({
        id: tag(f.el), slider: true, value: '',
        min: +(f.el.min || f.el.getAttribute('aria-valuemin') || 0), max: +(f.el.max || f.el.getAttribute('aria-valuemax') || 100),
        step: +(f.el.step || f.el.getAttribute('aria-valuestep') || 1) || 1,
        label: (clean(f.el.getAttribute('aria-label')) || (f.el.labels && f.el.labels[0] ? textOf(f.el.labels[0]) : '')
               || (els.length > 1 ? rowLabel(f.el, els, [f.el]) : '')).slice(0, 80),
      }) : ({
        id: tag(f.el),
        label: clean(f.el.getAttribute('placeholder')) || clean(f.el.getAttribute('aria-label'))
               || (f.el.labels && f.el.labels[0] ? textOf(f.el.labels[0]) : '')
               || (els.length > 1 ? (textBetween(b, els[els.indexOf(f.el) - 1], f.el) || rowLabel(f.el, els, [f.el])) : ''),
        kind: /^(date|month|time|datetime-local)$/.test(f.el.type || '') ? f.el.type : '',
        value: f.el.isContentEditable ? clean(f.el.innerText) : (f.el.value || ''),
        after: textAfterField(b, f.el, els[els.indexOf(f.el) + 1]),
        before: els.length > 1 ? textBetween(b, els[els.indexOf(f.el) - 1], f.el, 400) : '',
      }));
      q.answered = q.fields.every(f => f.value.trim());
    } else if (g.kind === 'select') {
      const els = g.rows.map(r => r.el);
      q.rows = g.rows.map(r => {
        const row = {id: tag(r.el), sid: r.sel ? tag(r.sel) : '', label: els.length > 1 ? rowLabel(r.el, els, [r.el, r.sel].filter(Boolean)) : ''};
        row.before = els.length > 1 ? textBetween(b, els[els.indexOf(r.el) - 1], r.el, 400) : '';
        if (r.sel) {
          row.options = [...r.sel.options].map((o, i) => ({i, text: clean(o.text),
            ph: i === 0 && (o.value === '' || !/[\p{L}\p{N}]/u.test(clean(o.text)) || /выбер|^-+|choose|select/i.test(clean(o.text)))}));
          const cur = row.options[r.sel.selectedIndex];
          row.value = cur ? cur.text : '';
          row.chosen = !!cur && !cur.ph;
        } else { row.options = []; row.value = textOf(r.el); row.chosen = r.el.hasAttribute('data-qa-dd'); }   // метку ставит скрипт после выбора
        return row;
      });
      q.type = q.rows.length > 1 ? 'match' : 'select';
      q.answered = q.rows.every(r => r.chosen);
      // варианты — одни номера/буквы («1», «2», «А»): ищем рядом расшифровку «1) текст», «2. текст»
      const codes = [...new Set(q.rows.flatMap(r => (r.options || []).filter(o => !o.ph).map(o => o.text)))];
      if (codes.length >= 2 && codes.every(c => /^([0-9]{1,2}|[А-ЯЁA-Z])$/i.test(c))) {
        const legend = {};
        for (let a = lca(els), i = 0; a && a !== document.body && i < 7; a = a.parentElement, i++) {
          // «1) текст», «1. текст», «1<tab>текст» одной строкой
          for (const line of (a.innerText || '').split(/\n+/)) {
            const m = /^\s*([0-9]{1,2}|[А-ЯЁA-Z])\s*[).:\-—–\t]\s*(\S.{2,})$/i.exec(line);
            if (m && codes.includes(m[1]) && !legend[m[1]] && /[\p{L}]{3}/u.test(m[2])) legend[m[1]] = clean(m[2]).slice(0, 220);
          }
          // номер и текст в соседних ячейках (onlinetestpad): ячейка «1», рядом — текст
          for (const c of a.querySelectorAll('td,th,div,span,b,strong,p,li')) {
            if (c.closest('select') || c.childElementCount > 1) continue;
            const code = clean(c.textContent).replace(/[).]$/, '');
            if (!codes.includes(code) || legend[code] || !/^([0-9]{1,2}|[А-ЯЁA-Z])$/i.test(code)) continue;
            const p = c.parentElement;
            const sib = c.nextElementSibling || (p && p !== a && p.childElementCount === 1 ? p.nextElementSibling : null);
            const txt = sib ? clean(sib.innerText) : '';
            if (/[\p{L}]{3}/u.test(txt) && !sib.querySelector('select,input')) legend[code] = txt.slice(0, 220);
          }
          if (Object.keys(legend).length >= Math.ceil(codes.length / 2)) break;
        }
        if (Object.keys(legend).length) q.legend = legend;
      }
    } else {
      q.container = tag(g.box);
      // номер места в своём элементе («1» + «M13») меняется при перестановке — это не часть текста
      const posEl = g.items.map((k, i) => [...k.querySelectorAll('*')].find(e => !e.childElementCount && clean(e.textContent).replace(/[.)]$/, '') === String(i + 1)
        && !clean(textBefore(k, e)) && textExcept(k, [e])));
      const numbered = g.kind === 'order' && posEl.every(Boolean);
      q.items = g.items.map((k, i) => {
        const up = arrow(k, UP_RE), down = arrow(k, DOWN_RE);
        const t = textExcept(k, [up, down, numbered ? posEl[i] : null].filter(Boolean))
          .replace(/^[✥☰≡⋮⠿↕⇅\s]+|[✥☰≡⋮⠿↕⇅\s]+$/g, '') || textOf(k);   // значок-ручка — не текст
        return {id: tag(k), text: t, up: up ? tag(up) : '', down: down ? tag(down) : '',
                at: g.kind === 'match_drag' ? g.zones.findIndex(z => z.contains(k)) : -1};
      });
      if (g.kind === 'match_drag') {
        q.zones = g.zones.map((z, i) => {
          if (g.zlabels) return {id: tag(z), text: g.zlabels[i]};
          let t = textExcept(z, [...z.querySelectorAll('*')].filter(dragLike));
          if (!t) t = rowLabel(z, g.zones, [z]);
          return {id: tag(z), text: t};
        });
        q.pool = g.hasPool === false ? '' : q.container;
        q.zroot = tag(lca([g.box, ...g.zones]));
        // «A ⇔ ▢», карточки «E», «F»: вместо букв — их расшифровка из списков на странице
        const code = t => (clean(t).match(/^([A-ZА-ЯЁ]|\d{1,2})(?![\p{L}\d])[^\p{L}\d]*$/u) || [])[1] || '';
        const ic = q.items.map(x => code(x.text)), zc = q.zones.map(x => code(x.text)), need = new Set([...ic, ...zc].filter(Boolean));
        if (ic.every(Boolean)) {
          const root = lca([g.box, ...g.zones]), legend = {}; let firstLeg = null;
          for (let a = root.parentElement, i = 0; a && i < 7 && Object.keys(legend).length < need.size; a = a.parentElement, i++)
            for (const c of a.querySelectorAll('td,th,div,span,b,strong,p,li,label')) {
              if (root.contains(c) || c.childElementCount > 1 || !visible(c)) continue;
              const k = clean(c.textContent).replace(/\s*[).:]$/, '');
              if (!need.has(k) || legend[k]) continue;
              for (let p = c, j = 0; p && p !== a && j < 3; p = p.parentElement, j++) {
                const sib = p.nextElementSibling, t = sib ? clean(sib.innerText) : '';
                if (!t) continue;
                if (/[\p{L}\d]{2}/u.test(t) && t.length < 400) { legend[k] = t; firstLeg = firstLeg || c; }
                break;
              }
            }
          if (ic.every(k => legend[k]) && zc.every(k => !k || legend[k])) {
            q.items.forEach((x, i) => { x.code = x.text; x.text = legend[ic[i]]; });
            q.zones.forEach((x, i) => { if (zc[i]) { x.code = zc[i]; x.text = legend[zc[i]]; } });
            let head = '';
            for (let a = firstLeg.parentElement, i = 0; a && a !== document.body && i < 8 && !/[\p{L}]{3}/u.test(head); a = a.parentElement, i++)
              head = clean(whole(textBefore(a, firstLeg))).replace(/\s*Тип (ответа|вопроса)\s*:\s*(\S+\s*){0,3}$/i, '');   // подпись сайта — не вопрос
            const task = clean(head).replace(/^Вопрос\s*:\s*/i, '');
            q.text = 'Сопоставьте: ' + task.slice(-300);
            if (task.length > 300) uncut.set(q.text, 'Сопоставьте: ' + task);
          } else if (zc.every(Boolean)) {
            // хотя бы часть текстов — формулы картинками: оставляем буквы и показываем модели снимок
            q.text = 'Сопоставьте буквы (что они значат — на снимке)' + ([...need].filter(k => legend[k]).map(k => ' ' + k + ' — ' + legend[k]).join(';')).slice(0, 700);
            q.qimg = tag(b); q.codesimg = true;
          }
        }
        if (g.zones.length && q.zones.every(z => !z.text)) {
          // слова тащат в пропуски внутри текста: нумеруем их и показываем модели текст с номерами
          q.zones.forEach((z, i) => { z.text = 'Пропуск ' + (i + 1); });
          q.gaps = true;
          const w = document.createTreeWalker(b, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT), parts = [], done = new Set(); let n;
          while ((n = w.nextNode())) {
            const zi = g.zones.findIndex(z => z.contains(n));
            if (zi >= 0) { if (!done.has(zi)) { done.add(zi); parts.push('[Пропуск ' + (zi + 1) + ']'); } continue; }
            if (n.nodeType !== 3 || g.box.contains(n) || !shown(n.parentElement) || n.parentElement.closest('button,script,style,option')) continue;
            const t = clean(n.nodeValue); if (t) parts.push(t);
          }
          const full = clean(parts.join(' '));
          q.text = full.slice(-900);
          uncut.set(q.text, full);   // модели нужны все пропуски, и первые тоже
        }
      }
      q.answered = false;
    }
    q.fulltext = uncut.get(q.text) || '';
    out.push(q);
  }

  // Кнопки «Далее» и финальные
  const inConsent = el => {
    for (let a = el, i = 0; a && i < 8; i++, a = a.parentElement) {
      const s = (a.id || '') + ' ' + (typeof a.className === 'string' ? a.className : '');
      if (/cookie|consent|gdpr|\bcmp\b|privacy|fc-dialog/i.test(s)) return true;
      if (i > 0) {
        if (a.querySelector('input[type=radio],input[type=checkbox],select,textarea')) break;   // дошли до самого теста
        const pos = getComputedStyle(a).position, tx = a.innerText || '';
        if ((pos === 'fixed' || pos === 'sticky') && tx.length < 800
            && /cookie|куки|персональн\S* данн|политик\S* конфиденциальн/i.test(tx)) return true;
      }
    }
    return false;
  };
  const OTHER_TEST_RE = /^(следующ|нов)\S*\s+(тест|стать|виктор|новост|опрос)/i;   // ссылка на другую страницу сайта
  const navs = [], finals = [];
  for (const el of document.querySelectorAll('button,[role=button],input[type=submit],input[type=button],a,div,span')) {
    if (inTaken(el) || !visible(el)) continue;
    const isBtn = /^(BUTTON|INPUT|A)$/.test(el.tagName) || el.getAttribute('role') === 'button';
    if (!isBtn && !(pointer(el) && !(el.parentElement && pointer(el.parentElement)))) continue;
    const t = clean(el.innerText || el.value);
    if (!t || t.length > 40) continue;
    if (el.closest('[class*=comment],[id*=comment]')) continue;   // «Отправить» под полем для комментария
    if (el.closest('a[href]') && OTHER_TEST_RE.test(t)) continue;
    if (inConsent(el)) continue;   // «Принять» в баннере cookie — не кнопка теста
    const kind = ANSWER_BTN_RE.test(t) ? 'nav' : FINAL_RE.test(t) ? 'final' : NAV_RE.test(t) ? 'nav' : null;
    if (!kind || [...navs, ...finals].some(x => x.el.contains(el) || el.contains(x.el))) continue;
    (kind === 'nav' ? navs : finals).push({el, text: t});
  }
  const btn = x => ({id: tag(x.el), text: x.text, disabled: !!x.el.disabled || x.el.getAttribute('aria-disabled') === 'true'});
  const cm = /(?:вопрос|задание|question)\s*№?\s*(\d{1,3})\s*(?:из|of|\/)\s*\d{1,3}/i.exec(document.body.innerText || '');
  // «Отвеченный ранее вопрос» — сайт сам говорит, что ответ уже есть
  const old = /отвеченный ранее вопрос/i.test(document.body.innerText || '');
  // Где идёт тест: блок вопросов и всё, во что он вложен. Сам вопрос сайт потом уберёт, а внешние блоки останутся,
  // и итог обычно появится в них. Запоминаем один раз: на странице результата «вопросом» может показаться чужой блок
  const oldArea = window.__qaTestArea || [];
  if (groups.length && !oldArea.some(e => e.isConnected && e !== document.body)) {
    const chain = [];
    for (let a = lca(groups.flatMap(g => g.els)); a && a !== document.documentElement; a = a.parentElement) chain.push(a);
    window.__qaTestArea = chain;
  }
  return {questions: out, nav: navs.map(btn), final: finals.map(btn), counter: cm && !old ? cm[1] : '',
          menu: menuEls.map(e => ({id: tag(e), text: textOf(e), current: isOpened(e), disabled: !!e.disabled}))};
}
"""

# Закрывает всплывающие окна (cookie, подписка, реклама, «Разрешить уведомления»), если они
# не часть теста. Возвращает тексты нажатых кнопок.
_CLOSE_POPUPS_JS = r"""
() => {
  const DECLINE = /^(отклонить|отказаться|только необходимые|только обязательные|нет,? спасибо|не сейчас|позже|не разрешать|закрыть|скрыть|(закрыть|скрыть|пропустить) рекламу|close|decline|reject|no,? thanks|not now|later|dismiss|×|✕|✖|x)$/i;
  const ACCEPT = /^(понятно|хорошо|ок|ok|принять|согласен|согласна|принимаю|accept|got it|i agree|agree|разрешить все cookie)$/i;
  const vis = el => { const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  const W = innerWidth, H = innerHeight, done = [];
  const overlays = [...document.querySelectorAll('body *')].filter(el => {
    const s = getComputedStyle(el);
    if (s.position !== 'fixed' && s.position !== 'sticky' && !(s.position === 'absolute' && +s.zIndex >= 100)) return false;
    if (!vis(el) || el.closest('[data-qa-g]')) return false;
    const r = el.getBoundingClientRect(), t = (el.innerText || '');
    const big = r.width * r.height > W * H * 0.15;
    return big || /cookie|куки|файлы cookie|уведомлени|подпис|реклам|advert/i.test(t + ' ' + (el.className || ''));
  }).filter((el, _, all) => !all.some(o => o !== el && o.contains(el)));
  for (const ov of overlays) {
    // окно самого теста (вопрос, варианты, «Вы уверены?») не трогаем
    if (ov.querySelector('input[type=radio],input[type=checkbox],select,textarea,[role=radio],[role=option],[data-qa-g]')) continue;
    if (/вопрос|question|\d+\s*(из|\/)\s*\d+|заверш|результат/i.test(ov.innerText || '')) continue;
    const btns = [...ov.querySelectorAll('button,[role=button],a,span,div,i,svg')].filter(vis);
    const label = b => ((b.innerText || '').trim() || b.getAttribute('aria-label') || b.getAttribute('title') || '').trim();
    // «X» бывает и логотипом соцсети X (Twitter) в кнопках «поделиться» — такие и любые ссылки наружу не трогаем
    const SOCIAL = /share|social|twitter|x\.com|vk\.com|vkontakte|telegram|t\.me|facebook|whatsapp|ok\.ru|odnoklassniki|viber|pinterest|linkedin|поделит/i;
    const safe = b => {
      let e = b;
      for (let i = 0; e && i < 5; i++, e = e.parentElement) {
        const attrs = [e.getAttribute('class'), e.getAttribute('aria-label'), e.getAttribute('title'),
                       e.getAttribute('href'), e.getAttribute('data-network'), e.getAttribute('data-share')].join(' ');
        if (SOCIAL.test(attrs)) return false;
      }
      const a = b.closest('a[href]');
      if (a) {
        const h = a.getAttribute('href') || '';
        if (!/^(#|javascript:)/i.test(h)) return false;     // ссылка ведёт на страницу — это не «закрыть»
      }
      if (b.closest('[target=_blank]')) return false;
      return true;
    };
    // одиночная буква «x» — крестик, только если это кнопка в верхнем правом углу окна
    const corner = b => { const r = b.getBoundingClientRect(), o = ov.getBoundingClientRect();
      return r.top - o.top < 80 && o.right - r.right < 80 && r.width < 60 && r.height < 60; };
    const ok = b => safe(b) && (!/^x$/i.test(label(b)) || corner(b));
    const pick = btns.find(b => DECLINE.test(label(b)) && ok(b))
      || btns.find(b => /(^|[\s_-])(close|dismiss|modal-close|popup-close)([\s_-]|$)/i.test(b.getAttribute('class') || '') && safe(b))
      || btns.find(b => ACCEPT.test(label(b)) && safe(b));
    if (pick) { pick.click(); done.push(label(pick) || 'закрыть'); }
  }
  return done;
}
"""

# Прокрутка вниз: следующий вопрос на некоторых сайтах появляется, только когда до него долистали
_SCROLL_DOWN_JS = r"""
() => {
  // листаем прокручиваемые блоки ВНУТРИ фрейма теста; документ фрейма — только если таких нет
  let moved = 0;
  for (const el of document.querySelectorAll('div,section,main,form')) {
    const s = getComputedStyle(el);
    if (!/(auto|scroll)/.test(s.overflowY) || el.scrollHeight - el.clientHeight < 40) continue;
    const before = el.scrollTop; el.scrollTop = before + Math.round(el.clientHeight * 0.8);
    moved += el.scrollTop - before;
  }
  if (!moved) { const b = scrollY; window.scrollBy(0, Math.round(innerHeight * 0.8)); moved = scrollY - b; }
  return moved;
}
"""

# Индикатор прогресса «3 из 15», «Вопрос 3/15», «Чертёж 3/5» → [текущий, всего] (максимум по странице)
_PROGRESS_JS = r"""
() => {
  const t = document.body ? document.body.innerText : '';
  const re = /(вопрос|задани[ея]|чертёж|чертеж|шаг|страниц[аы]|question|step|page)?\s*(\d{1,3})\s*(из|of|\/)\s*(\d{1,3})(?!\d)/gi;
  let m, best = null;
  while ((m = re.exec(t))) {
    const before = t.slice(Math.max(0, m.index - 4), m.index);
    const a = +m[2], b = +m[4];
    if (b < 3 || b > 300 || a < 1 || a > b) continue;
    if (/(^|\s)на\s*$/i.test(before)) continue;           // «Оценить на 1 из 10»
    // «Результат: 4 из 6 баллов», «Правильных ответов: 4 из 6» — это итог, а не номер вопроса
    if (/^\s*(балл|очк|правильн|верн)/i.test(t.slice(m.index + m[0].length, m.index + m[0].length + 12))) continue;
    if (/(результат|балл\S*|верн\S*|ответов|набрали)\s*:?\s*$/i.test(t.slice(Math.max(0, m.index - 24), m.index))) continue;
    if (!m[1] && m[3] === '/' && !/\s\/\s/.test(m[0])) continue;  // «2/3» без слова — может быть дробь
    if (!best || b > best[1] || (b === best[1] && a > best[0])) best = [a, b];
  }
  return best;
}
"""

# Кнопки перехода с необычным текстом («Проверить пересечение», «К чертежу 2»), например в карточке
# разбора между частями теста. Без финальных, «начать заново», «поделиться» и т.п.
_CONTINUE_JS = r"""
() => {
  const BAD = /узнать|изменить|пропустить|предыдущ|skip|previous|change answer|^(далее|дальше|вперед|вперёд|ответить|next)|результат|итог|отправ|заверш|законч|finish|submit|заново|ещё раз|еще раз|повтор|restart|again|назад|back|поделит|скопир|ссылк|шаблон|оцен|войти|вход|регистр|подпис|скачать|печат|share|copy|login|сделано на|webask|cookie|меню|закрыть|скрыть|начать|пройти тест|(похож|друг|ещё|еще|больше|все)\S*\s+(\S+\s+)?(тест|виктор|опрос)/i;
  const SITE = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[class*=share],[class*=social],[class*=comment]';
  const vis = el => { const r = el.getBoundingClientRect(); if (r.width < 20 || r.height < 12) return false;
    const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.05; };
  document.querySelectorAll('[data-qa-c]').forEach(e => e.removeAttribute('data-qa-c'));
  const out = []; let i = 0;
  for (const el of document.querySelectorAll('button,[role=button],input[type=button],input[type=submit]')) {
    if (!vis(el) || el.disabled || el.closest(SITE) || el.closest('[data-qa-g]')) continue;
    const t = ((el.innerText || el.value || '') + '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 50 || !/[\p{L}]{3}/u.test(t) || BAD.test(t)) continue;
    if (out.some(o => o.el.contains(el) || el.contains(o.el))) continue;
    el.setAttribute('data-qa-c', 'c' + i); out.push({el, id: 'c' + (i++), text: t.replace(/\s*enter$/i, '')});
  }
  return out.map(o => ({id: o.id, text: o.text}));
}
"""

# Последний вариант вопроса ниже экрана — долистать до него (вдруг ниже есть ещё варианты)
_REVEAL_JS = r"""
(id) => {
  const e = document.querySelector('[data-qa="' + id + '"]');
  if (!e) return false;
  const r = e.getBoundingClientRect();
  if (r.bottom <= innerHeight && r.top >= 0) return false;
  e.scrollIntoView({block: 'nearest'});
  return true;
}
"""

# Номера-метки на вариантах для снимка (on=true) и их удаление (on=false)
_BADGES_JS = r"""
([ids, on]) => {
  document.querySelectorAll('.qa-badge').forEach(b => b.remove());
  if (!on) return 0;
  ids.forEach((id, i) => {
    const e = document.querySelector('[data-qa="' + id + '"]');
    if (!e) return;
    const r = e.getBoundingClientRect(), b = document.createElement('div');
    b.className = 'qa-badge'; b.textContent = String(i + 1);
    Object.assign(b.style, {position: 'absolute', left: (r.left + scrollX - 6) + 'px', top: (r.top + scrollY - 6) + 'px',
      background: '#d00', color: '#fff', font: 'bold 18px sans-serif', padding: '1px 7px', borderRadius: '12px',
      zIndex: 2147483647, pointerEvents: 'none'});
    document.body.appendChild(b);
  });
  return ids.length;
}
"""

# Фреймы рекламы и счётчиков — тестов там не бывает, разбирать их незачем (это самое медленное)
_AD_FRAME_RE = re.compile(
    r"doubleclick|googlesyndication|googleads|adservice|adfox|adriver|an\.yandex|yandex\.\w+/(ads|an|metrika)|"
    r"mc\.yandex|criteo|adnxs|smartadserver|tns-counter|top-fwz|rtb|/ads?/|/adv/|banner|recaptcha|"
    r"vk\.com/(widget|rtrg)|ok\.ru/(dk|widget)|facebook\.com/plugins|youtube\.com/embed|player\.", re.I)

_OPTION_STATE_JS = r"""
(ids) => {
""" + _STYLE_DIFFERS_JS + r"""
  return ids.map(id => {
    const e = id && document.querySelector('[data-qa="' + id + '"]');
    if (!e) return null;
    if (e.matches('input[type=radio],input[type=checkbox]')) return e.checked;
    const c = e.getAttribute('class') || '';
    return e.getAttribute('aria-checked') === 'true' || e.getAttribute('aria-selected') === 'true'
      || e.getAttribute('aria-pressed') === 'true' || /(^|[\s_-])(active|selected|checked|chosen|picked|sel|marked|highlighted|highlight|hilite|correct|incorrect|wrong|right|success|error|danger|fail|failed)([\s_-]|$)/i.test(c)
      || !!e.querySelector('input:checked') || styleDiffers(e);
  });
}
"""

# Пары кликами. Страница перерисовывает кнопки после каждого клика и дописывает к ним номера («Лапласа1»),
# поэтому элемент каждый раз ищем заново по исходному тексту. mode: find — найти и пометить, mark — запомнить пары
_PAIRS_JS = r"""
([boxId, tagName, left, right, mode, side, i, newId]) => {
  const root = document.querySelector('[data-qa="' + boxId + '"]') || document.body;
  const norm = s => (s || '').replace(/[\s\u2061-\u2064]+/g, '');
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  const bare = e => { const c = e.cloneNode(true); return norm(c.textContent); };
  const flat = s => norm(s).replace(/[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ⁺⁻₀-₉]/g, c => ({'ⁿ':'n','⁺':'+','⁻':'−'}[c] || String('⁰¹²³⁴⁵⁶⁷⁸⁹'.indexOf(c) >= 0 ? '⁰¹²³⁴⁵⁶⁷⁸⁹'.indexOf(c) : '₀₁₂₃₄₅₆₇₈₉'.indexOf(c)))).replace(/[\^_()]/g, '');
  const all = [...root.querySelectorAll(tagName)].filter(vis);
  const find = (list, k, last) => {
    const want = flat(list[k]), others = [...left, ...right].map(flat).filter(t => t !== want);
    const fit = e => { const t = flat(bare(e)); if (t === want) return 2;
      return !others.includes(t) && t.includes(want) && t.length <= want.length + 4 ? 1 : 0; };
    const best = Math.max(0, ...all.map(fit)); if (!best) return null;
    const hits = all.filter(e => fit(e) === best);
    return last ? hits[hits.length - 1] : hits[0];
  };
  if (mode === 'find') {
    const e = side === 'l' ? find(left, i, false) : find(right, i, true);
    if (!e) return null;
    e.setAttribute('data-qa', newId);
    return newId;
  }
  if (mode === 'state') { const c = document.body.cloneNode(true);
    c.querySelectorAll('*').forEach(e => [...e.attributes].forEach(a => { if (a.name.startsWith('data-qa')) e.removeAttribute(a.name); }));
    return c.innerHTML; }
  const els = [...left.map((_, k) => find(left, k, false)), ...right.map((_, k) => find(right, k, true))].filter(Boolean);
  let a = els[0]; while (a && !els.every(e => a.contains(e))) a = a.parentElement;
  if (a && a !== document.body) a.setAttribute('data-qa-pairs', JSON.stringify({l: left, r: right, tag: tagName, done: mode === 'done'}));
  return true;
}
"""

# Перетаскивание в места: после каждого броска страница может нарисовать всё заново — ищем карточку по тексту,
# а место по номеру среди мест. Возвращает [id карточки, id места, карточка уже на месте?]
_DRAG_FIND_JS = r"""
([rootId, text, zi, total, prefix, ZSEL]) => {
  const root = document.querySelector('[data-qa="' + rootId + '"]'); if (!root) return null;
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  if (window.__qaSlotSel) ZSEL += ',' + window.__qaSlotSel;
  let zs = [...root.querySelectorAll(ZSEL)].filter(vis); zs = zs.filter(z => !zs.some(o => o !== z && z.contains(o)));
  if (zs.length !== total) {
    const by = {};
    for (const z of zs) { const r = z.getBoundingClientRect(), k = Math.round(r.width / 4) + 'x' + Math.round(r.height / 4); (by[k] = by[k] || []).push(z); }
    zs = Object.values(by).find(l => l.length === total) || [];
    if (!zs.length) return null;
  }
  const z = zs[zi], same = [...root.querySelectorAll('*')].filter(e => vis(e) && !zs.includes(e) && norm(e.innerText) === norm(text));
  const it = same[same.length - 1];
  if (!it) return norm(z.innerText).includes(norm(text)) ? ['', '', true] : null;
  it.setAttribute('data-qa', prefix + 'i'); z.setAttribute('data-qa', prefix + 'z');
  return [prefix + 'i', prefix + 'z', z.contains(it)];
}
"""
_ZONE_SEL = ("[class*=drop],[class*=slot],[class*=zone],[class*=basket],[class*=bucket],"
             "[data-drop],[data-droppable]")   # то же, что ZONE_SEL в разборе страницы

_READ_ORDER_JS = r"""
(id) => {
  const box = document.querySelector('[data-qa="' + id + '"]');
  if (!box) return null;
  return [...box.children].filter(k => k.getBoundingClientRect().height > 1 && !/sortable-(ghost|chosen|drag)/.test(k.className || ''))
    .map(k => k.getAttribute('data-qa') || '');
}
"""

_IN_ZONE_JS = r"""
([itemId, zoneId, itemText]) => {
  const z = document.querySelector('[data-qa="' + zoneId + '"]');
  const it = document.querySelector('[data-qa="' + itemId + '"]');
  if (!z) return false;
  if (it && z.contains(it)) return true;
  return (z.innerText || '').replace(/\s+/g, ' ').includes(itemText);
}
"""

# Куда вернуть карточку, когда все они лежат на местах: пустая рамка рядом с местами. Возвращает метку или null
_EMPTY_POOL_JS = r"""
([placeIds, newId]) => {
  const get = id => document.querySelector('[data-qa="' + id + '"]'), places = placeIds.map(get).filter(Boolean);
  if (!places.length) return null;
  const size = e => e.getBoundingClientRect(), one = size(places[0]);
  let a = places[0];
  while (a && !places.every(p => a.contains(p))) a = a.parentElement;
  for (let i = 0; a && i < 4; a = a.parentElement, i++) {
    const fit = [...a.querySelectorAll('div,ul,ol,section,td,p')].filter(e => !(e.innerText || '').trim() && !e.querySelector('img,svg,input,button')
      && !places.some(p => p.contains(e) || e.contains(p)) && size(e).width >= one.width * 0.8 && size(e).height >= 12);
    // родная рамка карточек обычно названа по-своему, а отступы — просто пустые блоки без класса
    fit.sort((x, y) => !!y.className - !!x.className || (x.contains(y) ? 1 : y.contains(x) ? -1 : 0));
    if (fit.length) { fit[0].setAttribute('data-qa', newId); return newId; }
  }
  return null;
}
"""

_DESCRIBE_JS = r"""
(ids) => ids.map(id => {
  const parts = [];
  for (let e = document.querySelector('[data-qa="' + id + '"]'), i = 0; e && i < 3; e = e.parentElement, i++)
    parts.push('<' + e.tagName.toLowerCase() + [...e.attributes].filter(a => !a.name.startsWith('data-qa')).map(a => ' ' + a.name + '="' + a.value.slice(0, 80) + '"').join('') + '>');
  return parts.join(' в ');
})
"""

_HTML5_DRAG_JS = r"""
([s, d, up]) => {
  const a = document.querySelector('[data-qa="' + s + '"]'), b = document.querySelector('[data-qa="' + d + '"]');
  if (!a || !b) return false;
  const dt = new DataTransfer();
  const r = b.getBoundingClientRect();
  const x = r.left + r.width / 2, y = r.top + r.height * (up ? 0.25 : 0.75);
  const fire = (el, type) => el.dispatchEvent(new DragEvent(type, {bubbles: true, cancelable: true, dataTransfer: dt, clientX: x, clientY: y}));
  fire(a, 'dragstart'); fire(b, 'dragenter'); fire(b, 'dragover'); fire(b, 'drop'); fire(a, 'dragend');
  return true;
}
"""

# Пункты открытого самодельного списка: mark — запомнить, что видно ДО открытия; list — новые пункты.
# fieldId — поле, по которому нажали: вместе со списком могла всплыть реклама, её отличаем по месту на странице
_POPUP_JS = r"""
([mode, prefix, fieldId]) => {
  const sel = '[role=option],[role=menuitem],[role=menuitemradio],.select2-results__option,[class*="option"],.dropdown-item,li';
  const out = [];
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  // что было видно ДО открытия списка: всё новое — его пункты, как бы они ни назывались
  if (mode === 'mark') { window.__qaSeen = new WeakSet(); for (const e of document.body.querySelectorAll('*')) if (seen(e)) window.__qaSeen.add(e); }
  if (mode === 'search') { const a = document.activeElement;
    const f = a && a.matches('input') && window.__qaSeen && !window.__qaSeen.has(a) ? a
      : [...document.querySelectorAll('input:not([type]),input[type=text],input[type=search]')].find(e => window.__qaSeen && !window.__qaSeen.has(e) && seen(e));
    if (!f) return []; f.setAttribute('data-qa', prefix + 'find'); return [{id: prefix + 'find', text: ''}]; }
  // Ссылка на чужой сайт — точно не пункт списка. Пункты-ссылки своего сайта («#») остаются
  const toOtherSite = e => { const a = e.closest('a[href]');
    return !!a && /^https?:$/.test(a.protocol) && a.hostname.replace(/^www\./, '') !== location.hostname.replace(/^www\./, ''); };
  // Верхний из новых блоков, в котором лежит пункт: само меню списка или всё окно рекламы
  const rootOf = e => { while (e.parentElement && e.parentElement !== document.body && !window.__qaSeen.has(e.parentElement)) e = e.parentElement; return e; };
  const isCover = e => { const r = e.getBoundingClientRect();
    return getComputedStyle(e).position === 'fixed' && r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9; };
  // Отсеянное запоминаем для лога: по нему видно, почему пункта не хватает
  const withoutAds = all => {
    const kept = onlyItems(all);
    window.__qaAds = [...new Set(all.filter(e => !kept.includes(e)).map(e => (e.innerText || '').replace(/\s+/g, ' ').trim()))].filter(Boolean).slice(0, 10);
    return kept;
  };
  const onlyItems = all => {
    const els = all.filter(e => !toOtherSite(e) && ![...e.querySelectorAll('a[href]')].some(toOtherSite));
    const field = fieldId && document.querySelector('[data-qa="' + fieldId + '"]');
    const roots = [...new Set(els.map(rootOf))];
    if (!field || roots.length < 2) return els;
    // меню стоит в коде рядом с полем или в конце страницы, как и реклама; но реклама накрывает весь экран
    const steps = root => { let n = 0; for (let e = field; e && !e.contains(root.parentElement); e = e.parentElement) n++; return n; };
    const best = roots.reduce((a, b) => (steps(b) - steps(a) || isCover(b) - isCover(a)) < 0 ? b : a);
    const own = roots.filter(root => root.parentElement === best.parentElement && isCover(root) === isCover(best));
    return els.filter(e => own.includes(rootOf(e)));
  };
  let items = [...document.querySelectorAll(sel)];
  if (mode === 'list' && window.__qaSeen)
    items = withoutAds(items.filter(e => seen(e) && !e.hasAttribute('data-qa-pre') && !e.querySelector(sel) && (e.innerText || '').trim()));
  for (const el of items) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || s.display === 'none') continue;
    if (mode === 'mark') { el.setAttribute('data-qa-pre', '1'); continue; }
    if (el.hasAttribute('data-qa-pre') || el.querySelector(sel)) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 200) continue;
    let id = el.getAttribute('data-qa');
    if (!id) { id = prefix + out.length; el.setAttribute('data-qa', id); }
    out.push({id, text: t});
  }
  if (mode === 'mark') return [];
  document.querySelectorAll('[data-qa-pre]').forEach(e => e.removeAttribute('data-qa-pre'));
  if (!out.length && window.__qaSeen) {
    const fresh = withoutAds([...document.body.querySelectorAll('*')].filter(e => !window.__qaSeen.has(e) && seen(e)
      && getComputedStyle(e).cursor === 'pointer' && !/^(INPUT|SVG|PATH|IMG)$/i.test(e.tagName)));
    for (const el of fresh) {
      if (fresh.some(x => x !== el && el.contains(x))) continue;
      const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!t || t.length > 200) continue;
      const id = prefix + 'n' + out.length; el.setAttribute('data-qa', id); out.push({id, text: t});
    }
  }
  return out;
}
"""

# Раскрывает «Справка ▸» внутри теста, но не в меню и подвале сайта
_OPEN_DETAILS_JS = r"""
() => {
  const areas = ['main', 'form', '[class*=quiz]', '[class*=test]', '[class*=question]'];
  document.querySelectorAll(areas.map(a => a + ' details:not([open])').join(','))
    .forEach(d => { if (!d.closest('header,nav,footer,aside')) d.open = true; });
  return true;
}
"""

# Есть ли на экране (и чуть ниже) картинки, которые ещё не догрузились
_IMAGES_LOADING_JS = r"""
() => [...document.images].some(i => !i.complete && i.loading !== 'lazy' && i.getAttribute('src')
  && i.getBoundingClientRect().top < innerHeight * 1.5 && getComputedStyle(i).display !== 'none')
"""

_ANY_VISIBLE_JS = r"""
(ids) => ids.some(id => { const e = document.querySelector('[data-qa="' + id + '"]');
  return !!e && e.getBoundingClientRect().height > 1 && getComputedStyle(e).visibility !== 'hidden'; })
"""

# Текст страницы ВМЕСТЕ с веб-компонентами (shadow DOM): onlinetestpad рисует итог в <otp-test-result>,
# и обычный body.innerText его не содержит — видно только меню и подвал сайта.
# Тексты блоков, в которых шёл тест, от внутреннего к внешнему: в какой из них сайт выведет итог, заранее не известно
_TEST_AREA_JS = """(limit) => {
  const texts = [];
  for (const e of window.__qaTestArea || []) {
    if (!e.isConnected || e === document.body) continue;
    const t = (e.innerText || '').replace(/\\u00ad/g, '').slice(0, limit);
    if (t && t !== texts[texts.length - 1]) texts.push(t);
  }
  return texts;
}"""
_DEEP_TEXT_JS = """(limit) => {
  let t = document.body ? (document.body.innerText || '') : '';
  // ссылка на другой тест «Попробуйте назвать 100% этих сериалов» — не балл
  for (const a of document.querySelectorAll('a[href]')) {
    const name = (a.innerText || '').trim();
    if (/\\d/.test(name) && name.split(/\\s+/).length >= 4 && !/^(#|javascript:)/i.test(a.getAttribute('href'))) t = t.split(name).join('');
  }
  const walk = (root, depth) => {
    if (depth > 4) return;
    for (const e of root.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      for (const c of e.shadowRoot.children)
        if (c.tagName !== 'STYLE' && c.tagName !== 'SCRIPT') t += '\\n' + (c.innerText || c.textContent || '');
      walk(e.shadowRoot, depth + 1);
    }
  };
  try { walk(document, 0); } catch (e) {}
  return t.replace(/\\u00ad/g, '').slice(0, limit);
}"""
# То же, но весь текст веб-компонентов, включая скрытые вкладки («Показать мои ответы» с «Баллов: 1 из 1»):
# процент итога сайт может рисовать картинкой, а разбор по вопросам лежит в скрытой вкладке.
_DEEP_ALLTEXT_JS = """(limit) => {
  let t = '';
  const walk = (root, depth) => {
    if (depth > 4) return;
    for (const e of root.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      const w = document.createTreeWalker(e.shadowRoot, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = w.nextNode())) {
        const p = n.parentElement;
        if (p && (p.tagName === 'STYLE' || p.tagName === 'SCRIPT')) continue;
        const s = n.textContent.trim();
        if (s) t += s + '\\n';
      }
      walk(e.shadowRoot, depth + 1);
    }
  };
  try { walk(document, 0); } catch (e) {}
  return t.replace(/\\u00ad/g, '').slice(0, limit);
}"""
