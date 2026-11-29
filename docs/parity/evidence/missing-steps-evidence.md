# Проверка диагностики нескольких отсутствующих шагов

На Linux проверены исходники, экспортированные с `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`: Python 3.13.15, pytest 9.2.0, `gherkin-official` 33.1.0 и `cucumber-messages` 34.2.0 из временного overlay. Исходники загружались через `PYTHONPATH`, установленный wheel и другие среды не проверены. Использовался Python fallback при отсутствии нативного Go parser.

Изолированный проект содержал `pytest.ini` с `testpaths = features` и feature без определений шагов:

```gherkin
Feature: Missing definitions
  Scenario: Two undefined steps
    Given an undefined first step
    When an undefined second step
```

Запуск с `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `-p pytest_cuke.plugin`, `-p no:cacheprovider`, `--cuke-autoload -q` завершился с кодом 1 и `1 failed`. Отдельная ошибка `StepDefinitionNotFoundError` идентифицировала первый шаг; второй встречался только в представлении объекта сценария в traceback. Python-заготовка определения в выводе не обнаружена.

Эта проверка охватывает один autoload-сценарий с двумя отсутствующими определениями; она не оценивает отдельный режим сбора или генератора, другие парсеры и ситуации с фикстурами. Согласованные требования показывать Python-заготовку по умолчанию и заранее перечислять все отсутствующие шаги этим сценарием не выполнены.

## Python-заготовка без Node (2026-11-15)

В `<product>/` в `runner.missing_step_hint` добавлена заготовка, которая включается в `StepDefinitionNotFoundError` при обычном запуске:

```
Suggested step definition:

from pytest_cuke import given


@given("I have 5 apples")
def step_i_have_5_apples():
    raise NotImplementedError("Implement step: I have 5 apples")
```

Для `Given/When/Then` выбирается соответствующий декоратор, для `And/But/*` — `step`; кавычки и обратные слэши экранируются, имя функции строится из текста шага. Node и snippets formatter не требуются.

Проверка `<tmp>/`: feature с одним отсутствующим шагом, Python 3.13.15 / pytest 8.4.2, запуск без Node → код 1, в выводе заготовка и `NotImplementedError`; тела не выполняются. Unit-тесты `tests/unit/execution/test_missing_step_hint.py` — 2 passed. Предварительный список достоверно отсутствующих шагов, распознавание `@not_implemented` в preflight и `mock-run` этим срезом не покрыты и остаются отдельной задачей.
