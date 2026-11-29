# Фильтрация feature и scenario tags

На исходниках `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` consumer feature помечена `@featuretag` и содержит три сценария: `@smoke`, `@smoke @slow`, `@slow`. Все имеют работающий шаг. Запуск autoload с `-m "featuretag and smoke and not slow"`, Python 3.13.15 / pytest 9.2: собраны три сценария, два исключены и один ожидаемый `Smoke only` прошёл, код 0.

Это проверяет один составной фильтр и наследование тега feature; остальные сочетания, пользовательские extensions и другие среды не проверены этой пробой.
