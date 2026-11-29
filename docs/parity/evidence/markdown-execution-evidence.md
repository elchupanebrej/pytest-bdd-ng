# Исполнение сценария из Markdown

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/03 Markdown parsing.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.13 / pytest 9, файл `.feature.md` содержит narrative text и сценарий с Given/When/And/Then. Шаг Given создаёт фикстуру со списком, два шага When/And добавляют значения, Then проверяет порядок. `pytest -v --cuke-autoload steps.feature.md`: 1 passed. Это подтверждает пользовательский поток разбора и исполнения Markdown, а не все синтаксические варианты Markdown.
