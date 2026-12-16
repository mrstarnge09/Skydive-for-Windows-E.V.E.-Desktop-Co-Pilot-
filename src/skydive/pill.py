# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Floating Top-Center Capsule UI, Orb & Settings Dialog
PACKAGE: skydive.pill
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .audio import list_audio_inputs, list_audio_outputs
from .mail_watcher import (
    MAIL_PROVIDER_PRESETS,
    ImapMailClient,
    format_imap_error,
    load_mail_password,
    save_mail_password,
)
from .overlay import apply_capture_exclusion
from .paths import CONFIG_PATH

DEFAULT_CONFIG: Dict[str, object] = {
    "model": "gemini-4-live",
    "voice": "Kore",
    "fps": 1.5,
    "mode": "Auto",
    "mic_input": "",
    "speaker_output": "",
    "auto_listen_on_summon": False,
    "mail_enabled": False,
    "mail_provider": "Gmail",
    "mail_host": "imap.gmail.com",
    "mail_port": 993,
    "mail_email": "",
    "mail_folder": "INBOX",
    "mail_poll_sec": 60,
    "mail_banner_alert": True,
}


def load_skydive_config() -> Dict[str, object]:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
    except Exception:
        pass
    return cfg


def save_skydive_config(cfg: Dict[str, object]) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


class SkydiveOrbWidget(QWidget):
    """Animated status orb reacting to voice RMS level and Skydive execution state."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(34, 34)
        self._state: str = "idle"
        self._mic_level: float = 0.0
        self._phase: float = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(24)

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_mic_level(self, level: float) -> None:
        self._mic_level = max(0.0, min(1.0, level))

    def _tick(self) -> None:
        self._phase = (self._phase + 0.12) % (2.0 * math.pi)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        palette = {
            "idle": (QColor(100, 116, 139), QColor(148, 163, 184)),
            "listening": (QColor(14, 165, 233), QColor(125, 211, 252)),
            "thinking": (QColor(99, 102, 241), QColor(196, 181, 253)),
            "acting": (QColor(16, 185, 129), QColor(110, 231, 183)),
            "guiding": (QColor(245, 158, 11), QColor(253, 224, 71)),
            "paused": (QColor(244, 63, 94), QColor(253, 164, 175)),
        }
        core_c, rim_c = palette.get(self._state, palette["idle"])

        pulse = 0.12 * math.sin(self._phase) + (0.35 * self._mic_level if self._state == "listening" else 0.0)
        outer_r = 11.0 + 4.5 * pulse
        inner_r = 8.5 + 2.5 * pulse

        # Outer halo
        p.setPen(QPen(QColor(rim_c.red(), rim_c.green(), rim_c.blue(), 120), 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(cx - outer_r, cy - outer_r, outer_r * 2, outer_r * 2))

        # Core plasma gradient
        grad = QRadialGradient(cx - 2, cy - 2, inner_r * 1.4)
        grad.setColorAt(0.0, QColor(255, 255, 255, 235))
        grad.setColorAt(0.45, rim_c)
        grad.setColorAt(1.0, core_c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawEllipse(QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2))


class SkydiveSettingsDialog(QDialog):
    """Settings modal for Skydive model, voice, FPS, audio devices, and IMAP mail notifications."""

    def __init__(self, config: Dict[str, object], parent: Optional[QWidget] = None, initial_tab: int = 0):
        super().__init__(parent)
        self.setWindowTitle("Skydive for Windows — Settings")
        self.setMinimumWidth(460)
        self.setStyleSheet(
            """
            QDialog { background-color: #131720; color: #E2E8F0; font-family: 'Segoe UI'; }
            QTabWidget::pane { border: 1px solid #263044; border-radius: 8px; padding: 6px; background: #161B26; }
            QTabBar::tab { background: #1E2433; color: #94A3B8; padding: 7px 14px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 3px; }
            QTabBar::tab:selected { background: #2563EB; color: #FFFFFF; font-weight: 600; }
            QLabel { color: #CBD5E1; font-size: 12px; }
            QComboBox, QDoubleSpinBox, QSpinBox, QLineEdit {
                background: #1E2433; color: #F8FAFC; border: 1px solid #334155;
                border-radius: 6px; padding: 5px 8px;
            }
            QCheckBox { color: #CBD5E1; }
            QPushButton {
                background: #2563EB; color: white; border: none; border-radius: 6px;
                padding: 6px 14px; font-weight: 600;
            }
            QPushButton:hover { background: #1D4ED8; }
            """
        )

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()

        # --- Tab 1: Voice & Vision ---
        tab_vv = QWidget()
        form = QFormLayout(tab_vv)

        self.model_combo = QComboBox()
        self.model_combo.addItems(["gemini-4-live", "gemini-3.8-live", "gemini-3.1-flash-live-preview"])
        self.model_combo.setCurrentText(str(config.get("model", "gemini-4-live")))
        form.addRow("Live Model:", self.model_combo)

        self.voice_combo = QComboBox()
        self.voice_combo.addItems(["Kore", "Aoede", "Puck", "Charon", "Fenrir"])
        self.voice_combo.setCurrentText(str(config.get("voice", "Kore")))
        form.addRow("Voice:", self.voice_combo)

        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(0.5, 3.0)
        self.fps_spin.setSingleStep(0.5)
        self.fps_spin.setValue(float(config.get("fps", 1.5)))
        form.addRow("Screen Stream FPS:", self.fps_spin)

        self.mic_combo = QComboBox()
        self.mic_combo.addItem("(Default Microphone)", "")
        for name in list_audio_inputs():
            self.mic_combo.addItem(name, name)
        idx_in = self.mic_combo.findData(str(config.get("mic_input", "")))
        if idx_in >= 0:
            self.mic_combo.setCurrentIndex(idx_in)
        form.addRow("Microphone:", self.mic_combo)

        self.spk_combo = QComboBox()
        self.spk_combo.addItem("(Default Speakers)", "")
        for name in list_audio_outputs():
            self.spk_combo.addItem(name, name)
        idx_out = self.spk_combo.findData(str(config.get("speaker_output", "")))
        if idx_out >= 0:
            self.spk_combo.setCurrentIndex(idx_out)
        form.addRow("Speaker Output:", self.spk_combo)

        self.auto_mic_chk = QCheckBox("Start live microphone automatically on Ctrl+Space")
        self.auto_mic_chk.setChecked(bool(config.get("auto_listen_on_summon", False)))
        form.addRow("", self.auto_mic_chk)

        self.tabs.addTab(tab_vv, "Voice & Vision")

        # --- Tab 2: Mail Alerts (IMAP) ---
        tab_mail = QWidget()
        mform = QFormLayout(tab_mail)

        self.mail_enabled_chk = QCheckBox("Enable background incoming mail notifications")
        self.mail_enabled_chk.setChecked(bool(config.get("mail_enabled", False)))
        mform.addRow("", self.mail_enabled_chk)

        self.mail_provider_combo = QComboBox()
        self.mail_provider_combo.addItems(list(MAIL_PROVIDER_PRESETS.keys()))
        self.mail_provider_combo.setCurrentText(str(config.get("mail_provider", "Gmail")))
        self.mail_provider_combo.currentTextChanged.connect(self._on_provider_changed)
        mform.addRow("Provider:", self.mail_provider_combo)

        self.mail_host_edit = QLineEdit(str(config.get("mail_host", "imap.gmail.com")))
        mform.addRow("IMAP Host:", self.mail_host_edit)

        self.mail_port_spin = QSpinBox()
        self.mail_port_spin.setRange(1, 65535)
        self.mail_port_spin.setValue(int(config.get("mail_port", 993)))
        mform.addRow("IMAP Port:", self.mail_port_spin)

        self.mail_email_edit = QLineEdit(str(config.get("mail_email", "")))
        self.mail_email_edit.setPlaceholderText("you@gmail.com")
        mform.addRow("Email:", self.mail_email_edit)

        self.mail_pass_edit = QLineEdit()
        self.mail_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        existing_pw = load_mail_password()
        if existing_pw:
            self.mail_pass_edit.setText(existing_pw)
        self.mail_pass_edit.setPlaceholderText("16-char App Password (not your regular login password)")
        mform.addRow("App Password:", self.mail_pass_edit)

        pw_hint = QLabel(
            "Gmail needs 2-Step Verification ON first (myaccount.google.com/signinoptions/twosv), "
            "then create a 16-char App Password (myaccount.google.com/apppasswords). "
            "Workspace/school accounts that block App Passwords can still open Gmail in Chrome via Skydive."
        )
        pw_hint.setWordWrap(True)
        pw_hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        mform.addRow("", pw_hint)

        self.mail_folder_edit = QLineEdit(str(config.get("mail_folder", "INBOX")))
        mform.addRow("Folder:", self.mail_folder_edit)

        self.mail_poll_spin = QSpinBox()
        self.mail_poll_spin.setRange(15, 600)
        self.mail_poll_spin.setSingleStep(15)
        self.mail_poll_spin.setValue(int(config.get("mail_poll_sec", 60)))
        mform.addRow("Check Every (sec):", self.mail_poll_spin)

        self.mail_banner_chk = QCheckBox("Show on-screen overlay banner for new mail")
        self.mail_banner_chk.setChecked(bool(config.get("mail_banner_alert", True)))
        mform.addRow("", self.mail_banner_chk)

        test_row = QHBoxLayout()
        self.test_mail_btn = QPushButton("Test Mail Connection")
        self.test_mail_btn.clicked.connect(self._on_test_mail)
        self.mail_test_lbl = QLabel("")
        self.mail_test_lbl.setWordWrap(True)
        test_row.addWidget(self.test_mail_btn)
        test_row.addWidget(self.mail_test_lbl, 1)
        mform.addRow("", test_row)

        self.tabs.addTab(tab_mail, "Mail Alerts")
        if 0 <= initial_tab < self.tabs.count():
            self.tabs.setCurrentIndex(initial_tab)

        layout.addWidget(self.tabs)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_provider_changed(self, provider: str) -> None:
        host, port = MAIL_PROVIDER_PRESETS.get(provider, ("", 993))
        if host:
            self.mail_host_edit.setText(host)
        self.mail_port_spin.setValue(port)

    def _on_test_mail(self) -> None:
        host = self.mail_host_edit.text().strip()
        port = int(self.mail_port_spin.value())
        user = self.mail_email_edit.text().strip()
        pw = self.mail_pass_edit.text()
        folder = self.mail_folder_edit.text().strip() or "INBOX"
        if not host or not user or not pw:
            self.mail_test_lbl.setStyleSheet("color: #FBBF24; font-size: 11px;")
            self.mail_test_lbl.setText("Enter host, email, and app password first.")
            return
        try:
            ok, msg, _cnt = ImapMailClient(host, port, user, pw, folder).test_connection()
            self.mail_test_lbl.setStyleSheet("color: #34D399; font-size: 11px;" if ok else "color: #F87171; font-size: 11px;")
            self.mail_test_lbl.setText(msg)
        except Exception as exc:
            self.mail_test_lbl.setStyleSheet("color: #F87171; font-size: 11px;")
            self.mail_test_lbl.setText(format_imap_error(exc, host))

    def get_config(self, base: Dict[str, object]) -> Dict[str, object]:
        out = dict(base)
        out["model"] = self.model_combo.currentText()
        out["voice"] = self.voice_combo.currentText()
        out["fps"] = float(self.fps_spin.value())
        out["mic_input"] = self.mic_combo.currentData() or ""
        out["speaker_output"] = self.spk_combo.currentData() or ""
        out["auto_listen_on_summon"] = self.auto_mic_chk.isChecked()
        out["mail_enabled"] = self.mail_enabled_chk.isChecked()
        out["mail_provider"] = self.mail_provider_combo.currentText()
        out["mail_host"] = self.mail_host_edit.text().strip()
        out["mail_port"] = int(self.mail_port_spin.value())
        out["mail_email"] = self.mail_email_edit.text().strip()
        out["mail_folder"] = self.mail_folder_edit.text().strip() or "INBOX"
        out["mail_poll_sec"] = int(self.mail_poll_spin.value())
        out["mail_banner_alert"] = self.mail_banner_chk.isChecked()
        pw = self.mail_pass_edit.text()
        if pw and out["mail_email"]:
            save_mail_password(str(out["mail_email"]), pw)
        return out


class SkydivePillWindow(QWidget):
    """
    Top-center floating macOS-Skydive-style capsule for Windows:
    - Always-on-top, translucent dark glass, draggable
    - Mode switcher (Auto / Act / Guide), Mic toggle, Screen Vision toggle
    - Prompt input, prominent Stop button, collapsible transcript/action drawer
    """

    prompt_submitted = Signal(str)
    mic_toggled = Signal(bool)
    vision_toggled = Signal(bool)
    mode_changed = Signal(str)
    stop_requested = Signal()
    clear_overlay_requested = Signal()
    settings_requested = Signal()
    mail_clicked = Signal()
    apps_menu_requested = Signal(object)

    COLLAPSED_WIDTH = 830
    COLLAPSED_HEIGHT = 56
    EXPANDED_HEIGHT = 276

    def __init__(self, initial_mode: str = "Auto", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._drag_offset: Optional[QPoint] = None
        self._drawer_open: bool = False
        self._mic_on: bool = False
        self._vision_on: bool = True
        self._mail_unread: int = 0
        self._mode: str = initial_mode if initial_mode in ("Auto", "Act", "Guide") else "Auto"
        self._state: str = "idle"

        self._setup_window()
        self._build_ui()
        self._position_top_center()

    def _setup_window(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self.COLLAPSED_WIDTH, self.COLLAPSED_HEIGHT)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_capture_exclusion(self)

    def _position_top_center(self) -> None:
        screen = self.screen() or self.windowHandle().screen() if self.windowHandle() else None
        if screen is None:
            from PySide6.QtWidgets import QApplication
            screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = geo.left() + (geo.width() - self.width()) // 2
            y = geo.top() + 14
            self.move(x, y)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # --- Top Capsule Bar ---
        self.capsule = QWidget()
        self.capsule.setFixedHeight(self.COLLAPSED_HEIGHT)
        self.capsule.setObjectName("capsule")
        cap_layout = QHBoxLayout(self.capsule)
        cap_layout.setContentsMargins(12, 8, 12, 8)
        cap_layout.setSpacing(8)

        self.orb = SkydiveOrbWidget()
        cap_layout.addWidget(self.orb)

        self.status_lbl = QLabel("Skydive")
        self.status_lbl.setFixedWidth(74)
        self.status_lbl.setStyleSheet("color: #E2E8F0; font-weight: 600; font-size: 12px;")
        cap_layout.addWidget(self.status_lbl)

        self.prompt_input = QLineEdit()
        self.prompt_input.setPlaceholderText("Ask or tell Skydive what to do... (Enter)")
        self.prompt_input.returnPressed.connect(self._on_submit_prompt)
        self.prompt_input.setStyleSheet(
            """
            QLineEdit {
                background: rgba(30, 41, 59, 0.72);
                color: #F8FAFC;
                border: 1px solid rgba(148, 163, 184, 0.22);
                border-radius: 15px;
                padding: 6px 12px;
                font-size: 12.5px;
                font-family: 'Segoe UI';
            }
            QLineEdit:focus {
                border: 1px solid rgba(56, 189, 248, 0.75);
                background: rgba(15, 23, 42, 0.92);
            }
            """
        )
        cap_layout.addWidget(self.prompt_input, 1)

        # Mode segmented buttons
        self.mode_buttons: Dict[str, QPushButton] = {}
        mode_wrap = QWidget()
        mode_lay = QHBoxLayout(mode_wrap)
        mode_lay.setContentsMargins(2, 2, 2, 2)
        mode_lay.setSpacing(2)
        mode_wrap.setStyleSheet("background: rgba(15, 23, 42, 0.85); border-radius: 13px;")
        for m in ("Auto", "Act", "Guide"):
            btn = QPushButton(m)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, mode_name=m: self._set_mode(mode_name))
            self.mode_buttons[m] = btn
            mode_lay.addWidget(btn)
        cap_layout.addWidget(mode_wrap)

        self.mic_btn = QPushButton("Mic")
        self.mic_btn.setToolTip("Toggle live voice streaming")
        self.mic_btn.setFixedHeight(30)
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.clicked.connect(self._toggle_mic)
        cap_layout.addWidget(self.mic_btn)

        self.vision_btn = QPushButton("Screen")
        self.vision_btn.setToolTip("Toggle live screen sharing")
        self.vision_btn.setFixedHeight(30)
        self.vision_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.vision_btn.clicked.connect(self._toggle_vision)
        cap_layout.addWidget(self.vision_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setToolTip("Stop immediately (or press Esc twice)")
        self.stop_btn.setFixedHeight(30)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        cap_layout.addWidget(self.stop_btn)

        self.mail_btn = QPushButton("Mail")
        self.mail_btn.setToolTip("Check mail / configure incoming mail alerts")
        self.mail_btn.setFixedHeight(30)
        self.mail_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mail_btn.clicked.connect(self.mail_clicked.emit)
        cap_layout.addWidget(self.mail_btn)

        self.apps_btn = QPushButton("Apps")
        self.apps_btn.setToolTip("Plugins & interactive multi-app Guides")
        self.apps_btn.setFixedHeight(30)
        self.apps_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apps_btn.clicked.connect(lambda: self.apps_menu_requested.emit(self.apps_btn))
        cap_layout.addWidget(self.apps_btn)

        self.drawer_btn = QPushButton("▾")
        self.drawer_btn.setToolTip("Expand / collapse live activity")
        self.drawer_btn.setFixedSize(28, 28)
        self.drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drawer_btn.clicked.connect(self.toggle_drawer)
        cap_layout.addWidget(self.drawer_btn)

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.setFixedSize(28, 28)
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.clicked.connect(self.settings_requested.emit)
        cap_layout.addWidget(self.settings_btn)

        root.addWidget(self.capsule)

        # --- Collapsible Activity Drawer ---
        self.drawer = QWidget()
        self.drawer.setVisible(False)
        drawer_lay = QVBoxLayout(self.drawer)
        drawer_lay.setContentsMargins(14, 10, 14, 10)
        drawer_lay.setSpacing(6)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(168)
        self.log_view.setStyleSheet(
            """
            QTextEdit {
                background: rgba(10, 14, 23, 0.85);
                color: #E2E8F0;
                border: 1px solid rgba(148, 163, 184, 0.16);
                border-radius: 10px;
                padding: 8px;
                font-family: 'Segoe UI';
                font-size: 12px;
            }
            """
        )
        drawer_lay.addWidget(self.log_view)

        footer = QHBoxLayout()
        hint = QLabel("Ctrl+Space toggle  •  Esc×2 emergency abort  •  Move mouse to take control")
        hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        footer.addWidget(hint)
        footer.addStretch(1)

        clear_btn = QPushButton("Clear Overlay")
        clear_btn.setFixedHeight(24)
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.setStyleSheet(
            "QPushButton { background: rgba(51,65,85,0.8); color: #E2E8F0; border-radius: 6px; padding: 2px 10px; font-size: 11px; }"
            "QPushButton:hover { background: rgba(71,85,105,0.95); }"
        )
        clear_btn.clicked.connect(self.clear_overlay_requested.emit)
        footer.addWidget(clear_btn)
        drawer_lay.addLayout(footer)

        root.addWidget(self.drawer)

        self._refresh_button_styles()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Draw main dark frosted glass capsule background
        cap_rect = QRectF(0.5, 0.5, self.width() - 1.0, self.COLLAPSED_HEIGHT - 1.0)
        p.setBrush(QBrush(QColor(15, 19, 29, 236)))
        border_c = QColor(56, 189, 248, 120) if self._state != "acting" else QColor(52, 211, 153, 175)
        p.setPen(QPen(border_c, 1.3))
        p.drawRoundedRect(cap_rect, 28.0, 28.0)

        if self._drawer_open:
            dr_rect = QRectF(0.5, self.COLLAPSED_HEIGHT + 5.0, self.width() - 1.0, self.height() - self.COLLAPSED_HEIGHT - 6.0)
            p.setBrush(QBrush(QColor(15, 19, 29, 236)))
            p.setPen(QPen(QColor(148, 163, 184, 70), 1.0))
            p.drawRoundedRect(dr_rect, 16.0, 16.0)

    def _refresh_button_styles(self) -> None:
        for m, btn in self.mode_buttons.items():
            active = m == self._mode
            bg = "#0284C7" if (active and m == "Auto") else "#059669" if (active and m == "Act") else "#D97706" if (active and m == "Guide") else "transparent"
            fg = "#FFFFFF" if active else "#94A3B8"
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; color: {fg}; border: none; border-radius: 11px; padding: 2px 9px; font-size: 11px; font-weight: 600; }}"
            )

        mic_bg = "#0EA5E9" if self._mic_on else "rgba(30, 41, 59, 0.9)"
        mic_fg = "#FFFFFF" if self._mic_on else "#CBD5E1"
        self.mic_btn.setText("Mic ON" if self._mic_on else "Mic")
        self.mic_btn.setStyleSheet(
            f"QPushButton {{ background: {mic_bg}; color: {mic_fg}; border: 1px solid rgba(148,163,184,0.22); border-radius: 15px; padding: 0 11px; font-size: 11.5px; font-weight: 600; }}"
        )

        vis_bg = "rgba(16, 185, 129, 0.24)" if self._vision_on else "rgba(30, 41, 59, 0.9)"
        vis_bd = "rgba(52, 211, 153, 0.7)" if self._vision_on else "rgba(148,163,184,0.22)"
        self.vision_btn.setStyleSheet(
            f"QPushButton {{ background: {vis_bg}; color: #E2E8F0; border: 1px solid {vis_bd}; border-radius: 15px; padding: 0 10px; font-size: 11.5px; font-weight: 600; }}"
        )

        stop_bg = "#DC2626" if self._state in ("acting", "thinking", "guiding") else "rgba(127, 29, 29, 0.65)"
        self.stop_btn.setStyleSheet(
            f"QPushButton {{ background: {stop_bg}; color: #FFFFFF; border: 1px solid rgba(248,113,113,0.45); border-radius: 15px; padding: 0 12px; font-size: 11.5px; font-weight: 700; }}"
            "QPushButton:hover { background: #EF4444; }"
        )

        if self._mail_unread > 0:
            self.mail_btn.setText(f"Mail {self._mail_unread}")
            mail_bg = "rgba(245, 158, 11, 0.28)"
            mail_bd = "rgba(251, 191, 36, 0.85)"
            mail_fg = "#FDE68A"
        else:
            self.mail_btn.setText("Mail")
            mail_bg = "rgba(30, 41, 59, 0.9)"
            mail_bd = "rgba(148,163,184,0.22)"
            mail_fg = "#CBD5E1"
        self.mail_btn.setStyleSheet(
            f"QPushButton {{ background: {mail_bg}; color: {mail_fg}; border: 1px solid {mail_bd}; border-radius: 15px; padding: 0 10px; font-size: 11.5px; font-weight: 600; }}"
            "QPushButton:hover { background: rgba(51,65,85,0.95); color: #FFFFFF; }"
        )

        self.apps_btn.setStyleSheet(
            "QPushButton { background: rgba(99, 102, 241, 0.22); color: #E0E7FF; border: 1px solid rgba(129, 140, 248, 0.55); border-radius: 15px; padding: 0 10px; font-size: 11.5px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(99, 102, 241, 0.38); color: #FFFFFF; }"
        )

        icon_style = (
            "QPushButton { background: rgba(30,41,59,0.85); color: #CBD5E1; border: none; border-radius: 14px; font-size: 13px; }"
            "QPushButton:hover { background: rgba(51,65,85,0.95); color: #FFFFFF; }"
        )
        self.drawer_btn.setStyleSheet(icon_style)
        self.settings_btn.setStyleSheet(icon_style)

    def _on_submit_prompt(self) -> None:
        text = self.prompt_input.text().strip()
        if text:
            self.prompt_input.clear()
            self.set_drawer_open(True)
            self.prompt_submitted.emit(text)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._refresh_button_styles()
        self.mode_changed.emit(mode)

    def _toggle_mic(self) -> None:
        self._mic_on = not self._mic_on
        self._refresh_button_styles()
        self.mic_toggled.emit(self._mic_on)

    def set_mic_state(self, on: bool) -> None:
        if self._mic_on != on:
            self._mic_on = on
            self._refresh_button_styles()

    def _toggle_vision(self) -> None:
        self._vision_on = not self._vision_on
        self._refresh_button_styles()
        self.vision_toggled.emit(self._vision_on)

    def set_drawer_open(self, open_: bool) -> None:
        self._drawer_open = open_
        self.drawer.setVisible(open_)
        self.drawer_btn.setText("▴" if open_ else "▾")
        self.setFixedSize(self.COLLAPSED_WIDTH, self.EXPANDED_HEIGHT if open_ else self.COLLAPSED_HEIGHT)
        self.update()

    def toggle_drawer(self) -> None:
        self.set_drawer_open(not self._drawer_open)

    @Slot(str)
    def set_state(self, state: str) -> None:
        self._state = state
        self.orb.set_state(state)
        labels = {
            "idle": "Skydive",
            "listening": "Listening",
            "thinking": "Thinking",
            "acting": "Acting",
            "guiding": "Guiding",
            "paused": "Paused",
        }
        self.status_lbl.setText(labels.get(state, "Skydive"))
        self._refresh_button_styles()
        self.update()

    @Slot(float)
    def set_mic_level(self, level: float) -> None:
        self.orb.set_mic_level(level)

    @Slot(str, str)
    def append_transcript(self, role: str, text: str) -> None:
        if not self._drawer_open:
            self.set_drawer_open(True)
        color = "#38BDF8" if role == "user" else "#34D399" if role == "assistant" else "#FBBF24"
        tag = "You" if role == "user" else "Skydive" if role == "assistant" else "System"
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.log_view.append(f'<span style="color:{color}; font-weight:600;">{tag}:</span> {escaped}')

    @Slot(str)
    def append_action(self, action_text: str) -> None:
        escaped = action_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.log_view.append(f'<span style="color:#94A3B8; font-size:11px;">  ⚡ {escaped}</span>')

    @Slot(int)
    def set_mail_badge(self, unread_count: int) -> None:
        self._mail_unread = max(0, int(unread_count))
        self._refresh_button_styles()

    @Slot(str, str, str)
    def append_mail_alert(self, sender: str, subject: str, snippet: str = "") -> None:
        if not self._drawer_open:
            self.set_drawer_open(True)
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        line = f'<span style="color:#FBBF24; font-weight:600;">✉ {esc(sender)}:</span> {esc(subject)}'
        if snippet:
            line += f' <span style="color:#94A3B8; font-size:11px;">— {esc(snippet)}</span>'
        self.log_view.append(line)

    # Dragging the pill around the screen
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self.COLLAPSED_HEIGHT:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
