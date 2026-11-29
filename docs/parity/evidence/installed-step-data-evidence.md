# Данные шагов с установленным wheel

В изолированном venv из `installed-tutorial-evidence.md` установлен wheel, собранный с `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`. Consumer feature содержит два исходных пользовательских сценария: чтение DocString с `text/plain`, несколькими строками и Unicode, и чтение DataTable с Unicode и пустой ячейкой. Определения шагов используют `step.doc_string` и `step.data_table.raw`.

Запуск с autoload и Python parser, Python 3.13.15 / pytest 9.2 на Linux: 2 passed, код 0. Это проверка смысла исходных контрактов, не обязательство сохранять старый путь `step.argument`; остальные формы аргументов и сред не проверены.

Примечание к wheel: он собран из частичного экспорта без каталога `native/gherkin_go`; нативный Go backend в этой сборке отсутствует. Проверки относятся к Python backend или его fallback и не характеризуют полноценную сборку нативного parser.
