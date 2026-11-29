# Матрица выбора тегов feature

Эталон `origin/refactoring` `fb5f16f`, `features/02 Feature/06 Tag.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, три файла feature с тегами `@passed`, `@failed`, `@both` и четырьмя сценариями; `cuke_features_dir = .` задаёт корень сбора. Реальные запуски `pytest -q` с фильтрами `-m` дали:

| Фильтр | Passed | Failed | Deselected |
| --- | ---: | ---: | ---: |
| passed | 1 | 0 | 3 |
| failed | 0 | 1 | 3 |
| passed or failed | 1 | 1 | 2 |
| not both | 1 | 1 | 2 |
| both | 1 | 1 | 2 |
| без фильтра | 2 | 2 | 0 |

Ожидаемые ошибки вызваны соответствующим шагом. Отдельно согласовано восстановление автопоиска в дереве тестов по умолчанию, без настройки корня.
