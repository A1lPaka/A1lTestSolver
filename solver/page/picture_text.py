"""Подготовка картинок и текста с них для модели."""
import io
import re

from PIL import Image


def plain_latex(t: str) -> str:
    """LaTeX → обычная запись: \\begin{pmatrix} 2 & 3 \\\\ 4 & -5 \\end{pmatrix} → [[2, 3], [4, -5]]."""
    def matrix(m):
        rows = [r for r in re.split(r"\\\\", m[1]) if r.strip()]
        return "[" + ", ".join("[" + ", ".join(c.strip() for c in r.split("&")) + "]" for r in rows) + "]"
    t = re.sub(r"\\begin\{\w*matrix\}(.*?)\\end\{\w*matrix\}", matrix, t.replace("$", " "), flags=re.S)
    for a, b in (("\\cdot", "·"), ("\\times", "×"), ("\\ldots", "…"), ("\\dots", "…")):
        t = t.replace(a, b)
    t = re.sub(r"\\(?:text|mathrm|mathbf)\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"_\{(\w+)\}", r"_\1", t)
    return " ".join(t.split())


def enlarge(jpeg: bytes) -> bytes:
    """Снимок вдвое крупнее. Не вышло — возвращаем как был."""
    try:
        im = Image.open(io.BytesIO(jpeg)).convert("RGB")
        out = io.BytesIO()
        im.resize((im.width * 2, im.height * 2), Image.LANCZOS).save(out, "JPEG", quality=88)
        return out.getvalue()
    except Exception:
        return jpeg
