<p align="center">
  <img src="docs/images/header.svg" width="100%" alt="OzonParser — цены, составы и характеристики из Ozon">
</p>

<p align="center">
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.0/OzonParser-0.4.0-windows-x64.zip"><img src="docs/images/windows-zip.svg" width="260" alt="Скачать приложение Windows x64, помощник Excel и оба расширения"></a>
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.0/OzonParser-extension-0.4.0.zip"><img src="docs/images/chrome-zip.svg" width="260" alt="Скачать расширение Chrome"></a>
  <a href="https://github.com/Xtr1me/OzonParser/releases/download/v0.4.0/OzonParser-firefox-0.4.0-unsigned.zip"><img src="docs/images/firefox-zip.svg" width="260" alt="Скачать неподписанное расширение Firefox для временной установки"></a>
</p>

<p align="center">
  <a href="https://github.com/Xtr1me/OzonParser/releases/tag/v0.4.0">Версия 0.4.0</a> &nbsp; · &nbsp;
  <a href="docs/GUIDE.md#update">Как обновить</a> &nbsp; · &nbsp;
  <a href="docs/GUIDE.md">Инструкция</a> &nbsp; · &nbsp;
  <a href="docs/CLI.md">Codex и командная строка</a>
</p>

## Быстрый старт

**Для открытия в Excel одним нажатием скачайте Windows x64.** Внутри оба расширения и помощник. Для скачивания XLSX, JSON или CSV достаточно расширения вашего браузера.

1. **Распакуйте ZIP и подключите расширение.** В Chrome откройте `chrome://extensions/` → **Режим разработчика** → **Загрузить распакованное расширение** → папка `extension`. В Firefox откройте `about:debugging#/runtime/this-firefox` → **Загрузить временное дополнение** → `manifest.json` из версии Firefox. [Установка до перезапуска Firefox](docs/GUIDE.md#firefox)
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
