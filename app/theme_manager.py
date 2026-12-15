from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from qfluentwidgets import setTheme, Theme, setThemeColor, isDarkTheme


class ThemeManager:
    _accent_color_set = False
    _dark_qss_cache = None
    _light_qss_cache = None

    def __init__(self, settings: QSettings, window=None):
        self.settings = settings
        self.window = window

    @classmethod
    def ensure_base_theme(cls, settings: QSettings):
        if not cls._accent_color_set:
            setThemeColor('#005fb8')
            cls._accent_color_set = True
        want_dark = (settings.value('theme', 'dark') == 'dark')
        if isDarkTheme() != want_dark:
            setTheme(Theme.DARK if want_dark else Theme.LIGHT)

    def apply_theme(self):
        theme_str = self.settings.value('theme', 'dark')
        want_dark = (theme_str == 'dark')

        self.ensure_base_theme(self.settings)

        stylesheet = self.get_dark_theme() if want_dark else self.get_light_theme()

        target = self.window if self.window is not None else QApplication.instance()
        if target:
            target.setStyleSheet(stylesheet)

        if self.window is not None:
            if hasattr(self.window, 'update_theme_icons'):
                self.window.update_theme_icons()
            if hasattr(self.window, '_history_page') and self.window._history_page:
                if hasattr(self.window._history_page, 'update_theme_icons'):
                    self.window._history_page.update_theme_icons(want_dark)
            if hasattr(self.window, '_files_page') and self.window._files_page:
                if hasattr(self.window._files_page, 'update_theme_icons'):
                    self.window._files_page.update_theme_icons(want_dark)
            if hasattr(self.window, '_telegram_page') and self.window._telegram_page:
                if hasattr(self.window._telegram_page, 'update_theme_icons'):
                    self.window._telegram_page.update_theme_icons(want_dark)
            if hasattr(self.window, 'update_download_items_theme_icons'):
                self.window.update_download_items_theme_icons(want_dark)
            if hasattr(self.window, '_settings_page') and self.window._settings_page:
                if hasattr(self.window._settings_page, 'update_theme_icons'):
                    self.window._settings_page.update_theme_icons()
                elif hasattr(self.window._settings_page, 'update_status_indicators'):
                    self.window._settings_page.update_status_indicators()
            if hasattr(self.window, '_about_page') and self.window._about_page:
                if hasattr(self.window._about_page, 'update_theme_icons'):
                    self.window._about_page.update_theme_icons()

    def get_dark_theme(self):
        if ThemeManager._dark_qss_cache is not None:
            return ThemeManager._dark_qss_cache
        ThemeManager._dark_qss_cache = """
            #MainWindow, QDialog {
                font-family: 'Segoe UI Variable', 'Segoe UI', 'Roboto', sans-serif;
                font-size: 14px;
            }

            /* Главные фоны (Цвета как в Windows 11 Dark Mode) */
            #MainWindow, QDialog { background-color: #202020; }
            #NavBar {
                background-color: #202020;
                border-right: 1px solid rgba(255, 255, 255, 0.05);
            }
            #TopBar, #BottomBar {
                background-color: #272727;
            }
            #TopBar { border-bottom: 1px solid rgba(255, 255, 255, 0.05); }
            #BottomBar { border-top: 1px solid rgba(255, 255, 255, 0.05); }

            /* Карточки и списки */
            #EmptyCard, #DownloadItem, #HistoryItem {
                background-color: #272727;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px; /* Более строгий радиус Windows 11 */
            }
            #DownloadItem:hover, #HistoryItem:hover {
                border: 1px solid rgba(255, 255, 255, 0.16);
            }
            #EmptyCard { padding: 24px; }

            /* Сворачиваемые карточки-аккордеоны настроек */
            #AccordionCard {
                background-color: #272727;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
            }
            #AccordionCard:hover {
                border: 1px solid rgba(255, 255, 255, 0.14);
            }
            #AccordionHeader {
                background-color: transparent;
                border: none;
                border-radius: 8px;
            }
            #AccordionHeader[expanded="true"] {
                border-bottom: 1px solid rgba(255, 255, 255, 0.06);
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
            }
            #AccordionHeader:hover {
                background-color: rgba(255, 255, 255, 0.04);
            }
            #AccordionTitle { font-weight: 600; font-size: 14px; color: #ffffff; }
            #AccordionSummary { color: #a0a0a0; font-size: 12px; }
            #AccordionBody { background-color: transparent; }

            #PageTitle { font-size: 20px; font-weight: 600; color: #ffffff; }
            #FilterBarCard {
                background-color: #272727;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
            }
            #StatsPill {
                background-color: rgba(255, 255, 255, 0.06);
                color: #a0a0a0;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                padding: 3px 10px;
                font-size: 12px;
                font-weight: 500;
            }
            #StatusBadgeSuccess {
                background-color: rgba(16, 185, 129, 0.15);
                color: #10b981;
                border: 1px solid rgba(16, 185, 129, 0.3);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeWarning {
                background-color: rgba(245, 158, 11, 0.15);
                color: #f59e0b;
                border: 1px solid rgba(245, 158, 11, 0.3);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeDanger {
                background-color: rgba(239, 68, 68, 0.15);
                color: #ef4444;
                border: 1px solid rgba(239, 68, 68, 0.3);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeMuted {
                background-color: rgba(255, 255, 255, 0.06);
                color: #a0a0a0;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #ActionLinkLabel { color: #60a5fa; }

            QGroupBox#SettingsGroup {
                background-color: #272727;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                margin-top: 24px;
                padding: 16px;
            }
            QGroupBox#SettingsGroup::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 12px;
                padding: 0 4px;
                color: #ffffff;
                font-weight: 500;
            }

            QToolTip {
                background-color: #2b2b2b;
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 12px;
            }

            #DownloadsList, QTableWidget {
                background-color: transparent;
                border: none;
                outline: none;
            }
            #DownloadsList::item,
            #DownloadsList::item:hover,
            #DownloadsList::item:selected,
            #DownloadsList::item:selected:hover,
            #DownloadsList::item:selected:!active {
                background: transparent;
                border: none;
                padding: 0;
                margin: 0;
            }
            QTableWidget::item { color: #ffffff; }
            QHeaderView::section {
                background-color: #272727;
                color: #ffffff;
                border: none;
                padding: 4px;
            }

            /* Тексты */
            QLabel, QCheckBox, QRadioButton { color: #ffffff; background: transparent; }
            #TitleLabel, #AboutTitleLabel { font-weight: 600; font-size: 14px; color: #ffffff; }
            #UrlLabel, #HintLabel, #EmptyListItem, #AboutVersionLabel { color: #a0a0a0; font-size: 12px; }
            #StatusLabelItem { color: #c0c0c0; font-size: 13px; }
            QToolButton#CardActionBtn {
                background-color: transparent;
                border: none;
                border-radius: 6px;
                padding: 4px;
            }
            QToolButton#CardActionBtn:hover { background-color: rgba(255, 255, 255, 0.09); }
            QToolButton#CardActionBtn:pressed { background-color: rgba(255, 255, 255, 0.04); }
            #StatusLabelSuccess { color: #10b981 !important; font-weight: 600; }
            #StatusLabelWarning { color: #f59e0b !important; font-weight: 600; }
            #StatusLabelDanger { color: #ef4444 !important; font-weight: 600; }
            #AboutCard, #NotesCard {
                background-color: #272727;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
            }
            #AboutCard:hover, #NotesCard:hover {
                border: 1px solid rgba(255, 255, 255, 0.16);
            }
            #FeatureIconBadge {
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
            }
            #AboutVersionBadge {
                background-color: rgba(255, 255, 255, 0.08);
                color: #e0e0e0;
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }

            /* Превью и бейджи карточки загрузки */
            #Thumbnail {
                background-color: #2b2b2b;
                border-radius: 8px;
                border: 1px solid rgba(255, 255, 255, 0.05);
            }
            QPushButton#BadgeQuality {
                background-color: rgba(0, 95, 184, 0.25);
                color: #60a5fa;
                border: 1px solid rgba(0, 95, 184, 0.45);
                border-radius: 6px;
                padding: 1px 8px;
                font-weight: 600;
                font-size: 11px;
            }
            QPushButton#BadgeQuality:hover {
                background-color: #005fb8;
                color: #ffffff;
                border-color: #106ebe;
            }
            QPushButton#BadgeQuality:pressed {
                background-color: #005a9e;
            }
            #BadgeTimeRange {
                background-color: rgba(245, 158, 11, 0.15);
                color: #f59e0b;
                border: 1px solid rgba(245, 158, 11, 0.3);
                border-radius: 6px;
                padding: 1px 8px;
                font-weight: 600;
                font-size: 11px;
            }
            #SizeLabelItem {
                color: #60a5fa;
                font-weight: 600;
                font-size: 13px;
                font-family: monospace, sans-serif;
            }

            /* Сайдбар кнопки (Мягкое полупрозрачное наведение) */
            #NavButton {
                background-color: transparent;
                color: #ffffff;
                border: none;
                padding: 8px 12px 8px 15px;
                text-align: left;
                border-radius: 6px;
            }
            #NavButton:hover { background-color: rgba(255, 255, 255, 0.06); }
            #NavButton:pressed { background-color: rgba(255, 255, 255, 0.03); color: #aaaaaa; }

            /* Кнопки действий нижней панели */
            #ActionButton {
                background-color: #005fb8;
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                padding: 0 12px;
                font-size: 13px;
                font-weight: 500;
            }
            #ActionButton:hover { background-color: #106ebe; }
            #ActionButton:pressed { background-color: #005a9e; }

            /* Второстепенные кнопки */
            #SecondaryButton {
                background-color: rgba(255, 255, 255, 0.06);
                color: #ffffff;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                padding: 0 12px;
                font-size: 13px;
            }
            #SecondaryButton:hover { background-color: rgba(255, 255, 255, 0.1); }
            #SecondaryButton:pressed { background-color: rgba(255, 255, 255, 0.03); }

            /* Кнопка режима отрезка (таймкоды) */
            #TimerangeButton {
                background-color: transparent;
                border: none;
                border-radius: 6px;
            }
            #TimerangeButton:hover {
                background-color: rgba(255, 255, 255, 0.08);
            }
            #TimerangeButton:pressed {
                background-color: rgba(255, 255, 255, 0.04);
            }
            #TimerangeButton:checked {
                background-color: #005fb8;
                border: 1px solid #106ebe;
            }
            #TimerangeButton:checked:hover {
                background-color: #106ebe;
            }

            /* Обычный прогресс-бар (запасной) */
            #ItemProgressBar, QProgressBar {
                border: none;
                background-color: rgba(255, 255, 255, 0.1);
                border-radius: 4px;
                text-align: center;
                height: 6px;
            }
            #ItemProgressBar::chunk, QProgressBar::chunk {
                background-color: #005fb8;
                border-radius: 4px;
            }

            /* Защита базовых элементов от искажения */
            QComboBox, QSpinBox, QTextEdit {
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 6px;
                color: #ffffff;
                padding: 5px 10px;
            }
            QSpinBox::up-button, QSpinBox::down-button, QComboBox::drop-down {
                background: transparent;
                border: none;
            }
        """
        ThemeManager._dark_qss_cache += _files_style(True) + _telegram_style(True)
        return ThemeManager._dark_qss_cache

    def get_light_theme(self):
        if ThemeManager._light_qss_cache is not None:
            return ThemeManager._light_qss_cache
        ThemeManager._light_qss_cache = """
            #MainWindow, QDialog {
                font-family: 'Segoe UI Variable', 'Segoe UI', 'Roboto', sans-serif;
                font-size: 14px;
            }

            /* Главные фоны */
            #MainWindow, QDialog { background-color: #f3f3f3; }
            #NavBar {
                background-color: #f3f3f3;
                border-right: 1px solid rgba(0, 0, 0, 0.05);
            }
            #TopBar, #BottomBar {
                background-color: #ffffff;
            }
            #TopBar { border-bottom: 1px solid rgba(0, 0, 0, 0.05); }
            #BottomBar { border-top: 1px solid rgba(0, 0, 0, 0.05); }

            /* Карточки и списки */
            #EmptyCard, #DownloadItem, #HistoryItem {
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.06);
                border-radius: 8px;
            }
            #DownloadItem:hover, #HistoryItem:hover {
                border: 1px solid rgba(0, 0, 0, 0.16);
            }
            #EmptyCard { padding: 24px; }

            /* Сворачиваемые карточки-аккордеоны настроек */
            #AccordionCard {
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.06);
                border-radius: 8px;
            }
            #AccordionCard:hover {
                border: 1px solid rgba(0, 0, 0, 0.14);
            }
            #AccordionHeader {
                background-color: transparent;
                border: none;
                border-radius: 8px;
            }
            #AccordionHeader[expanded="true"] {
                border-bottom: 1px solid rgba(0, 0, 0, 0.06);
                border-bottom-left-radius: 0px;
                border-bottom-right-radius: 0px;
            }
            #AccordionHeader:hover {
                background-color: rgba(0, 0, 0, 0.03);
            }
            #AccordionTitle { font-weight: 600; font-size: 14px; color: #000000; }
            #AccordionSummary { color: #606060; font-size: 12px; }
            #AccordionBody { background-color: transparent; }

            #PageTitle { font-size: 20px; font-weight: 600; color: #000000; }
            #FilterBarCard {
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.06);
                border-radius: 8px;
            }
            #StatsPill {
                background-color: rgba(0, 0, 0, 0.04);
                color: #606060;
                border: 1px solid rgba(0, 0, 0, 0.08);
                border-radius: 6px;
                padding: 3px 10px;
                font-size: 12px;
                font-weight: 500;
            }
            #StatusBadgeSuccess {
                background-color: rgba(16, 124, 65, 0.1);
                color: #107c41;
                border: 1px solid rgba(16, 124, 65, 0.25);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeWarning {
                background-color: rgba(180, 83, 9, 0.1);
                color: #b45309;
                border: 1px solid rgba(180, 83, 9, 0.25);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeDanger {
                background-color: rgba(220, 38, 38, 0.1);
                color: #dc2626;
                border: 1px solid rgba(220, 38, 38, 0.25);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #StatusBadgeMuted {
                background-color: rgba(0, 0, 0, 0.04);
                color: #606060;
                border: 1px solid rgba(0, 0, 0, 0.08);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }
            #ActionLinkLabel { color: #005fb8; }

            QGroupBox#SettingsGroup {
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.06);
                border-radius: 8px;
                margin-top: 24px;
                padding: 16px;
            }
            QGroupBox#SettingsGroup::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 12px;
                padding: 0 4px;
                color: #000000;
                font-weight: 500;
            }

            QToolTip {
                background-color: #f9f9f9;
                color: #202020;
                border: 1px solid rgba(0, 0, 0, 0.15);
                border-radius: 6px;
                padding: 6px 10px;
                font-size: 12px;
            }

            #DownloadsList, QTableWidget {
                background-color: transparent;
                border: none;
                outline: none;
            }
            #DownloadsList::item,
            #DownloadsList::item:hover,
            #DownloadsList::item:selected,
            #DownloadsList::item:selected:hover,
            #DownloadsList::item:selected:!active {
                background: transparent;
                border: none;
                padding: 0;
                margin: 0;
            }
            QTableWidget::item { color: #000000; }
            QHeaderView::section {
                background-color: #ffffff;
                color: #000000;
                border: none;
                padding: 4px;
            }

            /* Тексты */
            QLabel, QCheckBox, QRadioButton { color: #000000; background: transparent; }
            #TitleLabel, #AboutTitleLabel { font-weight: 600; font-size: 14px; color: #000000; }
            #UrlLabel, #HintLabel, #EmptyListItem, #AboutVersionLabel { color: #606060; font-size: 12px; }
            #StatusLabelItem { color: #444444; font-size: 13px; }
            QToolButton#CardActionBtn {
                background-color: transparent;
                border: none;
                border-radius: 6px;
                padding: 4px;
            }
            QToolButton#CardActionBtn:hover { background-color: rgba(0, 0, 0, 0.06); }
            QToolButton#CardActionBtn:pressed { background-color: rgba(0, 0, 0, 0.03); }
            #StatusLabelSuccess { color: #107c41 !important; font-weight: 600; }
            #StatusLabelWarning { color: #b45309 !important; font-weight: 600; }
            #StatusLabelDanger { color: #dc2626 !important; font-weight: 600; }
            #AboutCard, #NotesCard {
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.08);
                border-radius: 8px;
            }
            #AboutCard:hover, #NotesCard:hover {
                border: 1px solid rgba(0, 0, 0, 0.16);
            }
            #FeatureIconBadge {
                background-color: rgba(0, 0, 0, 0.03);
                border: 1px solid rgba(0, 0, 0, 0.06);
                border-radius: 8px;
            }
            #AboutVersionBadge {
                background-color: rgba(0, 0, 0, 0.06);
                color: #404040;
                border: 1px solid rgba(0, 0, 0, 0.1);
                border-radius: 6px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }

            /* Превью и бейджи карточки загрузки */
            #Thumbnail {
                background-color: #e8e8e8;
                border-radius: 8px;
                border: 1px solid rgba(0, 0, 0, 0.06);
            }
            QPushButton#BadgeQuality {
                background-color: rgba(0, 95, 184, 0.1);
                color: #005fb8;
                border: 1px solid rgba(0, 95, 184, 0.25);
                border-radius: 6px;
                padding: 1px 8px;
                font-weight: 600;
                font-size: 11px;
            }
            QPushButton#BadgeQuality:hover {
                background-color: #005fb8;
                color: #ffffff;
                border-color: #005fb8;
            }
            QPushButton#BadgeQuality:pressed {
                background-color: #005a9e;
            }
            #BadgeTimeRange {
                background-color: rgba(180, 83, 9, 0.1);
                color: #b45309;
                border: 1px solid rgba(180, 83, 9, 0.25);
                border-radius: 6px;
                padding: 1px 8px;
                font-weight: 600;
                font-size: 11px;
            }
            #SizeLabelItem {
                color: #005fb8;
                font-weight: 600;
                font-size: 13px;
                font-family: monospace, sans-serif;
            }

            /* Сайдбар кнопки */
            #NavButton {
                background-color: transparent;
                color: #000000;
                border: none;
                padding: 8px 12px 8px 15px;
                text-align: left;
                border-radius: 6px;
            }
            #NavButton:hover { background-color: rgba(0, 0, 0, 0.04); }
            #NavButton:pressed { background-color: rgba(0, 0, 0, 0.02); color: #555555; }

            /* Кнопки действий нижней панели */
            #ActionButton {
                background-color: #005fb8;
                color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.08);
                border-radius: 6px;
                padding: 0 12px;
                font-size: 13px;
                font-weight: 500;
            }
            #ActionButton:hover { background-color: #106ebe; }
            #ActionButton:pressed { background-color: #005a9e; }

            /* Второстепенные кнопки */
            #SecondaryButton {
                background-color: rgba(0, 0, 0, 0.04);
                color: #202020;
                border: 1px solid rgba(0, 0, 0, 0.08);
                border-radius: 6px;
                padding: 0 12px;
                font-size: 13px;
            }
            #SecondaryButton:hover { background-color: rgba(0, 0, 0, 0.07); }
            #SecondaryButton:pressed { background-color: rgba(0, 0, 0, 0.02); }

            /* Кнопка режима отрезка (таймкоды) */
            #TimerangeButton {
                background-color: transparent;
                border: none;
                border-radius: 6px;
            }
            #TimerangeButton:hover {
                background-color: rgba(0, 0, 0, 0.06);
            }
            #TimerangeButton:pressed {
                background-color: rgba(0, 0, 0, 0.03);
            }
            #TimerangeButton:checked {
                background-color: #005fb8;
                border: 1px solid #106ebe;
            }
            #TimerangeButton:checked:hover {
                background-color: #106ebe;
            }

            /* Обычный прогресс-бар */
            #ItemProgressBar, QProgressBar {
                border: none;
                background-color: rgba(0, 0, 0, 0.05);
                border-radius: 4px;
                text-align: center;
                height: 6px;
            }
            #ItemProgressBar::chunk, QProgressBar::chunk {
                background-color: #005fb8;
                border-radius: 4px;
            }

            /* Защита базовых элементов */
            QComboBox, QSpinBox, QTextEdit {
                background-color: rgba(0, 0, 0, 0.02);
                border: 1px solid rgba(0, 0, 0, 0.05);
                border-radius: 6px;
                color: #000000;
                padding: 5px 10px;
            }
            QSpinBox::up-button, QSpinBox::down-button, QComboBox::drop-down {
                background: transparent;
                border: none;
            }
        """
        ThemeManager._light_qss_cache += _files_style(False) + _telegram_style(False)
        return ThemeManager._light_qss_cache

def _files_style(dark):
    ink = "255,255,255" if dark else "0,0,0"
    muted = "#b3b3b3" if dark else "#606060"
    accent = "#64adff" if dark else "#005fb8"
    danger = "239,68,68" if dark else "220,38,38"
    green = "16,185,129" if dark else "16,124,65"
    return f"""
    #FileMasterRow, #FileGridCard, #FileInspectorCard {{
        background: {'#272727' if dark else '#ffffff'};
        border: 1px solid rgba({ink},{0.08 if dark else 0.06}); border-radius: 8px;
    }}
    #FileMasterRow:hover, #FileGridCard:hover {{ border-color: rgba({ink},0.16); }}
    #FileMasterRow[selected="true"], #FileGridCard[selected="true"] {{
        background: rgba(0,95,184,0.07); border-color: rgba(0,95,184,0.4);
    }}
    #FileMasterRow[active="true"], #FileGridCard[active="true"] {{
        background: rgba(0,95,184,{0.12 if dark else 0.08});
        border: 1px solid rgba(0,95,184,{0.65 if dark else 0.55});
        border-left: 3px solid #005fb8;
    }}
    #FileSpecsGrid, #FileSegment, #QuickPlayBtn, #FileTool {{
        background: rgba({ink},{0.03 if dark else 0.025});
        border: 1px solid rgba({ink},0.08); border-radius: 6px;
    }}
    #FileSegment, #QuickPlayBtn, #FileTool, #InspectorDangerBtn {{
        color: {'white' if dark else '#202020'}; font-size: 12px; font-weight: 600;
        padding: 2px 4px;
    }}
    #FileSegment:hover, #QuickPlayBtn:hover, #FileTool:hover {{ background: rgba({ink},0.1); }}
    #FileTool:disabled {{ color: rgba({ink},0.35); }}
    #FileSegment:checked {{ background: #005fb8; color: white; border-color: #177bcf; }}
    #FileMasterRow[active="true"] #QuickPlayBtn {{
        border-color: rgba(0,95,184,0.65); background: rgba(0,95,184,0.18);
    }}
    #FileBatchBar {{
        background: rgba(0,95,184,{0.14 if dark else 0.09});
        border: 1px solid rgba(0,95,184,{0.4 if dark else 0.32}); border-radius: 8px;
    }}
    #InspectorDangerBtn {{
        color: rgb({danger}); background: rgba({danger},{0.12 if dark else 0.08});
        border: 1px solid rgba({danger},0.28); border-radius: 6px;
    }}
    #InspectorDangerBtn:hover {{ background: rgba({danger},0.21); }}
    #InspectorDangerBtn:disabled {{ color: {muted}; background: transparent; }}
    #FileName {{ font-size: 13px; font-weight: 600; }}
    #InspectorName {{ font-size: 14px; font-weight: 600; }}
    #FileMuted, #FilePath {{ color: {muted}; font-size: 11px; background: transparent; border: none; text-align: left; }}
    #FilePath:hover {{ color: {accent}; }}
    #FileValue, #FileSize {{ font-weight: 600; font-size: 12px; }}
    #FileSize {{ color: {accent}; }}
    #BadgeAudio, #BadgeExt, QLabel#BadgeQuality, #FileDuration {{
        font-size: 11px; font-weight: 600; border-radius: 6px; padding: 0 5px;
    }}
    #BadgeAudio {{ color: rgb({green}); background: rgba({green},0.15); border: 1px solid rgba({green},0.3); }}
    #BadgeExt {{ color: {muted}; background: rgba({ink},0.06); border: 1px solid rgba({ink},0.1); }}
    QLabel#BadgeQuality {{ color: {accent}; background: rgba(0,95,184,0.16); border: 1px solid rgba(0,95,184,0.4); }}
    #FileDuration {{ color: white; background: rgba(0,0,0,0.78); }}
    #MediaThumb {{ background: {'#18212d' if dark else '#e4eef9'}; border-radius: 6px; color: {accent}; font-size: 28px; }}
    #PreviewPlay {{ background: rgba(0,95,184,0.92); border: 1px solid #529add; border-radius: 19px; }}
    #PreviewPlay:hover {{ background: #167bd9; }}
    #FileSplitter::handle {{ background: transparent; }}
    #FileSplitter::handle:hover {{ background: rgba(0,95,184,0.18); }}
    #FileScroll, #FileScroll > QWidget {{ background: transparent; border: none; }}
    #FileScroll QScrollBar:vertical, #DownloadsList[library="true"] QScrollBar:vertical {{
        background: transparent; width: 9px; margin: 0;
    }}
    #FileScroll QScrollBar::handle:vertical, #DownloadsList[library="true"] QScrollBar::handle:vertical {{
        background: rgba({ink},0.32); border-radius: 2px; min-height: 25px; margin: 0 2px;
    }}
    #FileScroll QScrollBar::add-line:vertical, #FileScroll QScrollBar::sub-line:vertical,
    #DownloadsList[library="true"] QScrollBar::add-line:vertical, #DownloadsList[library="true"] QScrollBar::sub-line:vertical {{ height: 0; }}
    #FileScroll QScrollBar::add-page:vertical, #FileScroll QScrollBar::sub-page:vertical,
    #DownloadsList[library="true"] QScrollBar::add-page:vertical, #DownloadsList[library="true"] QScrollBar::sub-page:vertical {{ background: transparent; }}
    #GridQuality, #GridPlay {{ background: rgba(0,0,0,0.76); color: white; border-radius: 5px; }}
    #GridQuality {{ padding: 1px 5px; font-size: 11px; font-weight: 600; }}
    #GridCheck, #RowCheck {{ spacing: 0; padding: 2px; }}
    #GridCheck::indicator, #RowCheck::indicator {{
        width: 15px; height: 15px; border: 1px solid #898989; border-radius: 4px;
        background: {'#303030' if dark else '#fdfdfd'};
    }}
    #GridCheck::indicator:checked, #RowCheck::indicator:checked {{
        background: #005fb8; border-color: #318ee4; image: url(:/qfluentwidgets/images/icons/Accept_white.svg);
    }}
    """


def _telegram_style(dark: bool) -> str:
    ink = "255,255,255" if dark else "0,0,0"
    muted = "#a0a0a0" if dark else "#606060"
    accent = "#64adff" if dark else "#005fb8"
    danger = "239,68,68" if dark else "220,38,38"
    green = "16,185,129" if dark else "16,124,65"
    surface = "#272727" if dark else "#ffffff"
    log_bg = "#1b1b1b" if dark else "#f6f6f6"
    log_fg = "#dcdcdc" if dark else "#242424"
    return f"""
    #TelegramCard, #TelegramInspectorCard {{
        background: {surface};
        border: 1px solid rgba({ink},{0.08 if dark else 0.06});
        border-radius: 8px;
    }}
    #TelegramInsetBox, #TelegramStepsStrip {{
        background: rgba({ink},{0.03 if dark else 0.025});
        border: 1px solid rgba({ink},0.07);
        border-radius: 6px;
    }}
    #TelegramLogView {{
        background: {log_bg};
        color: {log_fg};
        border: 1px solid rgba({ink},0.08);
        border-radius: 6px;
        font-family: 'Cascadia Mono', Consolas, monospace;
        font-size: 12px;
        padding: 8px;
    }}
    #TelegramIconBadge, #TelegramSwitchIcon {{
        background: rgba({ink},0.05);
        border: 1px solid rgba({ink},0.08);
        border-radius: 6px;
    }}
    #TelegramStatusOnline {{
        background: rgba({green},0.14);
        border: 1px solid rgba({green},0.34);
        border-radius: 6px;
    }}
    #TelegramStatusOnline QLabel {{
        color: rgb({green});
        font-size: 12px;
        font-weight: 600;
    }}
    #TelegramStatusOffline {{
        background: rgba({danger},0.14);
        border: 1px solid rgba({danger},0.32);
        border-radius: 6px;
    }}
    #TelegramStatusOffline QLabel {{
        color: rgb({danger});
        font-size: 12px;
        font-weight: 600;
    }}
    #TelegramPinCode {{
        color: {accent};
        font-family: 'Cascadia Mono', Consolas, monospace;
        font-size: 19px;
        font-weight: 700;
        letter-spacing: 2px;
    }}
    #TelegramChatIdPill {{
        color: rgb({green});
        background: rgba({green},0.13);
        border: 1px solid rgba({green},0.3);
        border-radius: 6px;
        padding: 3px 9px;
        font-family: 'Cascadia Mono', Consolas, monospace;
        font-size: 13px;
        font-weight: 600;
    }}
    #TelegramChatIdUnbound, #TelegramMuted {{
        color: {muted};
        font-size: 12px;
    }}
    #TelegramCardTitle {{
        font-size: 14px;
        font-weight: 600;
    }}
    #TelegramSwitchTitle {{
        font-size: 13px;
        font-weight: 500;
    }}
    #TelegramBadgeHint {{
        color: {accent};
        background: rgba(0,95,184,{0.18 if dark else 0.10});
        border: 1px solid rgba(0,95,184,0.38);
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}
    #TelegramBadgeMuted {{
        color: {muted};
        background: rgba({ink},0.05);
        border: 1px solid rgba({ink},0.09);
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 500;
    }}
    #TelegramStepNum {{
        color: {accent};
        background: rgba(0,95,184,{0.22 if dark else 0.12});
        border-radius: 9px;
        font-size: 11px;
        font-weight: 700;
    }}
    #TelegramCmdChip {{
        color: {accent};
        background: rgba(0,95,184,{0.18 if dark else 0.10});
        border: 1px solid rgba(0,95,184,0.38);
        border-radius: 5px;
        padding: 2px 8px;
        font-family: 'Cascadia Mono', Consolas, monospace;
        font-size: 11.5px;
        font-weight: 600;
        text-align: center;
    }}
    #TelegramCmdChip:hover {{
        background: rgba(0,95,184,{0.28 if dark else 0.18});
        border-color: rgba(0,95,184,0.65);
    }}
    #TelegramDangerBtn {{
        color: rgb({danger});
        background: rgba({danger},{0.12 if dark else 0.08});
        border: 1px solid rgba({danger},0.28);
        border-radius: 6px;
        padding: 0 10px;
        font-size: 12.5px;
        font-weight: 500;
    }}
    #TelegramDangerBtn:hover {{
        background: rgba({danger},0.21);
    }}
    #TelegramDangerBtn:disabled {{
        color: {muted};
        background: transparent;
        border-color: rgba({ink},0.08);
    }}
    #TelegramDivider {{
        background: rgba({ink},0.07);
        max-height: 1px;
        min-height: 1px;
        border: none;
    }}
    #TelegramSplitter::handle {{ background: transparent; }}
    #TelegramSplitter::handle:hover {{ background: rgba(0,95,184,0.18); }}
    #TelegramScroll, #TelegramScroll > QWidget {{ background: transparent; border: none; }}
    """
