# Проверка CLI матрицы совместимости

Проверка через установленный wheel `ad7335d4`, Python 3.13 / pytest 9.2: `cuke compatibility --config <tmp>/ --python 3.11 --pytest 8.0` также вернул код 2 с `invalid pytest-factors item '9'`. Это воспроизводит дефект на пользовательском CLI, а не только при запуске исходников; данная проверка не запускает указанную пару интерпретатора и pytest.

Исходная возможность в `origin/refactoring` на `fb5f16f`: `features/18 Development/04 Compatibility Matrix.feature.md` требует проверки пары Python/pytest с кодом 0/1 и вывода поддерживаемых tox-окружений. Имя прежнего CLI сохранять не требуется.

На экспорте `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` запускается `python -m pytest_cuke.cli compatibility` с текущим `pyproject.toml`. В окружении Python 3.13.15, pytest 9.2 и зависимостей экспорта проверены три вызова: `--list`, `--python 3.11 --pytest 8.0` и `--expand-tox`. Все три завершаются кодом 2 с диагностикой `invalid pytest-factors item '9': expected a pytest version such as 8.0, 6.2.5, or latest`.

`pyproject.toml:332–336` действительно включает строку `"9"` в `pytest-factors`, а собственный парсер конфигурации её отвергает. CLI таким образом не может проверить даже поддерживаемую пару на конфигурации снимка. Исправление или допустимые формы версии не выбирались в рамках исследования; важно восстановить работоспособный пользовательский сценарий и согласованные владельцем границы поддержки. Проба работает с исходниками, не установленным wheel.

## Проверка политики с локально исправленной копией настроек

Создана отдельная временная копия `pyproject.toml`, в которой из `pytest-factors` удалена только строка `"9"`; исходный снимок не изменялся. Команда с `--config` на эту копию дала:

- `--python 3.11 --pytest 7.4`: код 0, `supported` — расходится с выбранным владельцем минимумом pytest 8.0.
- `--python 3.11 --pytest 8.0`: код 0, `supported`.
- `--python 3.14 --pytest 8.4.1`: код 0, `supported` — расходится с выбранным минимумом pytest 8.4.2 для Python 3.14.
- `--python 3.14 --pytest 8.4.2`: код 0, `supported`.
- `--python 3.15 --pytest 9.0`: код 1, `incompatible`.
- `--python 3.15 --pytest 9.1.1`: код 1, `pytest_unavailable`; инструмент не имеет зафиксированной политики для этой версии, хотя она выбрана владельцем как минимум для Python 3.15.

Это проверка решения CLI, а не запуска соответствующих интерпретаторов и версий pytest. После исправления разбора настроек требуется согласовать саму политику матрицы с решениями владельца.

## Реальная граничная пара Python 3.15 / pytest 9.1.1

В отдельный venv с CPython 3.15.2 offline установлены wheel `ad7335d4` и ровно pytest 9.1.1. Импорт `pytest_cuke` подтверждён из этого venv. Tutorial на установленном пакете запущен с autoload и дал 1 passed, код 0. Это показывает, что CLI-отказ `pytest_unavailable` не доказывает отказ данного tutorial на выбранной паре. Остальные сценарии, платформы и интеграции данной пробой не охвачены.

## Tox с корректной изолированной конфигурацией

В отдельном проекте `tox.ini` содержит `envlist = py311-pytest80, py314-pytestlatest`. Вызов установленного wheel `cuke compatibility --config tox.ini --expand-tox` вернул 0 и напечатал оба имени окружений. Это подтверждает семантический аналог исходной команды на проверенной конфигурации и уточняет, что описанный выше отказ вызван данными собственного `pyproject.toml`, а не отсутствием всего механизма CLI.

## Исправление разбора версий (2026-11-15)

В `<product>/` `normalize_pytest_factor` принимает одиночный major (`9`), а `_is_python_version_supported_by_pytest` для неизвестного patch/minor (например `911`) использует границы major-линии. Текущий `pyproject.toml` больше не ломает CLI:

- `cuke compatibility --list --json` → код 0, записи для 7.0–8.4, 9, latest;
- `--python 3.11 --pytest 8.0 --json` → код 0, `compatible`, `toxEnvName=py311-pytest80-coverage-lin`;
- `--python 3.15 --pytest 9.1.1` теперь распознаётся как известная пара (unit-проверка), а не `pytest_unavailable`.

Политика минимумов при этом **ещё не приведена к решению владельца**: `MIN_SUPPORTED_PYTEST` остаётся 7.0, а Python 3.14/3.15 не имеют отдельных минимумов 8.4.2/9.1.1. `config/env-matrix.yaml`, tox и e2e-проверки всё ещё объявляют pytest 7.0/7.4; их синхронное изменение не выполнялось, потому что оно меняет состав CI-матрицы и требует согласованного набора полос. Это остаётся открытым обязательным пунктом, а не заявленным паритетом.

## Политика минимумов применена (2026-11-15)

Согласованная политика приведена к единому виду:

- `runtime_compat.py`: `MIN_SUPPORTED_PYTEST=(8,0,0)`, `MIN_SUPPORTED_PYTEST_BY_PYTHON={(3,14):(8,4,2),(3,15):(9,1,1)}`; bare minor-фактор считается покрывающим патч-пол (например, `84` для 3.14), точный патч ниже пола (`841`) отклоняется.
- `pyproject.toml`: runtime/test зависимости `pytest>=8.0`; факторы `8.0–8.4, 9, 9.1, latest`.
- `config/env-matrix.yaml`: `pytest_requirement`/`runtime_policy.pytest.minimum` = `>=8.0`; py311/Linux floor `8.0.x`, py312/Linux `8.4.x`; required CI py311 использует `py311-pytest80`, py312 — `8.0/8.1/8.4`; удалены активные pytest 7.x полосы, provenance и mandated lanes; исторические exclusions для 7.0–7.2 сохранены как история.
- `tox.ini`: удалены pytest72/73/74 deps и соответствующие envlist-полосы; добавлен `py311-pytest80`.
- e2e/step assertions, feature и `docs/compatibility-and-migration-audit.md` переведены на pytest 8.0/8.0.x.

Проверки:

- `cuke compatibility --check-environments --inventory config/env-matrix.yaml` → `pass; required_lanes=48; tox_environments=62`.
- CLI pair checks: `3.11/7.4 → eol_pytest`, `3.11/8.0 → compatible`, `3.14/8.4.1 → eol_pytest`, `3.14/8.4.2 → compatible`, `3.15/9.0 → eol_pytest`, `3.15/9.1.1 → compatible`.
- e2e сценарии: active runtime policy, runtime floors/canonical inventory, installed metadata floors, historical rows и environment-inventory-check — **1 passed** каждый.
- `tests/unit/compatibility` — 76 passed; полный `tests/unit` — 968 passed.
- `tox list --no-desc` содержит `py311-pytest80` и `py312-pytest80` и больше не содержит pytest 7.x полос.

Границы: фактические запуски Python 3.14/3.15 с точными pytest 8.4.2/9.1.1 в этом ходе не выполнялись; проверена политика и inventory, а не все CI-полосы. Windows/macOS полосы не запускались.
