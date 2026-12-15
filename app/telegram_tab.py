import logging
from PyQt6.QtCore import Qt, QObject, QRunnable, QThreadPool, pyqtSignal
from .telegram_bot import sanitize_bot_event_text
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from .flow_layout import FlowLayout
from qfluentwidgets import (
    FluentIcon,
    IconWidget,
    InfoBar,
    InfoBarPosition,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    SingleDirectionScrollArea,
    SubtitleLabel,
    SwitchButton,
    Theme,
    ToolButton,
    isDarkTheme,
)

logger = logging.getLogger(__name__)

BOT_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ('/status', 'tg_cmd_status_desc', '/status'),
    ('/list', 'tg_cmd_list_desc', '/list'),
    ('/pause', 'tg_cmd_pause_desc', '/pause'),
    ('/resume', 'tg_cmd_resume_desc', '/resume'),
    ('/speed N', 'tg_cmd_speed_desc', '/speed 500'),
    ('/help', 'tg_cmd_help_desc', '/help'),
)


def format_pin_display(pin: str) -> str:
    """Форматирует 6-значный PIN в вид XXX-XXX."""
    digits = str(pin or '').strip()
    if len(digits) == 6:
        return f"{digits[:3]}-{digits[3:]}"
    return digits or '------'


def build_auth_command(pin: str) -> str:
    """Формирует команду авторизации /auth без дефиса."""
    clean = str(pin or '').replace('-', '').strip()
    return f"/auth {clean}" if clean else "/auth"


def format_bot_event_line(ts: str, tag: str, message: str) -> str:
    """Форматирует строку для журнала событий бота."""
    return f"{ts} [{tag}] {message}"


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


class _TestSignals(QObject):
    finished = pyqtSignal(int, bool, str)


class _TestNotification(QRunnable):
    def __init__(self, manager, generation):
        super().__init__()
        self.manager = manager
        self.generation = generation
        self.signals = _TestSignals()
        self.target = getattr(manager, 'last_chat_id', None)
        self.bot = getattr(manager, 'bot', None)

    def run(self):
        if (self.bot is not getattr(self.manager, 'bot', None)
                or self.target != getattr(self.manager, 'last_chat_id', None)):
            self.signals.finished.emit(self.generation, False, '')
            return
        try:
            ok, message = self.manager.send_test_message()
        except Exception as exc:
            ok, message = False, str(exc)
        self.signals.finished.emit(self.generation, ok, message)


class TelegramTab(QWidget):
    def __init__(self, translator, bot_manager, settings, parent=None):
        super().__init__(parent)
        self.translator = translator
        self.bot_manager = bot_manager
        self.settings = settings
        self._is_dark = isDarkTheme()
        self._current_pin = ''
        self._loading_settings = False
        self._test_generation = 0
        self._testing = False
        self.command_buttons: dict[str, QPushButton] = {}
        self.command_desc_labels: dict[str, QLabel] = {}
        self.initUI()
        self.load_settings()

    def _tr(self, key: str, default: str, **kwargs) -> str:
        text = self.translator.translate(key, default)
        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:
                return text
        return text

    def _make_icon_badge(self, icon: FluentIcon, size: int = 30, obj_name: str = 'TelegramIconBadge') -> QFrame:
        badge = QFrame(self)
        badge.setObjectName(obj_name)
        badge.setFixedSize(size, size)
        lay = QHBoxLayout(badge)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        iw = IconWidget(icon, badge)
        iw.setFixedSize(15, 15)
        lay.addWidget(iw)
        badge._icon_widget = iw
        badge._fluent_icon = icon
        return badge

    def _make_divider(self) -> QFrame:
        line = QFrame(self)
        line.setObjectName('TelegramDivider')
        line.setFrameShape(QFrame.Shape.HLine)
        return line

    def initUI(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll_area = SingleDirectionScrollArea(orient=Qt.Orientation.Vertical, parent=self)
        self.scroll_area.setObjectName('TelegramScroll')
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.enableTransparentBackground()

        self.scroll_content = QWidget(self.scroll_area)
        self.scroll_content.setObjectName('TelegramContent')
        self.scroll_content.setStyleSheet('#TelegramContent { background: transparent; }')
        root = QVBoxLayout(self.scroll_content)
        root.setContentsMargins(18, 12, 18, 12)
        root.setSpacing(10)

        # Header
        header_row = QHBoxLayout()
        header_row.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)

        title_line = QHBoxLayout()
        title_line.setSpacing(10)
        self.title = SubtitleLabel('', self)
        self.title.setObjectName('PageTitle')
        title_line.addWidget(self.title)

        self.status_pill = QFrame(self)
        self.status_pill.setObjectName('TelegramStatusOffline')
        self.status_pill.setFixedHeight(26)
        pill_lay = QHBoxLayout(self.status_pill)
        pill_lay.setContentsMargins(9, 0, 10, 0)
        pill_lay.setSpacing(6)
        self.status_icon = IconWidget(FluentIcon.CANCEL, self.status_pill)
        self.status_icon.setFixedSize(13, 13)
        self.status_label = QLabel('', self.status_pill)
        pill_lay.addWidget(self.status_icon)
        pill_lay.addWidget(self.status_label)
        title_line.addWidget(self.status_pill)
        title_line.addStretch(1)
        title_col.addLayout(title_line)

        self.desc = QLabel('', self)
        self.desc.setObjectName('TelegramMuted')
        self.desc.setWordWrap(True)
        title_col.addWidget(self.desc)

        header_row.addLayout(title_col, 1)

        self.btn_test = PushButton(FluentIcon.SYNC, '', self)
        self.btn_test.setFixedHeight(32)
        header_row.addWidget(self.btn_test)

        self.btn_stop = PushButton(FluentIcon.PAUSE, '', self)
        self.btn_stop.setFixedHeight(32)
        header_row.addWidget(self.btn_stop)

        root.addLayout(header_row)

        # Split Master-Detail Console
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName('TelegramSplitter')
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)

        left_widget = QWidget(self.splitter)
        left_col = QVBoxLayout(left_widget)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(10)

        # Card A: Bot Token + 3-step guide
        self.token_card = QFrame(left_widget)
        self.token_card.setObjectName('TelegramCard')
        tc_lay = QVBoxLayout(self.token_card)
        tc_lay.setContentsMargins(15, 13, 15, 13)
        tc_lay.setSpacing(10)

        tc_head = QHBoxLayout()
        tc_head.setSpacing(9)
        self._token_badge_icon = self._make_icon_badge(FluentIcon.VPN)
        self.token_label = QLabel('', self.token_card)
        self.token_label.setObjectName('TelegramCardTitle')
        self.botfather_badge = QLabel('@BotFather', self.token_card)
        self.botfather_badge.setObjectName('TelegramBadgeHint')
        tc_head.addWidget(self._token_badge_icon)
        tc_head.addWidget(self.token_label)
        tc_head.addStretch(1)
        tc_head.addWidget(self.botfather_badge)
        tc_lay.addLayout(tc_head)

        token_row = QHBoxLayout()
        token_row.setSpacing(8)
        self.token_input = PasswordLineEdit(self.token_card)
        self.token_input.setFixedHeight(34)
        self.btn_save = PushButton(FluentIcon.PLAY, '', self.token_card)
        self.btn_save.setFixedHeight(34)
        self.btn_clear = PushButton(FluentIcon.DELETE, '', self.token_card)
        self.btn_clear.setObjectName('TelegramDangerBtn')
        self.btn_clear.setFixedHeight(34)
        token_row.addWidget(self.token_input, 1)
        token_row.addWidget(self.btn_save)
        token_row.addWidget(self.btn_clear)
        tc_lay.addLayout(token_row)

        self.steps_strip = QFrame(self.token_card)
        self.steps_strip.setObjectName('TelegramStepsStrip')
        st_lay = FlowLayout(self.steps_strip, margin=8, h_spacing=8, v_spacing=4)
        self.step_labels: list[QLabel] = []
        for idx in range(1, 4):
            step_item = QWidget(self.steps_strip)
            step_item.setStyleSheet('background: transparent;')
            si_lay = QHBoxLayout(step_item)
            si_lay.setContentsMargins(0, 0, 0, 0)
            si_lay.setSpacing(6)
            num = QLabel(str(idx), step_item)
            num.setObjectName('TelegramStepNum')
            num.setFixedSize(18, 18)
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl = QLabel('', step_item)
            lbl.setObjectName('TelegramMuted')
            self.step_labels.append(lbl)
            si_lay.addWidget(num)
            si_lay.addWidget(lbl)
            if idx < 3:
                dot = QLabel('•', step_item)
                dot.setObjectName('TelegramMuted')
                si_lay.addWidget(dot)
            st_lay.addWidget(step_item)
        tc_lay.addWidget(self.steps_strip)
        left_col.addWidget(self.token_card)

        # Card B: SwitchButton behavior settings
        self.settings_card = QFrame(left_widget)
        self.settings_card.setObjectName('TelegramCard')
        sc_lay = QVBoxLayout(self.settings_card)
        sc_lay.setContentsMargins(15, 12, 15, 12)
        sc_lay.setSpacing(8)

        sc_head = QHBoxLayout()
        sc_head.setSpacing(9)
        self._settings_badge_icon = self._make_icon_badge(FluentIcon.SETTING)
        self.settings_card_title = QLabel('', self.settings_card)
        self.settings_card_title.setObjectName('TelegramCardTitle')
        sc_head.addWidget(self._settings_badge_icon)
        sc_head.addWidget(self.settings_card_title)
        sc_head.addStretch(1)
        sc_lay.addLayout(sc_head)

        self.cb_interactive_quality = SwitchButton(self.settings_card)
        self.cb_live_progress = SwitchButton(self.settings_card)
        self.cb_silent_mode = SwitchButton(self.settings_card)
        self._switch_rows: list[tuple[QLabel, QLabel, SwitchButton, str, str]] = []

        switch_specs = (
            (FluentIcon.VIDEO, self.cb_interactive_quality, 'tg_quality_title', 'tg_quality_desc'),
            (FluentIcon.SPEED_HIGH, self.cb_live_progress, 'tg_progress_title', 'tg_progress_desc'),
            (FluentIcon.MUTE, self.cb_silent_mode, 'tg_silent_title', 'tg_silent_desc'),
        )
        for idx, (icon, sw, t_key, d_key) in enumerate(switch_specs):
            if idx > 0:
                sc_lay.addWidget(self._make_divider())
            row_lay = QHBoxLayout()
            row_lay.setSpacing(10)
            row_lay.setContentsMargins(0, 2, 0, 2)
            mini_icon = self._make_icon_badge(icon, size=28, obj_name='TelegramSwitchIcon')
            txt_col = QVBoxLayout()
            txt_col.setSpacing(1)
            lbl_t = QLabel('', self.settings_card)
            lbl_t.setObjectName('TelegramSwitchTitle')
            lbl_t.setWordWrap(True)
            lbl_d = QLabel('', self.settings_card)
            lbl_d.setObjectName('TelegramMuted')
            lbl_d.setWordWrap(True)
            txt_col.addWidget(lbl_t)
            txt_col.addWidget(lbl_d)
            sw.setOnText('')
            sw.setOffText('')
            row_lay.addWidget(mini_icon)
            row_lay.addLayout(txt_col, 1)
            row_lay.addWidget(sw)
            sc_lay.addLayout(row_lay)
            self._switch_rows.append((lbl_t, lbl_d, sw, t_key, d_key))

        left_col.addWidget(self.settings_card)

        # Card C: Live Event Log
        self.log_card = QFrame(left_widget)
        self.log_card.setObjectName('TelegramCard')
        lc_lay = QVBoxLayout(self.log_card)
        lc_lay.setContentsMargins(15, 12, 15, 12)
        lc_lay.setSpacing(8)

        lc_head = QHBoxLayout()
        lc_head.setSpacing(9)
        self._log_badge_icon = self._make_icon_badge(FluentIcon.COMMAND_PROMPT)
        self.log_card_title = QLabel('', self.log_card)
        self.log_card_title.setObjectName('TelegramCardTitle')
        self.log_badge = QLabel('', self.log_card)
        self.log_badge.setObjectName('TelegramBadgeMuted')
        self.btn_clear_log = PushButton('', self.log_card)
        self.btn_clear_log.setFixedHeight(26)
        lc_head.addWidget(self._log_badge_icon)
        lc_head.addWidget(self.log_card_title)
        lc_head.addStretch(1)
        lc_head.addWidget(self.log_badge)
        lc_head.addWidget(self.btn_clear_log)
        lc_lay.addLayout(lc_head)

        self.event_log_view = QPlainTextEdit(self.log_card)
        self.event_log_view.setObjectName('TelegramLogView')
        self.event_log_view.setReadOnly(True)
        self.event_log_view.setMaximumBlockCount(50)
        self.event_log_view.setMinimumHeight(88)
        self.event_log_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lc_lay.addWidget(self.event_log_view, 1)

        left_col.addWidget(self.log_card, 1)

        # Right Pinned Access & Commands Panel
        left_widget.setMinimumWidth(360)
        self.access_panel = QFrame(self.splitter)
        self.access_panel.setObjectName('TelegramInspectorCard')
        self.access_panel.setMinimumWidth(295)
        self.access_panel.setMaximumWidth(340)
        ap_lay = QVBoxLayout(self.access_panel)
        ap_lay.setContentsMargins(14, 12, 14, 12)
        ap_lay.setSpacing(9)

        ap_head = QHBoxLayout()
        ap_head.setSpacing(9)
        self._access_badge_icon = self._make_icon_badge(FluentIcon.CERTIFICATE)
        self.access_card_title = QLabel('', self.access_panel)
        self.access_card_title.setObjectName('TelegramCardTitle')
        ap_head.addWidget(self._access_badge_icon)
        ap_head.addWidget(self.access_card_title)
        ap_head.addStretch(1)
        ap_lay.addLayout(ap_head)

        # PIN Inset Box
        self.pin_box = QFrame(self.access_panel)
        self.pin_box.setObjectName('TelegramInsetBox')
        pb_lay = QVBoxLayout(self.pin_box)
        pb_lay.setContentsMargins(12, 10, 12, 10)
        pb_lay.setSpacing(8)
        pin_top = QHBoxLayout()
        self.pin_title = QLabel('', self.pin_box)
        self.pin_title.setObjectName('TelegramMuted')
        self.pin_title.setWordWrap(True)
        self.pin_display = QLabel('------', self.pin_box)
        self.pin_display.setObjectName('TelegramPinCode')
        pin_top.addWidget(self.pin_title)
        pin_top.addStretch(1)
        pin_top.addWidget(self.pin_display)
        pb_lay.addLayout(pin_top)

        pin_btns = QHBoxLayout()
        pin_btns.setSpacing(6)
        self.btn_copy_auth = PrimaryPushButton(FluentIcon.COPY, '', self.pin_box)
        self.btn_copy_auth.setFixedHeight(30)
        self.btn_new_pin = ToolButton(FluentIcon.SYNC, self.pin_box)
        self.btn_new_pin.setFixedSize(32, 30)
        pin_btns.addWidget(self.btn_copy_auth, 1)
        pin_btns.addWidget(self.btn_new_pin)
        pb_lay.addLayout(pin_btns)
        ap_lay.addWidget(self.pin_box)

        # Chat ID Inset Box
        self.admin_box = QFrame(self.access_panel)
        self.admin_box.setObjectName('TelegramInsetBox')
        ab_lay = QVBoxLayout(self.admin_box)
        ab_lay.setContentsMargins(12, 10, 12, 10)
        ab_lay.setSpacing(8)
        adm_top = QHBoxLayout()
        self.admin_title = QLabel('', self.admin_box)
        self.admin_title.setObjectName('TelegramMuted')
        self.pairing_state_label = QLabel('', self.admin_box)
        self.pairing_state_label.setObjectName('TelegramMuted')
        self.admin_title.setWordWrap(True)
        adm_top.addWidget(self.admin_title)
        adm_top.addStretch(1)
        adm_top.addWidget(self.pairing_state_label)
        ab_lay.addLayout(adm_top)

        adm_bottom = QHBoxLayout()
        adm_bottom.setSpacing(8)
        self.admin_display = QLabel('', self.admin_box)
        self.admin_display.setObjectName('TelegramChatIdUnbound')
        self.admin_display.setWordWrap(True)
        self.btn_unbind = PushButton(FluentIcon.DELETE, '', self.admin_box)
        self.btn_unbind.setObjectName('TelegramDangerBtn')
        self.btn_unbind.setFixedHeight(28)
        adm_bottom.addWidget(self.admin_display)
        adm_bottom.addStretch(1)
        adm_bottom.addWidget(self.btn_unbind)
        ab_lay.addLayout(adm_bottom)
        ap_lay.addWidget(self.admin_box)

        ap_lay.addWidget(self._make_divider())

        self.commands_title = QLabel('', self.access_panel)
        self.commands_title.setObjectName('TelegramSwitchTitle')
        ap_lay.addWidget(self.commands_title)

        cmds_lay = QVBoxLayout()
        cmds_lay.setSpacing(6)
        for cmd_label, desc_key, copy_val in BOT_COMMANDS:
            row = QHBoxLayout()
            row.setSpacing(8)
            chip = QPushButton(cmd_label, self.access_panel)
            chip.setObjectName('TelegramCmdChip')
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFixedHeight(24)
            chip.clicked.connect(lambda _checked=False, v=copy_val: self._copy_command(v))
            desc_lbl = QLabel('', self.access_panel)
            desc_lbl.setObjectName('TelegramMuted')
            desc_lbl.setWordWrap(True)
            row.addWidget(chip)
            row.addWidget(desc_lbl, 1)
            cmds_lay.addLayout(row)
            self.command_buttons[cmd_label] = chip
            self.command_desc_labels[desc_key] = desc_lbl
        ap_lay.addLayout(cmds_lay)

        ap_lay.addStretch(1)
        ap_lay.addWidget(self._make_divider())
        self.commands_footer = QLabel('', self.access_panel)
        self.commands_footer.setObjectName('TelegramMuted')
        self.commands_footer.setWordWrap(True)
        ap_lay.addWidget(self.commands_footer)

        self.splitter.addWidget(left_widget)
        self.splitter.addWidget(self.access_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([710, 320])

        root.addWidget(self.splitter, 1)

        self.scroll_area.setWidget(self.scroll_content)
        outer.addWidget(self.scroll_area)

        # Signal wiring
        self.btn_save.clicked.connect(self.start_bot)
        self.btn_stop.clicked.connect(self.stop_bot)
        self.btn_test.clicked.connect(self.test_bot)
        self.btn_clear.clicked.connect(self.clear_token)
        self.btn_new_pin.clicked.connect(self._on_new_pin)
        self.btn_copy_auth.clicked.connect(self._on_copy_auth)
        self.btn_unbind.clicked.connect(self._on_unbind)
        self.btn_clear_log.clicked.connect(self._on_clear_log)
        self.cb_interactive_quality.checkedChanged.connect(self._on_quality_setting_changed)
        self.cb_live_progress.checkedChanged.connect(self._on_progress_setting_changed)
        self.cb_silent_mode.checkedChanged.connect(self._on_silent_setting_changed)

        signals = getattr(self.bot_manager, 'signals', None)
        if signals is not None:
            if hasattr(signals, 'admin_paired'):
                signals.admin_paired.connect(self._on_admin_paired)
            if hasattr(signals, 'event_logged'):
                signals.event_logged.connect(self._on_event_logged)

        self._refresh_event_log()
        self.update_translations()
        self.update_theme_icons(self._is_dark)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adapt_width()

    def _adapt_width(self):
        narrow = self.width() < 730
        self.log_badge.setVisible(self.width() >= 810)
        orientation = Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)
            self.access_panel.setMaximumWidth(16777215 if narrow else 340)
            self.splitter.setSizes([650, 600] if narrow else [710, 320])

    def _set_running_ui(self, is_running: bool):
        self.token_input.setReadOnly(is_running)
        if is_running:
            self.status_pill.setObjectName('TelegramStatusOnline')
            self.status_icon.setIcon(FluentIcon.COMPLETED)
            self.status_label.setText(self._tr('tg_status_on', 'В сети'))
            self.btn_save.setEnabled(False)
            self.btn_stop.setEnabled(True)
            self.btn_test.setEnabled(not self._testing)
        else:
            self.status_pill.setObjectName('TelegramStatusOffline')
            self.status_icon.setIcon(FluentIcon.CANCEL)
            self.status_label.setText(self._tr('tg_status_off', 'Отключен'))
            self.btn_save.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.btn_test.setEnabled(False)
        _repolish(self.status_pill)

    def _set_pairing_ui(self, admin_id: str):
        clean_id = str(admin_id or '').strip()
        if clean_id and clean_id != 'None':
            self.admin_display.setObjectName('TelegramChatIdPill')
            self.admin_display.setText(clean_id)
            self.pairing_state_label.setText(self._tr('tg_chat_connected', 'Подключён'))
            self.pairing_state_label.setStyleSheet('color: #10b981; font-size: 11.5px; font-weight: 600;')
            self.btn_unbind.setEnabled(True)
        else:
            self.admin_display.setObjectName('TelegramChatIdUnbound')
            self.admin_display.setText(self._tr('tg_chat_unbound_hint', 'Не привязан (отправьте /auth PIN)'))
            self.pairing_state_label.setText(self._tr('tg_chat_unbound', 'Не привязан'))
            self.pairing_state_label.setStyleSheet('')
            self.btn_unbind.setEnabled(False)
        _repolish(self.admin_display)

    def _refresh_pin_texts(self):
        pin = self._current_pin or (
            self.bot_manager.get_or_create_pin() if hasattr(self.bot_manager, 'get_or_create_pin') else ''
        )
        self._current_pin = str(pin or '')
        self.pin_display.setText(format_pin_display(self._current_pin))
        auth_cmd = build_auth_command(self._current_pin)
        self.btn_copy_auth.setText(self._tr('tg_btn_copy_auth', 'Копировать {cmd}', cmd=auth_cmd))
        if len(self.step_labels) >= 3:
            self.step_labels[0].setText(self._tr('tg_step_1', '@BotFather → /newbot'))
            self.step_labels[1].setText(self._tr('tg_step_2', 'Вставьте токен и запустите'))
            self.step_labels[2].setText(self._tr('tg_step_3', 'Отправьте {cmd}', cmd=auth_cmd))

    def _event_line(self, ts, tag, message):
        key, _, value = message.partition(' ')
        if key.startswith("tg_evt_"):
            message = self._tr(key, message, value=value)
        return format_bot_event_line(ts, tag, message)

    def _refresh_event_log(self):
        events = []
        if hasattr(self.bot_manager, 'get_recent_events'):
            events = self.bot_manager.get_recent_events() or []
        if events:
            lines = [self._event_line(ts, tag, msg) for ts, tag, msg in events]
            self.event_log_view.setPlainText('\n'.join(lines))
            sb = self.event_log_view.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())
        else:
            self.event_log_view.clear()

    def _on_event_logged(self, ts: str, tag: str, message: str):
        # A queued event can arrive after Clear. The manager owns the snapshot.
        if hasattr(self.bot_manager, 'get_recent_events'):
            self._refresh_event_log()
        else:
            self.event_log_view.appendPlainText(self._event_line(ts, tag, message))
        if tag in ('ONLINE', 'OFFLINE'):
            self._set_running_ui(bool(getattr(self.bot_manager, '_is_running', False)))

    def _on_clear_log(self):
        if hasattr(self.bot_manager, 'clear_event_log'):
            self.bot_manager.clear_event_log()
        self.event_log_view.clear()
        InfoBar.info(
            self._tr('tg_card_log_title', 'Журнал событий бота'),
            self._tr('tg_log_cleared', 'Журнал очищен'),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def _copy_command(self, cmd: str):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(cmd)
        InfoBar.info(
            self._tr('tg_copied_title', 'Скопировано'),
            self._tr('tg_copied_cmd_msg', 'Команда {cmd} скопирована в буфер обмена.', cmd=cmd),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def _on_copy_auth(self):
        auth_cmd = build_auth_command(self._current_pin)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(auth_cmd)
        InfoBar.info(
            self._tr('tg_copied_title', 'Скопировано'),
            self._tr('tg_copied_auth_msg', 'Команда {cmd} скопирована в буфер обмена.', cmd=auth_cmd),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def update_theme_icons(self, is_dark: bool | None = None):
        if is_dark is None:
            is_dark = isDarkTheme()
        self._is_dark = bool(is_dark)
        theme = Theme.DARK if self._is_dark else Theme.LIGHT

        for badge in (
            self._token_badge_icon,
            self._settings_badge_icon,
            self._log_badge_icon,
            self._access_badge_icon,
        ):
            badge._icon_widget.setIcon(badge._fluent_icon.icon(theme))

        for child in self.settings_card.findChildren(QFrame, 'TelegramSwitchIcon'):
            if hasattr(child, '_icon_widget') and hasattr(child, '_fluent_icon'):
                child._icon_widget.setIcon(child._fluent_icon.icon(theme))

        self.btn_test.setIcon(FluentIcon.SYNC.icon(theme))
        self.btn_stop.setIcon(FluentIcon.PAUSE.icon(theme))
        self.btn_save.setIcon(FluentIcon.PLAY.icon(theme))
        self.btn_clear.setIcon(FluentIcon.DELETE.icon(theme))
        self.btn_new_pin.setIcon(FluentIcon.SYNC.icon(theme))
        self.btn_unbind.setIcon(FluentIcon.DELETE.icon(theme))

    def update_translations(self):
        self.title.setText(self._tr('tg_title', 'Telegram-бот'))
        self.desc.setText(self._tr('tg_console_subtitle', 'Консоль подключения, параметров диалога и авторизации владельца'))
        self.btn_test.setText(self._tr('tg_btn_test', 'Проверить бота'))
        self.btn_stop.setText(self._tr('tg_btn_stop', 'Остановить'))

        self.token_label.setText(self._tr('tg_card_token_title', 'Токен бота'))
        self.token_input.setPlaceholderText(self._tr('tg_token_placeholder', 'Токен @BotFather'))
        if hasattr(self.token_input, 'viewButton'):
            self.token_input.viewButton.setToolTip(self._tr('tg_toggle_token_tooltip', 'Показать или скрыть токен'))
        self.btn_save.setText(self._tr('tg_btn_start_short', 'Запустить'))
        self.btn_clear.setText(self._tr('tg_btn_clear_short', 'Сбросить'))

        self.settings_card_title.setText(self._tr('tg_card_settings_title', 'Параметры работы в чате'))
        defaults = {
            'tg_quality_title': 'Спрашивать качество видео (1080p, 720p, MP3)',
            'tg_quality_desc': 'Выбор формата кнопками перед добавлением в очередь',
            'tg_progress_title': 'Живой прогресс-бар скачивания в чате',
            'tg_progress_desc': 'Плавное обновление статуса в одном сообщении (с троттлингом)',
            'tg_silent_title': 'Тихий режим (без звука)',
            'tg_silent_desc': 'Отправка уведомлений бота без звукового сигнала',
        }
        for lbl_t, lbl_d, _sw, t_key, d_key in self._switch_rows:
            lbl_t.setText(self._tr(t_key, defaults[t_key]))
            lbl_d.setText(self._tr(d_key, defaults[d_key]))

        self.log_card_title.setText(self._tr('tg_card_log_title', 'Журнал событий бота'))
        self.log_badge.setText(self._tr('tg_log_badge', 'Последние операции'))
        self.btn_clear_log.setText(self._tr('tg_btn_clear_log', 'Очистить'))
        self.event_log_view.setPlaceholderText(
            self._tr('tg_log_empty', 'События работы бота (запуск, привязка, команды, ссылки) появятся здесь...')
        )

        self.access_card_title.setText(self._tr('tg_card_access_title', 'Доступ и команды'))
        self.pin_title.setText(self._tr('tg_pin_label', 'PIN для подключения:'))
        self.btn_new_pin.setToolTip(self._tr('tg_btn_new_pin', 'Новый PIN'))
        self.admin_title.setText(self._tr('tg_admin_label', 'Привязанный Chat ID:'))
        self.btn_unbind.setText(self._tr('tg_btn_unbind_short', 'Отвязать'))

        self.commands_title.setText(self._tr('tg_commands_title', 'Команды в Telegram'))
        self.commands_footer.setText(
            self._tr('tg_commands_footer', 'Ссылки из чата автоматически передаются в очередь загрузок на ПК.')
        )
        cmd_defaults = {
            'tg_cmd_status_desc': 'Статус очереди и активных задач',
            'tg_cmd_list_desc': 'Список текущих загрузок',
            'tg_cmd_pause_desc': 'Остановить все загрузки',
            'tg_cmd_resume_desc': 'Возобновить очередь',
            'tg_cmd_speed_desc': 'Лимит скорости в KB/s',
            'tg_cmd_help_desc': 'Показать список команд',
        }
        for desc_key, lbl in self.command_desc_labels.items():
            lbl.setText(self._tr(desc_key, cmd_defaults[desc_key]))

        self._refresh_pin_texts()
        self._refresh_event_log()
        self._adapt_width()
        admin_id = getattr(self.bot_manager, '_admin_chat_id', '') or str(self.settings.value('tg_admin_chat_id', '') or '').strip()
        self._set_pairing_ui(admin_id)
        self._set_running_ui(bool(getattr(self.bot_manager, '_is_running', False)))

    def load_settings(self):
        self._loading_settings = True
        try:
            token = self.settings.value('tg_bot_token', '')
            if token:
                self.token_input.setText(token)
            else:
                self.token_input.clear()

            if hasattr(self.bot_manager, 'get_or_create_pin'):
                self._current_pin = str(self.bot_manager.get_or_create_pin() or '')
            self._refresh_pin_texts()

            admin_id = getattr(self.bot_manager, '_admin_chat_id', '') or str(self.settings.value('tg_admin_chat_id', '') or '').strip()
            self._set_pairing_ui(admin_id)

            self.cb_interactive_quality.setChecked(self.settings.value('tg_interactive_quality', True, type=bool))
            self.cb_live_progress.setChecked(self.settings.value('tg_live_progress', True, type=bool))
            self.cb_silent_mode.setChecked(self.settings.value('tg_silent_mode', False, type=bool))
            if hasattr(self.bot_manager, '_silent_mode'):
                self.bot_manager._silent_mode = self.cb_silent_mode.isChecked()

            self._set_running_ui(bool(getattr(self.bot_manager, '_is_running', False)))
            self._refresh_event_log()
        finally:
            self._loading_settings = False

    def _on_new_pin(self):
        new_pin = self.bot_manager.generate_new_pin()
        self._current_pin = str(new_pin or '')
        self._refresh_pin_texts()
        InfoBar.info(
            self._tr('tg_pin_updated_title', 'PIN обновлён'),
            self._tr('tg_pin_updated_msg', 'Новый код для команды /auth: {pin}', pin=format_pin_display(self._current_pin)),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def _on_unbind(self):
        if hasattr(self.bot_manager, 'unbind_admin'):
            self.bot_manager.unbind_admin()
        else:
            self.settings.remove('tg_admin_chat_id')
            self.settings.remove('tg_whitelist_users')
            self.settings.sync()
        self.load_settings()
        InfoBar.success(
            self._tr('tg_unbind_done_title', 'Привязка снята'),
            self._tr('tg_unbind_done_msg', 'Аккаунты отвязаны. Введите /auth с новым PIN в боте для повторного подключения.'),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def _on_admin_paired(self, chat_id):
        clean_id = str(chat_id or '').strip()
        self._set_pairing_ui(clean_id)
        self._test_generation += 1
        self._testing = False
        self._set_running_ui(bool(getattr(self.bot_manager, '_is_running', False)))
        if hasattr(self.bot_manager, 'get_or_create_pin'):
            self._current_pin = str(self.bot_manager.get_or_create_pin() or '')
        self._refresh_pin_texts()
        if clean_id and clean_id != 'None':
            InfoBar.success(
                self._tr('tg_paired_title', 'Telegram привязан'),
                self._tr('tg_paired_msg', 'Бот успешно привязан к Chat ID: {chat_id}', chat_id=clean_id),
                parent=self,
                position=InfoBarPosition.TOP,
            )

    def _on_quality_setting_changed(self, state):
        if self._loading_settings:
            return
        self.settings.setValue('tg_interactive_quality', bool(state))
        self.settings.sync()

    def _on_progress_setting_changed(self, state):
        if self._loading_settings:
            return
        self.settings.setValue('tg_live_progress', bool(state))
        self.settings.sync()

    def _on_silent_setting_changed(self, state):
        if self._loading_settings:
            return
        val = bool(state)
        self.settings.setValue('tg_silent_mode', val)
        self.settings.sync()
        if hasattr(self.bot_manager, '_silent_mode'):
            self.bot_manager._silent_mode = val

    def start_bot(self):
        token = self.token_input.text().strip()
        if not token:
            InfoBar.error(
                self._tr('error', 'Ошибка'),
                self._tr('tg_error_empty_token', 'Введите токен бота'),
                parent=self,
                position=InfoBarPosition.TOP,
            )
            return

        try:
            self.bot_manager.start_bot(token)
            self.settings.setValue('tg_bot_token', token)
            self.settings.sync()
            self._set_running_ui(True)
            InfoBar.success(
                self._tr('success', 'Успех'),
                self._tr('tg_success_start', 'Telegram-бот запущен'),
                parent=self,
                position=InfoBarPosition.TOP,
            )
        except Exception as e:
            self._set_running_ui(bool(getattr(self.bot_manager, '_is_running', False)))
            error = sanitize_bot_event_text(str(e), token)
            InfoBar.error(
                self._tr('error', 'Ошибка'),
                f"{self._tr('tg_error_start', 'Не удалось подключиться:')} {error}",
                parent=self,
                position=InfoBarPosition.TOP,
            )

    def stop_bot(self):
        self._test_generation += 1
        self._testing = False
        self.bot_manager.stop_bot()
        self._set_running_ui(False)

    def clear_token(self):
        self.stop_bot()
        self.settings.remove('tg_bot_token')
        if hasattr(self.bot_manager, 'unbind_admin'):
            self.bot_manager.unbind_admin()
        else:
            self.settings.remove('tg_admin_chat_id')
            self.settings.sync()
        self.token_input.clear()
        self.load_settings()
        InfoBar.success(
            self._tr('success', 'Успех'),
            self._tr('tg_success_clear', 'Токен удален'),
            parent=self,
            position=InfoBarPosition.TOP,
        )

    def test_bot(self):
        if self._testing or not self.btn_test.isEnabled():
            return
        self._testing = True
        self.btn_test.setEnabled(False)
        worker = _TestNotification(self.bot_manager, self._test_generation)
        worker.signals.finished.connect(self._test_result)
        QThreadPool.globalInstance().start(worker)

    def _test_result(self, generation, success, message):
        if generation != self._test_generation:
            return
        self._testing = False
        self.btn_test.setEnabled(bool(getattr(self.bot_manager, '_is_running', False)))
        if success:
            msg = self._tr('tg_evt_test', 'Тестовое сообщение отправлено')
            InfoBar.success(self._tr('success', 'Успех'), msg, parent=self, position=InfoBarPosition.TOP)
        else:
            if not getattr(self.bot_manager, 'last_chat_id', None):
                msg = self._tr('tg_evt_no_chat', 'Сначала привяжите чат')
            else:
                detail = sanitize_bot_event_text(message, self.token_input.text().strip())
                msg = self._tr('tg_evt_error', 'Ошибка отправки: {value}', value=detail)
            InfoBar.warning(self._tr('warning', 'Внимание'), msg, parent=self, position=InfoBarPosition.TOP)
