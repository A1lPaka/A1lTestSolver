# A1lTestSolver

Программа с окном (PySide6, стиль Windows 98), которая запускает агента для онлайн-тестов на локальной модели Ollama или через режим ИИ в поиске Google.

Запуск: двойной щелчок по `start_window.bat`.

- `original/agent.py` — исходный агент одним файлом, для сравнения. Не менять.
- `design/` — прикидки окон.
- `app/` — программа целиком: `python -m app`. Связывает окно с агентом.
- `solver/` — сам агент.
- `ui/` — окно в стиле Windows 98. Витрина всех деталей: `python -m ui.showcase`.

Деление начато с версии agent.py от 2026-12-22, SHA-256 `ddd61938efa119a08f3e88e56a115e82b4f29c3cf8b0fc36b57862da738892a5`.

## Авторы

- [A1lPaka](https://github.com/A1lPaka): дизайн приложения и продуктовый дизайн.
- [FirtstSecondLast](https://github.com/FirtstSecondLast): автор идеи и тестер.
- [Claude](https://claude.com/claude-code): код.
