# Несколько имён одного шага

Эталон: `origin/refactoring` `fb5f16f`, `features/03 Scenario/05 Alias.feature.md`. Установленный pure Python wheel `ad7335d4`, Python 3.13 / pytest 9: каждая из двух функций имеет по два декоратора `given` или `when`; все четыре имени выполняются и меняют общую фикстуру. Итог проверяется как `[1, 1, 2, 2]`; `pytest -v --cuke-autoload alias.feature`: 1 passed.
