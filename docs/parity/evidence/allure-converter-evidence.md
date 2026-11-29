# Offline-конвертация Messages в Allure

Установленный pure wheel из `ad7335d4a6b8c65b9815cad2c1609482e0b5d444`, Python 3.13.15, Linux и доступные зависимости Allure. `python -m pytest_cuke.cli convert allure full.ndjson --output DIR` обработал реальный полный поток из потребительского Outline: код 0; создан Allure result JSON со сценарием `Outline example` и статусом `passed`.

Повтор с отсутствующим входным файлом вернул 2 и диагностику `cannot read input ... No such file or directory`. Это проверка двух исходных developer-сценариев; частичные потоки, вложения, другие статусы и HTML-рендеринг этой пробой не проверены.
