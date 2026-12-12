[← Быстрый старт и скачивание](../README.md) · [Приложение Windows и расширение](GUIDE.md)

# Codex и командная строка

Для запуска из исходников на Windows нужны Python 3.12 с Python Launcher и Google Chrome. Скачайте [исходный код версии 0.4.1](https://github.com/Xtr1me/OzonParser/archive/refs/tags/v0.4.1.zip), распакуйте ZIP и запустите `Setup.cmd`. Откройте PowerShell в папке проекта. Двойной щелчок по `ozon.cmd` запускает интерфейс Windows.

## Первые команды

```powershell
.\ozon.cmd doctor
.\ozon.cmd demo
.\ozon.cmd search "маска для волос" --limit 5 --preset cosmetics
.\ozon.cmd search "стиральная машина" --preset general --limit 10 --mode profile
.\ozon.cmd items 4299786396 169417226
```

| Параметр | Значения |
| --- | --- |
| `--preset` | `cosmetics` ищет в том числе состав и характеристики. `general` собирает подробности без отдельного ожидания состава. `quick` сохраняет выдачу без открытия товаров. |
| `--mode` | `chrome` открывает временное окно, `headless` работает без окна, `profile` использует отдельный профиль, `extension` подключает Playwright Extension. |
| `--limit` | Число товаров за запуск через приложение или CLI, от 1 до 500. В расширении OzonParser предел одного запуска составляет 100 новых артикулов. |

Для настройки отдельного профиля выполните `.\ozon.cmd profile`. Чтобы взять уже открытую выдачу, установите [Playwright Extension](https://chromewebstore.google.com/detail/playwright-extension/mmlmfjhmonkocbjadbfplnigmagldckm), выполните `.\ozon.cmd search --current --limit 50` и подтвердите выбор только нужной вкладки.

## Объединение JSON и продолжение сбора

```powershell
.\ozon.cmd import "E:\папка\ozon-карточки.json" "E:\папка\карточка.json"
.\ozon.cmd import "E:\папка\новые.json" --append "имя-папки-импорта"
.\ozon.cmd resume "имя-запуска"
```

Подставьте свои пути. Для `--append` или `resume` используйте значение `run` нужного запуска. Закройте книгу Excel перед дополнением. [Как сохраняются предыдущие версии](GUIDE.md#excel)

## Для агента

В [навыке ozon-parser](../skills/ozon-parser/SKILL.md) укажите путь к папке проекта на своём компьютере. При передаче ссылок с параметрами запускайте Python напрямую и передавайте весь адрес одним строковым аргументом.

```powershell
$url = 'https://www.ozon.ru/search/?text=маска+для+волос&from_global=true'
.\.venv\Scripts\python.exe -B -X utf8 run.py search $url --limit 5 --preset cosmetics
```

Прогресс идёт в stderr, краткий JSON-отчёт в stdout. Проверьте `status`, `rows`, `compositions`, `characteristics`, `warnings` и `with_errors`. Пути к файлам находятся в `files`. Чтобы сэкономить контекст, выбирайте из `products.json` только нужные поля и товары. При ограничении доступа остановите автоматический сбор.

| Код выхода | Значение |
| --- | --- |
| 0 | Команда выполнена. Статус различает реальные данные, импорт и демонстрацию. |
| 1 | Ошибка выполнения |
| 2 | Неверные аргументы |
| 3 | Неполная или пустая выборка |
| 4 | Ограничение доступа |
| 5 | Остановка |

## Сборка и проверки

Закройте приложение перед пересборкой. `Build.cmd` создаёт в папке проекта `OzonParser.exe` и `OzonParserExcel.exe`. Для помощника предусмотрены отдельные настройки сборки в `tools/excel_hooks`. Они исключают неиспользуемый браузерный драйвер. Основные тесты используют локальные примеры и установленный Chrome. Для проверки расширения один раз установите Chromium в папку проекта.

```powershell
.\Build.cmd
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -B -X utf8 -m tools.replay_check
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $PWD '.private\pw-browsers'
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -B -X utf8 -m tools.extension_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.collections_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.queue_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.composition_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.characteristics_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.excel_check
.\.venv\Scripts\python.exe -B -X utf8 -m tools.build_firefox
```

### Firefox и локальная связь с Excel

`tools.build_firefox` создаёт в `dist` неподписанный ZIP с общими файлами расширения и манифестом для Firefox. Для теста нужен установленный Firefox и [geckodriver](https://github.com/mozilla/geckodriver/releases). Команда принимает путь к драйверу через `--driver`. Укажите свой путь, если драйвер отсутствует в PATH. Два теста с флагом `--native` предполагают, что помощник уже подключён через `Connect-Excel.cmd`.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m tools.firefox_check --driver .\.private\firefox-test\geckodriver.exe --native
.\.venv\Scripts\python.exe -B -X utf8 -m tools.firefox_check --driver .\.private\firefox-test\geckodriver.exe --batch-recovery retry
.\.venv\Scripts\python.exe -B -X utf8 -m tools.firefox_check --driver .\.private\firefox-test\geckodriver.exe --batch-recovery resume
.\.venv\Scripts\python.exe -B -X utf8 -m tools.excel_check --native
```

Тест Firefox использует одноразовый профиль, временно загружает пакет, затем открывает меню с локальным тестовым сценарием. Учебная карточка на 127.0.0.1 доступна только в тестовой копии. В выпускаемый ZIP тестовые разрешения не включаются. Для двух тестов генератора XLSX нужен Node.js.

### Подготовка выпуска Firefox

`python -m tools.firefox_release` собирает два ZIP для Mozilla с пакетом и исходниками. Для самостоятельного распространения выбирайте **On your own**. После подписи проверьте установку XPI в отдельном профиле. Запустите `python -m tools.firefox_release --signed dist/OzonParser-firefox-0.4.1.xpi` с именем нового файла. Команда сверяет содержимое со сборкой и создаёт `updates/firefox.json`. Криптографическую подпись проверяет сам Firefox. При выпуске разместите исходный подписанный XPI без перепаковки по адресу из `update_link` и проверьте совпадение SHA-256.

Для отдельного эксперимента с Obscura поместите стандартную сборку в `tools\obscura\obscura.exe` и выполните `.\.venv\Scripts\python.exe -B -X utf8 tools\obscura_probe.py`. Параметр `--live` добавляет гостевую проверку поиска с учётом robots.txt. [Результаты и ограничения](../QA.md)
