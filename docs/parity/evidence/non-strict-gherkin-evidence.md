# Нестрогий порядок шагов Gherkin

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/01 Non-strict gherkin.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.13 / pytest 9, проверены отдельные feature с `When` и `And` в Background без собственных шагов и непосредственно в сценарии. `pytest -v --cuke-autoload background.feature scenario.feature`: `2 passed`. Шаги использовали текущие публичные декораторы `when`. Это подтверждает обе формы исходного сценария, а также принятое решение 79 для Background-only.
