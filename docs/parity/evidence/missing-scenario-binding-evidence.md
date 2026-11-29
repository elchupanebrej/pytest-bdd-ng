# Привязка отсутствующего сценария

Эталон: `origin/refactoring` `fb5f16f`, `features/03 Scenario/01 Scenario binding.feature.md`, сценарий Skip when bound scenario is missing. На установленном pure Python wheel `ad7335d4`, Python 3.13 / pytest 9, `@scenario` привязан к существующему feature без сценариев и имени `Missing scenario`. `pytest -v test_missing.py`: один skipped, причина `No scenarios found`, код 0. Это воспроизводит исходный случай; ситуация отсутствующего имени при наличии других сценариев отдельно не проверена.

Дополнительно при наличии в feature другого существующего сценария и отключённом autoload привязка к отсутствующему имени также дала `1 skipped`, причина `No scenarios found`; проверено на Python 3.11 / pytest 8.0.

Отдельный исходный сценарий `scenarios(".")`: при существующем каталоге с feature без сценариев и `cuke_features_dir = .`, `pytest -v --cuke-no-autoload test_empty.py` на Python 3.11 / pytest 8.0 дал 1 skipped (`No scenarios found`).

С включённым Messages этот выбранный пропуск на pytest 8 и 9 превращается в ошибку setup: [проба](empty-feature-reporting-evidence.md).
