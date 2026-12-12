<p align="center">
  <img src="docs/images/header.svg" width="100%" alt="OzonParser — цены, составы и характеристики из Ozon">
</p>

<p align="center">
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.0/OzonParser-0.4.0-windows-x64.zip"><img src="docs/images/windows-zip.svg" width="260" alt="Скачать приложение Windows x64 и помощник Excel"></a>
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.1/OzonParser-extension-0.4.1.zip"><img src="docs/images/chrome-zip.svg" width="260" alt="Скачать расширение Chrome"></a>
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.1/OzonParser-firefox-0.4.1.xpi"><img src="docs/images/firefox-zip.svg" width="260" alt="Скачать подписанное расширение Firefox"></a>
</p>

<p align="center">
  <a href="https://github.com/Xtr1me/OzonParser/releases/tag/v0.4.1">Расширения 0.4.1</a> &nbsp; · &nbsp;
  <a href="docs/GUIDE.md#update">Как обновить</a> &nbsp; · &nbsp;
  <a href="docs/GUIDE.md">Инструкция</a> &nbsp; · &nbsp;
  <a href="docs/CLI.md">Codex и командная строка</a>
</p>

## Быстрый старт

**Для сбора и скачивания таблицы достаточно расширения.** Если хотите открывать Excel одной кнопкой, сначала распакуйте архив Windows 0.4.0. В нём лежат прежние версии расширений. [Как подключить Excel к 0.4.1](docs/GUIDE.md#connect)

1. **Подключите расширение.** В Firefox откройте [подписанный файл XPI](https://github.com/Xtr1me/OzonParser/releases/download/v0.4.1/OzonParser-firefox-0.4.1.xpi) и подтвердите установку. [Если файл скачался](docs/GUIDE.md#firefox). В Chrome распакуйте ZIP расширения → `chrome://extensions/` → **Режим разработчика** → **Загрузить распакованное расширение** → папка `extension`.
2. **Попробуйте на пяти товарах.** Откройте выдачу на Ozon. В меню OzonParser введите **5** → **Собрать карточки**. Оставьте рабочее окно на экране.
3. **Получите таблицу.** Нажмите **Скачать XLSX**. Для запуска Microsoft Excel из браузера один раз выполните `Connect-Excel.cmd` из архива Windows. После этого нажимайте **Открыть в Excel**.

<table>
  <tr>
    <th width="50%">Сбор из выдачи</th>
    <th width="50%">Проверка и экспорт подборки</th>
  </tr>
  <tr>
    <td valign="top"><img src="docs/images/search.png" width="400" alt="В поле количества указано 5, активное окно включено. Кнопка «Собрать карточки»"></td>
    <td valign="top"><img src="docs/images/details.png" width="400" alt="Пять составов, четыре карточки с характеристиками. Кнопки «Дособрать характеристики», «Открыть в Excel» и «Скачать XLSX»"></td>
  </tr>
</table>

## Если сбор прервался

Нажмите **Продолжить сбор**. Оставшиеся ссылки сохраняются в выбранной подборке. Если Ozon запросил проверку, сначала восстановите доступ. В старой подборке без очереди откройте выдачу, введите желаемый итог и выберите **Добрать до 50**. [Подробнее](docs/GUIDE.md#resume)

## Работа с подборкой

| Задача | Действие |
| --- | --- |
| Начать с одного товара | Откройте товар → **Начать с этой карточки**. |
| Добавить товары | Выберите подборку. В карточке нажмите **Добавить карточку**, в выдаче — **Добавить ещё**. За один проход можно собрать до 100 новых артикулов. |
| Заполнить пропуски | Нажмите **Дособрать составы** или **Дособрать характеристики**. Цифра на кнопке показывает количество повторных открытий. |
| Дополнить последнюю книгу | Закройте её в Excel → **Дополнить Excel** → **Дополнить книгу**. [Сохранение версий](docs/GUIDE.md#excel) |
| Перенести подборку в другой браузер | **Скачать JSON** → в другом браузере **+ Новая** → **Импорт JSON…**. |

<details>
<summary><b>Как объединить несколько JSON в программе Windows</b></summary>

В `OzonParser.exe` нажмите **Открыть JSON…**. Выберите файлы с Ctrl или Shift и нажмите **Открыть Excel**. Для дополнения старой таблицы выберите нужный импорт по дате и времени, затем **Добавить JSON…**.

<img src="docs/images/windows.png" width="543" alt="Окно Windows после импорта пяти товаров">

</details>

Цены зависят от региона и сессии. Пустое поле означает, что парсеру не удалось получить текст. Подборки хранятся на компьютере, отдельно для каждого профиля браузера.

[Excel в один клик](docs/GUIDE.md#connect) · [Решение проблем](docs/GUIDE.md#help) · [Проверки](QA.md) · [Все выпуски](https://github.com/Xtr1me/OzonParser/releases)
