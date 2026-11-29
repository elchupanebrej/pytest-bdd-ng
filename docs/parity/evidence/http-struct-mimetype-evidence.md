# StructBDD по HTTP с явным MIME

Эталон: `origin/refactoring` `fb5f16f`, `features/02 Feature/09 Load/04 HTTP feature loading.feature.md`, сценарий загрузки YAML StructBDD по URL без расширения. На установленном pure Python wheel `ad7335d4` с `[struct-bdd]`, Python 3.11 / pytest 8.0, локальный HTTP server отдаёт исходный вид документа с одним работающим шагом, путь `/feature`, HTTP 200.

`scenarios(url, features_path_type="url", features_mimetype=Mimetype.struct_bdd_yaml)` приводит к ошибке сбора, exit 2: `AttributeError: Mimetype object has no attribute lower`, обёрнутой в `FeatureSourceError`. Повтор воспроизведён. Для того же сервера `features_mimetype=Mimetype.struct_bdd_yaml.value` даёт 1 passed, exit 0. Следовательно, пользовательская задача выполняется при передаче строки, но объявленный в `pytest_cuke/scenario.py` тип параметра `Mimetype | None` на этом пути не работает. Это дефект текущего контракта, а не требование сохранять старые имена API.

То же проверено для обычного Gherkin по URL `/feature`: `Mimetype.gherkin_plain` приводит к той же ошибке `.lower()` и exit 2; `Mimetype.gherkin_plain.value` даёт 1 passed и exit 0. Проблема не ограничена StructBDD.

## Recheck on the final wheel (2026-11-29)

The row that relies on this receipt claims the `Mimetype.struct_bdd_yaml` path works. The historical defect above was fixed before the final cycle; this section records the recheck on the final wheel named by the parity ledger.

- Wheel: `pytest_cuke-2.3.1-py3-none-any.whl`, SHA-256 `5a55f5300bed1c759dc6eec9ead8c573b8a122c5c380c0847ed7ba4336c035be`, built from `aa4a5893571a44a940fd739c1334e62e89babf3c`.
- Runtime: CPython 3.13.15, pytest 9.2.0, installed into a venv from that wheel; `pytest_cuke` resolves under `site-packages` and `direct_url.json` names the wheel.
- Server: local HTTP server returns `200 application/x.struct_bdd+yaml` for `GET /feature`.
- Code: `scenarios(url, features_mimetype=Mimetype.struct_bdd_yaml, features_path_type="url")` with a passing step.
- Command: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 <venv>/bin/python -m pytest -q -p pytest_cuke.plugin test_probe.py`.
- Result: `1 passed, 1 warning in 0.14s`, exit 0.
