"""Проверка до запуска: работает ли Ollama и есть ли в ней нужная модель."""
import httpx
import ollama

_TIMEOUT = 10   # сек: Ollama отвечает сразу, а если занята — чуть позже


def check_model(model: str) -> None:
    """Всё в порядке — ничего не делает, иначе ошибка с понятным текстом. Без этой проверки browser-use делает
    12 неудачных шагов и просто останавливается."""
    try:
        ollama.Client(timeout=_TIMEOUT).show(model)
    except (ConnectionError, httpx.TransportError) as error:
        raise RuntimeError("Ollama не отвечает. Запустите её и попробуйте ещё раз.") from error
    except ollama.ResponseError as error:
        if error.status_code != 404:
            raise
        raise RuntimeError(f"В Ollama нет модели {model}. Скачать её: ollama pull {model}") from error
