# Cucumber HTML: файл создан, но страница не отображается

Установленный pure wheel `ad7335d4`, Python 3.13 / pytest 9.2, Linux, `@cucumber/html-formatter` 24.2.0. Consumer `<tmp>/` с одним проходящим и одним намеренно падающим сценарием выполнен с `--cuke-html=report.html`: pytest вернул 1, как ожидается для падающего сценария, и создал HTML около 929 KiB.

При открытии файла изолированным headless Chromium через Playwright тело страницы пустое, `pageerror` содержит React error 299; по [официальному объяснению React](https://react.dev/errors/299) целевой контейнер не является DOM-элементом. В HTML скрипт formatter расположен перед `<div id="content">` и перед инициализацией `window.CUCUMBER_MESSAGES`; код продукта `message_plugin.py:generate_html_report` создаёт шаблон в таком порядке. Для контроля скрипт в копии того же файла перемещён после контейнера и данных: тот же браузер показывает `50% (1 / 2) passed`, `PASSED 1`, `FAILED 1`, ошибки страницы нет. Контроль менял только временный отчёт, не код продукта.

Это подтверждает проблему конкретного live HTML-пути и указанной версии npm formatter; иные версии, сценарии и платформы не проверены. Одно создание HTML-файла не доказывает пригодность отчёта. Chrome DevTools MCP недоступен; использован локальный Playwright с изолированным браузером.

Сверка исходников: `origin/refactoring` в `live_formatter_runner.py` пытается загрузить шаблон formatter по `src/index.mustache.html`, затем `src/index.mustache`; у проверенного пакета 24.2.0 второй путь действительно существует. Целевой `message_plugin.py` ищет только варианты `index.mustache.html` и при отсутствии использует встроенный шаблон с неверным порядком. Это показывает различие поиска шаблона; запуск исходной ветки с той же npm-версией не выполнен, поэтому регрессия именно относительно неё не доказана.

Повтор с локальным `pytest-xdist -n 2` создал один HTML-файл и вернул 1 из-за намеренно упавшего сценария. После той же перестановки только во временной контрольной копии Chromium показывает ровно 2 сценария: `PASSED 1`, `FAILED 1`; ошибок страницы нет. Секция Hooks содержит три session start и три session finish, что отражает наблюдаемый вывод, но их ожидаемую семантику и удалённые workers эта проба не устанавливает. Исходный, непереставленный HTML по-прежнему содержит тот же порядок скрипта и контейнера.

Происхождение дополнительно проверено отдельным запуском того же consumer с `-n 2 --cuke-messages-ndjson=xdist-messages.ndjson`: поток содержит один `testRunStarted`, один `testRunFinished`, а шесть `testRunHookStarted` распределены по одному start и одному finish для `workerId=master`, `gw0`, `gw1`. Таким образом в этом запуске три пары соответствуют координатору и двум workers; информация об источнике в Messages присутствует, но в проверенном HTML не отображается. Проверены только два локальных worker; удалённый запуск не проверен.

В Chromium также повторно открыты сохранённые обычный и локальный xdist HTML с тремя исходами `passed`, `failed`, `skipped` из `<tmp>/`: оба исходных файла дают пустую страницу и page error. В двух временных контрольных копиях после той же перестановки скрипта показано по `PASSED 1`, `FAILED 1`, `SKIPPED 1`, без page errors. Это проверка сводных счётчиков, не всех UI-взаимодействий.

## Исправление live HTML и стадий xdist (2026-11-14)

В рабочем дереве `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, изменения не закоммичены) исправлены две причины пустой страницы, установленные выше:

- `message_plugin.py:generate_html_report` теперь ищет `src/index.mustache` и `index.mustache`, как исходная ветка. У проверенного пакета `@cucumber/html-formatter` 24.2.0 существует именно `src/index.mustache`; прежний поиск только `index.mustache.html` всегда уходил во встроенный шаблон.
- Встроенный fallback-шаблон исправлен: `<div id="content"></div>`, затем `window.CUCUMBER_MESSAGES`, затем скрипт formatter. Ранее скрипт выполнялся до контейнера и данных.

Потребительская проверка (Linux, Python 3.13.15, pytest 8.4.2, `@cucumber/html-formatter` 24.2.0, `<tmp>/`): `pytest -q --cuke-html=report.html` дал ожидаемые `1 failed, 1 passed`, HTML 950928 байт. Изолированный Chromium (кэш Playwright, `chromium-1243`) показал `50% (1 / 2) passed`, `PASSED 1`, `FAILED 1`, traceback упавшего шага и `PAGE_ERRORS: []`; лог `<tmp>/`. Прежний пустой отчёт и React error 299 не воспроизводятся. Проверен только этот пакет formatter и браузер.

Параллельный запуск `-n 2` после исправления показал ту же картину без page errors: `<tmp>/`. До изменения продукта общая пара стадий выводилась трижды без идентификаторов. Теперь:

- имя общей пары контроллера остаётся `pytest session start` / `pytest session finish`;
- стадии workers получают идентификатор: `pytest session start (gw0)`, `(gw1)` и аналогично finish. Это реализовано в `session_hook_name` и проверено в HTML: `<tmp>/` — одна общая пара и по паре на worker;
- `LiveMessageAdapter` больше не отбрасывает run-hook события workers с такими именами; структурная дедупликация по-прежнему схлопывает одинаковые имена, поэтому старые потоки без идентификаторов не размножаются.
- В live Allure (`--cuke-allure`) контейнер `Test session` содержит `pytest session start`, `(gw0)`, `(gw1)` и соответствующие finish. Общая стадия `pytest test run` при падении только тестов теперь `passed`, а не `broken`; при ошибке отчётности/сообщений остаётся `broken` (`_only_test_failures`, unit-тест).

Тесты: `tests/unit/plugins/test_message_html_report.py` (2), `tests/unit/plugins/test_run_hook_names.py` (2), `tests/unit/reporting/test_native_allure_session_stage.py` (2), обновлённый `tests/unit/message/test_message_consolidation.py` — все зелёные на pytest 8.4.2 и 9.2.0 (Python 3.13). Красное состояние зафиксировано до реализации: падение порядка fallback и отсутствие `src/index.mustache`; старый тест адаптера ожидал подавление worker-стадий и был заменён по новому согласованному требованию. Более широкий прогон `tests/unit/message tests/unit/reporting tests/unit/plugins`: 411 passed, 4 failed в `tests/unit/plugins/test_message_plugin.py`; эти четыре падения относятся к уже существующим WIP-изменениям потока сообщений (количество опций, пустая очередь, tolerant/bypassed события) и не затрагивают изменённые функции, но отдельно не доказано, что они существовали до этого среза.

Границы: только Linux, Python 3.13, local xdist с двумя workers, без удалённых workers и без установленного wheel. Интерактивные элементы HTML и другие formatter не проверялись.

## Offline Cucumber HTML из сохранённого Messages NDJSON (2026-11-15)

Реализовано согласованное дополнение из вопроса 115. В `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, WIP):

- рендеринг HTML вынесен в `pytest_cuke/html_report.py` (`render_cucumber_html`), live-путь использует его же;
- entry point `cucumber-html` (`pytest_cuke.html_replay:replay_html_formatter_request`) запускает `python -m pytest_cuke.html_replay_worker`, который читает NDJSON из stdin и пишет документ в stdout; runtime публикует файл транзакционно;
- неполный поток обрабатывается общим механизмом replay: синтетический `testRunFinished` (`success=false`) даёт formatter завершить документ, публикуется частичный HTML и sidecar `<report>.incomplete.json`, команда возвращает 2.

Потребительские проверки на сохранённых потоках `<tmp>/` (html-formatter 24.2.0, Linux, Python 3.13.15, pytest 8.4.2):

- полный `messages-xdist-labeled.ndjson`: `cuke replay ... --formatter cucumber-html=offline.html` → код 0, HTML 952157 байт; Chromium показывает `50% (1 / 2) passed`, `PASSED 1`, `FAILED 1`, worker-стадии `(gw0)/(gw1)`, `PAGE_ERRORS: []` (лог `<tmp>/`).
- усечённый `messages-partial.ndjson` (без `testRunFinished`): код 2, HTML 952282 байта отображается (`50% (1 / 2) passed`, `PAGE_ERRORS: []`), marker `offline-partial.html.incomplete.json` с причиной и номером строки (лог `<tmp>/`).

Unit-тесты `tests/unit/plugins/test_html_replay.py` — 3 passed на pytest 8.4.2 и 9.2.0; live HTML-тесты — 2 passed. Таймаут formatter поднят до 120 с из-за медленного импорта пакета с `<workspace>`; на обычной ФС это не должно быть нужно.

Границы: только Linux/Python 3.13, локальный html-formatter; npm-пакет должен быть установлен (автоустановка не выполняется), удалённые workers и установленный wheel не проверялись.
