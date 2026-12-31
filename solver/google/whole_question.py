"""Полный текст вопроса для Google. Общее чтение страницы бережёт контекст локальной модели: длинный текст обрезает
с начала, а подписи сайта («Вопрос 9 из 16», «Тип ответа») иногда оставляет вместо самого задания."""
import logging
import re
from dataclasses import replace

from ..page_js import FORMULA_ALT_JS
from ..questions import Question, QuestionType
from ..text import _norm

# Поднимается от полей ответа вверх и на каждом уровне отдаёт строки текста до последнего поля.
# Места ответа отмечены: [Пропуск 1]. inline — все места стоят внутри одного абзаца, то есть это пропуски в тексте.
_LEVELS_JS = r"""([ids, gapIds, rowIds]) => {
""" + FORMULA_ALT_JS + r"""
  const get = id => id && document.querySelector('[data-qa="' + id + '"]');
  const own = ids.map(get).filter(Boolean), gaps = gapIds.map(get);
  if (!own.length || gaps.some(g => !g)) return null;
  const SKIP = 'script,style,noscript,template,button,select,textarea,header,nav,footer,aside,[role=navigation],[role=banner],[role=button]';
  const MATH = 'math,.katex,mjx-container,.MathJax,sup,sub';   // формулы умеет собирать только общее чтение
  const before = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  const isBlock = e => !/^(inline|contents|ruby)/.test(getComputedStyle(e).display);
  const blockOf = e => { let b = e.parentElement; while (b && !isBlock(b)) b = b.parentElement; return b; };
  const words = e => { const c = e.cloneNode(true); c.querySelectorAll('select,button,script,style').forEach(x => x.remove()); return c.textContent; };
  own.sort((a, b) => before(a, b) ? -1 : 1);
  const last = own[own.length - 1], home = gaps.length ? blockOf(gaps[0]) : null;
  const inline = gaps.length > 1 && !!home && !/^(TD|TH|TR|LI)$/.test(home.tagName)
    && gaps.every(g => blockOf(g) === home) && /\p{L}{2}/u.test(words(home));
  const end = inline ? home : null;
  // строка с полем — не задание: её подпись идёт в запрос отдельно
  const rows = rowIds.map(get).filter(Boolean);
  const boxes = inline || rows.length < 2 ? [] : rows.map(row => {
    let box = row;
    while (box.parentElement && !rows.some(r => r !== row && box.parentElement.contains(r))) box = box.parentElement;
    return box;
  });
  const strangers = [...document.querySelectorAll('[data-qa-g]')]
    .filter(e => !own.some(o => o.contains(e) || e.contains(o) || o.getAttribute('data-qa-g') === e.getAttribute('data-qa-g')));
  const read = root => {
    const lines = [''];
    const walk = node => {
      if (node.nodeType === 3) { lines[lines.length - 1] += node.data.replace(/\u00ad/g, '').replace(/\s+/g, ' '); return true; }
      if (node.nodeType !== 1) return true;
      if (formulaAlt(node)) { lines[lines.length - 1] += ' ' + formulaAlt(node) + ' '; return true; }
      const gap = gaps.indexOf(node);
      if (gap >= 0 && !boxes.length) { lines[lines.length - 1] += ' [Пропуск ' + (gap + 1) + '] '; return !!end || node !== last; }
      if (boxes.includes(node)) return !node.contains(last);
      if (own.includes(node)) return !!end || node !== last;
      if (node.matches(SKIP)) return true;
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden') return true;
      const block = isBlock(node) || node.tagName === 'BR';
      if (block) lines.push('');
      for (const child of node.childNodes) if (!walk(child)) return false;
      if (block) lines.push('');
      return node !== end;
    };
    walk(root);
    return lines.map(l => l.replace(/\s+/g, ' ').trim()).filter(Boolean);
  };
  const levels = [];
  let root = own[0].parentElement;
  while (root && !own.every(o => root.contains(o))) root = root.parentElement;
  for (let k = 0; root && k < 9; k++, root = root.parentElement) {
    if (strangers.some(s => root.contains(s)) || (root.innerText || '').length > 20000) break;
    if (root.querySelector(MATH)) break;
    levels.push(read(root));
    if (root === document.body) break;
  }
  // строки с полями целиком, место поля — ___
  const lines = boxes.map((box, i) => {
    const parts = [], walker = document.createTreeWalker(box, NodeFilter.SHOW_ALL);
    for (let n = walker.currentNode; n; n = walker.nextNode()) {
      if (n === rows[i]) parts.push(' ___ ');
      else if (n.nodeType === 3 && !rows[i].contains(n) && !n.parentElement.closest(SKIP) && n.parentElement.getClientRects().length) parts.push(n.data);
    }
    return box.querySelector(MATH) ? '' : parts.join('').replace(/\u00ad/g, '').replace(/\s+/g, ' ').trim();
  });
  return {levels, inline, lines};
}"""

_GAP_RE = re.compile(r"\[Пропуск \d+\]")
_COUNTER_RE = re.compile(r"^(?:.*\s)?(?:вопрос|задание)\s*№?\s*\d+\s*(?:из|/)\s*\d+\s*", re.I)
_LABEL_RE = re.compile(r"^(?:вопрос|задание)\s*:\s*", re.I)
_SERVICE_RE = re.compile(r"^(?:тип (?:ответа|вопроса)\s*:|пропущено\s*:|отвеченный ранее вопрос|вы можете изменить (?:ваш|свой) ответ|"
                         r"(?:введите|впишите|запишите)?\s*(?:ваш |свой )?ответ\s*:?$|варианты ответов\s*:?$)", re.I)
_FIELD_LABEL_RE = re.compile(r"\s*(?:(?:введите|впишите|запишите)\s+)?(?:(?:ваш|свой)\s+)?ответ\s*:?\s*$", re.I)   # «… выстрелов. Ответ:»
_LONG = 300   # знаков: такой текст общее чтение могло обрезать


def own_lines(lines: list[str]) -> list[str]:
    """Строки самого вопроса: без шапки сайта, номера и подписей."""
    kept: list[str] = []
    for line in lines:
        counter = _COUNTER_RE.match(line)
        if counter:
            kept, line = [], line[counter.end():]   # всё, что выше номера вопроса, — шапка сайта
        if _LABEL_RE.match(line):
            kept, line = [], _LABEL_RE.sub("", line)
        if line.strip() and not _SERVICE_RE.match(line.strip()):
            kept.append(line.strip())
    return kept


class WholeQuestion:
    """Даёт копию вопроса с полным текстом. Сам вопрос не меняет: по его тексту и подписям ставится ответ."""

    async def read(self, question: Question) -> Question:
        if not self._may_be_cut(question):
            return question
        try:
            found = await question.frame.evaluate(_LEVELS_JS, [self._own_ids(question), self._gap_ids(question), self._row_ids(question)])
        except Exception as error:   # страница как раз сменилась
            logging.info("Полный текст вопроса прочитать не вышло: %s", (str(error) or repr(error)).splitlines()[0][:100])
            return question
        if not found:
            return question
        is_inline = found["inline"]
        text = self._choose(question, [own_lines(lines) for lines in found["levels"]], is_inline)
        return self._with_text(question, text, is_inline, found["lines"]) if text else question

    @staticmethod
    def _may_be_cut(question: Question) -> bool:
        if question.frame is None or question.picture.holds_question or question.picture.holds_codes:
            return False
        if question.has_numbered_statements and not question.text.startswith("…"):
            return False   # номера утверждений рисует браузер, здесь их не видно, а общее чтение их уже дописало
        if any(card.code for card in question.cards):
            return False   # задание с буквами вместо текстов общее чтение уже собрало само
        return (question.type in (QuestionType.MATCH_DRAG, QuestionType.MATCH) or len(question.fields) > 1
                or question.text.startswith("…") or len(question.text) >= _LONG)

    @staticmethod
    def _gap_ids(question: Question) -> list[str]:
        if question.type is QuestionType.MATCH_DRAG:
            return [place.id for place in question.places] if question.has_gaps else []
        return [part.id for part in (question.fields if question.type is QuestionType.TEXT else question.rows)]

    @staticmethod
    def _row_ids(question: Question) -> list[str]:
        return [] if question.has_gaps else [part.id for part in (question.fields or question.rows or question.places)]

    def _own_ids(self, question: Question) -> list[str]:
        parts = [*question.options, *question.fields, *question.rows, *question.places, *question.cards]
        return [part.id for part in parts]

    @staticmethod
    def _choose(question: Question, levels: list[list[str]], is_inline: bool) -> str:
        """Самый близкий к полям уровень, где видно задание."""
        for lines in levels:
            task = []
            for line in lines:
                if _GAP_RE.search(line):
                    break
                task.append(line)
            if not re.search(r"[^\W\d_]{3}", " ".join(task)):
                continue
            text = " ".join(lines if is_inline or question.has_gaps else task)
            is_guess = question.type in (QuestionType.MATCH_DRAG, QuestionType.MATCH) or len(question.fields) > 1
            if is_guess or _norm(_FIELD_LABEL_RE.sub("", question.text.lstrip("… ")))[-60:] in _norm(text):
                return text
        return ""

    @staticmethod
    def _with_text(question: Question, text: str, is_inline: bool, lines: list[str]) -> Question:
        if is_inline and question.type is QuestionType.TEXT:
            fields = [replace(field, before=f"Пропуск {number}", label="", after="")
                      for number, field in enumerate(question.fields, 1)]
            return replace(question, text=text, fields=fields)
        if is_inline and question.has_lists:
            rows = [replace(row, label=f"Пропуск {number}", before="") for number, row in enumerate(question.rows, 1)]
            return replace(question, text=text, rows=rows)
        fields = [replace(field, before=WholeQuestion._own_label(field.before, text)) for field in question.fields]
        if len(lines) == len(fields) and all(re.search(r"[^\W_]", line) for line in lines):
            split = [line.partition("___") for line in lines]
            fields = [replace(field, before=before.strip(), label="", after=after.strip())
                      for field, (before, _, after) in zip(fields, split)]
        rows = [replace(row, label=WholeQuestion._own_label(row.label, text), before=WholeQuestion._own_label(row.before, text))
                for row in question.rows]
        return replace(question, text=text, fields=fields, rows=rows)

    @staticmethod
    def _own_label(label: str, task: str) -> str:
        """К подписи первого поля прилипают задание и подписи сайта: оставляем то, что после них."""
        if task and task in label:
            label = label[label.rindex(task) + len(task):]
            return re.sub(r"^\s*Тип (?:ответа|вопроса)\s*:\s*(?:[^A-ZА-ЯЁ]*)?", "", label.strip()).strip()
        return label
