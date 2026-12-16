# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Main Application & System Tray Orchestrator
FILE: skydive_app.py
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

from skydive_audio import SkydiveAudioEngine
from skydive_live_client import SkydiveLiveWorker
from skydive_overlay import SkydiveOverlayWindow
from skydive_pill import (
    SkydivePillWindow,
    SkydiveSettingsDialog,
    load_skydive_config,
    save_skydive_config,
)
from skydive_win32 import (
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

        self.worker = SkydiveLiveWorker(controller=self.controller, overlay=self.overlay, parent=self)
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
        self.pill.settings_requested.connect(self._open_settings)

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

        act_clear = QAction("Clear Screen Annotations", menu)
        act_clear.triggered.connect(self.overlay.clear_all)
        menu.addAction(act_clear)

        act_settings = QAction("Settings...", menu)
        act_settings.triggered.connect(self._open_settings)
        menu.addAction(act_settings)

        menu.addSeparator()
        act_quit = QAction("Quit Skydive", menu)
        act_quit.triggered.connect(self.quit_app)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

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
    def _open_settings(self) -> None:
        dlg = SkydiveSettingsDialog(self.config, parent=self.pill)
        if dlg.exec():
            self.config = dlg.get_config(self.config)
            save_skydive_config(self.config)
            self.audio.set_devices(
                str(self.config.get("mic_input", "")),
                str(self.config.get("speaker_output", "")),
            )
            self.pill.append_transcript("system", "Settings saved (reconnect live session to apply model/voice).")

    @Slot()
    def quit_app(self) -> None:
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
