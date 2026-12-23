"""Какие модели установлены в Ollama. Сами модели при этом не загружаются."""
import httpx
import ollama

_TIMEOUT = 5   # сек


def installed_models() -> list[str] | None:
    """Названия по алфавиту. None — Ollama не отвечает."""
    try:
        found = ollama.Client(timeout=_TIMEOUT).list().models
    except (ConnectionError, httpx.TransportError):
        return None
    return sorted(model.model for model in found if model.model)
