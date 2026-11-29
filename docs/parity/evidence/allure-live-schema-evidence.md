# Live Allure: поля и вложения

Эталон `origin/refactoring` `fb5f16f`, `features/12 Formatters/07 Allure schema field coverage.feature.md`, первый сценарий. Из него извлечены feature, conftest и Python-тест; изменён импорт фасада `pytest_bdd` на `pytest_cuke`, настройка root/автозагрузки и CLI-опция адаптированы. Установленный pure Python wheel `ad7335d4`, Python 3.13 / pytest 9: `pytest -q test_schema_live.py --cuke-allure=allure-results` дал ожидаемые 1 passed, 1 failed, и два result JSON.

Оба JSON прошли `jsonschema.Draft202012Validator` по исходному `origin/refactoring:docs/allure3-events.schema.json`. Проверены поля `uuid`, `name`, `status`, `start`, `stop`, `labels`, `steps`, `parameters`, вложенные пары name/value и поля шагов; failure содержит `statusDetails.message` и `trace`. Для обоих шагов с attachment проверены файлы с текстом `live log` и `failure log`. Это конкретная проверка live-режима; импорт внешних вложений, другие поля и HTML-рендеринг не покрыты.

Схемная проверка в этой пробе относилась к `*-result.json`. При отдельной проверке session container обнаружено различие с прежней схемой, не мешающее генерации отчётов Allure 2/3: [подробности](allure-container-semantics-evidence.md).

Для того же прогона проверены два `*-result.json` в ранее созданном каталоге offline-конвертации: оба также проходят исходную схему `allure3-events.schema.json` через `Draft202012Validator`. Это проверка этих двух файлов, а не всех возможных результатов и не подтверждение соответствия container старой схеме.
