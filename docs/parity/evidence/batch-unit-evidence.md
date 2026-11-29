# Пакетный сбор: unit-проверка на wheel

Отдельный consumer `<tmp>/`, установленный wheel `ad7335d4`, Python 3.13 / pytest 9.2: файл `features/incomplete.feature.md` содержит лишь Markdown-заголовок без Feature и обнаруживается штатным autoload. Запуск завершился кодом 0 с `1 skipped: No scenarios found`. Это расходится с решением 99 считать такой источник ошибкой также при автоматическом обнаружении.

Отдельный consumer `<tmp>/` в том же окружении содержит полностью пустой `features/empty.feature`. Autoload также возвращает `1 skipped: No scenarios found` с кодом 0; по решению 106 это должна быть ошибка. Пустой каталог и файл с корректным заголовком Feature без сценариев — другие случаи.

Тот же файл заменён на `Feature: under construction` без сценариев: autoload вернул `1 skipped: No scenarios found`, код 0. В исходной ветке отдельно описана и в целевой проверена успешная обработка отсутствующих сценариев в существующем feature и каталоге: [проба](missing-scenario-binding-evidence.md). Это обоснование сохранять пустой валидный Feature как отдельный случай, а не расширять решение 106 на него.

На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, в отдельном каталоге выполнен скопированный из того же снимка `tests/unit/parser/test_batch_collection.py`: `pytest -q test_batch_collection.py`, 22 passed. Проверяемые там случаи включают кэш в пределах сессии, spawn, fallback на последовательный разбор и обработку ошибок; результаты unit-тестов не заменяют полного CLI/xdist/платформенного прогона. Часть текущих тестов закрепляет существующее вычисление числового порога; согласованная пользователем политика именованных режимов и отказ от магических чисел требует изменения соответствующего поведения и тестов.

Сквозная проверка на wheel, Python 3.11 / pytest 8.0: три отдельных feature-файла дали по 3 passed в режимах по умолчанию, `--cuke-disable-batch-collection`, `--cuke-batch-threshold=1`, а также при ini `cuke_batch_threshold=1` и `cuke_disable_batch_collection=true`. Отдельный проект с явной `scenario`/`scenarios` привязкой и `--cuke-disable-batch-collection` дал 2 passed. Эти проверки подтверждают сбор и выполнение при настройках; факт использования отдельного процесса в каждом случае ими не измерялся.

Уточнение происхождения названия `Batch collection cache is used on second run`: исходный шаг `origin/refactoring:src/pytest_bdd_testing/step/batch_collection.py:27–32` лишь повторно запускает pytest, проверяет те же 3 passed и существование `.pytest_cache`; доказательства повторного использования результатов именно batch-парсера там нет. Текущее поведение session-cache подтверждено unit-тестом; требование персистентного кэша между отдельными запусками этим исходным сценарием не установлено.

В consumer-проекте два последовательных запуска действительно дали по 3 passed и `.pytest_cache` существует **даже при `cuke_disable_batch_collection=true`**. Это воспроизводит буквальные assertions исходного сценария и показывает, что они сами по себе не доказывают работу batch-кэша.

Для существующего пустого каталога отдельная реальная привязка `test_features = scenarios("empty_dir")` на wheel, Python 3.11 / pytest 8.0, завершилась `1 skipped: No scenarios found`, код 0. Исходный пример использует неприсвоенный вызов `scenarios("empty_dir")` и проверяет только 3 passed фоновых файлов; поэтому он сам по себе не доказывает обработку фактически собранной пустой привязки.

Исходный пример `Batch collection handles malformed feature file` содержит Markdown `# Not a feature` и проверяет только отсутствие failed. В текущем wheel фактическая явная регистрация такого файла дала `1 skipped: No scenarios found`, код 0. Это отличается от синтаксически некорректного YAML или Gherkin, где подтверждена ошибка сбора; по решениям 91 и 99 Markdown без Feature также считается ошибкой.


## Пользовательский parser и пакетный сбор

На установленном wheel `ad7335d4`, Python 3.13 / pytest 9.2, скопированный пользовательский legacy parser из `examples/custom-parser-adapter` применён к трём feature-файлам. С `--cuke-batch-threshold=1` и с `--cuke-disable-batch-collection` получено по 3 passed, parser получил конфигурацию и отработал все три файла. При пороге 1 журнал примера показал по два вызова parser на файл; при отключённом batch — по одному. Гарантия единственного вызова `parse` в просмотренном контракте не установлена; само число вызовов не классифицируется как регрессия. В режиме намеренной `TypeError("intentional legacy parser failure")` оба запуска завершились кодом 2 и сохранили текст ошибки. Проба `<tmp>/` не доказывает запуск parser в отдельном процессе или поведение remote URL.

## Именованные режимы пакетного сбора (2026-11-15)

В `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, WIP) вместо магических порогов введена пара настроек:

- `--cuke-batch-mode=auto|off|threshold` / `cuke_batch_mode` (по умолчанию `auto`);
- `--cuke-batch-threshold` / `cuke_batch_threshold` — только вместе с `threshold`, положительное целое;
- CLI-пара заменяет файловую целиком: `--cuke-batch-threshold=N` без режима означает `threshold`, а `--cuke-batch-mode=threshold` без CLI-порога не берёт порог из файла и завершается ошибкой; `auto`/`off` с порогом — ошибка; порог 0/-1 — ошибка конфигурации (код 4), а не выбор по умолчанию;
- `--cuke-disable-batch-collection` остаётся эквивалентным `off`.

Проверка `tests/integration/features/test_batch_controls.py` (реальные subprocess-запуски pytest): `threshold=1` включает spawn, `off` и `auto` с двумя файлами не запускают spawn, disable-флаги отключают сбор, все несовместимые комбинации дают код 4 без INTERNALERROR. `tests/unit/parser/test_batch_collection.py` + интеграционные контроли — 40 passed на pytest 8.4.2, Python 3.13.15. Для pytest 9 отдельный прогон этих тестов не выполнялся; unit-резолвер общий. Границы: Windows/default 1000 файлов и реальный большой набор не проверялись.
