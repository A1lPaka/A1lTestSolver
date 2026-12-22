"""Подключение к Chrome: список вкладок и поиск нужной вкладки."""
import asyncio
import json
import time
import urllib.request

from .config import PORT

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # в обход прокси


def _cdp_get(path: str, port: int = PORT):
    with _opener.open(f"http://127.0.0.1:{port}{path}", timeout=3) as resp:
        body = resp.read().decode("utf-8")
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return body


def get_tabs_info(port: int = PORT) -> tuple[str, list[dict]]:
    """WebSocket-адрес браузера и список обычных вкладок (с их targetId)."""
    ws_url = _cdp_get("/json/version", port)["webSocketDebuggerUrl"]
    pages = [
        t for t in _cdp_get("/json", port)
        if t.get("type") == "page"
        and not t.get("url", "").startswith(("devtools://", "chrome-extension://"))
    ]
    return ws_url, pages


def activate_tab(target_id: str, port: int = PORT) -> None:
    """Выводит вкладку на передний план по её targetId (без Playwright)."""
    _cdp_get(f"/json/activate/{target_id}", port)


async def _wait_page_by_target(browser, target_id: str, timeout: float = 8.0):
    """Находит playwright-страницу для вкладки с данным targetId (она появляется не мгновенно)."""
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        for ctx in browser.contexts:
            for page in list(ctx.pages):
                try:
                    s = await ctx.new_cdp_session(page)
                    try:
                        tid = (await s.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
                    finally:
                        await s.detach()
                except Exception:
                    continue  # вкладка закрылась, пока мы её перебирали
                if tid == target_id:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=max(1, deadline - time.perf_counter()) * 1000)
                    except Exception:
                        pass
                    return page
        await asyncio.sleep(0.2)
    return None
