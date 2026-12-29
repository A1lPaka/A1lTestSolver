# Схема классов

Как устроен агент после этапов 5.2–5.6. Поведение осталось как у `original/agent.py`, изменилось только устройство кода.

## Главная мысль

Раньше почти всё делал один класс `QuizDriver`: находил вопросы, описывал их модели, ставил ответы, жал кнопки, искал подсказки. Это было 1600 строк, и в них трудно что-то поменять, не задев остальное.

Теперь это бригада: у каждого одна работа, а `TestSession` — бригадир, который решает, чья сейчас очередь.

```mermaid
flowchart TD
    Console[ConsoleApp: консоль] --> Printer[EventPrinter: события словами]
    Console --> Run[TestRun: один запуск от начала до отчёта]
    Run --> Notes[NotesReader, ReferenceLibrary: конспекты]
    Run --> Model[QuizModel: модель]
    Run --> Report[Report, RunHistory: отчёт и журнал]
    Model --> Actions[AgentActions: что модель может сделать]
    Actions --> Session[TestSession: бригадир]
    Session --> Research[Researcher: поиск по вопросу целиком]
    Research --> Search[WebSearch: три поисковика сразу и сами сайты]
    Research --> Ai[AiAdviser: режим ИИ Google, запасной]
    Session --> Reader[QuestionReader: находит вопросы]
    Session --> Describer[QuestionDescriber: объясняет вопрос модели]
    Session --> Writers[AnswerWriter: ставит ответ]
    Session --> Navigator[Navigator: жмёт «Далее»]
    Session --> Finish[FinishGuard: можно ли заканчивать]
    Describer --> Solvers[FactSolver: точные расчёты]
    Describer --> Notes
```

Стрелка значит «пользуется». Стрелок назад нет: например, `QuestionReader` ничего не знает ни о модели, ни о бригадире.

## Кто за что отвечает

### Вопросы: `solver/questions/` (этап 5.2, готово)

| Класс | Что делает | Файл |
|---|---|---|
| `QuestionType` | список видов вопроса: один ответ, несколько, ввод, список, пары, порядок, перетаскивание, таблица | `question.py` |
| `Question` | один вопрос: текст, вид, варианты, отвечен ли | `question.py` |
| `Option`, `InputField`, `Row`, `Card`, `Place`, `Picture`, `PairColumns`, `Table` | части вопроса: вариант, поле, строка со списком, карточка, место для неё, картинка, столбцы пар, таблица | `question.py` |
| `QuestionCleaner` | убирает лишнее, что сайт показал рядом с вопросами: кнопки, экран результата, повторы | `cleaner.py` |
| `QuestionTextCleaner` | убирает из текста вопроса шапку сайта и подписи | `cleaner.py` |
| `QuestionRules` | о чём вопрос: опрос, расчёт, дата, правописание, смысл текста | `rules.py` |
| `QuestionDifficulty` | почему вопрос сложный и модели нужно подумать | `difficulty.py` |
| `OptionMatcher` | находит вариант по тексту модели, даже с опечаткой | `matching.py` |
| `SearchEvidence` | за какой вариант один найденный текст | `evidence.py` |
| `StressQuestion` | вопрос на ударение: что искать и какой вариант подтвердился | `stress.py` |

### Расчёты: `solver/solvers/` (этап 5.2, готово)

Общий класс `FactSolver`: `recognizes` — «это моя тема?», `facts` — «что могу посчитать точно?». Наследники: `MatrixSolver`, `LinearSystemSolver`, `MusicSolver`, `CipherSolver`. Новый расчёт — это новый наследник и строка в `solvers/__init__.py`.

### Чтение страницы: `solver/page/` (этап 5.3, готово)

Эти классы на вопросы не отвечают и кнопки теста не нажимают.

| Класс | Что делает | Файл |
|---|---|---|
| `TestPage` | вкладка с тестом: подключение, фреймы, прокрутка, всплывающие окна | `test_page.py` |
| `QuestionReader` | находит вопросы и кнопки | `reader.py` |
| `PageSnapshot`, `PageButton` | что нашлось на странице за один взгляд | `snapshot.py` |
| `QuestionWaiter` | ждёт, пока сайт дорисует следующий вопрос | `waiter.py` |
| `ProgressCounter` | помнит самый дальний «Вопрос 7 из 10» | `progress.py` |
| `PictureReader` | снимок вопроса и чтение текста с картинки | `pictures.py` |
| `PictureLabels` | подписи к картинкам из поиска в Яндексе | `picture_labels.py` |
| `PassagePicker` | отрывки из конспекта к вопросу и есть ли в них ответ | `passages.py` |
| `QuestionDescriber` | объясняет модели один вопрос | `describer.py` |
| `QuestionBody` и наследники | часть описания, своя для каждого вида вопроса | `bodies.py` |
| `PageDescriber`, `PageView` | собирает весь блок «ВОПРОСЫ НА СТРАНИЦЕ» | `describer.py` |
| `QuestionLines` | помнит тексты вопросов, чтобы условие задачи не сошло за результат теста | `question_lines.py` |
| `ResultReader`, `ScoreText` | узнаёт страницу результата и находит в тексте балл | `result.py` |
| `ResultPlace` | где искать балл, когда от Chrome уже отключились: фрейм и тексты вопросов | `result.py` |

### Ход теста: `solver/session/` (этап 5.4, готово)

| Класс | Что делает | Файл |
|---|---|---|
| `TestSession` | бригадир: решает, чья очередь, и зовёт остальных | `session.py` |
| `TestSubject` | о чём тест: тема, произведение, опрос ли это | `subject.py` |
| `AnswerBook`, `AnswerRecord` | память: что отвечено, что не получилось, что пропущено | `answer_book.py` |
| `Answerer` | один ответ модели: прощает опечатки, ставит, записывает | `answerer.py` |
| `Navigator` | кнопки «Далее», «Ответить», «Продолжить»; финальную не нажимает | `navigator.py` |
| `FinishGuard` | проверяет, что неотвеченных вопросов не осталось | `finish_guard.py` |
| `SearchPlanner` | нужен ли поиск по вопросу и какой запрос | `search_planner.py` |
| `Researcher` | поиск по вопросу целиком: хватает ли найденного, звать ли режим ИИ | `researcher.py` |
| `SearchReport` | короткий текст о найденном для модели | `search_report.py` |
| `AiAdviser` | запасной источник: спрашивает режим ИИ и находит названный вариант | `ai_adviser.py` |
| `AiPrompt` | текст запроса: вопрос и варианты, без личных данных | `ai_prompt.py` |
| `SearchHints` | помнит итоги поиска и объясняет их модели: сходятся источники, спорят или ответа нет | `search_hints.py` |

`SearchPlanner`, `SearchHints`, `AnswerBook`, `Answerer` и `TestSubject` добавлены к первому плану: без них `TestSession` остался бы слишком большим.

### Ответы: `solver/answers/` (этап 5.4, готово)

Общий класс `AnswerWriter` с методом `write(вопрос, значения)`. Не вышло — он сообщает об этом ошибкой `AnswerError`, её текст читает модель. На каждый способ ответа свой наследник:

| Класс | Вид вопроса | Файл |
|---|---|---|
| `SingleChoiceWriter` | один вариант | `choice.py` |
| `MultiChoiceWriter` | несколько вариантов | `choice.py` |
| `GridWriter` | таблица | `choice.py` |
| `TextWriter` | ввод текста и ползунок | `text.py` |
| `DropdownWriter` | выпадающие списки, обычные и самодельные | `dropdown.py` |
| `OrderWriter` | расставить по порядку | `order.py` |
| `PairClickWriter` | соединить пары кликами | `pairs.py` |
| `CardDragWriter` | перетащить карточки на места | `cards.py` |

Сама мышь — отдельный класс `Mouse` (клик и перетаскивание): им пользуются почти все наследники и `Navigator`.

### Источники: `solver/sources/` (этап 5.5, готово)

Откуда программа берёт сведения для ответа. О странице теста и о модели эти классы ничего не знают.

| Класс | Что делает | Файл |
|---|---|---|
| `Chrome`, `ChromeTab` | список вкладок, описание страницы и показ нужной вкладки | `chrome.py` |
| `BackgroundTabs` | открывает и закрывает фоновые вкладки | `background_tabs.py` |
| `NotesReader`, `Notes` | читает конспекты из вкладок и готовит из них часть задания | `notes_reader.py` |
| `PdfReader` | достаёт текст из PDF | `pdf_reader.py` |
| `ReferenceLibrary`, `Passage` | хранит тексты и находит отрывки к вопросу | `library.py` |
| `TestTitle` | что понятно из заголовка: тема, произведение, опрос | `test_title.py` |
| `LiteraryWork` | произведение: название, автор и тот ли текст скачан | `test_title.py` |
| `BookFinder`, `BookText` | ищет полный текст произведения | `book_finder.py` |
| `WebSearch`, `SearchFindings` | спрашивает все поисковики сразу, при нужде зовёт чтение сайтов, считает лимит | `web_search.py` |
| `SearchEngine` | один поисковик: открыть выдачу, прочитать, запомнить неудачи | `search_engine.py` |
| `SourceMerger`, `Source`, `SearchHit`, `EngineAnswer`, `SourceKind` | общий список сайтов без повторов | `search_results.py` |
| `VoteCounter`, `Verdict`, `Agreement` | сколько независимых источников за каждый вариант и сходятся ли они | `source_votes.py` |
| `SiteReader` | глубокий поиск: абзацы с самих сайтов | `site_reader.py` |
| `AiMode` | спрашивает режим ИИ Google, ждёт ответ, после двух неудач подряд выключается | `ai_mode.py` |
| `AiModePage`, `AiPageState` | **всё, что зависит от страницы Google**: адрес, где ответ, дописан ли он, капча | `ai_mode_page.py` |
| `IncognitoPage` | одно свёрнутое окно инкогнито на весь тест | `incognito.py` |
| `ImageSearch`, `ImageLabel` | поиск по картинке | `image_search.py` |

К первому плану добавлены `BackgroundTabs` (фоновые вкладки нужны трём видам поиска) и `LiteraryWork` (вместо общей переменной `REF_WORK`). `ChromeTab`, `Notes`, `Passage`, `BookText`, `SearchFindings`, `Source`, `ImageLabel` — просто данные, без своей работы.

JavaScript для этих страниц лежит рядом, в `page_scripts.py`. Подключение к Chrome и поиск вкладки по id — функции в `chrome.py`: памяти у них нет.

### Модель: `solver/model/` (этап 5.6, готово)

| Класс | Что делает | Файл |
|---|---|---|
| `QuizModel` | разговор с Ollama: добавляет к шагу вопросы, повторяет неудачный шаг, выгружает модель | `quiz_model.py` |
| `ThinkingPolicy`, `Thinking` | решает, думать ли на этом шаге, и почему | `thinking.py` |
| `ThinkingLog` | пишет размышления в лог и обрывает их, если модель пошла по кругу | `thinking_log.py` |
| `ReplyFixer` | исправляет ответ модели: пустое действие, расхождение с её же рассуждением | `reply_fixer.py` |
| `GuessCheck` | вместо догадки сначала запускает поиск | `guess_check.py` |
| `ReplyMemory` | понимает поле memory: какой ответ назвала модель и уверена ли она | `reply.py` |
| `AgentActions` | действия: ответить, кликнуть, перетащить, искать, закончить | `actions.py` |
| `ClickGuard` | какие кнопки модели нажимать нельзя: финальную, «Начать» заново, «Далее» раньше времени | `click_guard.py` |
| `ElementDragger` | перетаскивает элемент настоящими движениями мыши | `elements.py` |
| `AnswerAction`, `DragAction`, `VerifiedClickAction`, `WebSearchAction` | что модель передаёт в каждое действие, просто данные | `action_params.py` |

К первому плану добавлены `ThinkingLog`, `GuessCheck`, `ReplyMemory`, `ClickGuard` и `ElementDragger`: без них `QuizModel`, `ReplyFixer` и `AgentActions` делали бы по несколько дел сразу.

### Запуск: `solver/run/` (этап 5.6, готово)

| Класс | Что делает | Файл |
|---|---|---|
| `Settings` | все настройки одним объектом | `settings.py` |
| `ConsoleApp` | спрашивает в консоли, какие вкладки взять | `console_app.py` |
| `EventPrinter` | печатает события словами; всё напечатанное попадает в лог | `event_printer.py` |
| `TestRun` | один запуск от подготовки до отчёта: `run`, `stop` и `choose` — что решил человек | `test_run.py` |
| `HumanQuestion` | вопрос с кнопками: работа стоит, пока человек не выберет | `human_question.py` |
| `ScoreWatch` | после теста тихо ждёт балла: человек сдаёт тест сам, программа только читает | `score_watch.py` |
| `TestSolver` | общее для решателей: проверить, подключиться, решить, остановить, отпустить | `test_solver.py` |
| `ModelSolver` | решатель на модели из Ollama: browser-use и `TestSession` | `model_solver.py` |
| `TestPreparation` | до первого вопроса: конспекты, тема, текст произведения | `preparation.py` |
| `TaskText` | текст задания для модели | `task_text.py` |
| `QuizAgent` | агент browser-use, подключённый к вкладке с тестом | `quiz_agent.py` |
| `Report` | отчёт об ответах | `report.py` |
| `RunHistory`, `RunRecord` | журнал прогонов и одна его строка | `history.py` |
| `RunLog` | полный лог запуска: `start` и `stop`, свой файл у каждого теста | `run_log.py` |

К первому плану добавлены `TestPreparation` и `QuizAgent`: иначе `TestRun` делал бы всё сам. Ещё добавлен `AnswerRecord` в `session/answer_book.py` — один поставленный ответ, раньше это был словарь.

Проверка, что Ollama работает и модель в ней есть, — функция `check_model` в `model/model_check.py`. Её вызывает `ModelSolver`.

Каким решателем проходить тест, говорит `Settings.solver`, а создаёт его `create_solver` в `solvers_list.py`. `TestRun` не знает, какой именно решатель работает.

Подготовка библиотеки browser-use (заплатка для текста из одного символа, лог) — функция `set_up_browser_use` в `browser_use_setup.py`. Её вызывает `__main__.py` после всех импортов.

`Settings` нужны всем пакетам, поэтому `run/__init__.py` ничего не импортирует: иначе получился бы круг.

### Google ИИ-поиск: `solver/google/`

Отдельный решатель без модели. Страницу читают, ответы ставят и «Далее» жмут те же классы, что и раньше.

| Класс | Что делает | Файл |
|---|---|---|
| `GoogleSolver` | бригадир: вопрос → Google → ответ на страницу → дальше | `google_solver.py` |
| `GoogleAdviser`, `Advice` | один вопрос — один запрос, один переспрос, память ответов | `google_adviser.py` |
| `AnswerForm` и наследники | о чём просить для каждого вида вопроса и как понять ответ. Выбор и ввод — `forms.py`, списки, таблицы, пары, карточки и порядок — `relation_forms.py`, перечень всех — `forms_list.py` | `forms.py` |
| `GooglePrompt` | текст запроса без личных данных | `google_prompt.py` |
| `QuestionCamera`, `Shot` | снимает только картинки вопроса и варианты; не вышло или видно имя — `NoPicture` | `question_camera.py` |
| `PictureSheet` | складывает снятое на белый лист и нумерует варианты | `question_camera.py` |
| `SteadyReader` | после ответа узнаёт тот же вопрос; одинаковый текст с другой картинкой — другой вопрос | `steady_reader.py` |
| `GoogleChat` | один чат на тест в окне инкогнито: послать конспект, спросить, дождаться ответа, на капче позвать человека | `google_chat.py` |
| `WholeQuestion` | полный текст вопроса для Google: задание и места пропусков, без подписей сайта | `whole_question.py` |
| `ForwardNavigator` | кнопки перехода, но «Вернуться» и «Назад» не нажимает | `forward_navigator.py` |
| `HumanHelp` | зовёт человека и понимает, когда можно продолжать | `human_help.py` |
| `MissedQuestion` | замечает вопрос, который чтение страницы пропустило | `missed_question.py` |
| `ExactAnswer` | сверяет Google с точным расчётом матриц и систем | `exact_answer.py` |

Всё, что известно о самой странице Google, по-прежнему в `sources/ai_mode_page.py`. Общее с `TestSession` вынесено в `session/page_look.py` (`PageLook`), личные данные вырезает `solver/privacy.py` (`PrivacyFilter`).

### События: `solver/events.py` (этап 6, готово)

Агент сообщает о ходе теста событиями и не знает, кто их получает. Каждому, кому есть что сказать, в конструктор передают `tell` — функцию, которой он отдаёт событие. В консоли это `EventPrinter`, в окне будет своё.

| Событие | Когда приходит |
|---|---|
| `StageStarted` | начался этап (`Stage`): подготовка, подключение, решение, поиск результата, выгрузка модели |
| `Note` | подробность: «notes.pdf: страниц 12» |
| `QuestionShown` | модель получила новый вопрос: номер и текст |
| `AnswerGiven` | ответ поставлен |
| `HelpNeeded` | вопрос стоит проверить самому: пропущен, отвечен догадкой или не распознан |
| `ThinkingStarted`, `ThinkingDone` | ИИ думает над ответом; больше не думает. Сообщают `GoogleChat` и `QuizModel` |
| `SearchStarted`, `SearchDone` | программа ищет в интернете; поиск кончился. Google ищет всё решение, модель — только когда ей нужно |
| `HumanNeeded`, `HumanDone` | работа стоит и ждёт человека (где — `HumanPlace`, какие кнопки — `HumanChoice`); человек справился |
| `ErrorHappened` | работа прервана ошибкой |
| `Finished` | всегда последнее: чем кончилось (`Outcome`), ответы, результат, время |

Консоль (`ConsoleApp`) и окно (`RunThread`) пользуются одним и тем же `TestRun`.

## Что останется функциями

Маленькие действия без памяти: сравнение текстов (`text.py`) и JavaScript для страниц (`page_js.py`, `sources/page_scripts.py`). Класс там ничего бы не упростил.

## Куда делись глобальные переменные

Их больше нет, всё передаётся через конструктор.

| Было | Стало |
|---|---|
| `DRIVER` | `TestSession`: создаёт `TestRun` и передаёт модели и действиям |
| `REF`, `REF_WORK` | `ReferenceLibrary` (создаёт `TestPreparation`) и `LiteraryWork` |
| `SEARCH_STATE` | счётчик внутри `WebSearch` |
| `LAST_ACTION` | `AnswerBook.last_action_failed` |
| настройки из `config.py` | `Settings` |

## Окно (`ui/`)

Детали ничего не знают про агента. Цвета и размеры — только в `Win98Theme`.

| Класс | За что отвечает | Файл |
|---|---|---|
| `Win98Theme` | весь вид: цвета, размеры, шрифт, увеличение точки | `theme.py` |
| `SmoothFont` | шрифт MS W98 UI из `ui/fonts`: обычный для текста, жирный для заголовка | `smooth_font.py` |
| `fit_to_screen()` | размер точки под масштаб Windows и высоту экрана | `screen_fit.py` |
| `Area` | движок расстановки: от свободного места отрезают куски под детали | `area.py` |
| `Canvas` | рисует рамки, текст и значки | `canvas.py` |
| `PixelWidget` | основа деталей: крупные точки, расстановка, смена вида | `pixel_widget.py` |
| `Clickable` | нажатие мышью и пробелом: основа кнопок и галочки | `widgets/clickable.py` |
| `Win98Button`, `TitleButton`, `CheckBox`, `ListBox`, `CheckList`, `TextField`, `TextBox`, `ScrollBar`, `ProgressBar`, `Label`, `TitleBar` | детали | `widgets/` |
| `Win98Window` | окно без системной рамки, основа экранов | `window.py` |
| `HeightAnimation` | анимация: новое окно вырастает из прежнего, по крестику окно сплющивается | `height_animation.py` |
| `StartWindow` | начальное окно «Запустить браузер», сообщает о нажатии | `start_window.py` |
| `SettingsWindow` | окно настроек: тест, конспекты, Google или модель, образ, аватар, «Старт»; поле образа и список аватаров видны только при своих галочках | `settings_window.py` |
| `RunWindow` | ход теста: этап, номер вопроса, последний ответ или просьба о помощи, «Стоп»; после теста остаётся и говорит, чем кончилось: то же, что в уведомлении Windows | `run_window.py` |
| `AvatarWindow` | то же с аватаром, если стоит галочка «Аватар»: ответ в облачке, под ним аватар | `avatar_window.py` |
| `AvatarView` | аватар в окошке: выезжает, просыпается, потом покой по кругу, а во время поиска и раздумий — они; нужен человек — машет ему, тест прервался — ломается сам, закончился — показывает палец вверх | `avatar/avatar_view.py` |
| `GoogleRhythm`, `ModelRhythm` | что показать, пока агент работает. Google: лупа, а после двух секунд тишины раздумье. Модель: раздумье, а лупа только во время поиска в интернете | `avatar/work_rhythm.py` |
| `AvatarFolder`, `Avatar`, `AvatarSettings`, `Step` | аватары из папки `avatars`: кадры, ленты и настройки каждого | `avatar/avatar_files.py` |
| `EditorWindow` | отдельная программа с настройками аватара: кого показывать, ленты кадров, размер, фон | `avatar_editor/editor_window.py` |
| `FilmStrip` | лента кадров в ней, одной строкой: выбрать, перетащить | `avatar_editor/film_strip.py` |
| `MovePad` | крест из стрелок: сдвигает аватара в окошке | `avatar_editor/move_pad.py` |
| `ReportWindow` | ответы, если тест остановили | `report_window.py` |
| `QuestionWindow` | вопрос и одна-две кнопки | `question_window.py` |
| `TabRow`, `SolverChoice`, `Persona`, `StartChoice` | что показано и что выбрано в настройках, только данные | `choices.py` |
| `TrayIcon` | значок возле часов и его меню | `tray_icon.py` |
| `Showcase`, `ShowcaseWindow` | витрина деталей | `showcase.py` |

## Программа (`app/`)

Связывает окно с агентом: только здесь известно про оба.

| Класс | За что отвечает | Файл |
|---|---|---|
| `Program` | какое окно сейчас видно и что делать по кнопкам | `program.py` |
| `RunThread` | один тест в своём потоке: выбор из окна отдаёт агенту, события агента — окну | `run_thread.py` |
| `RunScreens` | окна одного теста: что показать по каждому событию | `run_screens.py` |
| `ScoreThread` | ждёт балла в своём потоке, пока открыт итог | `score_thread.py` |
| `SingleCopy` | программа открыта в одном экземпляре: замок и разговор двух копий | `single_copy.py` |
| `SecondStart` | второй запуск: закрыть прежнюю копию, а посреди теста сначала спросить | `second_start.py` |
| `Background` | мелкие дела вне потока окна: сохранить настройки, открыть Chrome | `background.py` |
| `Watcher` | в своём потоке смотрит, что изменилось, и сообщает окну | `watcher.py` |
| `BrowserTabs` | вкладки Chrome в том виде, в каком их показывает окно; вывести вкладку вперёд | `browser_tabs.py` |
| `ChoiceFile`, `SavedChoice` | кто отвечает, модель, образ и аватар, которые помнятся между запусками | `saved_choice.py` |
| `start_window_log()` | ошибки окна в `logs/window.log` | `window_log.py` |

В `solver/` для окна добавлены `ChromeLauncher` (`sources/chrome_launcher.py`) и `installed_models()` (`model/installed_models.py`).
