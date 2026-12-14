import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, QThreadPool
from PyQt6.QtWidgets import QApplication, QGroupBox, QListWidgetItem, QWidget

from app.history_tab import HistoryTab
from app.settings_tab import SettingsTab
from app.theme_manager import ThemeManager
from app.translation import Translator
from app.ui_components import AccordionSectionCard, EmptyStateCard


_QAPP = None


def _ensure_qapp():
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication(sys.argv)
        app = _QAPP
    return app


class TestThemeAndLocalizationParity(unittest.TestCase):
    def test_theme_qss_covers_unified_selectors_in_dark_and_light(self):
        required_selectors = [
            "#EmptyCard",
            "#DownloadItem",
            "#HistoryItem",
            "#AccordionCard",
            "#AccordionHeader",
            "#AccordionTitle",
            "#AccordionSummary",
            "#AccordionBody",
            "#PageTitle",
            "#FilterBarCard",
            "#StatsPill",
            "#StatusBadgeSuccess",
            "#StatusBadgeWarning",
            "#StatusBadgeDanger",
            "#StatusBadgeMuted",
            "#ActionLinkLabel",
        ]
        settings = QSettings("TestOrg", "TestThemeParity")
        tm = ThemeManager(settings)
        dark_qss = tm.get_dark_theme()
        light_qss = tm.get_light_theme()
        for sel in required_selectors:
            self.assertIn(sel, dark_qss, f"Missing {sel} in dark theme")
            self.assertIn(sel, light_qss, f"Missing {sel} in light theme")

    def test_locale_files_have_identical_keys_and_placeholders(self):
        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")
        locales = {}
        for lang in ("ru", "en", "uk"):
            with open(os.path.join(assets_dir, f"{lang}.json"), "r", encoding="utf-8") as f:
                locales[lang] = json.load(f)

        base_keys = set(locales["ru"].keys())
        self.assertEqual(base_keys, set(locales["en"].keys()))
        self.assertEqual(base_keys, set(locales["uk"].keys()))

        placeholder_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
        for key in base_keys:
            ru_ph = set(placeholder_re.findall(str(locales["ru"][key])))
            en_ph = set(placeholder_re.findall(str(locales["en"][key])))
            uk_ph = set(placeholder_re.findall(str(locales["uk"][key])))
            self.assertEqual(ru_ph, en_ph, f"Placeholder mismatch en/{key}")
            self.assertEqual(ru_ph, uk_ph, f"Placeholder mismatch uk/{key}")


class TestSettingsAccordionRefresh(unittest.TestCase):
    def test_accordions_collapse_expand_fast_and_preserve_values(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = os.path.join(tmp, "settings.ini")
            settings = QSettings(ini_path, QSettings.Format.IniFormat)
            translator = Translator()
            translator.set_language("ru")

            parent_stub = QWidget()
            parent_stub.settings = settings
            parent_stub.ffmpeg_path = ""
            parent_stub.thread_pool = QThreadPool()
            parent_stub.on_theme_change = lambda _t: None
            parent_stub.on_language_change = lambda _l: None

            tab = SettingsTab(translator, parent_stub)

            self.assertEqual(tab.findChildren(QGroupBox), [])
            expected_keys = {
                "download_storage",
                "formats_codecs",
                "quality",
                "sniffer",
                "cookies",
                "diagnostics",
                "app_system",
            }
            self.assertEqual(set(tab.accordion_sections.keys()), expected_keys)
            for card in tab.accordion_sections.values():
                self.assertIsInstance(card, AccordionSectionCard)

            # Modify value inside section, collapse, verify value preserved (FR-005) & speed (<250ms)
            tab.parallel_downloads_spin.setValue(4)
            t0 = time.perf_counter()
            tab.accordion_sections["download_storage"].set_expanded(False)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(elapsed_ms, 250.0)
            self.assertFalse(tab.accordion_sections["download_storage"].is_expanded())
            self.assertFalse(settings.value("settings_accordion/download_storage", True, type=bool))
            self.assertEqual(tab.parallel_downloads_spin.value(), 4)

            tab.expand_all_sections()
            self.assertTrue(all(c.is_expanded() for c in tab.accordion_sections.values()))
            tab.collapse_all_sections()
            self.assertTrue(all(not c.is_expanded() for c in tab.accordion_sections.values()))

            # Clicking scroll_to_quality_settings auto-expands the quality accordion
            tab.scroll_to_quality_settings()
            self.assertTrue(tab.accordion_sections["quality"].is_expanded())

            # Translations update accordion headers live
            translator.set_language("en")
            self.assertEqual(tab.settings_title_lbl.text(), "Settings")
            self.assertEqual(tab.btn_expand_all.text(), "Expand All")


class TestHistoryAndDownloadsUnifiedUI(unittest.TestCase):
    def test_history_cards_filters_empty_and_no_results_states(self):
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            translator = Translator()
            translator.set_language("ru")
            with patch("app.path_manager.get_data_dir", return_value=tmp):
                tab = HistoryTab(translator)

            # Empty initial state
            self.assertIs(tab.content_stack.currentWidget(), tab.empty_container)
            self.assertIsInstance(tab.empty_card, EmptyStateCard)

            tab.add_to_history("https://youtube.com/watch?v=1", "First Video", "YouTube", "completed")
            tab.add_to_history("https://vimeo.com/2", "Broken Clip", "Vimeo", "error")
            self.assertIs(tab.content_stack.currentWidget(), tab.history_list)
            self.assertEqual(tab.history_list.count(), 2)

            # Status filter
            tab.btn_filter_errors.click()
            self.assertEqual(tab.history_list.count(), 1)

            # Non-matching search triggers no_results EmptyStateCard
            tab.on_search("does-not-exist-xyz")
            self.assertIs(tab.content_stack.currentWidget(), tab.empty_container)

            # Reset restores items
            tab.reset_filters()
            self.assertIs(tab.content_stack.currentWidget(), tab.history_list)
            self.assertEqual(tab.history_list.count(), 2)

            # Re-download signal from HistoryItemWidget card
            emitted = []
            tab.redownload_requested.connect(emitted.append)
            card = tab.history_list.itemWidget(tab.history_list.item(0))
            card.btn_redownload.click()
            self.assertEqual(len(emitted), 1)

            # Selection indicator state syncs with QListWidgetItem selection
            tab.history_list.setCurrentRow(0)
            tab.history_list.item(0).setSelected(True)
            self.assertTrue(card._is_selected)
            tab.history_list.setCurrentRow(1)
            tab.history_list.item(1).setSelected(True)
            self.assertFalse(card._is_selected)

            # Live translation update
            translator.set_language("uk")
            tab.update_translations()
            self.assertEqual(tab.btn_filter_stopped.text(), "Зупинені")

    def test_downloads_no_results_empty_state_switches_and_resets(self):
        _ensure_qapp()
        from types import SimpleNamespace
        from app.main_window import MainWindow

        # Bind MainWindow filter methods onto a lightweight stub so QMainWindow C++ teardown never crashes
        win = SimpleNamespace()
        from PyQt6.QtWidgets import QListWidget, QStackedWidget, QPushButton, QLineEdit, QComboBox

        win.current_filter_mode = "completed"
        win.downloads_list = QListWidget()
        win.downloads_list_stack = QStackedWidget()
        win.downloads_list_stack.addWidget(win.downloads_list)
        win.downloads_no_results_container = QWidget()
        win.downloads_list_stack.addWidget(win.downloads_no_results_container)
        win.btn_filter_all = QPushButton()
        win.btn_filter_all.setCheckable(True)
        win.search_downloads_input = QLineEdit()
        win.platform_filter_combo = QComboBox()
        win.platform_filter_combo.addItem("All", userData="all")
        win.apply_downloads_filter = MainWindow.apply_downloads_filter.__get__(win)
        win.reset_downloads_filters = MainWindow.reset_downloads_filters.__get__(win)

        item = QListWidgetItem(win.downloads_list)
        stub_widget = QWidget()
        stub_widget.task = SimpleNamespace(status="pending", title="Sample", url="https://example.com")
        win.downloads_list.addItem(item)
        win.downloads_list.setItemWidget(item, stub_widget)

        win.apply_downloads_filter()
        self.assertIs(win.downloads_list_stack.currentWidget(), win.downloads_no_results_container)

        win.reset_downloads_filters()
        self.assertEqual(win.current_filter_mode, "all")
        self.assertIs(win.downloads_list_stack.currentWidget(), win.downloads_list)
        self.assertFalse(item.isHidden())

    def test_accordion_status_badge_stays_compact_without_summary(self):
        app = _ensure_qapp()
        card = AccordionSectionCard("sniffer", "Универсальный сниффер потоков (Sniffer)")
        card.set_status_badge("Включено", "success")
        card.resize(900, 60)
        card.show()
        app.processEvents()

        badge_width = card.status_badge.width()
        hint_width = card.status_badge.sizeHint().width()
        self.assertLessEqual(badge_width, hint_width + 4)
        self.assertLess(badge_width, 160)
        self.assertLessEqual(card.title_label.width(), card.title_label.sizeHint().width() + 4)
        self.assertGreater(card.status_badge.x(), card.title_label.x() + card.title_label.width() + 50)
        self.assertLess(card.status_badge.x() + badge_width, card.chevron_widget.x())

        card.set_summary("FFmpeg: OK · Sniffer: OK")
        app.processEvents()
        self.assertTrue(card.summary_label.isVisible())
        self.assertLessEqual(card.status_badge.width(), card.status_badge.sizeHint().width() + 4)
        card.close()
