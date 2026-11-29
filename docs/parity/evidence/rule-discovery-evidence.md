# Исходный сценарий Rule

Исходная спецификация `features/02 Feature/05 Rule.feature.md` на `fb5f16f` содержит Feature Background, Rule A с собственным Background, Rule B, Rule C и идущий с отступом Rule CB с Examples из трёх строк; ожидается 8 passed.

На экспортированных исходниках `ad7335d4a6b8c65b9815cad2c1609482e0b5d444` воспроизведён тот же Gherkin и универсальное определение `@given(parsers.re(".+"))`, имена фасада адаптированы к `pytest_cuke`. Запуск autoload с Python parser, Python 3.13.15 / pytest 9.2 на Linux: 8 passed, код 0.

Это подтверждает исходное утверждение о сборе и выполнении восьми случаев. Отдельного утверждения об иерархическом представлении `Rule` или точном порядке background сверх проверки исходного сценария проба не делает.
