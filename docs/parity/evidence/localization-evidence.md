# Исходный сценарий локализации

На wheel из `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` в изолированном Python 3.13.15 / pytest 9.2 выполнен исходный сценарий `features/02 Feature/04 Localization.feature.md`: `#language: pt`, `Funcionalidade`, `Cenário`, `Dado`, `Quando`, `Então` и португальские определения шагов. Фасад адаптирован к `pytest_cuke`, запуск через autoload с Python parser. Результат: 1 passed, код 0. Вариант с пробелом `# language: pt` тоже прошёл. Это проверка одного языка, не всех локализаций.

Дополнительно на установленном native Linux wheel из `native-go-parity-evidence.md`, Python 3.11 / pytest 8.0, португальский сценарий с явным `--cuke-parser=go` и шагами Dado/Quando/Então прошёл: 1 passed, код 0. Это отдельный сценарий того же языка, не полная языковая матрица.
