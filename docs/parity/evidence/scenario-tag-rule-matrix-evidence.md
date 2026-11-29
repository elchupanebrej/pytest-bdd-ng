# Матрица выбора тегов сценариев и Rule

Эталон `origin/refactoring` `fb5f16f`, `features/03 Scenario/02 Tag.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, feature содержит проходящий сценарий с `@passed`, падающий с `@failed`, и Rule с `@both`, внутри которой один проходит и один падает. Реальные запуски `pytest -q --cuke-autoload tags.feature` с фильтрами `-m` дали:

| Фильтр | Passed | Failed | Deselected |
| --- | ---: | ---: | ---: |
| passed | 1 | 0 | 3 |
| failed | 0 | 1 | 3 |
| passed or failed | 1 | 1 | 2 |
| not both | 1 | 1 | 2 |
| both | 1 | 1 | 2 |
| без фильтра | 2 | 2 | 0 |

Ошибки в сценариях сознательные и соответствуют исходной матрице. Нулевой код получен только при отсутствии ожидаемых failed.
