# Сопоставление шагов без привязки к ключевому слову

Эталон: `origin/refactoring` `fb5f16f`, `features/04 Step/03 Step definition bounding.feature.md`, сценарий Same step is used with different keywords. Установленный pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0: четыре сценария используют `@given`, `@when`, `@then`, `@step` с `liberal=True` и несовпадающими типами ключевых слов; `pytest -v --cuke-autoload steps.feature`: 4 passed. Это покрывает локальный флаг определения, но не глобальную CLI-настройку.

При удалении локальных `liberal=True` флаг `--cuke-liberal-steps` дал 4 passed, код 0; контроль без флага дал 3 failed, 1 passed, код 1. Это подтверждает отдельно глобальную CLI-настройку.

Дополнительно все четыре исходных сценария `03 Step definition bounding.feature.md` извлечены из Markdown в отдельные временные проекты: точное соответствие типов, несколько декораторов, локальный liberal и общий CLI-флаг. Код шагов изменён только заменой импорта фасада `pytest_bdd` на `pytest_cuke`; старый флаг заменён на `--cuke-liberal-steps`. На установленном wheel, Python 3.11 / pytest 8.0, каждый дал по 1 passed, включая исходные проверки счётчиков и таблицы.
