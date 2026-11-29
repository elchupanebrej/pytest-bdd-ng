# Проверка Cucumber JSON: три исхода

Consumer на экспортированных исходниках `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`: три сценария с одним реализованным шагом каждый — успешный, выбрасывающий `AssertionError` и вызывающий `pytest.skip`. Запуск с `--cuke-autoload --cuke-parser=python --cuke-json=report.json --cuke-json-backend=native`: Python 3.13.15, pytest 9.2, Linux, 1 passed / 1 failed / 1 skipped и код 1.

JSON существует и содержит сценарии `Passing`, `Failing`, `Skipping` с результатами их шагов `passed`, `failed`, `skipped` соответственно. Это один локальный consumer, native backend; Cucumber/Node backend, HTML, Allure и distributed reporting этой пробой не проверены.

## Live native Allure

Тот же consumer запущен с `--cuke-allure=allure-results` вместо Cucumber JSON. Результат pytest — код 1 из-за намеренного падения. Созданы три `*-result.json`: `Passing`/`passed`, `Failing`/`failed`, `Skipping`/`skipped`; у каждого проверенного результата соответствующий Gherkin-шаг имеет тот же статус. Проверен локальный live native backend на исходниках, не установленный wheel, HTML-рендеринг, вложения или xdist.

## Два локальных xdist worker

Тот же consumer запущен с `-p xdist.plugin -n 2 --cuke-allure=allure-xdist`. Итог pytest: 1 passed, 1 failed, 1 skipped, код 1. Созданы ровно три Allure result JSON: каждый сценарий присутствует один раз со своим ожидаемым статусом и статусом шага. Проверены локальные workers с общей файловой системой; remote transport, вложения, отказы workers и HTML не охватываются.

## Cucumber HTML на установленном wheel

Тот же mixed-outcome consumer запущен в изолированном venv с pure wheel через `--cuke-html=report.html`, с локальным Node и npm formatter. Pytest завершился кодом 1 из-за намеренного падения; создан HTML с doctype и именами всех трёх сценариев. Это проверка создания и содержимого файла, не рендеринга браузером, визуальных статусов или xdist. Wheel собран без `native/gherkin_go`; использован Python parser.

## Cucumber HTML с локальным xdist

После отдельной установки `pytest-xdist` 3.8.0 в тот же venv mixed-outcome consumer запущен с `-n 2 --cuke-html=xdist-report.html`. Получены 1 passed, 1 failed, 1 skipped и код 1; создан один HTML-файл, содержащий имена трёх сценариев. Браузерный рендеринг и отсутствие дублей в отображении не проверены; remote workers не использовались. Отдельная установка xdist не доказывает его присутствия в `[full]`.

## Пропуск по тегу в native JSON

На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, сценарий с `@skip` содержит шаг, который упал бы при выполнении, второй сценарий проходит. Запуск с `--cuke-json=report.json --cuke-json-backend=native`: 1 passed, 1 skipped, код 0; JSON содержит сценарии с соответствующими шагами `skipped` и `passed`. Это отдельная проверка пропуска по тегу, а не только вызова `pytest.skip` внутри шага.


## Live Allure и отсутствие NDJSON в проекте

На установленном wheel `ad7335d4`, Python 3.13 / pytest 9.2, отдельный пустой consumer-проект `<tmp>/` выполнен с `--cuke-autoload --cuke-allure=allure-results`: `1 passed`. Получен один `*-result.json` со сценарием `Pass`, статус `passed`; рекурсивный поиск NDJSON внутри проекта не нашёл файлов. Проверка относится к пользовательскому каталогу, а не ко всем возможным временным файлам вне него; удалённый worker не проверялся.
