# Фильтрация тега после Background

Эталон `origin/refactoring` `fb5f16f`, `features/03 Scenario/04 Tag filtering.feature.md`: тег сценария после блока Background должен оставаться доступен фильтрации. Установленный pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0: feature содержит Background, помеченный и непомеченный сценарии. `pytest -v --cuke-autoload tags.feature -m tag`: помеченный выполнен, непомеченный исключён; `1 passed, 1 deselected`. Тело непомеченного сценария заведомо падает, если выполняется.
