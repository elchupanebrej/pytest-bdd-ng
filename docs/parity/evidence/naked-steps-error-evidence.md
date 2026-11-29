# Шаги вне Feature и Scenario

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/09 Load/01 Scenario without steps.feature.md`. Установленный pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0: файл содержит только `Given foo`, `When bar`, `Then baz`. Запуск с autoload и Python-парсером завершился одной ошибкой сбора с `FeatureConcreteParseError`, координатами строк и указанием ожидаемого `FeatureLine`. Это проверка некорректной структуры файла, отличная от допустимого сценария без собственных шагов.
