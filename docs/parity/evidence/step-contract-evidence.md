# Потребительская проверка определения шагов

На экспортированных исходниках `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, Python 3.13.15, pytest 9.2, Linux, выполнены три сценария в изолированном pytest-проекте с `--cuke-autoload --cuke-parser=python`. Результат: 3 passed, код 0.

1. Пользовательский `StepParser` с `request` сопоставляет `there are %start% cucumbers`, извлекает `start` и преобразует его в `int`; шаг проверяет значение 10.
2. Generator-шаг с `target_fixtures=["pickle_age", "cucumber_kind"]` возвращает два значения; следующий шаг получает оба обычной инъекцией и через `request.getfixturevalue`. После теста наблюдается файл, записанный в cleanup generator.
3. Регулярное выражение с необязательной именованной группой, `param_defaults` и конвертером в Enum корректно обрабатывает значения отсутствует, `rotten`, `fresh` и отдельный шаг с default `salted`.

Это проверяет перечисленные сочетания и одну среду; не является доказательством работы всех парсеров, областей действия и внешних расширений. Отдельный сценарий, в котором сам parser зависит от target_fixture предыдущего шага, описан в `preflight-step-fixture-evidence.md`.

Оба исходных примера single/multiple target fixtures извлечены целиком из `02 Target fixtures specification.feature.md`; заменён импорт фасада, задан текущий root и отключён autoload. Отдельные запуски на wheel, Python 3.11 / pytest 8.0: каждый 1 passed, включая чтение фикстур тестовой функцией и `request.getfixturevalue`.


## Дополнительные потребительские случаи

На установленном wheel `ad7335d4`, CPython 3.11 / pytest 8.0: generator-шаг с `target_fixture` после намеренного падения следующего шага выполнил cleanup; отдельный тест проверил журнал `started`/`cleaned`, итог ожидаемо `1 failed, 1 passed` (`<tmp>/`). В другой пробе шаг с `target_fixture="resource"` заменил обычную pytest-фикстуру: следующий Then и Python-функция сценария получили новое значение, `1 passed` (`<tmp>/`). Оба случая локальные, без xdist.
