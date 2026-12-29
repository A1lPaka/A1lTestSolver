"""Страница режима ИИ в поиске Google. Google меняет её без предупреждения: всё, что зависит от её устройства,
лежит только здесь. Проверено на настоящей странице 2026-12-26, её пример — tests/pages_google/ai_mode.html."""
import re
import time
from base64 import b64encode
from dataclasses import dataclass
from urllib.parse import quote, urlparse

from playwright.async_api import Page

from ..action_log import GOOGLE
from ..text import _CAPTCHA_RE
from .chrome import tab_id

_ADDRESS = "https://www.google.com/search?udm=50&hl=ru&q={q}"   # udm=50 — это и есть режим ИИ

_EMPTY_ADDRESS = "https://www.google.com/search?udm=50&hl=ru"
_MAX_ADDRESS = 6000   # знаков: слишком длинный адрес Google не принимает, такой вопрос печатаем в поле
_QUESTION_BOX = "textarea:visible"
_SEND_BUTTON = '[data-xid="input-plate-send-button"]:visible:enabled'

_PASTE_JS = """(box, data) => {
  const files = new DataTransfer(), bytes = Uint8Array.from(atob(data), c => c.charCodeAt(0));
  files.items.add(new File([bytes], 'question.jpg', {type: 'image/jpeg'}));
  box.focus();
  box.dispatchEvent(new ClipboardEvent('paste', {clipboardData: files, bubbles: true, cancelable: true}));
}"""
# В инкогнито Google каждый раз спрашивает о cookie, и окно с вопросом закрывает чат. Лишние cookie отклоняем
_DECLINE_COOKIES_JS = """() => {
  const button = document.getElementById('W0wltc')
    || [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Отклонить все');
  if (button) button.click();
}"""

# main-col — столбец с ответом, в чате их несколько, нужен последний.
# Gd7Hsc — подвал «В ответах могут быть ошибки»: он появляется, когда ответ дописан.
# Подвал и невидимые пометки «[Начало выделения]» — не часть ответа. Кнопки читаем: в них бывает слово из ответа.
AI_MODE_STATE_JS = r"""() => {
  const FOOTER = '[data-xid="Gd7Hsc"]';
  const SKIP = FOOTER + ',script,style,textarea,annotation,[aria-hidden=true]';
  const BLOCK = /^(DIV|P|LI|UL|OL|TR|TABLE|H[1-6]|BR)$/;
  const columns = document.querySelectorAll('[data-container-id="main-col"]'), column = columns[columns.length - 1];
  if (!column) return {answer: '', done: false, count: 0, page: document.body ? document.body.innerText.slice(0, 3000) : ''};
  let out = '';
  const read = (node) => {
    if (node.nodeType === Node.TEXT_NODE) { out += node.data; return; }
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(SKIP)) return;
    const math = node.querySelector('math');   // формула внутри строки обёрнута в DIV, но строку не рвёт
    const isBlock = BLOCK.test(node.tagName) && !(math && math.textContent.trim() === node.textContent.replace(/\u2060/g, '').trim());
    if (isBlock) out += '\n';
    for (const child of node.childNodes) read(child);
    if (isBlock) out += '\n';
  };
  read(column);
  return {answer: out, done: !!column.querySelector(FOOTER), count: columns.length, page: ''};
}"""

_HIDDEN_MARK_RE = re.compile(r"\[(?:Начало|Конец) выделения\]")
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_CAPTCHA_PATH = "/sorry/"
_SIGN_IN_HOST = "accounts.google."
_CAPTCHA = "капча"
_SIGN_IN = "просит вход"
_CLOSED = "окно закрыли"


@dataclass(frozen=True)
class AiPageState:
    """Что видно на странице прямо сейчас."""
    answer: str = ""
    is_done: bool = False
    is_started: bool = False   # на последнее сообщение уже отвечает, пусть и думает
    trouble: str = ""   # почему ответа не будет: «капча», «просит вход», «окно закрыли»; пусто — всё в порядке

    @property
    def is_captcha(self) -> bool:
        return self.trouble == _CAPTCHA

    @property
    def needs_human(self) -> bool:
        """Повторять бесполезно: дальше может пройти только человек."""
        return self.trouble in (_CAPTCHA, _SIGN_IN)


class AiModePage:
    """Чат с режимом ИИ: начать, написать ещё, прочитать последний ответ."""

    def __init__(self, page: Page) -> None:
        self._page = page
        self._answers_before = 0   # сколько ответов было в чате до последнего сообщения

    async def open(self, prompt: str, timeout: float) -> None:
        """Новый чат, prompt — его первое сообщение."""
        self._answers_before = 0
        address = _ADDRESS.format(q=quote(prompt))
        if len(address) <= _MAX_ADDRESS:
            await self._page.goto(address, wait_until="commit", timeout=timeout * 1000)
            return
        await self._page.goto(_EMPTY_ADDRESS, wait_until="domcontentloaded", timeout=timeout * 1000)
        if not (await self.state()).trouble:
            await self.say(prompt, timeout)

    async def say(self, text: str, timeout: float, jpeg: bytes | None = None) -> None:
        """Следующее сообщение в том же чате. jpeg — снимок вопроса, если он с картинкой."""
        await self._page.evaluate(_DECLINE_COOKIES_JS)
        self._answers_before = (await self._page.evaluate(AI_MODE_STATE_JS)).get("count", 0)
        if jpeg is not None:
            await self._paste(jpeg, timeout)
        await self._page.locator(_QUESTION_BOX).last.fill(text, timeout=timeout * 1000)
        # событием, а не мышью: щелчок мышью ждёт отрисовки, а в свёрнутом окне её почти нет
        await self._page.locator(_SEND_BUTTON).last.dispatch_event("click", timeout=timeout * 1000)

    async def _paste(self, jpeg: bytes, timeout: float) -> None:
        """Вставляет снимок, как Ctrl+V. Пока он загружается, «Отправить» на странице есть, но не нажимается."""
        started = time.perf_counter()
        await self._page.locator(_QUESTION_BOX).last.evaluate(_PASTE_JS, b64encode(jpeg).decode())
        await self._page.locator(_SEND_BUTTON).last.wait_for(timeout=timeout * 1000)
        GOOGLE.info("🌐 Снимок загружен за %.1f с.", time.perf_counter() - started)

    def is_in(self, page: Page) -> bool:
        """Чат всё ещё в этом окне. Окно могли закрыть, тогда откроется другое."""
        return self._page is page

    async def tab_id(self) -> str:
        return await tab_id(self._page)

    async def state(self) -> AiPageState:
        if self._page.is_closed():   # адрес у закрытой страницы остаётся прежним, и капчу ждали бы вечно
            return AiPageState(trouble=_CLOSED)
        address = urlparse(self._page.url)
        if address.path.startswith(_CAPTCHA_PATH):
            return AiPageState(trouble=_CAPTCHA)
        if _SIGN_IN_HOST in address.netloc:
            return AiPageState(trouble=_SIGN_IN)
        try:
            found = await self._page.evaluate(AI_MODE_STATE_JS)
        except Exception:
            return AiPageState()   # страница как раз загружается: в следующий раз прочитается
        if _CAPTCHA_RE.search(found["page"]):
            return AiPageState(trouble=_CAPTCHA)
        if found.get("count", 1) <= self._answers_before:
            return AiPageState()   # последний ответ ещё на прошлое сообщение
        return AiPageState(self._clean(found["answer"]), found["done"], is_started=True)

    @staticmethod
    def _clean(text: str) -> str:
        """Одна строка — одна мысль, без пустых строк."""
        text = _HIDDEN_MARK_RE.sub(" ", _INVISIBLE_RE.sub("", text))
        return "\n".join(line for line in (" ".join(part.split()) for part in text.split("\n")) if line)
