# Самостоятельные примеры с установленным wheel

Дополнительная проверка сохранённого `report-pinned.xml` с JUnit formatter 0.14.1: корень XML — `testsuite` с `tests=2`, внутри два элемента `testcase` с именами строк Outline. Отдельный consumer `<tmp>/` с тем же wheel и pinned formatter, локальным `pyproject.toml`, одним падающим и одним проходящим сценарием завершился с кодом 1; XML содержит `tests=2`, `failures=1` и ровно один элемент `failure` внутри падающего `testcase`. Первые пробы без локальной конфигурации унаследовали `<tmp>/` и не завершили сбор за 20 секунд; они не являются доказательством поведения корректно настроенного consumer.

В сохранённом выводе consumer `cucumber-usage` явно указан пользовательский шаблон `the Usage example documents an unused definition` со статусом `UNUSED`. В сохранённом `usage.json` consumer `cucumber-usage-json` шаблон `the Usage JSON example handles {word}` содержит два элемента `matches` (alpha и bravo); отдельного числового поля количества проверка не установила. Оба примера выполнялись с установленным wheel и дали по 2 passed.

В отдельном `<tmp>/` с установленным wheel одновременно включены JUnit, usage JSON и Messages NDJSON для одного падающего и одного проходящего сценария. Pytest вернул 1; все три файла созданы. JUnit содержит 2 теста и 1 failure, usage JSON — по одному совпадению для каждого пользовательского шага, NDJSON — 32 записи с `testRunFinished`. Это проверяет конкретное сочетание нескольких выводов, не любые сочетания formatter.

Тот же сохранённый NDJSON обработан командой `cuke replay messages.ndjson --formatter cucumber-junit=replay.xml --formatter usage-json=replay-usage.json`: код 0, оба файла созданы. Повторный JUnit содержит два теста и один failure; usage JSON содержит по одному совпадению для обоих пользовательских шагов и ноль для встроенного `trace`. Это проверяет воспроизведение конкретного полного потока двумя форматтерами.

Для того же потока `cuke replay messages.ndjson --formatter summary=-` завершился кодом 0 и вывел `2 scenarios (1 failed, 1 passed)` и `2 steps (1 failed, 1 passed)` с описанием ошибки. Код replay отражает успешность конвертации; он не подменяет код исходного запуска тестов, который был 1.

Тот же consumer отдельно запущен с терминальным `--cuke-summary` и файловым `--cuke-junit=summary-report.xml`. Код 1 соответствует намеренно упавшему тесту; stdout содержит `2 scenarios (1 failed, 1 passed)` и `2 steps (1 failed, 1 passed)`, XML — 2 теста и 1 failure. Проверены конкретные варианты консольного и файлового formatter и их совместное использование.

Сверка исходного сценария `05 Usage statistics.feature.md`: несмотря на название «Usage JSON contains step match counts», его единственная проверка — что JSON валиден; исходный step требует непустой объект. Текущий реальный formatter выдаёт непустой массив записей с массивами совпадений; это семантический аналог для просмотра совпадений, но не совпадение формы прежнего JSON. Текстовый исходный step для числа использовал упрощённую проверку stdout и явно допускал статический fake formatter; по нему нельзя заключать, что исходный тест надёжно проверял динамический счётчик.

В venv из `installed-tutorial-evidence.md` установлен wheel из `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` с runtime extra `[full]`. На Linux, Python 3.13.15 / pytest 9.2 каждый каталог примера запущен отдельно с `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -p pytest_cuke.plugin -q -c pyproject.toml --rootdir=.`. Импорт продукта разрешается в установленный пакет venv.

| Пример | Результат |
| --- | --- |
| `custom-parser-adapter` | 1 passed |
| `external-examples` | 2 passed |
| `run-aware-hooks` | 3 passed |
| `semantic-heading-validation` | 1 passed |
| `struct-bdd-formats` | 8 passed |
| `tolerant-steps` | 1 passed |

Все шесть запусков вернули 0. Это 16 сценариев в одной среде. Примеры Cucumber formatter, требующие Node/npm, в эту группу не включались; отдельный тест tutorial и ограничение имени его каталога приведены в `installed-tutorial-evidence.md`. Отдельные примеры не доказывают полное dev-окружение, сборку документации и все комбинации зависимостей.

## Примеры Cucumber formatter

Семь каталогов `examples/cucumber-*` скопированы отдельно и запущены с установленным wheel, имеющимся Node 26.13 и локальными npm-пакетами. Использованы `@cucumber/cucumber` 13.3.0, `@cucumber/pretty-formatter` 4.0.2 и `@cucumber/junit-xml-formatter` 0.15.0 (README JUnit указывает 0.14.1). Для каждого использована его документированная опция formatter.

- JSON: 3 passed, код 0; report.json разбирается как JSON.
- JUnit: 2 passed, код 0; report.xml разбирается как XML. Повтор с точной версией `0.14.1` из README также дал 2 passed и корректный XML.
- Progress bar, summary, usage и usage JSON: по 2 passed, код 0; usage.json разбирается как JSON.
- Snippets: ожидаемые 3 failed из-за намеренно отсутствующих шагов, код 1 согласно README; этот пример использует JavaScript formatter и не заменяет согласованную Python-подсказку по умолчанию.

При повторной проверке сохранённого stdout/stderr примера snippets найдено конкретное нарушение читаемости: вывод Node formatter с JavaScript-заготовками начинается посреди строки traceback (`elif not step_type:Given(...)`), после чего traceback продолжается. Это наблюдение относится к явно выбранному JS formatter в одном запуске; оно не меняет принятое требование Python-подсказки без Node по умолчанию. Для сохранения явно выбранных терминальных formatter их вывод и диагностика pytest должны оставаться читаемыми.

Это проверка запуска примеров и синтаксиса созданных файлов в одном Linux-окружении, не полная проверка содержимого всех отчётов.

Примечание к wheel: он собран из частичного экспорта без каталога `native/gherkin_go`; нативный Go backend в этой сборке отсутствует. Проверки относятся к Python backend или его fallback и не характеризуют полноценную сборку нативного parser.

В `custom-parser-adapter` пример через `pytest_cuke_get_mimetype` переопределяет MIME для `.feature`, через `pytest_cuke_get_parser` выбирает пользовательский parser; шаг проверяет сформированную модель и журнал фактического вызова parser. Прошедший пример покрывает этот вариант расширения, но не все возможные пользовательские реализации hooks.

В сохранённом stdout примера summary отдельно проверены строки `2 scenarios (2 passed)`, `6 steps (6 passed)` и время с длительностью выполнения шагов. Это положительный сценарий; число ошибок formatter этим примером не проверялось.

Отдельный consumer с одним проходящим и одним намеренно падающим сценарием, теми же установленным wheel и Cucumber formatter: `pytest --cuke-summary` дал код 1, вывод `2 scenarios (1 failed, 1 passed)` и `2 steps (1 failed, 1 passed)`. Проверен подсчёт неуспешных сценариев и шагов.


## Дополнительная сверка Summary с исходным сценарием

В сохранённом выводе установленного wheel (`<tmp>/`) `--cuke-summary` показал `2 scenarios (2 passed)`, `6 steps (6 passed)` и продолжительность в формате `0m...s`. Это подтверждает статистику и длительность для данного успешного запуска; не доказывает все варианты счётчиков. Исходный сценарий `features/12 Formatters/04 Summary formatter.feature.md` требовал текст об успешных сценариях и наличие длительности, точное количество зависит от набора тестов.
