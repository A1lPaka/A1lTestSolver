"""Снимок вопроса для Google: только картинки вопроса и варианты, без остальной страницы."""
import asyncio
import base64
import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from ..privacy import PrivacyFilter
from ..questions import Question

# Находит и помечает (data-qa-shot), что снимать. Блок вопроса целиком не берём: туда попадает и шапка сайта с именем.
# question — картинки вопроса, options — варианты, если они нарисованы.
_FIND_PICTURES_JS = r"""(control, {controlIds, hasRows, optionIds, blockId, closeId}) => {
  const root = control.getRootNode(), get = id => id && root.querySelector('[data-qa="' + id + '"]');
  const PICTURE = 'img,svg,canvas,object,mjx-container,.katex,[style*="background-image"]';
  const SITE = 'header,nav,footer,aside,[role=navigation],[role=banner],[role=contentinfo],[role=search],'
    + '[class*=header],[id*=header],[class*=avatar],[class*=userpic],[class*=profile],[class*=author],[class*=logo]';
  const LOGO = /logo|лого|avatar|userpic|profile|icon|sprite|banner|counter|pixel|emoji|smile|social|share/i;
  const size = (e, w, h) => { const r = e.getBoundingClientRect(); return r.width >= w && r.height >= h; };
  const shown = e => { const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const before = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  // у картинки, встроенной в страницу (data:…), вместо адреса случайные буквы: в них попадается и «icon»
  const fileName = e => (e.getAttribute('src') || '').replace(/^data:.*/s, '');
  const isSite = e => !!e.closest(SITE) || LOGO.test([fileName(e), e.getAttribute('class'), e.id].join(' '));
  const outermost = list => list.filter(e => !list.some(o => o !== e && o.contains(e)));
  const controls = controlIds.map(get).filter(Boolean).sort((a, b) => before(a, b) ? -1 : 1);
  const first = controls[0] || control, last = hasRows ? controls[controls.length - 1] || first : first, block = get(blockId);
  const isDrawing = p => p.matches(PICTURE) && size(p, 40, 30) && shown(p);

  // варианты: картинка внутри варианта или рядом с его кружком
  const options = optionIds.map(get).filter(Boolean);
  const cards = options.map(option => {
    let e = option;
    for (let k = 0; k < 3; k++) {
      if ([e, ...e.querySelectorAll('*')].some(isDrawing)) return [e, true];
      const up = e.parentElement;
      if (!up || options.some(o => o !== option && up.contains(o))) break;
      e = up;
    }
    return [option, false];
  });
  const drawn = cards.some(([, has]) => has) ? cards.map(([e]) => e) : [];

  // картинки вопроса: после предыдущего вопроса и до последнего своего поля
  const group = e => { const g = e.closest('[data-qa-g]') || e.querySelector('[data-qa-g]'); return g && g.getAttribute('data-qa-g'); };
  const strangers = [...root.querySelectorAll('[data-qa-g]')].filter(e => e.getAttribute('data-qa-g') !== group(first));
  const previous = strangers.filter(e => before(e, first)).pop();
  let pictures = outermost([...root.querySelectorAll(PICTURE)].filter(p => {
    if (!shown(p) || isSite(p) || !before(p, last) || previous && !before(previous, p)) return false;
    if (p.contains(first) || cards.some(([e]) => e.contains(p))) return false;
    if (before(first, p)) return size(p, 100, 70);   // картинка между полями: у следующего вопроса в том же блоке
    return block && block.contains(p) && size(p, 24, 16) && first.getBoundingClientRect().top - p.getBoundingClientRect().bottom < 900;
  }));
  if (get(closeId)) pictures = [get(closeId)];
  let shots = pictures;
  if (pictures.length > 1) {   // несколько картинок снимаем вместе с тем, что между ними, если там нет чужого
    let box = pictures[0];
    while (box && !pictures.every(p => box.contains(p))) box = box.parentElement;
    const isOwn = () => box && box !== document.body && !strangers.some(e => box.contains(e))
      && !cards.some(([e]) => box.contains(e)) && !box.querySelector(SITE);
    // график, прижатый к краю (float), бывает выше своего блока: снимок блока обрезал бы его
    const isWhole = () => pictures.every(p => {
      const a = box.getBoundingClientRect(), b = p.getBoundingClientRect();
      return b.top >= a.top - 2 && b.bottom <= a.bottom + 2 && b.left >= a.left - 2 && b.right <= a.right + 2;
    });
    while (isOwn() && !isWhole()) box = box.parentElement;
    if (isOwn()) shots = [box];
  }
  const all = [...shots, ...drawn];
  all.forEach((e, i) => e.setAttribute('data-qa-shot', String(i)));
  const images = all.flatMap(e => [e, ...e.querySelectorAll('*')]).filter(e => e.matches(PICTURE));
  const address = e => e.currentSrc || e.src || e.style.backgroundImage || e.outerHTML.replace(/ data-qa[\w-]*="[^"]*"/g, '');
  return {
    question: shots.length, options: drawn.length,
    hasDrawnCards: !optionIds.length && controls.some(e => [e, ...e.querySelectorAll('*')].some(isDrawing)),
    isBroken: images.some(e => e.tagName === 'IMG' && !(e.complete && e.naturalWidth)),
    source: images.map(address).join('\n'),
    texts: all.flatMap(e => [e.innerText || e.textContent, ...[e, ...e.querySelectorAll('[alt],[title],input,text')].map(
      p => [p.getAttribute('alt'), p.getAttribute('title'), p.value, p.matches('text') ? p.textContent : ''].filter(Boolean).join('\n'))]),
  };
}"""

# Прилипшая шапка и окошко чата могут лежать поверх картинки. На время снимка их не видно
_HIDE_FLOATING_JS = """(target) => {
  const holds = (e) => { for (let n = target; n; n = n.parentNode || n.host) if (n === e) return true; return target.contains(e); };
  const walk = (root) => {
    for (const e of root.querySelectorAll('*')) {
      if (/fixed|sticky/.test(getComputedStyle(e).position) && !holds(e)) {
        e.setAttribute('data-qa-hidden', e.style.getPropertyValue('visibility') + '|' + e.style.getPropertyPriority('visibility'));
        e.style.setProperty('visibility', 'hidden', 'important');
      }
      if (e.shadowRoot) walk(e.shadowRoot);
    }
  };
  walk(document);
}"""
_CLEAN_UP_JS = """() => {
  const walk = (root) => {
    for (const e of root.querySelectorAll('*')) {
      e.removeAttribute('data-qa-shot');
      const old = e.getAttribute('data-qa-hidden');
      if (old !== null) {
        const [value, priority] = old.split('|');
        value ? e.style.setProperty('visibility', value, priority) : e.style.removeProperty('visibility');
        e.removeAttribute('data-qa-hidden');
      }
      if (e.shadowRoot) walk(e.shadowRoot);
    }
  };
  walk(document);
}"""

# Все части снимка: номер → элемент
_PARTS_JS = """
  const parts = new Map(), walk = root => { for (const e of root.querySelectorAll('*')) {
    if (e.hasAttribute('data-qa-shot')) parts.set(+e.getAttribute('data-qa-shot'), e); if (e.shadowRoot) walk(e.shadowRoot); } };
  walk(document);
"""
# show — какие части показать; самая важная последняя: если все не помещаются, на экране останется она
_SHOW_JS = "([show, block]) => {" + _PARTS_JS + """
  for (const number of show) parts.get(number).scrollIntoView({block, inline: 'nearest', behavior: 'instant'});
}"""
# Тест во фрейме: внешняя страница сама не прокручивается. top и bottom — края нужных частей на экране
_SCROLL_PAGE_JS = """([top, bottom]) => {
  const high = innerHeight, by = top >= 0 && bottom <= high ? 0 : (top + bottom) / 2 - high / 2;
  if (by) scrollBy({top: by, behavior: 'instant'});
}"""
# Какие части сейчас видны целиком
_IN_SIGHT_JS = "async () => {" + _PARTS_JS + """
  // тест во фрейме узнаёт о прокрутке внешней страницы с опозданием, поэтому первому ответу «не видно» не верим
  return await new Promise(done => {
    const seen = new Map(), visible = () => [...parts].filter(([, e]) => seen.get(e) > 0.98).map(([number]) => number);
    const finish = () => { eye.disconnect(); done(visible()); };
    const eye = new IntersectionObserver(list => {
      list.forEach(i => seen.set(i.target, i.intersectionRatio));
      if (visible().length === parts.size) finish();
    }, {threshold: [0, 0.5, 0.98, 1]});
    parts.forEach(e => eye.observe(e));
    setTimeout(finish, 250);
  });
}"""
# Что из прилипшего (шапка, таймер, окошко чата) лежит поверх частей снимка. boxes — части в координатах этого фрейма
_COVERS_JS = """(boxes) => {
  const own = [...document.querySelectorAll('[data-qa-shot]')], covers = [];
  const isAbove = (e, x, y) => {
    const root = e.getRootNode(), part = own.find(o => { const r = o.getBoundingClientRect(); return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom; });
    if (getComputedStyle(e).pointerEvents === 'none') return e.childElementCount > 0 || !!e.textContent.trim();   // пустой — это фон
    const stack = root.elementsFromPoint(x, y), at = stack.findIndex(s => s === e || e.contains(s));
    if (at < 0) return false;
    return !part || part.getRootNode() !== root || at < stack.findIndex(s => s === part || part.contains(s));
  };
  const walk = root => root.querySelectorAll('*').forEach(e => {
    if (e.shadowRoot) walk(e.shadowRoot);
    const s = getComputedStyle(e);
    if (!/fixed|sticky/.test(s.position) || s.visibility === 'hidden' || s.display === 'none' || +s.opacity < 0.05) return;
    if (own.some(o => e.contains(o) || o.contains(e))) return;
    const r = e.getBoundingClientRect();
    for (const b of boxes) {
      const left = Math.max(r.left, b.x), right = Math.min(r.right, b.x + b.width), top = Math.max(r.top, b.y), bottom = Math.min(r.bottom, b.y + b.height);
      if (right - left < 0.5 || bottom - top < 0.5) continue;
      const spots = [0.1, 0.5, 0.9].flatMap(i => [0.1, 0.5, 0.9].map(j => [left + (right - left) * i, top + (bottom - top) * j]));
      if (spots.some(([x, y]) => isAbove(e, x, y))) covers.push({x: left, y: top, width: right - left, height: bottom - top});
    }
  });
  walk(document);
  return covers;
}"""

# «На каком рисунке…», «по графику»: без картинки такой вопрос не решить
_ABOUT_PICTURE_RE = re.compile(
    r"\b(?:на|по)\s+(?:\w+\s+)?(?:рисунк\w+|картинк\w+|фото\w*|схем[еы]\w*|график[еу]|диаграмм\w+|карте|снимк\w+|изображени\w+)"
    r"|\b(?:рисунок|картинк\w+|схема|график)\s+(?:ниже|выше)", re.I)
_TIMEOUT = 6000          # мс
_SHOT_TIMEOUT = 3000     # дольше обычный снимок не ждём: есть запасной
_SETTLE_PAUSE = 0.3      # сек между двумя снимками, которые сравниваем
_SETTLE_WAIT = 2.0       # сек: дольше не ждём, на странице может быть и вечная анимация
_MAX_COVERED = 0.03      # какую долю картинки может закрывать прилипшая шапка
_MAX_HEIGHT = 3000       # выше — это уже не картинка, а кусок страницы
_ROW_WIDTH, _GAP, _LABEL = 1400, 20, 36
_SMALL, _LARGE = (1000, 700), 3000


class NoPicture(Exception):
    """Снять вопрос не вышло. В тексте причина для человека."""


@dataclass(frozen=True)
class Shot:
    """Готовый снимок."""
    jpeg: bytes
    has_options: bool   # варианты нарисованы и подписаны красными номерами
    source: str         # отличает друг от друга картинки одинаковых по тексту вопросов


class QuestionCamera:
    """Снимает по отдельности картинки вопроса и варианты и складывает на чистый лист."""

    def __init__(self, privacy: PrivacyFilter) -> None:
        self._privacy = privacy

    async def shoot(self, question: Question) -> Shot | None:
        """None — картинок в вопросе нет. NoPicture — картинка есть, но отправлять её нельзя или нечего."""
        controls = self._controls(question)
        if not controls:
            raise NoPicture("Не вижу, где у вопроса картинка.")
        try:
            shot = await self._shoot(question, controls)
        except NoPicture:
            raise
        except Exception as error:
            raise NoPicture(f"Снимок вопроса не получился ({(str(error) or repr(error)).splitlines()[0][:80]}).") from None
        finally:
            await self._clean_up(question.frame)
        if shot is None and (question.needs_picture or _ABOUT_PICTURE_RE.search(question.text)):
            raise NoPicture("В вопросе говорится о картинке, а найти её не вышло.")
        return shot

    @staticmethod
    def _controls(question: Question) -> list[str]:
        """Метки всего, чем отвечают на вопрос."""
        items = [*question.options, *question.fields, *question.rows, *question.cards, *question.places]
        return [item.id for item in items if item.id] or [box for box in (question.pairs.box_id,) if box]

    async def _shoot(self, question: Question, controls: list[str]) -> Shot | None:
        first = question.frame.locator(f'[data-qa="{controls[0]}"]').first
        found = await first.evaluate(_FIND_PICTURES_JS, {
            "controlIds": controls, "hasRows": bool(question.fields or question.rows), "optionIds": [option.id for option in question.options],
            "blockId": question.picture.block_id, "closeId": question.picture.close_up_id}, timeout=_TIMEOUT)
        if found["hasDrawnCards"]:
            raise NoPicture("Карточки в вопросе — картинки, такие Google пока не отправляю.")
        count = found["question"] + found["options"]
        if not count or question.needs_picture and not question.options_are_pictures and not found["question"]:
            return None
        if found["isBroken"]:
            raise NoPicture("Картинка в вопросе не загрузилась.")
        if self._privacy.is_private(found["texts"], question.option_texts):
            raise NoPicture("В снимок вопроса попали бы личные данные, поэтому он не отправлен.")
        pictures = await self._take_settled(question.frame, count, found["question"])
        if not pictures:
            await self._hide_floating(question.frame, first)
            pictures = [await self._take(question.frame, number) for number in range(count)]
        jpeg = await asyncio.to_thread(PictureSheet().draw, pictures[:found["question"]], pictures[found["question"]:])
        return Shot(jpeg, bool(found["options"]), hashlib.sha1(found["source"].encode()).hexdigest())

    async def _take_settled(self, frame: Any, count: int, drawn: int) -> list[bytes]:
        """Вопрос только что открылся, и картинка может ещё проявляться или быть закрыта серой заглушкой. Снимаем,
        пока два снимка подряд не совпадут, а картинки вопроса не перестанут быть одноцветными. drawn — сколько их."""
        pictures = await self._take_together(frame, count)
        deadline = time.perf_counter() + _SETTLE_WAIT
        while pictures and time.perf_counter() < deadline:
            await asyncio.sleep(_SETTLE_PAUSE)
            again = await self._take_together(frame, count)
            is_same, pictures = again == pictures, again or pictures
            if is_same and not any([await asyncio.to_thread(self._is_blank, png) for png in pictures[:drawn]]):
                break
        return pictures

    @staticmethod
    def _is_blank(png: bytes) -> bool:
        low, high = Image.open(io.BytesIO(png)).convert("L").getextrema()
        return high - low < 16

    async def _take_together(self, frame: Any, count: int) -> list[bytes]:
        """Снимается экран целиком, а части вырезаются уже здесь: страница не мерцает. Всё не поместилось — прокрутка
        и ещё экран. Пусто — так не выйдет: часть выше экрана или закрыта шапкой, тогда каждая снимается отдельно."""
        try:
            return await asyncio.wait_for(self._cut_from_screens(frame, count), _SHOT_TIMEOUT / 1000)
        except Exception as error:
            logging.info("Снять экраном не вышло (%s).", (str(error) or repr(error)).splitlines()[0][:80])
            return []

    async def _cut_from_screens(self, frame: Any, count: int) -> list[bytes]:
        taken: dict[int, bytes] = {}
        show, block = [count - 1, 0], "nearest"   # сначала без лишних движений, потом нужная часть встаёт в середину
        while len(taken) < count:
            await self._show(frame, show, block)
            visible = [number for number in await frame.evaluate(_IN_SIGHT_JS) if number not in taken]
            fresh = await self._cut_from_screen(frame, visible) if visible else {}
            if not fresh and block == "center":
                return []
            taken.update(fresh)
            left = [number for number in range(count) if number not in taken]
            show, block = [left[len(left) // 2 if fresh else 0]] if left else [], "center"
        return [taken[number] for number in range(count)]

    @staticmethod
    async def _show(frame: Any, numbers: list[int], block: str) -> None:
        await frame.evaluate(_SHOW_JS, [numbers, block])
        if frame.parent_frame is None:
            return
        for wanted in (numbers, numbers[-1:]):   # все сразу, а не помещаются — хотя бы главную
            boxes = [await frame.locator(f'[data-qa-shot="{number}"]').first.bounding_box(timeout=_TIMEOUT) for number in wanted]
            if not all(boxes):
                return
            top, bottom = min(box["y"] for box in boxes), max(box["y"] + box["height"] for box in boxes)
            if bottom - top <= await frame.page.evaluate("() => innerHeight"):
                await frame.page.evaluate(_SCROLL_PAGE_JS, [top, bottom])
                return

    async def _cut_from_screen(self, frame: Any, numbers: list[int]) -> dict[int, bytes]:
        """Части, которые видны и не закрыты: номер → картинка."""
        boxes = [await frame.locator(f'[data-qa-shot="{number}"]').first.bounding_box(timeout=_TIMEOUT) for number in numbers]
        covers = {number: await self._covers(frame, box) for number, box in zip(numbers, boxes) if box}
        open_boxes = {number: box for number, box in zip(numbers, boxes) if box
                      and sum(cover["width"] * cover["height"] for cover in covers[number]) <= _MAX_COVERED * box["width"] * box["height"]}
        if not open_boxes:
            return {}
        page = frame.page
        width = await page.evaluate("() => innerWidth")
        session = await page.context.new_cdp_session(page)
        try:   # без clip: с ним Chrome на миг сдвигает страницу, это и было мерцание
            screen = await session.send("Page.captureScreenshot", {"format": "png"})
        finally:
            await session.detach()
        parts = await asyncio.to_thread(self._cut, base64.b64decode(screen["data"]), list(open_boxes.values()),
                                        [cover for number in open_boxes for cover in covers[number]], width)
        return dict(zip(open_boxes, parts))

    @staticmethod
    async def _covers(frame: Any, box: dict[str, float]) -> list[dict[str, float]]:
        """Куски прилипшей шапки или окошка чата поверх картинки — в самом фрейме и на странице вокруг него."""
        covers = []
        while frame:
            holder = await (await frame.frame_element()).bounding_box() if frame.parent_frame else {"x": 0, "y": 0}
            own = [{**box, "x": box["x"] - holder["x"], "y": box["y"] - holder["y"]}]
            covers += [{**cover, "x": cover["x"] + holder["x"], "y": cover["y"] + holder["y"]}
                       for cover in await frame.evaluate(_COVERS_JS, own)]
            frame = frame.parent_frame
        return covers

    @staticmethod
    def _cut(screen: bytes, boxes: list[dict[str, float]], covers: list[dict[str, float]], width: float) -> list[bytes]:
        picture = Image.open(io.BytesIO(screen)).convert("RGB")
        scale = picture.width / width   # при масштабе Windows 150% снимок в полтора раза больше страницы
        def corners(box: dict[str, float]) -> tuple[int, ...]:
            return tuple(round(value * scale) for value in (box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"]))
        for cover in covers:   # уголок таймера или шапки: на странице не трогаем, закрашиваем на снимке
            left, top, right, bottom = corners(cover)
            picture.paste("white", (max(0, left - 2), max(0, top - 2), right + 2, bottom + 2))
        parts = []
        for box in boxes:
            part = picture.crop(corners(box))
            if abs(scale - 1) > 0.01:
                part = part.resize((max(1, round(box["width"])), max(1, round(box["height"]))), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            part.save(out, "PNG")
            parts.append(out.getvalue())
        return parts

    @staticmethod
    async def _take(frame: Any, number: int) -> bytes:
        element = frame.locator(f'[data-qa-shot="{number}"]').first
        if frame.parent_frame:   # тест во фрейме: Playwright не прокручивает страницу вокруг, и снимок выходил пустым
            await QuestionCamera._show(frame, [number], "center")
        box = await element.bounding_box(timeout=_TIMEOUT)
        if not box or box["height"] > _MAX_HEIGHT:
            raise NoPicture("Картинка вопроса слишком большая для снимка.")
        try:
            return await element.screenshot(type="png", scale="css", animations="disabled", timeout=_SHOT_TIMEOUT)
        except Exception as error:
            logging.info("Обычный снимок не вышел (%s), снимаю напрямую.", (str(error) or repr(error)).splitlines()[0][:80])
            return await asyncio.wait_for(QuestionCamera._take_directly(frame.page, element), _TIMEOUT / 1000)

    @staticmethod
    async def _take_directly(page: Any, element: Any) -> bytes:
        """Снимок без ожиданий Playwright: тот ждёт, пока страница перерисуется и загрузит шрифты, а страница с рекламой
        или закрытая другим окном может этого не сделать."""
        await element.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'instant'})", timeout=_TIMEOUT)
        box = await element.bounding_box(timeout=_TIMEOUT)
        x, y = await page.evaluate("() => [scrollX, scrollY]")
        session = await page.context.new_cdp_session(page)
        try:
            shot = await session.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True, "clip": {
                "x": box["x"] + x, "y": box["y"] + y, "width": box["width"], "height": box["height"], "scale": 1}})
        finally:
            await session.detach()
        return base64.b64decode(shot["data"])

    @staticmethod
    async def _hide_floating(frame: Any, target: Any) -> None:
        """Тест может быть во фрейме, а шапка — на странице вокруг него."""
        await target.evaluate(_HIDE_FLOATING_JS, timeout=_TIMEOUT)
        while frame.parent_frame:
            await (await frame.frame_element()).evaluate(_HIDE_FLOATING_JS)
            frame = frame.parent_frame

    @staticmethod
    async def _clean_up(frame: Any) -> None:
        while frame:
            try:
                await frame.evaluate(_CLEAN_UP_JS)
            except Exception:
                pass   # страница уже сменилась, убирать нечего
            frame = frame.parent_frame


class PictureSheet:
    """Белый лист: сверху картинки вопроса, ниже варианты рядами, над каждым красный номер."""

    def draw(self, question: list[bytes], options: list[bytes]) -> bytes:
        placed, y, width = [], _GAP, 0
        for picture in map(self._open, question):
            placed.append((picture, _GAP, y, ""))
            y, width = y + picture.height + _GAP, max(width, picture.width)
        x, row_height = _GAP, 0
        for number, picture in enumerate(map(self._open, options), 1):
            if x > _GAP and x + picture.width > _ROW_WIDTH:
                x, y, row_height = _GAP, y + row_height + _GAP, 0
            placed.append((picture, x, y + _LABEL, str(number)))
            x, row_height = x + picture.width + _GAP, max(row_height, picture.height + _LABEL)
            width = max(width, x - 2 * _GAP)
        sheet = Image.new("RGB", (width + 2 * _GAP, y + row_height + _GAP), "white")
        for picture, left, top, label in placed:
            sheet.paste(picture, (left, top))
            if label:
                ImageDraw.Draw(sheet).text((left, top - _LABEL), label, fill="#d00000", font=ImageFont.load_default(28))
        return self._pack(sheet)

    @staticmethod
    def _open(png: bytes) -> Image.Image:
        return Image.open(io.BytesIO(png)).convert("RGB")

    @staticmethod
    def _pack(sheet: Image.Image) -> bytes:
        if sheet.width < _SMALL[0] and sheet.height < _SMALL[1]:   # мелкие индексы и минусы иначе не разобрать
            sheet = sheet.resize((sheet.width * 2, sheet.height * 2), Image.Resampling.LANCZOS)
        sheet.thumbnail((_LARGE, _LARGE))
        out = io.BytesIO()
        sheet.save(out, "JPEG", quality=90)
        return out.getvalue()
