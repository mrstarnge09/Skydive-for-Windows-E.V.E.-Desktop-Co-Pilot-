# -*- coding: utf-8 -*-
r"""
Unit & Integration Tests for Skydive for Windows
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
from PySide6.QtWidgets import QApplication

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from skydive.live_client import (  # noqa: E402
    SkydiveToolDispatcher,
    build_setup_payload,
    build_system_instruction,
    build_tool_declarations,
)
from skydive.mail_watcher import ImapMailClient, format_imap_error, parse_email_message  # noqa: E402
from skydive.memory import EveMemoryManager  # noqa: E402
from skydive.overlay import OverlayAnnotation, SkydiveOverlayWindow  # noqa: E402
from skydive.pill import SkydivePillWindow, SkydiveSettingsDialog, load_skydive_config  # noqa: E402
from skydive.plugins import PluginRegistry  # noqa: E402
from skydive.win32 import (  # noqa: E402
    HumanOverrideMonitor,
    MonitorRect,
    SkydiveInputController,
    capture_monitor_jpeg,
    compute_screen_diff,
    inspect_foreground_ui,
    is_text_safe,
    norm_box_to_screen,
    norm_to_screen,
    screen_box_to_norm,
)


def test_coordinate_mapping():
    rect = MonitorRect(left=100, top=50, width=1920, height=1080)
    assert norm_to_screen(0, 0, rect) == (100, 50)
    assert norm_to_screen(1000, 1000, rect) == (100 + 1919, 50 + 1079)
    assert norm_to_screen(-50, 1500, rect) == (100, 50 + 1079)
    px, py, pw, ph = norm_box_to_screen(500, 500, 100, 50, rect)
    assert px > 100 and py > 50 and pw == 192 and ph == 54
    print("✅ [Test] Normalized <-> Screen coordinate mapping passed.")


def test_safety_interlocks():
    assert is_text_safe("hello world")[0] is True
    assert is_text_safe("rm -rf /")[0] is False
    assert is_text_safe("del /s C:\\temp")[0] is False
    assert is_text_safe("format c:")[0] is False
    assert is_text_safe("Remove-Item C:\\foo -Recurse -Force")[0] is False

    real_ctrl = SkydiveInputController()
    ok, msg = real_ctrl.hotkey(["alt", "f4"])
    assert ok is False and "Safety" in msg
    print("✅ [Test] Safety guardrails & hotkey interlocks passed.")


def test_guide_mode_blocks_actions_allows_annotations():
    ctrl = MagicMock(spec=SkydiveInputController)
    ctrl.abort_event = MagicMock()
    ctrl.abort_event.is_set.return_value = False
    overlay = MagicMock()

    disp = SkydiveToolDispatcher(controller=ctrl, overlay=overlay)
    disp.set_mode("Guide")

    res_click = disp.execute("click", {"x": 500, "y": 500})
    assert res_click["ok"] is False
    assert "Guide mode" in res_click["error"]
    ctrl.click.assert_not_called()

    res_box = disp.execute(
        "highlight_box",
        {"x": 100, "y": 200, "width": 150, "height": 50, "label": "Settings", "step": 1},
    )
    assert res_box["ok"] is True
    overlay.push_annotation.assert_called_once()

    res_arrow = disp.execute("arrow_to", {"x": 300, "y": 400, "label": "Click here"})
    assert res_arrow["ok"] is True

    res_banner = disp.execute("show_guide_banner", {"text": "Step 1: Open Settings"})
    assert res_banner["ok"] is True
    overlay.set_banner.assert_called_once_with("Step 1: Open Settings")
    print("✅ [Test] Guide mode action blocking & visual overlay routing passed.")


def test_tool_declarations_and_prompts():
    decls = build_tool_declarations()
    names = {d["name"] for d in decls}
    for required in (
        "click",
        "click_element",
        "inspect_ui_elements",
        "type_text",
        "hotkey",
        "scroll",
        "open_app",
        "open_url",
        "highlight_box",
        "circle_target",
        "arrow_to",
        "clear_annotations",
        "list_plugins",
        "run_plugin_action",
        "start_app_guide",
        "check_mail",
        "task_complete",
    ):
        assert required in names, f"Missing tool {required}"
    assert all(d.get("behavior") == "NON_BLOCKING" for d in decls)

    setup_new = build_setup_payload("gemini-4-live", "Kore", "Auto")
    assert setup_new["setup"]["contextWindowCompression"] == {"slidingWindow": {}}
    assert setup_new["setup"]["sessionResumption"] == {}
    assert setup_new["setup"]["realtimeInputConfig"]["automaticActivityDetection"]["silenceDurationMs"] == 260

    setup_resume = build_setup_payload("gemini-4-live", "Kore", "Act", resume_handle="abc-123")
    assert setup_resume["setup"]["sessionResumption"] == {"handle": "abc-123"}

    for m in ("Auto", "Act", "Guide"):
        instr = build_system_instruction(m)
        assert m.upper() in instr.upper()
        assert "open_url" in instr
    print(f"✅ [Test] Tool declarations ({len(decls)} NON_BLOCKING tools) & setup payload passed.")


def test_screen_diff_and_uia_elements():
    rect = MonitorRect(left=0, top=0, width=1920, height=1080)
    nx, ny, nw, nh, cx, cy = screen_box_to_norm(960, 540, 192, 108, rect)
    assert (nx, ny, nw, nh, cx, cy) == (500, 500, 100, 100, 550, 550)

    a = np.zeros((180, 320), dtype=np.float32)
    b = np.zeros((180, 320), dtype=np.float32)
    assert compute_screen_diff(a, b) == 0.0
    b[20:60, 20:100] = 255.0
    assert compute_screen_diff(a, b) > SkydiveToolDispatcher.SCREEN_CHANGE_THRESHOLD

    ctrl = SkydiveInputController()
    ctrl._ui_cache = {1: {"id": 1, "role": "Button", "name": "Save", "cx": 420, "cy": 310}}
    ctrl.click = MagicMock(return_value=(800, 330))
    disp = SkydiveToolDispatcher(controller=ctrl, verify_screen_diff=True)
    disp._grab_thumb = MagicMock(side_effect=[a, a.copy()])

    res_unchanged = disp.execute("click_element", {"element_id": 1})
    assert res_unchanged["ok"] is True
    assert res_unchanged["screen_changed"] is False
    assert "No visible change detected" in res_unchanged["note"]

    res_missing = disp.execute("click_element", {"element_id": 99})
    assert res_missing["ok"] is False

    if not (os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("CI")):
        uia = inspect_foreground_ui(monitor_index=1)
        assert uia.get("ok") is True and isinstance(uia.get("elements"), list)
        print(f"✅ [Test] Live Windows UIAutomation scanned {uia.get('count', 0)} controls in '{uia.get('window', '')}'.")
    print("✅ [Test] Screen-diff guard, click_element cache, and UIA normalization passed.")


def test_memory_roundtrip(tmp_path: Path | None = None):
    db_file = (tmp_path / "test_mem.sqlite3") if tmp_path else (SRC_DIR.parent / "data" / "test_mem.sqlite3")
    mem = EveMemoryManager(db_path=db_file)
    mem.remember("user", "test memory entry")
    hits = mem.search_memory("test memory")
    assert len(hits) >= 1
    mem.close()
    if db_file.exists():
        db_file.unlink()
    print("✅ [Test] SQLite memory roundtrip passed.")


def test_screen_capture():
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("CI"):
        print("⏭️ [Test] Screen capture skipped in headless CI.")
        return
    jpg, rect = capture_monitor_jpeg(monitor_index=1, max_width=1280, quality=65)
    assert len(jpg) > 1000
    assert jpg[:2] == b"\xff\xd8"
    assert rect.width > 0 and rect.height > 0
    print(f"✅ [Test] Screen JPEG capture passed ({len(jpg)} bytes, monitor {rect.width}x{rect.height}).")


def test_qt_ui_components():
    app = QApplication.instance() or QApplication([])
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        # Verify classes instantiate cleanly even offscreen
        pill = SkydivePillWindow(initial_mode="Auto")
        pill.set_state("listening")
        pill.set_mic_level(0.45)
        pill.append_transcript("user", "Show me where settings is")
        assert pill._drawer_open is True
        pill.close()
        print("✅ [Test] Headless PySide6 Pill UI instantiation passed.")
        return

    overlay = SkydiveOverlayWindow(monitor_index=1)
    overlay.push_annotation(OverlayAnnotation(kind="box", nx=100, ny=100, nw=120, nh=60, label="Test", step=1))
    overlay.set_banner("Guide Banner Test")
    overlay.set_mode_state("guiding", True)
    app.processEvents()
    assert len(overlay.annotations) == 1

    pill = SkydivePillWindow(initial_mode="Auto")
    pill.set_state("listening")
    pill.set_mic_level(0.45)
    pill.set_mail_badge(3)
    assert pill.mail_btn.text() == "Mail 3"
    pill.append_transcript("user", "Show me where settings is")
    pill.append_mail_alert("Alice", "Build Passed", "All tests green")
    pill.append_action("highlight_box(Settings)")
    app.processEvents()
    assert pill._drawer_open is True

    cfg = load_skydive_config()
    assert "model" in cfg and "fps" in cfg and "mail_enabled" in cfg

    dlg = SkydiveSettingsDialog(cfg, parent=pill, initial_tab=1)
    assert dlg.tabs.count() == 2
    dlg.close()

    overlay.close()
    pill.close()
    print("✅ [Test] PySide6 Overlay, Mail Badge/Settings & Pill UI instantiation passed.")


def test_mail_parser_and_plugins():
    raw_email = (
        b"From: =?utf-8?q?GitHub_Alerts?= <noreply@github.com>\r\n"
        b"Subject: =?utf-8?q?[Skydive]_PR_Merged?=\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Your pull request was merged cleanly into main.\r\n"
    )
    summary = parse_email_message(42, raw_email)
    assert summary.uid == 42
    assert "GitHub" in summary.sender
    assert "PR Merged" in summary.subject
    assert "merged cleanly" in summary.snippet

    gmail_client = ImapMailClient("imap.gmail.com", 993, "you@gmail.com", "abcd efgh ijkl mnop")
    assert gmail_client.password == "abcdefghijklmnop"
    friendly_err = format_imap_error(Exception(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)"), "imap.gmail.com")
    assert "App Password" in friendly_err and "myaccount.google.com/apppasswords" in friendly_err

    # Failed IMAP auth must propagate ok=False (never ok=True) from mail.check_mail & mail.search_mail
    fake_watcher = MagicMock()
    fake_watcher.email_addr = "you@gmail.com"
    fake_watcher.host = "imap.gmail.com"
    fake_watcher.last_check_ok = False
    fake_watcher.last_error = friendly_err
    fake_watcher.get_recent_unread.return_value = []
    fake_watcher.search_messages.return_value = []

    ctrl = MagicMock(spec=SkydiveInputController)
    ctrl.abort_event = MagicMock()
    ctrl.abort_event.is_set.return_value = False
    reg = PluginRegistry(controller=ctrl, mail_watcher=fake_watcher)
    res_check = reg.execute_action("mail", "check_mail", {"limit": 5})
    assert res_check["ok"] is False and "App Password" in res_check["error"]
    res_search = reg.execute_action("mail", "search_mail", {"query": "job", "limit": 5})
    assert res_search["ok"] is False and "mail.google.com" in res_search["webmail_url"]

    summary_list = reg.list_summary()
    pids = {p["plugin_id"] for p in summary_list}
    for expected in ("mail", "browser", "devtools", "windows_system", "office_notes", "comms_media"):
        assert expected in pids, f"Missing built-in plugin {expected}"

    assert reg.find_guide("vscode") is not None
    assert reg.find_guide("chrome") is not None
    assert reg.find_guide("excel") is not None
    assert reg.find_guide("settings") is not None

    blocked = reg.execute_action("browser", "open_url", {"url": "https://example.com"}, guide_only=True)
    assert blocked["ok"] is False and "Guide mode" in blocked["error"]

    disp = SkydiveToolDispatcher(controller=ctrl, plugins=reg)
    res_disp_mail = disp.execute("check_mail", {"query": "job", "limit": 3})
    assert res_disp_mail["ok"] is False and "webmail_url" in res_disp_mail
    disp.set_mode("Guide")
    g_res = disp.execute("start_app_guide", {"app_or_topic": "vscode"})
    assert g_res["ok"] is True and len(g_res["steps"]) >= 3
    blocked_url = disp.execute("open_url", {"url": "https://mail.google.com"})
    assert blocked_url["ok"] is False and "Guide mode" in blocked_url["error"]
    print(f"✅ [Test] Mail parser & multi-app PluginRegistry ({len(pids)} plugins, {len(reg.list_all_guides())} guides) passed.")


def test_override_debounce_and_pause():
    ctrl = SkydiveInputController()
    ctrl.last_synthetic_pos = (100, 100)
    ctrl.last_synthetic_ts = 0.0
    overrides = []
    mon = HumanOverrideMonitor(
        controller=ctrl,
        on_emergency_stop=lambda: None,
        on_user_override=lambda reason: overrides.append(reason),
    )
    mon.autonomous_acting = True
    mon._on_mouse_move(250, 250)
    mon._on_mouse_move(300, 300)
    assert len(overrides) == 1
    assert ctrl.abort_event.is_set() is True

    disp = SkydiveToolDispatcher(controller=ctrl)
    disp.paused = True
    res = disp.execute("open_app", {"app_name": "chrome"})
    assert res["ok"] is False
    print("✅ [Test] Human override single-fire debounce & pause block passed.")


def run_all():
    print("==========================================================")
    print("Skydive for Windows — Verification Suite")
    print("==========================================================")
    test_coordinate_mapping()
    test_safety_interlocks()
    test_guide_mode_blocks_actions_allows_annotations()
    test_tool_declarations_and_prompts()
    test_screen_diff_and_uia_elements()
    test_mail_parser_and_plugins()
    test_override_debounce_and_pause()
    test_memory_roundtrip()
    test_screen_capture()
    test_qt_ui_components()
    print("\n✨ All Skydive for Windows checks passed!")


if __name__ == "__main__":
    run_all()
