# StructBDD по HTTP с явным MIME

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/09 Load/04 HTTP feature loading.feature.md`, сценарий загрузки YAML StructBDD по URL без расширения. На установленном pure Python wheel `ad7335d4` с `[struct-bdd]`, Python 3.11 / pytest 8.0, локальный HTTP server отдаёт исходный вид документа с одним работающим шагом, путь `/feature`, HTTP 200.

`scenarios(url, features_path_type="url", features_mimetype=Mimetype.struct_bdd_yaml)` приводит к ошибке сбора, exit 2: `AttributeError: Mimetype object has no attribute lower`, обёрнутой в `FeatureSourceError`. Повтор воспроизведён. Для того же сервера `features_mimetype=Mimetype.struct_bdd_yaml.value` даёт 1 passed, exit 0. Следовательно, пользовательская задача выполняется при передаче строки, но объявленный в `pytest_cuke/scenario.py` тип параметра `Mimetype | None` на этом пути не работает. Это дефект текущего контракта, а не требование сохранять старые имена API.

То же проверено для обычного Gherkin по URL `/feature`: `Mimetype.gherkin_plain` приводит к той же ошибке `.lower()` и exit 2; `Mimetype.gherkin_plain.value` даёт 1 passed и exit 0. Проблема не ограничена StructBDD.
