"""Страница режима ИИ в поиске Google. Google меняет её без предупреждения: всё, что зависит от её устройства,
лежит только здесь. Проверено на настоящей странице 2026-12-26, её пример — tests/pages_google/ai_mode.html."""
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlparse

from playwright.async_api import Page

from ..text import _CAPTCHA_RE

_ADDRESS = "https://www.google.com/search?udm=50&hl=ru&q={q}"   # udm=50 — это и есть режим ИИ

_EMPTY_ADDRESS = "https://www.google.com/search?udm=50&hl=ru"
_MAX_ADDRESS = 6000   # знаков: слишком длинный адрес Google не принимает, такой вопрос печатаем в поле
_QUESTION_BOX = "textarea:visible"
_SEND_BUTTON = '[data-xid="input-plate-send-button"]:visible:enabled'

# main-col — столбец с ответом, Gd7Hsc — подвал «В ответах могут быть ошибки»: он появляется, когда ответ дописан.
# Подвал и невидимые пометки «[Начало выделения]» — не часть ответа. Кнопки читаем: в них бывает слово из ответа.
AI_MODE_STATE_JS = r"""() => {
  const FOOTER = '[data-xid="Gd7Hsc"]';
  const SKIP = FOOTER + ',script,style,textarea,annotation,[aria-hidden=true]';
  const BLOCK = /^(DIV|P|LI|UL|OL|TR|TABLE|H[1-6]|BR)$/;
  const column = document.querySelector('[data-container-id="main-col"]');
  if (!column) return {answer: '', done: false, page: document.body ? document.body.innerText.slice(0, 3000) : ''};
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
  return {answer: out, done: !!column.querySelector(FOOTER), page: ''};
}"""

_HIDDEN_MARK_RE = re.compile(r"\[(?:Начало|Конец) выделения\]")
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_CAPTCHA_PATH = "/sorry/"
_SIGN_IN_HOST = "accounts.google."
_CAPTCHA = "капча"


@dataclass(frozen=True)
class AiPageState:
    """Что видно на странице прямо сейчас."""
    answer: str = ""
    is_done: bool = False
    trouble: str = ""   # почему ответа не будет: «капча», «просит вход»; пусто — всё в порядке

    @property
    def is_captcha(self) -> bool:
        return self.trouble == _CAPTCHA


class AiModePage:
    """Открывает режим ИИ с вопросом и читает, что на странице."""

    def __init__(self, page: Page) -> None:
        self._page = page

    async def open(self, prompt: str, timeout: float) -> None:
        address = _ADDRESS.format(q=quote(prompt))
        if len(address) <= _MAX_ADDRESS:
            await self._page.goto(address, wait_until="commit", timeout=timeout * 1000)
            return
        await self._page.goto(_EMPTY_ADDRESS, wait_until="domcontentloaded", timeout=timeout * 1000)
        if not (await self.state()).trouble:
            await self._type(prompt, timeout)

    async def _type(self, prompt: str, timeout: float) -> None:
        await self._page.locator(_QUESTION_BOX).first.fill(prompt, timeout=timeout * 1000)
        await self._page.locator(_SEND_BUTTON).first.click(timeout=timeout * 1000)

    @property
    def is_asked(self) -> bool:
        """Вопрос уже задан: он стоит в адресе."""
        return "q" in parse_qs(urlparse(self._page.url).query) and _CAPTCHA_PATH not in self._page.url

    async def state(self) -> AiPageState:
        address = urlparse(self._page.url)
        if address.path.startswith(_CAPTCHA_PATH):
            return AiPageState(trouble=_CAPTCHA)
        if _SIGN_IN_HOST in address.netloc:
            return AiPageState(trouble="просит вход")
        try:
            found = await self._page.evaluate(AI_MODE_STATE_JS)
        except Exception:
            return AiPageState()   # страница как раз загружается: в следующий раз прочитается
        if _CAPTCHA_RE.search(found["page"]):
            return AiPageState(trouble=_CAPTCHA)
        return AiPageState(self._clean(found["answer"]), found["done"])

    @staticmethod
    def _clean(text: str) -> str:
        """Одна строка — одна мысль, без пустых строк."""
        text = _HIDDEN_MARK_RE.sub(" ", _INVISIBLE_RE.sub("", text))
        return "\n".join(line for line in (" ".join(part.split()) for part in text.split("\n")) if line)
