# Data Model & Pure Helpers: Редизайн вкладки «Файлы» (`003-redesign-files-tab`)

## 1. Модели данных (in-memory, без новой БД/миграций)

### `FileEntry` (`@dataclass(slots=True)`)
Представляет один локальный медиафайл из папки загрузок.

| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `filepath` | `str` | Полный путь к файлу на диске |
| `filename` | `str` | `os.path.basename(filepath)` |
| `ext` | `str` | Расширение в верхнем регистре без точки (`MP4`, `MKV`, `MP3`, `M4A`) |
| `media_type` | `Literal["video", "audio"]` | Категория по `VIDEO_EXTENSIONS` / `AUDIO_EXTENSIONS` |
| `ctime` | `float` | Timestamp создания/изменения файла (от `FileScanWorker`) |
| `size_bytes` | `int` | Размер файла в байтах |
| `quality_badge` | `str` | Определённое качество/битрейт (`4K`, `1080p`, `320 kbps` или `""`) |
| `video_height` | `int \| None` | Высота кадра в пикселях (заполняется после `LocalThumbWorker` / имени файла) |
| `duration_text` | `str` | Опциональная длительность (`18:42` или `""`, если ещё не определена) |
| `codec` | `str` | Имя кодека из FFprobe |
| `bitrate` | `int` | Битрейт в кбит/с, 0 при отсутствии данных |

Имя, расширение и категория вычисляются из пути. При замене файла проверяются размер, дата и время изменения в наносекундах. После переименования завершённые результаты переносятся на новый путь, незаконченный запрос повторяется.

### `FilesSummary` (`@dataclass(slots=True)`)
Агрегация для `#StatsPill` в шапке и счётчиков на сегментированных кнопках фильтров.

| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `total_count` | `int` | Всего файлов в отсканированной папке |
| `video_count` | `int` | Количество видеофайлов |
| `audio_count` | `int` | Количество аудиофайлов |
| `total_size_bytes` | `int` | Суммарный размер всех файлов папки |
| `filtered_count` | `int` | Количество файлов после применения фильтра/поиска |
| `filtered_size_bytes` | `int` | Суммарный размер отфильтрованных файлов |

### `BatchSelectionState` (`@dataclass`)
Состояние режима массового выделения.

| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `enabled` | `bool` | Активен ли режим выделения (чекбоксы видны) |
| `selected_paths` | `set[str]` | Множество путей выбранных файлов |
| `selected_count` | `int` (property) | `len(selected_paths)` |
| `selected_size_bytes` | `int` | Суммарный вес отмеченных файлов |

### `FilesViewState`
Состояние пользовательских фильтров и раскладки вкладки:
- `media_type`: `"all" | "video" | "audio"` (по умолчанию `"all"`)
- `sort_mode`: `"date_desc" | "size_desc" | "name_asc"` (сохраняется в `QSettings`: `files_tab/sort_mode`)
- `view_mode`: `"list" | "grid"` (сохраняется в `QSettings`: `files_tab/view_mode`, по умолчанию `"list"`)
- `query`: `str` (текст `SearchLineEdit`)
- `active_filepath`: `str | None` (файл, отображаемый в правом `FileInspectorPanel`)

---

## 2. Чистые функции-хелперы (для модульного тестирования без GUI)

Все хелперы размещаются в `app/files_tab.py` и покрываются unit-тестами в `tests/test_files_tab_redesign.py`:

```python
def is_video_file(filepath: str) -> bool: ...
def is_audio_file(filepath: str) -> bool: ...
def format_file_size(size_bytes: int, translator=None) -> str: ...
def format_file_date(timestamp: float, now_ts: float | None = None, translator=None) -> str: ...
def compute_files_summary(
    all_entries: list[tuple[str, float, int]],
    filtered_entries: list[tuple[str, float, int]] | None = None,
) -> FilesSummary: ...
def compute_selection_size(
    all_entries: list[tuple[str, float, int]],
    selected_paths: set[str],
) -> tuple[int, int]: ...
```

Существующая функция `filter_and_sort_file_entries(entries, query="", media_type="all", sort_mode="date_desc")` сохраняет свою текущую сигнатуру и поведение без ломающих изменений.

---

## 3. Персистентность (`QSettings`)

| Ключ `QSettings` | Тип / Допустимые значения | Значение по умолчанию |
| :--- | :--- | :--- |
| `files_tab/view_mode` | `"list"` \| `"grid"` | `"list"` |
| `files_tab/sort_mode` | `"date_desc"` \| `"size_desc"` \| `"name_asc"` | `"date_desc"` |
