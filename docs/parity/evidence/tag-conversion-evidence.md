# Преобразование тегов в pytest-маркеры

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/02 Tag conversion.feature.md`. На установленном pure Python wheel снимка `ad7335d4`, Python 3.13 / pytest 9, создан feature с двумя сценариями. Реализация `pytest_cuke_convert_tag_to_marks(tag)` возвращает `pytest.mark.skip` для `todo`; первый сценарий содержит падающий шаг, второй — проходящий. Команда `pytest -v --cuke-autoload tags.feature` дала `1 passed, 1 skipped`, то есть пользовательский сценарий подтверждён. Это проверка конкретного hook и тега, не всех вариантов наследования тегов.
