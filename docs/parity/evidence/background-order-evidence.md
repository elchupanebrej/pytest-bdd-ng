# Background: порядок и DocString

Эталон `origin/refactoring` `fb5f16f`, `features/03 Scenario/07 Background.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, Background создаёт запись в общей fixture и передаёт многострочный DocString; два сценария соответственно проверяют запись и удаляют её перед добавлением нового значения. `pytest -v --cuke-autoload background.feature`: 2 passed, код 0. Таким образом проверены передача DocString, отдельное состояние fixture и выполнение Background до сценария.
