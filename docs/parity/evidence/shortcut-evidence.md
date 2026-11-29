# Файлы-ссылки на HTTP feature

На установленном pure wheel из `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, Python 3.13.15 / pytest 9.2 и локальном HTTP server проверены файлы `.url`, `.desktop`, `.webloc`. Каждый указывает на одну Gherkin feature; три отдельных запуска autoload с Python parser получили HTTP 200, дали по 1 passed и код 0.

Дополнительно проверен `broken.url` с секцией `[InternetShortcut]`, но без ключа URL. Запуск вернул код 0 и `1 skipped`; с `-rs` причина — только `No scenarios found`. Он не сообщает об отсутствующем URL или повреждённом файле. Это расходится с выбранной диагностикой ошибок ссылок и политикой не выдавать повреждённый источник за успешный запуск. Другие варианты повреждений и удалённые платформы не проверены.

## Другие форматы без URL

Файл `.webloc` с корректной plist-структурой, но без ключа URL, аналогично дал `1 skipped`, код 0 и `No scenarios found`. Файл `.desktop` типа Link без ключа URL завершился кодом 2; traceback содержит имя файла и `KeyError: 'URL'`. Это лучше выявляет ошибку, но не даёт отдельной понятной диагностики для пользователя. Проверены по одному типу повреждения на формат.

## Регистр расширения

На том же локальном HTTP server созданы корректные `upper.URL`, `upper.DESKTOP`, `upper.WEBLOC` с тем же адресом и содержимым, что у прошедших файлов в нижнем регистре. Три отдельных запуска установленного wheel каждый вернули код 0 и `1 skipped: No scenarios found`; запросов к серверу в этих запусках не было. Это воспроизводимое различие регистра в Linux; поведение на самой Windows отдельно не запускалось. `collector.py:55–59` сравнивает суффиксы с нижним регистром без нормализации.

## Исправление повреждённых ссылок и регистра (2026-11-14)

В рабочем дереве `<product>/` (HEAD `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, изменения не закоммичены) исправлены подтверждённые расхождения:

- `collector.link_suffix` нормализует расширение через `casefold()`, и `FeatureFileModule._getobj` использует его. Верхний регистр `.URL`, `.DESKTOP`, `.WEBLOC` теперь распознаётся как ссылка, а не как обычный feature-файл.
- Отсутствующий URL в `.url`, `.webloc` и `.desktop` (Type=Link) больше не приводит к `No scenarios found` или `KeyError`: поднимается `FeatureSourceError` с путём файла и причиной. Ошибки чтения INI/plist также превращаются в понятную ошибку источника.

Потребительская проверка (Linux, Python 3.13.15, pytest 8.4.2, локальный HTTP server, `<tmp>/`): пять ссылок — `.url`, `.URL`, `.desktop`, `.webloc`, `.WEBLOC` — дали `5 passed`, код 0; запросы к серверу выполнились для всех. Повреждённые `broken.url`, `broken.webloc`, `broken.desktop` дали код 2, `ERROR features/<file>` и сообщение `Broken feature link '<path>': missing URL...`, без ложного успешного пропуска.

Unit-тесты: `tests/unit/test_shortcut_sources.py` — 10 passed на pytest 8.4.2 и 9.2.0; вместе с `tests/unit/execution/test_collector.py` — 14 passed. Полный `tests/unit`: 927 passed, 6 failed; из них 4 — известные WIP-падения `test_message_plugin.py`, ещё 2 (`test_layer_architecture`, `test_pytest_configure_lifecycle`) относятся к существующему WIP `report_presentation` и не затрагивают collector.

Границы: проверены Linux и один локальный HTTP server; Windows/macOS, другие варианты повреждений (невалидный URL, нечитаемый файл) и установленный wheel не проверялись.
