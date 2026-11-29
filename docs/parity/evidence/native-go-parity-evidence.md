# Нативный Go backend на целевом SHA

Из `integration/restore-parity-2026-10-29` на `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` через `git archive` извлечён `native/gherkin_go`. В `/tmp` установлен Go 1.24.10 для Linux; SHA-256 архива сверена с официальным JSON Go releases. Библиотека собрана штатной командой `go build -buildmode=c-shared -buildvcs=false -o libgherkin_go.so ./bridge` с отдельными временными Go caches и GCC 11.4. Библиотека помещена в копию установленного Python-пакета из pure wheel того же SHA; это **не** проверка исходной сборки готового native wheel или других платформ. Python 3.13 / pytest 9.

`gherkin_go_version()` возвращает `v42.0.1`. На Gherkin Scenario Outline с двумя строками `pytest --cuke-parser=go` дал 2 passed; обёртка вокруг вызова bridge зафиксировала `ParseGherkinDocument`. Реальное выполнение нативного parser подтверждено.

На ранее успешно выполненном Python-парсером Markdown с заголовками `# Feature`, `## Scenario`, текстом описания и списком Gherkin-шагов `pytest --cuke-parser=go` обратился к `ParseGherkinMarkdown`, но завершился одной ошибкой сбора, код 2: `NativeParserCompatibilityError`, Go отклоняет вход, принимаемый Python. В режиме по умолчанию `auto` тот же Go вызов дал предупреждение о несовместимости и fallback на Python; сценарий прошёл (1 passed, код 0). В исходном коде текущего bridge извлекаются fenced Gherkin-блоки; если их нет, ему передаётся неизменённый Markdown. Статический просмотр Go bridge `origin/refactoring` показывает похожую логику, поэтому это установленная несовместимость backend текущего продукта, но новая регрессия против runtime эталона не доказана.

Повтор с копией пакета в Python 3.11 / pytest 8.0 дал тот же результат: явный Go на Gherkin — 2 passed с реальным `ParseGherkinDocument`; явный Go на Markdown — код 2 с реальным `ParseGherkinMarkdown`; auto на Markdown — 1 passed после вызова Go и fallback.

## Проверка платформенного wheel

В копию экспорта `ad7335d4` добавлены извлечённые из того же коммита `native/gherkin_go`; `PYTEST_CUKE_BUILD_GO=required uv build --wheel` с временным Go toolchain собрал `pytest_cuke-2.3.1-py3-none-linux_x86_64.whl`. Wheel установлен в отдельное окружение Python 3.11 / pytest 8.0; bridge загружен из `site-packages` и сообщает `v42.0.1`. Повторные пробы уже без подмены Python-пакета дали тот же результат: Gherkin c явным Go — 2 passed и вызов `ParseGherkinDocument`; Markdown с явным Go — код 2 и вызов `ParseGherkinMarkdown`; Markdown в auto — 1 passed после вызова Go и fallback. Проверены Linux x86_64 и один wheel, не Windows/macOS и не другие архитектуры. Ранние ручные пробы с копией пакета выше сохранены как промежуточные.

Дополнительный контур: Markdown-файл с обычным Gherkin внутри fenced-блока вместо заголовков сценария дал `NativeParserCompatibilityError` в режиме Go; Python и auto сообщили 1 skipped, причём auto показал предупреждение. Это другой синтаксис, чем исходный проверенный Markdown с `# Feature` и `## Scenario`; требование его исполнять и трактовка skip отдельно не согласованы.

Выбор backend через окружение без старого имени переменной: на установленном native wheel Python 3.11 / pytest 8.0, `PYTEST_ADDOPTS=--cuke-parser=python` дал 2 passed без вызовов Go bridge; `PYTEST_ADDOPTS=--cuke-parser=go` дал 2 passed с вызовом `ParseGherkinDocument`. Это смысловой аналог выбора из окружения на проверенном Gherkin-примере.


## Версия Go-парсера

Сценарий `features/08 Go Parser/01 Go parser backend.feature.md` в эталоне ожидает журналирование версии при первом использовании. На установленном native wheel `ad7335d4`, CPython 3.11 / pytest 8.0, `--cuke-parser=go --log-cli-level=DEBUG` выполнил сценарий, но версия в выводе не появилась. Программная функция возвращает версию, но вызовов при загрузке в исходниках не найдено. Это расхождение с текстом исходной спецификации, не доказательство исполнения исходной ветки. Выбор пользовательского интерфейса ожидает ответа на вопрос 130.

В экспортированных исходниках `origin/refactoring` функция `_gherkin_go._log_version` вызывается из `parse`, защищена флагом одного вызова и журналирует версию на уровне INFO; ошибка получения версии не прерывает разбор. При этом исходный BDD-шаг `Go parser version is logged` лишь проверяет, что `gherkin_go_version()` возвращает непустую строку, и не проверяет сам лог. Это статическое подтверждение намерения исходного кода, а не повторный runtime-прогон.

Дополнительная проверка установленного окружения эталона `<tmp>/`: `gherkin_go_available()` возвращает False, поэтому журналирование на реальном Go backend в этом окружении не воспроизведено; вывод о старом поведении остаётся статическим анализом кода.
