"""Скрытая часть страницы (shadow DOM): сайт рисует тест внутри своего элемента, и обычный поиск по странице его не видит."""
from typing import Any

# Где на странице такие части с кнопками или полями. Номера в списке не меняются, пока страница открыта.
_FIND_JS = """() => {
  const known = window.__qaShadows = window.__qaShadows || [], found = [];
  const CONTROLS = 'input,select,textarea,button,[role],[draggable],[contenteditable],[onclick]';
  const walk = (root, depth) => {
    for (const e of root.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      if (e.getBoundingClientRect().height > 1 && e.shadowRoot.querySelector(CONTROLS)) {
        if (!known.includes(e.shadowRoot)) known.push(e.shadowRoot);
        found.push(known.indexOf(e.shadowRoot));
      }
      if (depth < 4) walk(e.shadowRoot, depth + 1);
    }
  };
  walk(document, 0);
  return found;
}"""
# Подставляет скрытую часть вместо страницы: остальному коду незачем знать, что вопрос лежит не в самом document.
_AS_DOCUMENT_JS = """root => {
  const parts = [...root.children].filter(e => !/^(STYLE|SCRIPT|LINK|TEMPLATE)$/.test(e.tagName));
  const size = e => (e.innerText || '').length;
  const body = parts.length ? parts.reduce((a, b) => size(b) > size(a) ? b : a) : root.host;
  const own = ['querySelector', 'querySelectorAll', 'getElementById', 'elementFromPoint', 'elementsFromPoint', 'activeElement'];
  return new Proxy(document, {get: (page, name) => {
    if (name === 'body') return body;
    const value = own.includes(name) ? root[name] : page[name];
    return typeof value === 'function' ? value.bind(own.includes(name) ? root : page) : value;
  }});
}"""


class ShadowFrame:
    """Скрытая часть страницы, которая ведёт себя как фрейм. Всё, чего у неё нет своего, берёт у настоящего фрейма."""

    def __init__(self, owner: Any, number: int) -> None:
        self.owner = owner   # фрейм, внутри которого она лежит
        self._number = number

    async def evaluate(self, js: str, arg: Any = None) -> Any:
        return await self.owner.evaluate(
            f"([number, arg]) => {{ const root = (window.__qaShadows || [])[number]; if (!root || !root.host.isConnected) return null;\n"
            f"const page = ({_AS_DOCUMENT_JS})(root);\nreturn (document => ({js}\n))(page)(arg); }}", [self._number, arg])

    def __getattr__(self, name: str) -> Any:
        return getattr(self.owner, name)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ShadowFrame) and (self.owner, self._number) == (other.owner, other._number)

    def __hash__(self) -> int:
        return hash((self.owner, self._number))


def real_frame(frame: Any) -> Any:
    """Настоящий фрейм: его адрес нужен, чтобы потом найти тест снова."""
    return frame.owner if isinstance(frame, ShadowFrame) else frame


async def find_shadows(frame: Any) -> list[ShadowFrame]:
    return [ShadowFrame(frame, number) for number in await frame.evaluate(_FIND_JS) or []]
