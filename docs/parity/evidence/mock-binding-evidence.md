# Mock-run и повторные привязки

На исходниках `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, Python 3.13.15 / pytest 9.2, два разных Python-теста явно привязаны к одному Gherkin-сценарию. Тело Gherkin-шага и тела тестовых функций при вызове создают отдельные файлы.

Запуск с `--cuke-no-autoload --cuke-mock-run --cuke-messages-ndjson=messages.ndjson` дал 2 passed, код 0. Файл тела шага отсутствует; поток содержит `duplicate-bindings` и имена обоих файлов тестов. Это покрывает основные ожидаемые наблюдения исходного сценария повторных привязок. При повторном чтении сообщения проверены `kind=duplicate-bindings`, `severity=warning` и обе записи `bindings` с nodeid тестов; сценарные hooks эта проверка полей не охватывает.

Обе Python-функции тестов при этом выполнились и создали свои файлы. Исторический сценарий проверяет отсутствие вызова Gherkin-шага и before-scenario hook, а тела Python-функций оставляет пустыми; поэтому эта проба не устанавливает регрессию относительно старой спецификации. По решению 114 тела Python-функций, привязанных к BDD-сценарию, в mock-run также не должны выполняться; это согласованное дополнение.

Дополнительный контроль hooks на установленном wheel, Python 3.11 / pytest 8.0: в одном явно привязанном сценарии шаг и hooks before-scenario, after-scenario и before-step при вызове создают разные файлы. `pytest --cuke-mock-run test_mock.py` дал 1 passed, создался только файл Python test-функции; обычный запуск того же проекта дал 1 passed и создал все пять файлов. Таким образом проверено отсутствие выполнения трёх указанных BDD hooks и тела шага в mock-run; прочие hooks отдельно не проверены.

Исходный случай IDE bootstrap проверен на установленном wheel, Python 3.11 / pytest 8.0: `pytest --cuke-mock-run --cuke-messages-ndjson=ide.ndjson test_mock.py` дал 1 passed и сохранил attachments с MIME `application/vnd.pytest-bdd.launch+json` и `application/vnd.pytest-bdd.step-binding+json`; BDD hooks и тело шага не запустились. Проверено наличие типов, не все поля payload.

Исходный сценарий отсутствующего IDE-шага воспроизведён на установленном wheel, Python 3.11 / pytest 8.0: `pytest --cuke-mock-run --cuke-messages-ndjson=ide.ndjson test_missing.py` дал 1 failed и сохранил attachment `application/vnd.pytest-bdd.diagnostic+json` с `kind: missing-step`, `unmatchedStepText: this step is missing` и списком availableStepDefinitions, содержащим `other available step`. Присутствовали и другие определения окружения; точный состав списка не считается фиксированным.
