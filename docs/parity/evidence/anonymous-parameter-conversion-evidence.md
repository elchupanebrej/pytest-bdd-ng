# Конвертер анонимной regex-группы

Эталон `origin/refactoring` `fb5f16f`, `features/05 Step definition/03 Parameters/01 Conversion.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0: анонимная группа `I (\w+)` именуется через `anonymous_group_names`, затем преобразуется в Enum через `converters`. Реальный feature со строкой `I cucumber` проверяет `Item.CUCUMBER`; `pytest -v --cuke-autoload conversion.feature`: 1 passed.

Дополнительно из исходного `01 Conversion.feature.md` извлечены общий feature и все три исходных conftest; заменён только импорт фасада на `pytest_cuke`. Три отдельных запуска на Python 3.11 / pytest 8.0 — именованная regex-группа, анонимная regex-группа и Cucumber Expression — дали по 1 passed с проверкой Enum-конвертера.
