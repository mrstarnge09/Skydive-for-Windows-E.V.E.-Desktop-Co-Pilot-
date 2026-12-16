# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Main Application & System Tray Orchestrator
PACKAGE: skydive.app
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Qt, Signal, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .audio import SkydiveAudioEngine
from .live_client import SkydiveLiveWorker
from .mail_watcher import MailSummary, SkydiveMailWatcher
from .overlay import SkydiveOverlayWindow
from .pill import (
    SkydivePillWindow,
    SkydiveSettingsDialog,
    load_skydive_config,
    save_skydive_config,
)
from .plugins import PluginRegistry
from .win32 import (
    HumanOverrideMonitor,
    SkydiveInputController,
    enable_dpi_awareness,
)

WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
HOTKEY_ID_TOGGLE = 1001


def build_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QRadialGradient(26, 24, 30)
    grad.setColorAt(0.0, QColor(224, 242, 254))
    grad.setColorAt(0.45, QColor(56, 189, 248))
    grad.setColorAt(1.0, QColor(30, 64, 175))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawEllipse(6, 6, 52, 52)
    p.end()
    return QIcon(pix)


class WinHotkeyFilter(QAbstractNativeEventFilter):
    """Captures Windows WM_HOTKEY (Ctrl+Space) cleanly without leaking Space to active apps."""

    def __init__(self, on_toggle):
        super().__init__()
        self._on_toggle = on_toggle

    def nativeEventFilter(self, eventType, message):
        if os.name == "nt" and eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID_TOGGLE:
                self._on_toggle()
                return True, 0
        return False, 0


class SkydiveAppController(QObject):
    """Coordinates pill UI, click-through overlay, duplex audio, Win32 actions, and live AI stream."""

    emergency_stop_sig = Signal()
    user_override_sig = Signal(str)
    toggle_pill_sig = Signal()

    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.config = load_skydive_config()

        self.controller = SkydiveInputController(monitor_index=1)
        self.overlay = SkydiveOverlayWindow(monitor_index=1)
        self.pill = SkydivePillWindow(initial_mode=str(self.config.get("mode", "Auto")))

        self.audio = SkydiveAudioEngine(parent=self)
        self.audio.set_devices(
            str(self.config.get("mic_input", "")),
            str(self.config.get("speaker_output", "")),
        )

        self.mail_watcher = SkydiveMailWatcher(parent=self)
        self.plugins = PluginRegistry(controller=self.controller, mail_watcher=self.mail_watcher)

        self.worker = SkydiveLiveWorker(
            controller=self.controller,
            overlay=self.overlay,
            plugins=self.plugins,
            parent=self,
        )
        self.audio.on_mic_chunk = self.worker.push_audio_chunk

        # Signals wiring
        self.emergency_stop_sig.connect(self._on_emergency_stop)
        self.user_override_sig.connect(self._on_user_override)
        self.toggle_pill_sig.connect(self.toggle_pill_visibility)

        self.pill.prompt_submitted.connect(self._on_prompt_submitted)
        self.pill.mic_toggled.connect(self._on_mic_toggled)
        self.pill.vision_toggled.connect(self._on_vision_toggled)
        self.pill.mode_changed.connect(self._on_mode_changed)
        self.pill.stop_requested.connect(self._on_stop_clicked)
        self.pill.clear_overlay_requested.connect(self.overlay.clear_all)
        self.pill.settings_requested.connect(lambda: self._open_settings(0))
        self.pill.mail_clicked.connect(self._on_mail_button_clicked)
        self.pill.apps_menu_requested.connect(self._on_apps_menu_requested)

        self.mail_watcher.new_mail_sig.connect(self._on_new_mail)
        self.mail_watcher.unread_count_sig.connect(self.pill.set_mail_badge)
        self.mail_watcher.status_sig.connect(self._on_mail_status)

        self.audio.mic_level_changed.connect(self.pill.set_mic_level)
        self.worker.audio_out_sig.connect(self.audio.play_pcm)
        self.worker.barge_in_sig.connect(self.audio.clear_playback)
        self.worker.state_sig.connect(self._on_worker_state)
        self.worker.transcript_sig.connect(self.pill.append_transcript)
        self.worker.action_log_sig.connect(self.pill.append_action)
        self.worker.connected_sig.connect(self._on_connected)
        self.worker.acting_changed_sig.connect(self._on_acting_changed)

        # Register global Ctrl+Space hotkey via Win32 RegisterHotKey; fallback to pynput if already taken
        self._hotkey_registered = False
        self._hotkey_filter: Optional[WinHotkeyFilter] = None
        if os.name == "nt":
            ok = ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID_TOGGLE, MOD_CONTROL | MOD_NOREPEAT, VK_SPACE)
            if ok:
                self._hotkey_registered = True
                self._hotkey_filter = WinHotkeyFilter(lambda: self.toggle_pill_sig.emit())
                self.app.installNativeEventFilter(self._hotkey_filter)

        self.override_monitor = HumanOverrideMonitor(
            controller=self.controller,
            on_emergency_stop=lambda: self.emergency_stop_sig.emit(),
            on_user_override=lambda reason: self.user_override_sig.emit(reason),
            on_toggle_pill=None if self._hotkey_registered else (lambda: self.toggle_pill_sig.emit()),
        )
        self.override_monitor.start()

        # System Tray
        self.tray = QSystemTrayIcon(build_tray_icon(), self)
        self.tray.setToolTip("Skydive for Windows (Ctrl+Space)")
        menu = QMenu()
        act_toggle = QAction("Show / Hide Skydive (Ctrl+Space)", menu)
        act_toggle.triggered.connect(self.toggle_pill_visibility)
        menu.addAction(act_toggle)

        act_mail = QAction("Check Mail Now", menu)
        act_mail.triggered.connect(self._on_mail_button_clicked)
        menu.addAction(act_mail)

        act_clear = QAction("Clear Screen Annotations", menu)
        act_clear.triggered.connect(self.overlay.clear_all)
        menu.addAction(act_clear)

        act_settings = QAction("Settings...", menu)
        act_settings.triggered.connect(lambda: self._open_settings(0))
        menu.addAction(act_settings)

        menu.addSeparator()
        act_quit = QAction("Quit Skydive", menu)
        act_quit.triggered.connect(self.quit_app)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._on_tray_message_clicked)
        self.tray.show()

        self._apply_mail_config()

        self.pill.show()
        self.pill.prompt_input.setFocus()

        if not os.environ.get("GEMINI_API_KEY"):
            self.pill.append_transcript(
                "system",
                "GEMINI_API_KEY is not set. Run `setx GEMINI_API_KEY \"...\"` in PowerShell and restart.",
            )

    @Slot(QSystemTrayIcon.ActivationReason)
    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_pill_visibility()

    @Slot()
    def toggle_pill_visibility(self) -> None:
        if self.pill.isVisible():
            self.pill.hide()
        else:
            self.pill.show()
            self.pill.raise_()
            self.pill.activateWindow()
            self.pill.prompt_input.setFocus()
            if self.config.get("auto_listen_on_summon") and not self.audio.is_mic_active():
                self.pill.set_mic_state(True)
                self._on_mic_toggled(True)

    @Slot(str)
    def _on_prompt_submitted(self, text: str) -> None:
        self._ensure_session_started()
        self.worker.send_text(text)

    def _ensure_session_started(self) -> None:
        if not self.worker.is_running():
            self.worker.start_session(
                model=str(self.config.get("model", "gemini-4-live")),
                voice_name=str(self.config.get("voice", "Kore")),
                fps=float(self.config.get("fps", 1.5)),
                mode=str(self.config.get("mode", "Auto")),
            )

    @Slot(bool)
    def _on_mic_toggled(self, enabled: bool) -> None:
        if enabled:
            self._ensure_session_started()
            self.worker.resume_after_pause()
            self.audio.start_speaker()
            if not self.audio.start_mic():
                self.pill.set_mic_state(False)
                self.pill.append_transcript("system", "No microphone input device available.")
            else:
                self.pill.set_state("listening")
        else:
            self.audio.stop_mic()
            if self.worker.is_running():
                self.pill.set_state("listening")
            else:
                self.pill.set_state("idle")

    @Slot(bool)
    def _on_vision_toggled(self, enabled: bool) -> None:
        self.worker.set_vision_enabled(enabled)
        self.pill.append_transcript("system", f"Screen vision {'enabled' if enabled else 'paused'}.")

    @Slot(str)
    def _on_mode_changed(self, mode: str) -> None:
        self.config["mode"] = mode
        save_skydive_config(self.config)
        self.worker.set_mode(mode)
        self.pill.append_transcript("system", f"Mode switched to {mode}.")

    @Slot(bool, str)
    def _on_connected(self, ok: bool, msg: str) -> None:
        self.pill.append_transcript("system", msg)
        if not ok:
            self.audio.stop_mic()
            self.pill.set_mic_state(False)
            self.overlay.set_mode_state("idle", False)

    @Slot(str)
    def _on_worker_state(self, state: str) -> None:
        self.pill.set_state(state)
        self.overlay.set_mode_state(state, self.worker.is_running() and state != "idle")

    @Slot(bool)
    def _on_acting_changed(self, acting: bool) -> None:
        self.override_monitor.autonomous_acting = acting

    @Slot()
    def _on_stop_clicked(self) -> None:
        self.audio.stop_mic()
        self.pill.set_mic_state(False)
        self.worker.stop_session()
        self.overlay.clear_all()
        self.overlay.set_mode_state("idle", False)
        self.pill.append_transcript("system", "Stopped.")

    @Slot()
    def _on_emergency_stop(self) -> None:
        self.audio.stop_mic()
        self.pill.set_mic_state(False)
        self.worker.stop_session()
        self.overlay.clear_all()
        self.overlay.set_mode_state("idle", False)
        self.pill.append_transcript("system", "Emergency abort (Esc×2) — control returned.")

    @Slot(str)
    def _on_user_override(self, reason: str) -> None:
        self.worker.pause_or_interrupt(f"Paused — {reason}")
        self.overlay.set_mode_state("paused", True)

    @Slot()
    def _on_tray_message_clicked(self) -> None:
        self.pill.show()
        self.pill.raise_()
        self.pill.activateWindow()
        self.pill.set_drawer_open(True)

    def _apply_mail_config(self) -> None:
        self.mail_watcher.configure(
            enabled=bool(self.config.get("mail_enabled", False)),
            host=str(self.config.get("mail_host", "imap.gmail.com")),
            port=int(self.config.get("mail_port", 993)),
            email_addr=str(self.config.get("mail_email", "")),
            folder=str(self.config.get("mail_folder", "INBOX")),
            poll_sec=int(self.config.get("mail_poll_sec", 60)),
        )

    @Slot(list)
    def _on_new_mail(self, messages: list) -> None:
        if not messages:
            return
        latest: MailSummary = messages[-1]
        if len(messages) == 1:
            title = f"New Mail from {latest.sender}"
            body = f"{latest.subject}\n{latest.snippet}".strip()
        else:
            title = f"{len(messages)} New Emails Received"
            body = f"Latest from {latest.sender}: {latest.subject}"
        self.tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 6500)
        for msg in messages:
            self.pill.append_mail_alert(msg.sender, msg.subject, msg.snippet)
        if self.config.get("mail_banner_alert", True):
            self.overlay.set_banner(f"✉ {latest.sender}: {latest.subject}")

    @Slot(bool, str)
    def _on_mail_status(self, ok: bool, msg: str) -> None:
        if not ok:
            self.pill.append_transcript("system", msg)

    @Slot()
    def _on_mail_button_clicked(self) -> None:
        if not self.config.get("mail_enabled") or not self.config.get("mail_email"):
            self._open_settings(initial_tab=1)
            return
        self.mail_watcher.trigger_check_now()
        msgs = self.mail_watcher.get_recent_unread(limit=5)
        self.pill.set_drawer_open(True)
        if not self.mail_watcher.last_check_ok:
            return
        if not msgs:
            self.pill.append_transcript("system", "No unread emails right now.")
        else:
            for m in msgs:
                self.pill.append_mail_alert(m.sender, m.subject, m.snippet)

    @Slot(object)
    def _on_apps_menu_requested(self, anchor) -> None:
        menu = QMenu(self.pill)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #131823; color: #E2E8F0; border: 1px solid #334155;
                border-radius: 8px; padding: 6px; font-family: 'Segoe UI'; font-size: 12px;
            }
            QMenu::item { padding: 6px 14px; border-radius: 5px; }
            QMenu::item:selected { background-color: #2563EB; color: #FFFFFF; }
            QMenu::separator { height: 1px; background: #263044; margin: 4px 8px; }
            """
        )

        guides_menu = menu.addMenu("Visual App Guides (Guide Mode)")
        guides_menu.setStyleSheet(menu.styleSheet())
        for guide in self.plugins.list_all_guides():
            act = guides_menu.addAction(f"{guide.app_name} — {guide.summary[:40]}")
            act.triggered.connect(lambda _c=False, gid=guide.guide_id: self._launch_guide_playbook(gid))

        quick_menu = menu.addMenu("Quick Plugin Actions")
        quick_menu.setStyleSheet(menu.styleSheet())
        quick_items = [
            ("Check Unread Mail", "mail", "check_mail", {"limit": 5}),
            ("Windows Settings: Display", "windows_system", "open_settings", {"page": "display"}),
            ("Windows Settings: Sound", "windows_system", "open_settings", {"page": "sound"}),
            ("Windows Settings: Bluetooth", "windows_system", "open_settings", {"page": "bluetooth"}),
            ("Open Downloads Folder", "windows_system", "open_folder", {"folder": "downloads"}),
            ("Open Default Browser", "browser", "open_url", {"url": "https://www.google.com"}),
            ("Launch VS Code", "devtools", "launch_dev_app", {"app": "vscode"}),
            ("Launch Windows Terminal", "devtools", "launch_dev_app", {"app": "terminal"}),
        ]
        for label, pid, act_name, params in quick_items:
            qact = quick_menu.addAction(label)
            qact.triggered.connect(
                lambda _c=False, p=pid, a=act_name, pr=params: self._run_quick_plugin_action(p, a, pr)
            )

        menu.addSeparator()
        mail_cfg_act = menu.addAction("Configure Mail Alerts...")
        mail_cfg_act.triggered.connect(lambda: self._open_settings(1))

        pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
        menu.exec(pos)

    def _launch_guide_playbook(self, guide_id: str) -> None:
        self.pill._set_mode("Guide")
        res = self.worker.dispatcher.execute("start_app_guide", {"app_or_topic": guide_id})
        self.pill.set_drawer_open(True)
        if res.get("ok"):
            self.pill.append_transcript("assistant", f"Guide started for {res['app_name']}:")
            for st in res.get("steps", []):
                sc = f" [{st['shortcut']}]" if st.get("shortcut") else ""
                self.pill.append_transcript("system", f"Step {st['step']}: {st['title']}{sc} — {st['instruction']}")
        else:
            self.pill.append_transcript("system", str(res.get("error", "Could not start guide.")))

    def _run_quick_plugin_action(self, plugin_id: str, action: str, params: dict) -> None:
        res = self.plugins.execute_action(plugin_id, action, params, guide_only=False)
        self.pill.set_drawer_open(True)
        if plugin_id == "mail" and action == "check_mail" and res.get("ok"):
            msgs = res.get("messages", [])
            if not msgs:
                self.pill.append_transcript("system", "No unread emails found.")
            for m in msgs:
                self.pill.append_mail_alert(m.get("from", ""), m.get("subject", ""), m.get("snippet", ""))
            return
        if res.get("ok"):
            self.pill.append_action(f"plugin {plugin_id}.{action} -> OK")
        else:
            self.pill.append_transcript("system", str(res.get("error", "Plugin action failed.")))

    @Slot()
    def _open_settings(self, initial_tab: int = 0) -> None:
        dlg = SkydiveSettingsDialog(self.config, parent=self.pill, initial_tab=initial_tab)
        if dlg.exec():
            self.config = dlg.get_config(self.config)
            save_skydive_config(self.config)
            self.audio.set_devices(
                str(self.config.get("mic_input", "")),
                str(self.config.get("speaker_output", "")),
            )
            self._apply_mail_config()
            self.pill.append_transcript("system", "Settings saved.")

    @Slot()
    def quit_app(self) -> None:
        self.mail_watcher.stop()
        self.override_monitor.stop()
        self.worker.stop_session()
        self.audio.shutdown()
        if self._hotkey_registered and os.name == "nt":
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID_TOGGLE)
        self.tray.hide()
        self.overlay.close()
        self.pill.close()
        self.app.quit()


def main() -> int:
    enable_dpi_awareness()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Skydive for Windows")

    _ctrl = SkydiveAppController(app)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
