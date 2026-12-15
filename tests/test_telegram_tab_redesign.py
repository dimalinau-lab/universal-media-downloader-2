import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QLineEdit, QWidget

from app import telegram_bot as tb
from app import telegram_tab as tt
from app.theme_manager import ThemeManager
from app.translation import Translator


@pytest.fixture(scope="session")
def tg_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def tg_env(tmp_path, tg_app):
    settings = QSettings(str(tmp_path / "tg_test.ini"), QSettings.Format.IniFormat)
    bot_manager = tb.TelegramBotManager(settings)
    parent = QWidget()
    parent.settings = settings
    translator = Translator()
    translator.set_language("ru")
    tab = tt.TelegramTab(translator, bot_manager, settings, parent)
    parent.resize(1100, 720)
    tab.resize(1060, 680)
    parent.show()
    tab.show()
    tg_app.processEvents()
    yield tab, bot_manager, settings, parent
    parent.close()
    parent.deleteLater()
    tg_app.processEvents()


def test_pure_helpers_and_sanitizer():
    assert tt.format_pin_display("316875") == "316-875"
    assert tt.format_pin_display("") == "------"
    assert tt.build_auth_command("316-875") == "/auth 316875"
    assert tt.format_bot_event_line("11:20:00", "CMD", "/status") == "11:20:00 [CMD] /status"

    secret = "123456789:ABCDefghIJKLmnopQRSTuvwxYZ1234567"
    sanitized = tb.sanitize_bot_event_text(
        f"Failed https://api.telegram.org/bot{secret}/getMe with {secret}\nline2",
        token=secret,
    )
    assert secret not in sanitized
    assert "<TOKEN>" in sanitized
    assert "\n" not in sanitized


def test_bot_manager_event_ring_buffer(tmp_path, tg_app):
    settings = QSettings(str(tmp_path / "ring.ini"), QSettings.Format.IniFormat)
    mgr = tb.TelegramBotManager(settings)
    for i in range(60):
        mgr.record_event("INFO", f"msg-{i}")
    events = mgr.get_recent_events()
    assert len(events) == 50
    assert events[0][2] == "msg-10"
    assert events[-1][2] == "msg-59"
    mgr.clear_event_log()
    assert mgr.get_recent_events() == []


def test_token_visibility_start_stop_test_and_clear(tg_env, monkeypatch):
    tab, mgr, settings, _ = tg_env

    # Empty token shows error and does not start
    err_spy = Mock()
    monkeypatch.setattr(tt.InfoBar, "error", err_spy)
    tab.token_input.clear()
    tab.btn_save.click()
    err_spy.assert_called_once()
    assert not mgr._is_running

    # Password reveal toggle on PasswordLineEdit
    assert tab.token_input.echoMode() == QLineEdit.EchoMode.Password
    tab.token_input.setText("999999999:ValidTokenStringForTesting12345")
    tab.token_input.setPasswordVisible(True)
    assert tab.token_input.echoMode() == QLineEdit.EchoMode.Normal
    tab.token_input.setPasswordVisible(False)
    assert tab.token_input.echoMode() == QLineEdit.EchoMode.Password

    # Mock start/stop/test on bot_manager to avoid network calls
    def fake_start(token):
        mgr.current_token = token
        mgr._is_running = True
        mgr.record_event("ONLINE", "Polling запущен")

    def fake_stop():
        mgr._is_running = False
        mgr.current_token = None
        mgr.record_event("OFFLINE", "Бот остановлен")

    monkeypatch.setattr(mgr, "start_bot", fake_start)
    monkeypatch.setattr(mgr, "stop_bot", fake_stop)
    monkeypatch.setattr(mgr, "send_test_message", lambda: (True, "OK") if mgr._is_running else (False, "OFF"))

    tab.btn_save.click()
    QApplication.processEvents()
    assert mgr._is_running
    assert tab.status_pill.objectName() == "TelegramStatusOnline"
    assert not tab.btn_save.isEnabled()
    assert tab.btn_stop.isEnabled()
    assert tab.btn_test.isEnabled()
    assert "[ONLINE]" in tab.event_log_view.toPlainText()

    tab.btn_test.click()
    tab.btn_stop.click()
    QApplication.processEvents()
    assert not mgr._is_running
    assert tab.status_pill.objectName() == "TelegramStatusOffline"
    assert tab.btn_save.isEnabled()
    assert not tab.btn_stop.isEnabled()
    assert "[OFFLINE]" in tab.event_log_view.toPlainText()

    # Clear token resets field & removes setting
    tab.btn_clear.click()
    QApplication.processEvents()
    assert tab.token_input.text() == ""
    assert not settings.value("tg_bot_token", "")


def test_pin_copy_pairing_unbind_and_commands(tg_env):
    tab, mgr, settings, _ = tg_env

    # Initial PIN + copy /auth
    pin = mgr.get_or_create_pin()
    assert tab.pin_display.text() == tt.format_pin_display(pin)
    tab.btn_copy_auth.click()
    assert QApplication.clipboard().text() == f"/auth {pin}"

    # Regenerate PIN updates button & step 3
    tab.btn_new_pin.click()
    QApplication.processEvents()
    new_pin = mgr.get_or_create_pin()
    assert tab.pin_display.text() == tt.format_pin_display(new_pin)
    assert new_pin in tab.btn_copy_auth.text()
    assert new_pin in tab.step_labels[2].text()
    assert "[PIN]" in tab.event_log_view.toPlainText()

    # Pair via authorize_user signal
    mgr.authorize_user(1337873163)
    QApplication.processEvents()
    assert tab.admin_display.text() == "1337873163"
    assert tab.admin_display.objectName() == "TelegramChatIdPill"
    assert tab.btn_unbind.isEnabled()
    assert "[AUTH]" in tab.event_log_view.toPlainText()

    # Unbind resets chat ID and disables button
    tab.btn_unbind.click()
    QApplication.processEvents()
    assert tab.admin_display.objectName() == "TelegramChatIdUnbound"
    assert not tab.btn_unbind.isEnabled()
    assert not settings.value("tg_admin_chat_id", "")

    # Clickable commands copy expected value to clipboard
    for cmd_label, _desc_key, copy_val in tt.BOT_COMMANDS:
        tab.command_buttons[cmd_label].click()
        assert QApplication.clipboard().text() == copy_val


def test_switches_and_event_log_clear(tg_env):
    tab, mgr, settings, _ = tg_env

    assert tab.cb_interactive_quality.isChecked() is True
    assert tab.cb_live_progress.isChecked() is True
    assert tab.cb_silent_mode.isChecked() is False

    tab.cb_interactive_quality.indicator.click()
    tab.cb_live_progress.indicator.click()
    tab.cb_silent_mode.indicator.click()
    QApplication.processEvents()

    assert settings.value("tg_interactive_quality", type=bool) is False
    assert settings.value("tg_live_progress", type=bool) is False
    assert settings.value("tg_silent_mode", type=bool) is True
    assert mgr._silent_mode is True

    mgr.record_event("CMD", "Команда /status")
    QApplication.processEvents()
    assert "/status" in tab.event_log_view.toPlainText()
    tab.btn_clear_log.click()
    QApplication.processEvents()
    assert tab.event_log_view.toPlainText() == ""
    assert mgr.get_recent_events() == []


def test_translations_themes_and_resize(tg_env):
    tab, _, settings, parent = tg_env
    theme = ThemeManager(settings, parent)
    parent._telegram_page = tab

    key_sets = []
    for lang in ("ru", "en", "uk"):
        data = json.loads(Path("assets", f"{lang}.json").read_text("utf-8"))
        key_sets.append({k for k in data if k.startswith("tg_")})
        tab.translator.set_language(lang)
        tab.update_translations()
        assert tab.title.text() == data["tg_title"]
        assert tab.log_card_title.text() == data["tg_card_log_title"]
        for mode in ("dark", "light"):
            settings.setValue("theme", mode)
            theme.apply_theme()
            QApplication.processEvents()

    assert key_sets[0] == key_sets[1] == key_sets[2]

    # Narrow & wide geometry stays non-collapsed
    for w, h in ((780, 620), (1280, 820)):
        parent.resize(w, h)
        tab.resize(w - 180, h - 100)
        QApplication.processEvents()
        assert tab.access_panel.width() >= 295
        assert tab.token_input.width() >= 100
        assert tab.event_log_view.height() >= 80


def test_log_limit_translation_and_queued_clear(tg_env):
    import threading
    tab, mgr, _, _ = tg_env
    for i in range(60):
        mgr.record_event("CMD", f"tg_evt_cmd /test{i}")
    assert tab.event_log_view.blockCount() == 50
    assert "/test9" not in tab.event_log_view.toPlainText()
    tab.translator.set_language("en")
    tab.update_translations()
    assert "Command /test59" in tab.event_log_view.toPlainText()
    thread = threading.Thread(target=mgr.record_event, args=("TEST", "late"))
    thread.start()
    thread.join()
    tab.btn_clear_log.click()
    QApplication.processEvents()
    assert not tab.event_log_view.toPlainText()


def test_unbind_discards_previous_target(tg_env):
    tab, mgr, _, _ = tg_env
    mgr.authorize_user(777)
    mgr.bot = Mock()
    mgr._is_running = True
    tab.btn_unbind.click()
    assert mgr.last_chat_id is None
    assert not mgr.send_test_message()[0]
    mgr.bot.send_message.assert_not_called()


def test_failed_start_preserves_settings_and_masks_error(tg_env, monkeypatch):
    tab, mgr, settings, _ = tg_env
    settings.setValue("tg_bot_token", "previous")
    tab.token_input.setText("test-input")
    monkeypatch.setattr(mgr, "start_bot", Mock(side_effect=ValueError("invalid test-input")))
    error = Mock()
    monkeypatch.setattr(tt.InfoBar, "error", error)
    tab.btn_save.click()
    assert settings.value("tg_bot_token") == "previous"
    assert "test-input" not in error.call_args.args[1]
    assert tab.btn_save.isEnabled() and not tab.btn_test.isEnabled()


def test_background_test_notification_and_stop(tg_env, monkeypatch):
    import threading
    from PyQt6.QtCore import QThreadPool
    tab, mgr, _, _ = tg_env
    entered = threading.Event()
    release = threading.Event()
    success = Mock()

    def delayed():
        entered.set()
        release.wait(2)
        return True, "done"

    monkeypatch.setattr(mgr, "send_test_message", delayed)
    monkeypatch.setattr(tt.InfoBar, "success", success)
    mgr._is_running = True
    mgr.record_event("ONLINE", "tg_evt_online")
    assert tab.token_input.isReadOnly()
    tab.btn_test.click()
    assert entered.wait(1)
    assert not tab.btn_test.isEnabled()
    tab.btn_stop.click()
    release.set()
    assert QThreadPool.globalInstance().waitForDone(4000)
    QApplication.processEvents()
    assert not tab.token_input.isReadOnly()
    assert not tab.btn_test.isEnabled()
    success.assert_not_called()


def test_refresh_settings_and_compact_layout(tg_env):
    tab, mgr, settings, parent = tg_env
    settings.setValue("tg_silent_mode", True)
    tab.load_settings()
    assert mgr._silent_mode and tab.cb_silent_mode.isChecked()
    tab.translator.set_language("uk")
    tab.update_translations()
    for width in (600, 760, 1050):
        tab.resize(width, 510)
        QApplication.processEvents()
        assert tab.splitter.orientation() == (tt.Qt.Orientation.Vertical if width < 730
                                              else tt.Qt.Orientation.Horizontal)
        assert tab.token_input.width() >= 100
    assert tab.title.text() == "Telegram-бот"


def test_bot_test_error_is_safe(tg_env):
    tab, mgr, _, _ = tg_env
    mgr.bot = Mock()
    mgr._is_running = True
    mgr.last_chat_id = 123
    mgr.current_token = "fake-placeholder"
    mgr.bot.send_message.side_effect = RuntimeError("error fake-placeholder")
    ok, detail = mgr.send_test_message()
    assert not ok
    assert "fake-placeholder" not in detail
    assert "fake-placeholder" not in tab.event_log_view.toPlainText()
    assert "<TOKEN>" in tab.event_log_view.toPlainText()


def test_manager_routes_commands_and_urls_offline(tg_env, monkeypatch):
    from types import SimpleNamespace
    import telebot

    tab, manager, _, _ = tg_env
    client = Mock()
    callbacks = {}

    def register(content_types):
        def decorator(fn):
            callbacks[content_types[0]] = fn
            return fn
        return decorator

    client.message_handler.side_effect = register
    monkeypatch.setattr(telebot, "TeleBot", lambda token: client)
    monkeypatch.setattr(telebot.apihelper, "CONNECT_TIMEOUT", 15)
    monkeypatch.setattr(telebot.apihelper, "READ_TIMEOUT", 45)
    monkeypatch.setattr(manager, "_poll", lambda: None)
    monkeypatch.setattr(manager, "_send_loop", lambda: None)
    manager.authorize_user(777)
    received = []
    manager.signals.url_received.connect(received.append)
    tab.token_input.setText("offline-test")
    tab.btn_save.click()
    assert manager.is_running
    message = SimpleNamespace(chat=SimpleNamespace(id=777), from_user=None, text="/help")
    callbacks["text"](message)
    client.send_message.assert_called_once()
    message.text = "https://example.org/a https://example.org/b"
    callbacks["text"](message)
    assert received == [message.text.split()]
    assert manager.send_test_message()[0]
    tab.btn_stop.click()
    assert not manager.is_running
    client.stop_polling.assert_called_once()
    log = tab.event_log_view.toPlainText()
    for tag in ("ONLINE", "CMD", "URL", "TEST", "OFFLINE"):
        assert f"[{tag}]" in log
    assert "offline-test" not in log and "example.org" not in log
