# Проверка StructBDD YAML и JSON

На экспортированном `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` создан потребительский проект с `features/structured.bdd.yaml` и `features/structured.bdd.json`. Каждый файл описывает один сценарий с `Given a structured feature works`; определение шага находится в `conftest.py`.

Выполнен `python -m pytest -p pytest_cuke.plugin --cuke-autoload --cuke-parser=python -q -c pytest.ini --rootdir=. features` с исходниками снимка, Python 3.13.15, pytest 9.2, Linux и установленными optional loaders. Результат: 2 passed, код 0.

Это проверяет autoload и выполнение для двух форматов; HJSON, JSON5, TOML, HOCON, нечувствительность к регистру, диагностика некорректных файлов и отсутствующих extras, отчётность и установленный wheel не проверены этой пробой.

## Все заявленные расширения

К проекту добавлены `.bdd`, `.bdd.yml`, `.BDD.YAML`, `.bdd.json5`, `.bdd.hjson`, `.bdd.hocon`, `.bdd.toml`; вместе с первоначальными `.bdd.yaml` и `.bdd.json` это восемь разных поддерживаемых расширений плюс вариант регистра. У каждого файла один выполняемый сценарий с тем же реализованным шагом. Повторный запуск той же командой: 9 passed, код 0. JSON5/HJSON/HOCON в этой пробе используют совместимый JSON-синтаксис, поэтому особенности синтаксиса каждого формата не проверялись.

## Повреждённый файл и продолжение

К тому же проекту добавлен синтаксически повреждённый `features/broken.bdd.yaml`, запуск повторён с `--continue-on-collection-errors`. Итог: 9 passed, 1 error, код 1; диагностика называет `features/broken.bdd.yaml` и ошибку разбора. Это подтверждает выбранный владельцем opt-in режим для повреждённого YAML при наличии исправных файлов в одном проекте. Проверка не распространяется автоматически на другие виды ошибок и форматы.

## Пример с собственным синтаксисом форматов

Дополнительно пример `examples/struct-bdd-formats` запущен на установленном pure wheel с `[full]`: 8 passed, код 0. В примере HOCON, HJSON, JSON5 и TOML используют собственные синтаксические конструкции, а не только общий JSON-поднабор. Сведения об окружении и остальных примерах — в `installed-examples-evidence.md`. Это покрывает входящие в пример документы, не все конструкции форматов.

## Отсутствующий extra

В отдельном venv с базовым установленным pure wheel без `[struct-bdd]`, CPython 3.11.17 / pytest 8.0.0, consumer с `.bdd.hjson` запущен через autoload. Сбор остановился с кодом 2 и диагностикой `Structured BDD features require the optional structured-data dependencies; install pytest-cuke[struct-bdd]`. Проверена одна конфигурация отсутствующего extra; сочетания частично установленных зависимостей отдельно не проверены.
