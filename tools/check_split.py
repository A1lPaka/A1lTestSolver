"""Проверка деления original/agent.py на модули папки solver/.

Запуск из папки A1lTestSolver:  ..\\venv\\Scripts\\python.exe tools\\check_split.py

Показывает:
  - что перенесено с изменениями, перенесено дважды или появилось лишнего;
  - что потерялось: по списку TRANSFERRED должно быть в solver/, но его там нет;
  - какие имена в модулях не определены (забыли импорт);
  - что ещё не перенесено (это не ошибка, пока идут этапы 1-5).
Код самих модулей не запускается, файлы только читаются.
"""
import ast
import builtins
import symtable
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = ROOT / "original" / "agent.py"
PACKAGE = ROOT / "solver"

# Разрешённые отличия: имя функции -> список замен (было, стало).
# Всё остальное в функции по-прежнему должно совпасть с оригиналом.
# Пример: "ask_tabs": [("REF_WORK", "notes.REF_WORK")]
# Логи и история лежат рядом с папкой solver/, а не внутри неё: поднимаемся на уровень выше.
_PARENT_FOLDER = ("os.path.dirname(os.path.abspath(__file__))",
                  "os.path.dirname(os.path.dirname(os.path.abspath(__file__)))")
ALLOWED: dict[str, list[tuple[str, str]]] = {
    "_history_path": [_PARENT_FOLDER],
    "setup_full_log": [_PARENT_FOLDER],
}

# Уже перенесённые строки original/agent.py (первая, последняя). Каждый этап дописывает свои.
# Без этого списка пропавшую константу не отличить от той, до которой очередь ещё не дошла.
TRANSFERRED: list[tuple[int, int]] = [
    (65, 157),      # этап 1: config.py
    (1272, 2469),   # этап 1: page_js.py
    (2878, 2888), (2892, 2925), (2939, 2957), (3163, 3193),   # этап 1: solvers.py
    (188, 225),     # этап 2: page_js.py
    (565, 566), (578, 579), (791, 800), (929, 930), (5402, 5409),   # этап 2: text.py
    (2471, 2536), (2598, 2875), (2928, 2936), (2960, 3160), (3196, 3273),   # этап 2: questions.py
    (502, 531), (5497, 5676),   # этап 2: report.py
    (159, 184), (1250, 1271),   # этап 3: browser.py
    (228, 340), (803, 926), (933, 1240),   # этап 3: notes.py
    (600, 600), (605, 787),     # этап 3: search.py
    (602, 602), (1243, 1247),   # этап 3: text.py
    (3276, 4867), (4872, 4872),   # этап 4: driver.py
]


@dataclass(frozen=True)
class Piece:
    """Кусок верхнего уровня: функция, класс, константа или отдельная команда."""
    name: str
    text: str
    line: int


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def target_names(target: ast.AST) -> list[str]:
    """Имена слева от «=»: X = 1, а также X, Y = 1, 2."""
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]


def pieces(source: str) -> list[Piece]:
    """Делит файл на куски верхнего уровня. Импорты и описание файла пропускаем."""
    lines = source.splitlines()
    result = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        text = "\n".join(line.rstrip() for line in lines[start - 1:node.end_lineno])
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = node.name
        else:
            targets = getattr(node, "targets", None) or [getattr(node, "target", None)]
            names = [n for t in targets if t is not None for n in target_names(t)]
            # у «if ...:» и простых вызовов имени нет, узнаём их по первой строке
            name = ", ".join(names) or "«" + text.splitlines()[0][:70] + "»"
        result.append(Piece(name, text, start))
    return result


def undefined_names(source: str, filename: str) -> set[str]:
    """Имена, которые модуль использует, но нигде не определяет и не импортирует."""
    top = symtable.symtable(source, filename, "exec")
    known = {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    known |= set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__"}
    missing = set()

    def walk(table):
        for s in table.get_symbols():
            if (table is top or s.is_global()) and s.get_name() not in known:
                missing.add(s.get_name())
        for child in table.get_children():
            walk(child)

    walk(top)
    return missing


def import_problems(source: str, defined: dict[str, set[str]], rebound: set[str]) -> Iterator[str]:
    """Импорты внутри solver/: есть ли такое имя в том модуле и можно ли его импортировать напрямую."""
    tree = ast.parse(source)
    modules = {}   # как модуль назван здесь -> файл
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level == 0 and (node.module or "").split(".")[0] != PACKAGE.name:
            continue
        module = (node.module or "") if node.level else node.module.partition(".")[2]
        for alias in node.names:
            if not module:   # from . import notes
                if alias.name in defined:
                    modules[alias.asname or alias.name] = alias.name
                else:
                    yield f"нет модуля {alias.name}"
            elif module not in defined:
                yield f"нет модуля {module}"
            elif alias.name not in defined[module]:
                yield f"в {module} нет имени {alias.name}"
            elif alias.name in rebound:
                yield f"{alias.name} меняется через global: нужно {module}.{alias.name}, а не from {module} import"
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in modules:
            module = modules[node.value.id]
            if node.attr not in defined[module]:
                yield f"в {module} нет имени {node.attr}"


def rebound_names(source: str) -> set[str]:
    """Имена, которым функции присваивают новое значение через global."""
    return {name for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Global) for name in node.names}


def expected_text(piece: Piece) -> str:
    """Каким кусок должен быть в solver/: текст оригинала с разрешёнными заменами."""
    text = piece.text
    for old, new in ALLOWED.get(piece.name, []):
        text = text.replace(old, new)
    return text


def compare_problems(original: list[Piece], moved: dict[str, list[Piece]]) -> Iterator[str]:
    """Сверяет куски с оригиналом: лишние, изменённые, перенесённые дважды и потерянные."""
    expected = {piece.name: expected_text(piece) for piece in original}
    places = defaultdict(list)
    for module, items in moved.items():
        for piece in items:
            where = f"solver/{module}.py:{piece.line}"
            places[piece.name].append(where)
            if piece.name not in expected:
                yield f"ЛИШНЕЕ          {piece.name}  ({where})"
            elif piece.text != expected[piece.name]:
                yield f"ОТЛИЧАЕТСЯ      {piece.name}  ({where})"
    for name, where in places.items():
        if len(where) > 1:
            yield f"ДВАЖДЫ          {name}  ({', '.join(where)})"
    for piece in original:
        if piece.name not in places and any(first <= piece.line <= last for first, last in TRANSFERRED):
            yield f"ПОТЕРЯНО        {piece.name}  (строка {piece.line} оригинала)"


def allowed_problems(original: list[Piece]) -> Iterator[str]:
    """Устаревшие записи в ALLOWED: такого текста в оригинале нет."""
    texts = {piece.name: piece.text for piece in original}
    for name, changes in ALLOWED.items():
        for old, _ in changes:
            if old not in texts.get(name, ""):
                yield f"ЗАМЕНА НЕ НУЖНА {name}: в оригинале нет {old!r}"


def name_problems(sources: dict[str, str], moved: dict[str, list[Piece]], rebound: set[str]) -> Iterator[str]:
    """Забытые и неверные импорты в каждом модуле."""
    defined = {module: {name for piece in items for name in piece.name.split(", ")} for module, items in moved.items()}
    for module, source in sources.items():
        for name in sorted(undefined_names(source, module)):
            yield f"НЕ ОПРЕДЕЛЕНО   {name}  (solver/{module}.py)"
        for text in import_problems(source, defined, rebound):
            yield f"ИМПОРТ          {text}  (solver/{module}.py)"


def print_report(original: list[Piece], moved: dict[str, list[Piece]], problems: list[str]) -> None:
    done = {piece.name for items in moved.values() for piece in items}
    left = [piece for piece in original if piece.name not in done]
    for module, items in moved.items():
        print(f"solver/{module}.py: {len(items)}")
    print(f"\nПеренесено {len(original) - len(left)} из {len(original)}.")
    if left:
        print("Ещё не перенесено (строка в оригинале):")
        print("  " + ", ".join(f"{piece.name} ({piece.line})" for piece in left))
    print(f"\nПроблем: {len(problems)}" if problems else "\nПроблем нет.")
    for problem in problems:
        print("  " + problem)


def main() -> int:
    original_source = read(ORIGINAL)
    original = pieces(original_source)
    if len({piece.name for piece in original}) != len(original):
        sys.exit("В оригинале есть куски с одинаковым именем: скрипт на это не рассчитан")
    sources = {path.stem: read(path) for path in sorted(PACKAGE.glob("*.py"))}
    moved = {module: pieces(source) for module, source in sources.items()}
    problems = [
        *compare_problems(original, moved),
        *allowed_problems(original),
        *name_problems(sources, moved, rebound_names(original_source)),
    ]
    print_report(original, moved, problems)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
