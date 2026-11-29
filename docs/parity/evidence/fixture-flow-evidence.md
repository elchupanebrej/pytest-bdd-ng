# Общая pytest-фикстура в шагах и привязанном тесте

Эталон: `origin/refactoring` `fb5f16f`, `features/05 Step definition/01 Pytest fixtures substitution.feature.md`. Установленный pure Python wheel `ad7335d4`, Python 3.13 / pytest 9: generator fixture со списком передаётся в Given, When, Then, которые изменяют его, затем привязанная через абсолютный путь Python test-функция проверяет итог. `pytest -v test_pocket.py`: 1 passed. В исходном случае имя сценария не указывалось, а здесь оно задано явно; проверен пользовательский поток совместного использования фикстуры, а не идентичность API.
