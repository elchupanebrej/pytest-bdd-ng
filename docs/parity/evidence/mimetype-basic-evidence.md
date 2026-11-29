# Распознавание основных MIME типов

Эталон `origin/refactoring` `fb5f16f`, `features/11 Mimetype/01 Mimetype detection.feature.md`. На установленном pure Python wheel `ad7335d4`, Python 3.11 / pytest 8.0, прямой вызов встроенной реализации hook `pytest_cuke_get_mimetype(None, Path(...))` вернул ожидаемые значения для `.feature`, `.feature.md`, `.bdd.yaml`: Gherkin plain, Gherkin Markdown и StructBDD YAML. Функция не использует config в данном пути. Это точечная проверка распознавания, а не дополнительных пользовательских hooks.


## Пользовательский hook: потребительская проверка

На установленном wheel целевого снимка, CPython 3.11 / pytest 8.0, в conftest реализован `pytest_cuke_get_mimetype` с `tryfirst=True`, возвращающий MIME Gherkin для файла `example.story`. При явной привязке `@scenario("example.story", "Hook routing", features_base_dir=".")` сценарий с определённым шагом выполнился: `1 passed`. Контроль при удалённом hook с теми же файлами: `1 skipped`, поэтому успех зависит от пользовательского hook. Проверка подтверждает обработку явно подключённого нестандартного расширения, но не автопоиск по произвольным расширениям и не пользовательский parser.

Проверены все четыре значения из исходного Outline `11 Mimetype/02 Edge cases.feature.md` на установленном wheel, Python 3.11 / pytest 8.0: `.bdd.hjson`, `.bdd.json5`, `.bdd.toml`, `.bdd.hocon` возвращают соответственно `application/x.struct_bdd+hjson`, `+json5`, `+toml`, `+hocon`. Это прямые вызовы встроенного hook; выполнение всех форматов отдельно рассмотрено в `struct-bdd-evidence.md`.
