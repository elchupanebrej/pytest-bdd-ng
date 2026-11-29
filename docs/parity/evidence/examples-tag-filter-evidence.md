# Фильтрация тегов Examples

Эталон: `origin/refactoring` `fb5f16f`, `features/03 Scenario/08 Outline/02 Examples Tag.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.13 / pytest 9, проверен Scenario Outline с тегом feature и двумя блоками Examples: один с тегом `examples_tag`, второй без него, по одной строке в каждом. Реальные запуски `pytest -q --cuke-autoload tags.feature -m EXPRESSION` дали: `feature_tag` — 2 passed; `examples_tag` — 1 passed, 1 deselected; `not examples_tag` — 1 passed, 1 deselected; `not feature_tag` — 2 deselected, exit 5. Эта проверка подтверждает фильтрацию количества строк и наследование тега feature в данных случаях; другие комбинации исходной спецификации отдельно не проверены.

Дополнительные запуски с `-v` подтвердили идентичность: `examples_tag` выполняет строку tagged Examples на строке 8 feature, `not examples_tag` — строку untagged Examples на строке 11.

Дополнительно на Python 3.11 / pytest 8.0 проверен `--collect-only`: `feature_tag` выбирает 2 из 2 строк, `examples_tag` и `not examples_tag` — по 1 из 2, `not feature_tag` — 0 из 2.
