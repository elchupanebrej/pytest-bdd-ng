# Именованная привязка HTTP-сценария

Потребительский проект использует wheel из `installed-tutorial-evidence.md` (`ad7335d4a6b8c65b9815cad2c1609482e0b5d444`), Python 3.13.15 / pytest 9.2 и локальный HTTP server. Сервер возвращает `remote.feature` с одним работающим сценарием. Базовый адрес задан `cuke_features_base_url`; источник выбран через `features_path_type="url"`.

- `scenarios("remote.feature", features_path_type="url")`: HTTP GET 200, 1 passed, код 0. Это подтверждает базовый исходный пользовательский сценарий загрузки без фильтра имени.
- `@scenario("remote.feature", "Remote scenario", features_path_type="url")`: HTTP GET 200, но сбор завершается кодом 2 с `TypeError: 'str' object is not callable` в `scenario_locator.py:191`. Повтор показал тот же результат.

Это конкретный дефект именованной привязки для HTTP; нельзя по этой пробе утверждать отсутствие любого обходного способа выбрать сценарий. Приватные HTTP-источники и внешние CSV/TSV требуют отдельно согласованной доработки и здесь не проверены.

Примечание к wheel: он собран из частичного экспорта без каталога `native/gherkin_go`; нативный Go backend в этой сборке отсутствует. Проверки относятся к Python backend или его fallback и не характеризуют полноценную сборку нативного parser.
