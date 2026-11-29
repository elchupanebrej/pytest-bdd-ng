# Идемпотентность генерации привязки

Эталон `origin/refactoring` `fb5f16f`, `features/13 Code Generator/01 Code generation.feature.md`, Bind a feature idempotently. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, целевой тестовый модуль уже содержит действующую привязку `test_all = scenarios("generation.feature")`. `cuke generate steps --feature generation.feature --target test_generated.py --bind-only` вернул код 0, `No changes required`; побайтовое содержимое файла не изменилось. Затем pytest собрал и выполнил ровно один сценарий: 1 passed.

В исходном примере использовался неприсвоенный вызов `scenarios(...)`; текущая функция возвращает тестовую функцию, поэтому действующий смысловой аналог использует присваивание. Совпадение прежней формы API пользователем не требуется.
