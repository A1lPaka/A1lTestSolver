"""Точные расчёты без модели: тональности, шифр сдвига, матрицы."""
import re


# Расшифровать / зашифровать слово, собрать анаграмму: ответ получается по правилу, в интернете его нет.
# «Кто придумал шифр Цезаря?», «Расшифруйте аббревиатуру ООН» — вопросы на знание, сюда не входят.
_CIPHER_TASK_RE = re.compile(
    r"(?=.*(?:(?:рас|за|де)шифр(?:уй|ова[тн])|закодирова|раскодир|декодир))"
    r"(?=.*(?:цезар|виженер|атбаш|сдвиг|сдвинут|ключ|алфавит|номер\w*\s+букв|шифр(?:ом|а|е)\b))"
    r"(?!.*(?:аббревиатур|сокращени))|анаграмм\w*.*[А-ЯЁA-Z]{4}|[А-ЯЁA-Z]{4}.*анаграмм", re.I | re.S)
_CAPS_WORD_RE = re.compile(r"(?<![А-ЯЁA-Zа-яёa-z])(?:[А-ЯЁ]{3,}|[A-Z]{3,})(?![А-ЯЁA-Zа-яёa-z])")


def _is_cipher_task(text: str) -> bool:
    return bool(_CIPHER_TASK_RE.search(text) and _CAPS_WORD_RE.search(text))


# Построить гамму / аккорд / интервал: выводится по правилу, а поиск приносит общие статьи.
# «Кто ввёл понятие тональности?» сюда не входит — это знание.
_MUSIC_RE = re.compile(
    r"(?i)^(?!.*\b(?:кто|когда|в каком году)\b)(?=.*(?:"
    r"(?:параллельн|одноим[её]нн|тональност|гамм[аыеу]\b|трезвучи|септаккорд|аккорд)[^?]*(?:мажор|минор|бемол|диез|\bот\s+(?:до|ре|ми|фа|соль|ля|си)\b)"
    r"|(?:мажор|минор)[^?]*(?:параллельн|тональност|трезвучи|аккорд|ключев)"
    r"|(?:сколько|какой)\b[^?]*(?:полутон|знак\w* при ключе|ключев\w+ знак)))", re.S)
_FIFTHS = {"фа": -1, "до": 0, "соль": 1, "ре": 2, "ля": 3, "ми": 4, "си": 5}   # квинтовый круг


def _music_facts(text: str) -> str:
    """Точные сведения о тональности из вопроса и таблица интервалов: считает скрипт, а не модель."""
    if not _MUSIC_RE.search(text):
        return ""
    def name(k):   # номер на квинтовом круге → «ми-бемоль»
        alt, base = divmod(k + 1, 7)
        return [n for n, v in _FIFTHS.items() if v == base - 1][0] + {
            0: "", 1: "-диез", -1: "-бемоль", 2: "-дубль-диез", -2: "-дубль-бемоль"}.get(alt, "?")
    out = []
    for n, acc, mode in dict.fromkeys(re.findall(
            r"\b(до|ре|ми|фа|соль|ля|си)(?:[- ]?(бемоль|диез))?[- ]?(мажор|минор)", text.lower())):
        k = _FIFTHS[n] + {"бемоль": -7, "диез": 7}.get(acc, 0)
        major = mode == "мажор"
        sig = k if major else k - 3
        third = k + 4 if major else k - 3
        out.append(f"{name(k)} {mode}: знаков при ключе — {abs(sig)}{' диез.' if sig > 0 else ' бемол.' if sig < 0 else ''}; "
                   f"параллельная тональность — {name(k + 3) + ' минор' if major else name(k - 3) + ' мажор'}; "
                   f"одноимённая — {name(k)} {'минор' if major else 'мажор'}; тоническое трезвучие — "
                   f"{name(k)}, {name(third)}, {name(k + 1)}; доминантсептаккорд — "
                   f"{name(k + 1)}, {name(k + 5)}, {name(k + 2)}, {name(k - 1)}")
    if re.search(r"полутон|интервал", text, re.I):
        out.append("полутонов в интервалах: м. секунда 1, б. секунда 2, м. терция 3, б. терция 4, ч. кварта 5, тритон 6, "
                   "ч. квинта 7, м. секста 8, б. секста 9, м. септима 10, б. септима 11, октава 12")
    return "Скрипт рассчитал точно: " + ". ".join(out) + "." if out else ""


def _shift_table(text: str) -> str:
    """Шифр сдвига (Цезаря): модели плохо отсчитывают буквы, скрипт — безошибочно. Возвращает зашифрованное
    слово, сдвинутое по алфавиту; что из этого ответ, решает модель."""
    if not (_is_cipher_task(text) and re.search(r"цезар|сдвиг|сдвинут", text, re.I)) or re.search(r"виженер", text, re.I):
        return ""
    word = _CAPS_WORD_RE.findall(text)[-1]
    ru = bool(re.match(r"[А-ЯЁ]", word))
    abc = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ" if ru else "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if ru and re.search(r"\b32\b|без\s+(?:буквы\s+)?[«\"]?ё", text, re.I) and "Ё" not in word:
        abc = abc.replace("Ё", "")
    move = lambda k: "".join(abc[(abc.index(c) + k) % len(abc)] for c in word)
    m = (re.search(r"(?:сдви\w+)\D{0,40}?(\d{1,2})\b", text, re.I)
         or re.search(r"\b(\d{1,2})\s+(?:букв|позици)\w*\s+(?:впер|наз|влев|вправ)", text, re.I))
    if m and 0 < int(m.group(1)) < len(abc):
        k = int(m.group(1))
        return (f"Скрипт сдвинул «{word}» по алфавиту: на {k} назад — {move(-k)}; на {k} вперёд — {move(k)}. "
                "Буквы посчитаны точно, не пересчитывай: если шифровали сдвигом вперёд, расшифровка — назад, и наоборот.")
    return (f"Скрипт сдвинул «{word}» по алфавиту назад (буквы посчитаны точно, найди осмысленное слово): "
            + "; ".join(f"{k} — {move(-k)}" for k in range(1, len(abc))))


def _matrix_facts(text: str) -> str:
    """Определитель и миноры матриц из вопроса ([[2, 3], [4, -5]]), посчитанные точно: модель путает знаки."""
    from fractions import Fraction
    if not re.search(r"определител|минор|алгебраическ\w* дополнен|детерминант|\bdet\b", text, re.I):
        return ""

    def det(m):
        return m[0][0] if len(m) == 1 else sum((-1) ** j * m[0][j] * det([r[:j] + r[j + 1:] for r in m[1:]]) for j in range(len(m)))
    out = []
    for found in re.finditer(r"(?:\b([A-ZА-Я])\s*=\s*)?\[\s*(\[[^\[\]]+\](?:\s*,?\s*\[[^\[\]]+\])+)\s*\]", text):
        try:
            m = [[Fraction(x.strip().replace("−", "-").replace("–", "-").replace(" ", "")) for x in row.split(",")]
                 for row in re.findall(r"\[([^\[\]]+)\]", found[2])]
        except ValueError:
            continue   # в матрице буквы — считать нечего
        n = len(m)
        if not 2 <= n <= 4 or any(len(r) != n for r in m):
            continue
        fact = f"матрица {found[1] or ''}: определитель = {det(m)} (у транспонированной такой же)"
        if re.search(r"минор|дополнен", text, re.I):
            mn = {(i + 1, j + 1): det([r[:j] + r[j + 1:] for k, r in enumerate(m) if k != i]) for i in range(n) for j in range(n)}
            fact += "; миноры по убыванию: " + ", ".join(f"M{i}{j} = {v}" for (i, j), v in sorted(mn.items(), key=lambda x: -x[1]))
            # «сумма миноров M_13 + M_31»: считаем и само выражение
            for ex in re.finditer(r"M_?\d\d(?:\s*[-+−–]\s*M_?\d\d)+", text):
                parts = re.findall(r"([-+−–]?)\s*M_?(\d)(\d)", ex[0])
                if all((int(i), int(j)) in mn for _, i, j in parts):
                    fact += f"; {ex[0]} = " + str(sum((1 if sg in ("", "+") else -1) * mn[int(i), int(j)] for sg, i, j in parts))
            if re.search(r"дополнен", text, re.I):
                fact += "; алгебраические дополнения: " + ", ".join(f"A{i}{j} = {(-1) ** (i + j) * v}" for (i, j), v in mn.items())
        out.append(fact)
    return "; ".join(out)
