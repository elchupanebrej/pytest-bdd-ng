# Несколько Feature в одном файле

Эталон `origin/refactoring` `fb5f16f`, `features/02 Feature/08 Error reporting.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, файл содержит две секции Feature. `pytest -q --cuke-autoload --cuke-parser=python wrong.feature` сообщает одну ошибку сбора, `FeatureConcreteParseError`, строку и колонку 4:1, текст второй строки Feature и ожидаемые элементы грамматики. Код запуска pytest не считан отдельно, так как оболочка последующей командой печатала лог; наличие ошибки подтверждено содержимым pytest.

На отдельно собранном и установленном native Linux wheel того же SHA, Python 3.11 / pytest 8.0, `--cuke-parser=go` для того же файла тоже дал одну ошибку сбора с `FeatureConcreteParseError`, код 2.
