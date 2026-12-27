"""Страница «карточки → места», которая ведёт себя как разные сайты: чем перетаскивают, что с занятым местом, что лежит сразу."""
import json

LEFT = ["Архипелаг", "Пролив", "Дельта", "Водораздел"]
RIGHT = ["устье реки с рукавами", "граница между бассейнами рек", "группа близких островов", "полоса воды между берегами"]
KEY = [2, 3, 0, 1]   # какая карточка верна для каждого места

_PAGE = """<!DOCTYPE html><meta charset="utf-8"><style>
body{font:17px sans-serif;margin:20px}.line{display:flex;gap:12px;margin:6px 0}.pair{display:flex;gap:12px;align-items:center;margin:0 0 8px}
.letter,.tile,.hole{width:70px;height:38px;line-height:38px;text-align:center;background:#fff}.name{width:230px}.tile{cursor:move;user-select:none;touch-action:none;border:1px solid #888;box-sizing:border-box}
.wide{width:auto;min-width:70px;padding:0 8px}.hole{background:#d2d1cd}.big{width:280px}.rest{display:flex;flex-wrap:wrap;gap:8px;min-height:40px}.fly{position:relative;z-index:9;pointer-events:none}
</style><main><button onclick="this.remove();start()">Начать</button><div id="quiz"></div></main><script>
const O = OPTIONS, LEFT = LEFTS, RIGHT = RIGHTS, quiz = document.getElementById('quiz');
let v = O.init.slice(), step = 0;
const make = (cls, text = '') => { const e = document.createElement('div'); e.className = cls; e.textContent = text; return e; };
function put(k, to) {              // карточку k бросили на место to; -1 — обратно к карточкам
  if (to === null) return;
  const from = v.indexOf(k), was = to >= 0 ? v[to] : null;
  if (was !== null && was !== k && O.busy === 'refuse') return;
  if (from >= 0) v[from] = null;
  if (to >= 0) { v[to] = k; if (was !== null && was !== k && O.busy === 'swap' && from >= 0) v[from] = was; }
  setTimeout(draw, O.slow);
}
const slotAt = (x, y) => { const s = document.elementFromPoint(x, y)?.closest('[data-n]'); return s ? +s.dataset.n : null; };
function byCard(card) {            // как dnd-kit: место выбирается по самой карточке, а не по мыши
  const a = card.getBoundingClientRect(); let best = null, most = a.width * a.height * 0.4;
  for (const s of document.querySelectorAll('[data-n]')) { const b = s.getBoundingClientRect();
    const area = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
    if (area > most) { most = area; best = +s.dataset.n; } }
  return best;
}
function drag(card, k) {
  if (O.engine === 'html5') { card.draggable = true; card.ondragstart = e => { e.dataTransfer.setData('text/plain', k); }; return; }
  const [down, move, up] = O.engine === 'mouse' ? ['mousedown', 'mousemove', 'mouseup'] : ['pointerdown', 'pointermove', 'pointerup'];
  card.addEventListener(down, e => {
    e.preventDefault();
    const x = e.clientX, y = e.clientY, y0 = scrollY, at = performance.now(); let on = false, over = null;
    const go = m => {
      if (!on) { if (O.engine === 'hold' && performance.now() - at < 200) return end(); if (Math.hypot(m.clientX - x, m.clientY - y) < 6) return; on = true; card.classList.add('fly'); }
      card.style.transform = `translate(${m.clientX - x}px,${m.clientY - y + scrollY - y0}px)`;
      if (O.engine === 'kit') setTimeout(() => { over = byCard(card); }, 40);
    };
    const end = () => { document.removeEventListener(move, go); document.removeEventListener(up, stop); card.classList.remove('fly'); card.style.transform = ''; };
    const stop = u => { const to = !on ? null : O.engine === 'kit' ? over : slotAt(u.clientX, u.clientY); end(); put(k, to); };
    document.addEventListener(move, go); document.addEventListener(up, stop);
  });
}
function place(n, cls) {
  const s = make(cls); s.dataset.n = n;
  if (O.engine === 'html5') { s.ondragover = e => e.preventDefault(); s.ondrop = e => { e.preventDefault(); e.stopPropagation(); put(+e.dataTransfer.getData('text/plain'), n); }; }
  return s;
}
const tile = k => { const c = make('tile' + (O.letters ? '' : ' wide'), O.letters ? 'EFGH'[k] : RIGHT[k]); drag(c, k); return c; };
function draw() {
  const legend = O.letters ? [LEFT.map((t, i) => ['ABCD'[i], t]), RIGHT.map((t, i) => ['EFGH'[i], t])].flat() : [];
  const pairs = LEFT.map((t, i) => { const p = make('pair'), h = place(i, 'hole' + (O.letters ? '' : ' big')); p.append(make(O.letters ? 'letter' : 'name', O.letters ? 'ABCD'[i] : t), h); if (v[i] !== null) h.append(tile(v[i])); return p; });
  const rest = place(-1, 'rest'); RIGHT.forEach((_, k) => { if (!v.includes(k)) rest.append(tile(k)); });
  const gap = make(''); gap.style.height = O.gap + 'px';
  const next = document.createElement('button'); next.textContent = 'Далее';
  next.onclick = () => { recordAction('итог ' + v.join()); quiz.innerHTML = '<div><p>Сколько ног у кота?</p><label><input type="radio" name="a">Две</label><label><input type="radio" name="a">Четыре</label></div>'; };
  const panel = make(''); panel.append(...pairs, gap, make('', 'Варианты ответов:'), rest);
  quiz.replaceChildren(make('', 'Сопоставление. Перетащите карточки, чтобы получились верные пары понятий и определений'),
    ...legend.map(([a, t]) => { const l = make('line'); l.append(make('', a + '.'), make('', t)); return l; }), panel, next);
}
function start() { draw(); }
</script>"""


def drag_page(engine: str = "pointer", busy: str = "evict", init: str = "empty", slow: int = 0, gap: int = 0, letters: bool = True) -> str:
    """busy — что с занятым местом: refuse (не пускает), swap (меняет местами), evict (прежняя карточка уходит)."""
    first = {"empty": [None] * 4, "right": KEY, "wrong": [3, 2, 1, 0], "part": [2, None, 3, None]}[init]
    options = dict(engine=engine, busy=busy, init=first, slow=slow, gap=gap, letters=letters)
    return (_PAGE.replace("OPTIONS", json.dumps(options)).replace("LEFTS", json.dumps(LEFT)).replace("RIGHTS", json.dumps(RIGHT)))
