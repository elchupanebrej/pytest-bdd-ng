# Неполный поток Messages при конвертации в Allure

На установленном pure Python wheel `ad7335d4`, Python 3.13 / pytest 9, выполнен Gherkin Outline с двумя строками и опцией `--cuke-messages-ndjson=full.ndjson`: 2 passed, код 0, поток содержит 45 JSON-записей. Из копии удалена единственная запись `testRunFinished`; остальные 44 записи остались валидным JSON. `cuke convert allure full.ndjson --output allure-full`: код 0, шесть файлов. `cuke convert allure partial.ndjson --output allure-partial`: код 2, сообщение `expected exactly one test run finished message, found 0`, файлов отчёта нет. Это подтверждает отсутствие частичного Allure-вывода для одной разновидности неполноты; malformed JSON и другие дефекты потока не проверены.

Для проверки базового сценария сохранения Messages поток прочитан построчно как JSON; он содержит `testRunStarted` и `testRunFinished` и две записи `testCaseFinished`.

Разбор полного Allure-выхода обнаружил два отдельных `*-result.json`, оба `passed`, соответствующих двум строкам Outline. Это проверяет конвертацию нескольких выполнений одного сценария, не произвольный набор независимых feature-файлов.
В каждом result JSON проверены имена трёх шагов: один содержит значения `12/5/7`, другой — `5/4/1`.

Для проверки живого Allure-режима тот же Outline запущен на установленном wheel с `--cuke-allure=allure-live-outline`: 2 passed, код 0, получены два result JSON со статусами passed и соответствующими подставленными значениями шагов.

Отдельный граничный случай: пустой файл `empty.ndjson` команда `cuke convert allure ...` отвергает с кодом 2 и сообщением `input contains no Cucumber messages`; каталог отчёта не создаётся. Исходный `features/12 Formatters/06 Allure formatter.feature.md` ожидал код 0 и ноль файлов. Владелец согласовал ненулевой итог и частичный отчёт для неполного потока, но отдельно не определял, является ли пустой файл случаем, для которого необходимо создавать пустой отчёт; не приравниваем его автоматически к усечённому полному потоку.

## Частичная конвертация Allure (2026-11-15)

В `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, WIP) `cuke convert allure` сохраняет доступную часть отчёта:

- `_read_envelopes(..., allow_incomplete=True)` останавливается на первой повреждённой строке после достоверных сообщений и возвращает причину вместо немедленного отказа; пустой файл остаётся ошибкой без отчёта.
- при отсутствии `testRunFinished` или остановке на строке добавляется синтетический `testRunFinished` (`success=false`, причина `incomplete Messages stream: ...`), поэтому завершённые сценарии конвертируются, а run-level диагностика попадает вложение `Cucumber test run diagnostics` в первый result.
- после записи создаётся `allure.incomplete.json` с `incomplete: true`, исходным файлом и причиной; команда возвращает 2 с той же причиной.

Потребительская проверка `<tmp>/` (удалён последний `testRunFinished` из полного потока двух сценариев): `cuke convert allure partial-truncated.ndjson --output allure-partial` → код 2, два `*-result.json` (`passed` и `failed`), контейнеры, `allure.incomplete.json`, вложение `Cucumber test run diagnostics` с `{"success": false, "message": "incomplete Messages stream: missing test_run_finished message"}`.

Дополнительно `malformed-after-case.ndjson` (некорректная JSON-строка 23 после завершённого первого сценария): код 2, один `*-result.json` (`failure`, `failed`), незавершённая вторая попытка и незавершённые pickle/test case отброшены, marker содержит `line 23`, последующие строки не читались.

Unit-тесты `tests/unit/reporting/test_allure_partial.py` — 5 passed на pytest 8.4.2 и 9.2.0, включая фильтрацию завершённых попыток. Границы: поток, оборванный внутри единственного сценария, не даёт результата (завершённых попыток нет); это согласуется с «доступной частью», но отдельный случай не проверялся на реальном CLI. Allure 2/3 UI и удалённые workers не проверялись.
