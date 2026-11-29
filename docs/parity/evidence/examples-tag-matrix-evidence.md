# Матрица выбора тегов блоков Examples

Эталон `origin/refactoring` `fb5f16f`, `features/03 Scenario/08 Outline/02 Examples Tag.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, Scenario Outline содержит три блока Examples: `@passed` с одной проходящей строкой, `@failed` с одной заведомо падающей, `@both` с обеими. Реальные запуски `pytest -q --cuke-autoload tags.feature` с `-m` дали:

| Фильтр | Passed | Failed | Deselected |
| --- | ---: | ---: | ---: |
| passed | 1 | 0 | 3 |
| failed | 0 | 1 | 3 |
| passed or failed | 1 | 1 | 2 |
| not both | 1 | 1 | 2 |
| both | 1 | 1 | 2 |
| без фильтра | 2 | 2 | 0 |

Ожидаемые ошибки сознательно вызваны шагом и совпадают с исходной матрицей. Дополнительные сочетания с тегом feature проверены отдельно: [доказательство](examples-tag-filter-evidence.md).
