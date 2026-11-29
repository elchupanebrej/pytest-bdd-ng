# Scenario Outline и параметризованная pytest-фикстура

Эталон `origin/refactoring` `fb5f16f`, `features/03 Scenario/08 Outline/01 Runtime expansion.feature.md`: две строки Examples и pytest fixture с тремя параметрами образуют шесть запусков; шаги преобразуют целое и float и передают значения между шагами. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, `pytest -v --cuke-no-autoload test_outline.py`: 6 passed; все комбинации видны в именах. Все assertions на типы и арифметику выполнены.
