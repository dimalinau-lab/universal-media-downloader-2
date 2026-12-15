# UI & Integration Contract: Вкладка «Файлы» (`003-redesign-files-tab`)

## 1. Публичный контракт `FilesTab` (`app/files_tab.py`)

### Сохраняемые публичные методы и сигналы
- `go_downloads_requested = pyqtSignal()` — сигнал для кнопки «Перейти к загрузкам» в `EmptyStateCard` (подключается в `MainWindow` аналогично `HistoryTab.go_downloads_requested`).
- `load_files(self, force: bool = False) -> None` — запуск асинхронного `FileScanWorker` (с кэш-окном 10 сек при `force=False`).
- `invalidate_cache(self) -> None` — сброс `_last_scan_time` и обновление при следующем показе.
- `update_theme_icons(self, is_dark: bool) -> None` — перерисовка иконок и цветов в шапке, фильтре, строках/плитках, батч-панели и Инспекторе.
- `update_translations(self) -> None` — динамическое обновление всех локализованных текстов (RU / EN / UK) без перезапуска.
- `open_folder(self) -> None` — открытие текущей папки загрузок в Проводнике Windows.

### Новые внутренние компоненты в `app/files_tab.py`
1. **`FileMasterRowWidget(QFrame)`** — компактная строка режима «Список» (`68px` высота):
   - Необязательный чекбокс (видим только при `selection_mode=True`).
   - Миниатюра `96×54` (`border-radius: 6px`) + бейдж длительности.
   - Заголовок (1 строка с `ElideRight`), строка метаданных (`BadgeQuality` / `BadgeAudio`, `BadgeExt`, `FileSize`, дата).
   - Справа единственная компактная кнопка быстрого воспроизведения (`QuickPlayBtn`).
   - Свойства для QSS: `active="true"|"false"`, `selected="true"|"false"`.
2. **`FileGridCardWidget(QFrame)`** — карточка режима «Плитка» (`~236×198`):
   - Крупное превью 16:9 (ориентир `216×122`, размер адаптируется к ширине колонки) с оверлеем бейджа качества и длительности; в режиме выделения — чекбокс в левом верхнем углу.
   - 2-строчный заголовок + строка метаданных (`ext`, дата, размер).
   - Свойства для QSS: `active="true"|"false"`, `selected="true"|"false"`.
3. **`FileInspectorPanel(QFrame)`** — правая закреплённая панель Инспектора (`width 290–360px`):
   - Секция превью 16:9 с кнопкой Play поверх кадра и длительностью.
   - Полное имя файла (перенос до 2–3 строк) + elided путь (кликабельный для открытия папки).
   - 2×2 сетка спецификаций (`#FileSpecsGrid`): `Формат`, `Качество`, `Размер`, `Добавлен`.
   - Главная кнопка `PrimaryPushButton` (`Воспроизвести`).
   - 2×2 сетка инструментов: `Нарезать`, `Сжать`, `Аудио`, `FFprobe` (для аудиофайлов `Сжать` и `Аудио` отключаются с подсказкой).
   - Нижняя строка утилит: `Папка`, `Имя` (переименовать), `Удалить` (danger-стиль).
   - Скрывается/очищается, когда список пуст (`EmptyStateCard`).
4. **`FilesBatchBar(QFrame)`** — контекстная панель массового выделения (`#FileBatchBar`):
   - Скрыта по умолчанию; появляется при `selection_mode=True`.
   - Текст `Выбрано: N файлов · X.XX ГБ`, кнопки `Показать в папке`, `Удалить выбранные` (danger), `Выбрать все` / `Снять выделение`.

---

## 2. QSS Object Names & Dynamic Properties (`app/theme_manager.py`)

Должны быть синхронно добавлены в `get_dark_theme()` и `get_light_theme()` в строгом соответствии с `DESIGN.md` (без `box-shadow`, 1px микро-бордеры, радиусы `8px`/`6px`):

| ObjectName / Selector | Dark Theme | Light Theme |
| :--- | :--- | :--- |
| `#FileMasterRow`, `#FileGridCard` | `#272727`, `1px solid rgba(255,255,255,0.08)`, `radius: 8px` | `#ffffff`, `1px solid rgba(0,0,0,0.06)`, `radius: 8px` |
| `#FileMasterRow:hover`, `#FileGridCard:hover` | border `rgba(255,255,255,0.16)` | border `rgba(0,0,0,0.16)` |
| `#FileMasterRow[active="true"]`, `#FileGridCard[active="true"]` | bg `rgba(0,95,184,0.12)`, border `rgba(0,95,184,0.65)`, left indicator `3px solid #005fb8` | bg `rgba(0,95,184,0.08)`, border `rgba(0,95,184,0.55)`, left indicator `3px solid #005fb8` |
| `#FileInspectorCard` | `#272727`, `1px solid rgba(255,255,255,0.08)`, `radius: 8px` | `#ffffff`, `1px solid rgba(0,0,0,0.06)`, `radius: 8px` |
| `#FileSpecsGrid` | `rgba(255,255,255,0.03)`, `1px solid rgba(255,255,255,0.06)`, `radius: 6px` | `rgba(0,0,0,0.025)`, `1px solid rgba(0,0,0,0.06)`, `radius: 6px` |
| `#FileBatchBar` | `rgba(0,95,184,0.14)`, `1px solid rgba(0,95,184,0.40)`, `radius: 8px` | `rgba(0,95,184,0.09)`, `1px solid rgba(0,95,184,0.32)`, `radius: 8px` |
| `#InspectorDangerBtn` | `rgba(239,68,68,0.12)`, text `#ef4444`, border `rgba(239,68,68,0.28)`, `radius: 6px` | `rgba(220,38,38,0.08)`, text `#dc2626`, border `rgba(220,38,38,0.25)`, `radius: 6px` |
| `#BadgeAudio` | `rgba(16,185,129,0.15)`, text `#10b981`, border `rgba(16,185,129,0.30)`, `radius: 6px` | `rgba(16,124,65,0.10)`, text `#107c41`, border `rgba(16,124,65,0.28)`, `radius: 6px` |
| `#BadgeExt` | `rgba(255,255,255,0.06)`, text `#a0a0a0`, border `rgba(255,255,255,0.10)`, `radius: 6px` | `rgba(0,0,0,0.05)`, text `#606060`, border `rgba(0,0,0,0.08)`, `radius: 6px` |

---

## 3. Новые ключи локализации (`assets/ru.json`, `assets/en.json`, `assets/uk.json`)

| Ключ | RU | EN | UK |
| :--- | :--- | :--- | :--- |
| `files_stats_summary` | `{count} файлов · {size}` | `{count} files · {size}` | `{count} файлів · {size}` |
| `files_select_mode` | `Выделить` | `Select` | `Виділити` |
| `files_select_active` | `Выбор ({count})` | `Selected ({count})` | `Вибір ({count})` |
| `files_batch_summary` | `Выбрано: {count} · {size}` | `Selected: {count} · {size}` | `Вибрано: {count} · {size}` |
| `files_batch_delete` | `Удалить выбранные` | `Delete selected` | `Видалити вибрані` |
| `files_batch_delete_confirm` | `Удалить выбранные файлы ({count}, {size}) навсегда?` | `Permanently delete {count} selected files ({size})?` | `Видалити вибрані файли ({count}, {size}) назавжди?` |
| `files_clear_selection` | `Снять выделение` | `Clear selection` | `Зняти виділення` |
| `files_select_all` | `Выбрать все` | `Select all` | `Вибрати всі` |
| `files_view_list_tooltip` | `Вид: Список` | `List view` | `Вигляд: Список` |
| `files_view_grid_tooltip` | `Вид: Плитка` | `Grid view` | `Вигляд: Плитка` |
| `files_inspector_format` | `Формат` | `Format` | `Формат` |
| `files_inspector_quality` | `Качество` | `Quality` | `Якість` |
| `files_inspector_size` | `Размер` | `Size` | `Розмір` |
| `files_inspector_added` | `Добавлен` | `Added` | `Додано` |
| `files_inspector_play` | `Воспроизвести` | `Play` | `Відтворити` |
| `files_inspector_cut` | `Нарезать` | `Cut` | `Нарізати` |
| `files_inspector_compress` | `Сжать` | `Compress` | `Стиснути` |
| `files_inspector_audio` | `Аудио` | `Audio` | `Аудіо` |
| `files_inspector_ffprobe` | `FFprobe` | `FFprobe` | `FFprobe` |
| `files_inspector_folder` | `Папка` | `Folder` | `Папка` |
| `files_inspector_rename` | `Имя` | `Rename` | `Ім'я` |
| `files_inspector_delete` | `Удалить` | `Delete` | `Видалити` |
| `files_video_only_hint` | `Доступно только для видеофайлов` | `Available for video files only` | `Доступно лише для відеофайлів` |
| `files_empty_title` | `Скачанных файлов пока нет` | `No downloaded files yet` | `Завантажених файлів поки немає` |
| `files_empty_subtitle` | `Загруженные видео и аудио из выбранной папки появятся здесь для просмотра и обработки.` | `Downloaded videos and audio in your save folder will appear here for preview and editing.` | `Завантажені відео та аудіо з вибраної папки з'являться тут для перегляду й обробки.` |
| `files_no_results_title` | `Файлы не найдены` | `No matching files` | `Файли не знайдено` |
| `files_no_results_subtitle` | `Попробуйте изменить поисковый запрос или сбросить фильтр по типу.` | `Try changing your search query or resetting the media filter.` | `Спробуйте змінити пошуковий запит або скинути фільтр за типом.` |
| `files_reset_filters` | `Сбросить фильтры` | `Reset filters` | `Скинути фільтри` |
| `files_date_today` | `Сегодня` | `Today` | `Сьогодні` |
| `files_date_yesterday` | `Вчера` | `Yesterday` | `Вчора` |

Для шапки используются также `files_all`, `files_stats_one`, `files_stats_few`, `files_folder`, `files_search`. Единицы локализованы через `files_units` и `files_kbps`. Общая папка отмеченных файлов открывается одним действием. В режиме выделения скрытые фильтрами записи исключаются из групповых действий.

## Экспорт из Инспектора

Успех обработки возвращает фактический путь созданного файла. Инспектор обновляет библиотеку и после обрезки из предпросмотра. Диалог обрезки принимает ЧЧ:ММ:СС с необязательной дробной частью до трёх знаков (точка или запятая). Аудио сохраняется в исходном формате, видео в MP4. GIF создаётся рядом с исходником и не входит в фильтры видео и аудио.
