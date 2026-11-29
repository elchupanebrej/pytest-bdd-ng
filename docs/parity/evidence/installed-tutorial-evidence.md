# Tutorial с установленным wheel

Из экспорта `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` offline собран wheel `pytest_cuke-2.3.1-py3-none-any.whl`, установлен с runtime-зависимостями из локального кеша в отдельное venv Python 3.13.15. Установлен pytest 9.2; импорт `pytest_cuke` указывает в `site-packages` этого venv, не в исходники.

Копия `examples/tutorial` в каталоге `<tmp>/` при запуске `pytest -p pytest_cuke.plugin -q -c pyproject.toml --rootdir=. tests features` даёт 1 passed, код 0.

Та же копия в каталоге `<tmp>/` при той же команде останавливается с кодом 4: относительный импорт `.tests.steps.library_steps` в `conftest.py:11` вызывает `ImportError: attempted relative import with no known parent package`. Повтор с `--import-mode=importlib` даёт тот же результат. Различие важно для копирования примера в каталог с дефисами; продуктовые соглашения допускают и требуют kebab-case для имён каталогов. Проверена одна ОС и два имени каталога; другие варианты установки и платформы этой пробой не охвачены.

## Runtime extra `[full]`

В тот же изолированный venv выполнена offline-установка собранного wheel с extra `[full]`; она завершилась успешно. Через `importlib.util.find_spec` доступны `aiofiles`, `allure_commons`, `allure_pytest`, `mcp`, `mcp_pdb`, `uvicorn`, `pydantic`, `hjson`, `json5`, `pyhocon` и `yaml`. Это подтверждает установку перечисленных Python-зависимостей из локального кеша на одной платформе, но не работу каждой интеграции, наличие внешнего Node/npm или полноценное dev-окружение.

Проверка tutorial повторена на установленном wheel в отдельном окружении CPython 3.15.2 / pytest 9.1.1: 1 passed, код 0. Полная матрица совместимости этим не доказана.

Ещё один отдельный venv: CPython 3.14.7 / pytest 8.4.2, тот же установленный wheel и tutorial — 1 passed, код 0.

Общая нижняя граница: отдельный venv CPython 3.11.17 / pytest 8.0.0, тот же установленный wheel и tutorial — 1 passed, код 0.

Примечание к wheel: он собран из частичного экспорта без каталога `native/gherkin_go`; нативный Go backend в этой сборке отсутствует. Проверки относятся к Python backend или его fallback и не характеризуют полноценную сборку нативного parser.

На PyPy 3.11.15 / pytest 8.0.0 создан отдельный Linux venv с тем же wheel: tutorial прошёл, 1 passed, код 0. Это не проверка Windows, macOS и других интеграций на PyPy.

Проверка сразу после установки `[full]`: модуль `xdist` отсутствовал; для отдельной пробы распределённой отчётности `pytest-xdist` 3.8.0 установлен дополнительно. В вопросе 84 владелец решил включить `pytest-xdist` в `[full]`; вопрос 80 закрыт.

Первоначальная offline-установка GraalPy зависла на сборке `rpds-py` и достигла таймаута 45 секунд. Повтор с большим лимитом завершился; в отдельном venv GraalPy 3.13.14 / pytest 9.1.1 установленный wheel выполнил tutorial: 1 passed, код 0. Это один Linux-сценарий, а не полная проверка интеграций GraalPy.

## Копирование в каталог с дефисами (2026-11-15)

В `<product>/` `examples/tutorial/conftest.py` больше не использует относительный импорт `from .tests...`: он импортирует `tests.steps.library_steps`, а проект уже задаёт `pythonpath = ["."]`. Проверка на установленном wheel (`<tmp>/`, Python 3.13.15, pytest 8.4.2): пример скопирован в `<tmp>/` и `pytest -q` дал `1 passed`, код 0. Ранее в каталоге с дефисами возникал относительный импорт из root-conftest. Другие платформы и старый wheel не проверялись.
