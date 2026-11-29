# Результаты генератора и синтаксически неверный target

Экспорт исходников `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, Python 3.13.15, pytest 9.2, Linux. В consumer-проекте имеется feature с одним недостающим шагом и пустой `steps.py`. У pytest в изолированном окружении отключён autoload сторонних плагинов и явно подключён `pytest_cuke.plugin` через `PYTEST_ADDOPTS`.

1. `python -m pytest_cuke.cli generate steps --feature feature.feature --target steps.py` вернул 0 и сообщил `Updated ... added 1 step definition(s)`; файл содержит корректный декоратор шага и `@not_implemented`.
2. Повтор той же команды вернул 0 и сообщил `No changes required`; ещё один повтор также вернул 0, а побайтовое сравнение до и после подтвердило неизменность target.
3. Тот же вызов с target `broken.py`, содержащим синтаксически некорректный Python, вернул 2 с диагностикой синтаксиса. Сравнение байтов до и после подтвердило, что файл не изменён.

Пункты 1 и 2 различаются человекочитаемыми сообщениями при одинаковом коде 0. Согласованный владельцем машиночитаемый результат changed/unchanged/error остаётся требованием. Проба не проверяет все виды генерации, конкурентную запись и установленный wheel.

## Машиночитаемый результат (2026-11-14)

В `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, WIP) `cuke generate steps --json` печатает один JSON-объект:

- `{"status": "changed", "target": ..., "steps_added": N, "scenarios_added": M, "preview": bool}` при изменении (включая preview);
- `{"status": "unchanged", "target": ...}` при отсутствии изменений;
- `{"status": "error", "error": "..."}` при безопасном отказе; код возврата 2, текст ошибки также в stderr.

Код 0 для changed/unchanged сохранён. `--json` без `--target` отклоняется как ошибка. Без `--json` текстовый контракт не изменён.

Проверка: `tests/unit/generation/test_generation_result.py` запускает настоящий CLI `python -m pytest_cuke.cli generate steps` в временном проекте: первый запуск — `changed`, `steps_added=1`, в файле появляется `def step_a_thing`; повторный — `unchanged`; отсутствующий target — `error`, код 2. 2 passed на pytest 8.4.2 и 9.2.0, Python 3.13.15; `tests/unit/generation` — 18 passed. Формат выбран при проектировании; закреплён только этим тестом, установленный wheel не проверялся.
