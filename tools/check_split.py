"""Проверка деления original/agent.py на модули папки solver/.

Запуск из папки A1lTestSolver:  ..\\venv\\Scripts\\python.exe tools\\check_split.py

Показывает:
  - что перенесено с изменениями, перенесено дважды или появилось лишнего;
  - какие имена в модулях не определены (забыли импорт);
  - что ещё не перенесено (это не ошибка, пока идут этапы 1-5).
Код самих модулей не запускается, файлы только читаются.
"""
import ast
import builtins
import symtable
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = ROOT / "original" / "agent.py"
PACKAGE = ROOT / "solver"

# Разрешённые отличия: имя функции -> список замен (было, стало).
# Всё остальное в функции по-прежнему должно совпасть с оригиналом.
# Пример: "ask_tabs": [("REF_WORK", "notes.REF_WORK")]
ALLOWED: dict[str, list[tuple[str, str]]] = {}


def read(path):
    return path.read_text(encoding="utf-8")


def target_names(target):
    """Имена слева от «=»: X = 1, а также X, Y = 1, 2."""
    return [n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]


def pieces(source):
    """Куски верхнего уровня: [(имя, текст, номер строки)]. Импорты и описание файла пропускаем."""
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
        result.append((name, text, start))
    return result


def undefined_names(source, filename):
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


def import_problems(source, defined, rebound):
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


def main():
    original_source = read(ORIGINAL)
    original = pieces(original_source)
    expected = {name: text for name, text, _ in original}
    if len(expected) != len(original):
        sys.exit("В оригинале есть куски с одинаковым именем: скрипт на это не рассчитан")
    rebound = {n for node in ast.walk(ast.parse(original_source)) if isinstance(node, ast.Global) for n in node.names}

    sources = {p.stem: read(p) for p in sorted(PACKAGE.glob("*.py"))}
    moved = {module: pieces(source) for module, source in sources.items()}
    defined = {module: {n for name, _, _ in items for n in name.split(", ")} for module, items in moved.items()}

    problems, places = [], {}
    for module, items in moved.items():
        for name, text, line in items:
            where = f"solver/{module}.py:{line}"
            places.setdefault(name, []).append(where)
            if name not in expected:
                problems.append(f"ЛИШНЕЕ          {name}  ({where})")
                continue
            want = expected[name]
            for old, new in ALLOWED.get(name, []):
                if old not in want:
                    problems.append(f"ЗАМЕНА НЕ НУЖНА {name}: в оригинале нет {old!r}")
                want = want.replace(old, new)
            if text != want:
                problems.append(f"ОТЛИЧАЕТСЯ      {name}  ({where})")
        for name in sorted(undefined_names(sources[module], module)):
            problems.append(f"НЕ ОПРЕДЕЛЕНО   {name}  (solver/{module}.py)")
        for text in import_problems(sources[module], defined, rebound):
            problems.append(f"ИМПОРТ          {text}  (solver/{module}.py)")
    for name, where in places.items():
        if len(where) > 1:
            problems.append(f"ДВАЖДЫ          {name}  ({', '.join(where)})")

    left = [(name, line) for name, _, line in original if name not in places]
    for module, items in moved.items():
        print(f"solver/{module}.py: {len(items)}")
    print(f"\nПеренесено {len(original) - len(left)} из {len(original)}.")
    if left:
        print("Ещё не перенесено (строка в оригинале):")
        print("  " + ", ".join(f"{name} ({line})" for name, line in left))
    print(f"\nПроблем: {len(problems)}" if problems else "\nПроблем нет.")
    for p in problems:
        print("  " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
