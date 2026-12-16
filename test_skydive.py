# -*- coding: utf-8 -*-
r"""
Unit & Integration Tests for Skydive for Windows (Skydive for Windows)
FILE: test_skydive.py
"""

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skydive_live_client import (
    SkydiveToolDispatcher,
    build_system_instruction,
    build_tool_declarations,
)
from skydive_overlay import OverlayAnnotation, SkydiveOverlayWindow
from skydive_pill import SkydivePillWindow, load_skydive_config
from skydive_win32 import (
    MonitorRect,
    SkydiveInputController,
    capture_monitor_jpeg,
    is_text_safe,
    norm_box_to_screen,
    norm_to_screen,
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

    ctrl = MagicMock(spec=SkydiveInputController)
    ctrl.abort_event = MagicMock()
    ctrl.abort_event.is_set.return_value = False
    disp = SkydiveToolDispatcher(controller=ctrl)
    res = disp.execute("hotkey", {"keys": ["alt", "f4"]})
    # Should forward to controller.hotkey unless mocked; test real controller check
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

    res_box = disp.execute("highlight_box", {"x": 100, "y": 200, "width": 150, "height": 50, "label": "Settings", "step": 1})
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
    for required in ("click", "type_text", "hotkey", "scroll", "highlight_box", "circle_target", "arrow_to", "clear_annotations", "task_complete"):
        assert required in names, f"Missing tool {required}"
    for m in ("Auto", "Act", "Guide"):
        instr = build_system_instruction(m)
        assert m.upper() in instr.upper()
    print(f"✅ [Test] Tool declarations ({len(decls)} tools) & mode system prompts passed.")


def test_screen_capture():
    jpg, rect = capture_monitor_jpeg(monitor_index=1, max_width=1280, quality=65)
    assert len(jpg) > 1000
    assert jpg[:2] == b"\xff\xd8"  # JPEG magic header
    assert rect.width > 0 and rect.height > 0
    print(f"✅ [Test] Screen JPEG capture passed ({len(jpg)} bytes, monitor {rect.width}x{rect.height}).")


def test_qt_ui_components():
    app = QApplication.instance() or QApplication([])
    overlay = SkydiveOverlayWindow(monitor_index=1)
    overlay.push_annotation(OverlayAnnotation(kind="box", nx=100, ny=100, nw=120, nh=60, label="Test", step=1))
    overlay.set_banner("Guide Banner Test")
    overlay.set_mode_state("guiding", True)
    app.processEvents()
    assert len(overlay.annotations) == 1

    pill = SkydivePillWindow(initial_mode="Auto")
    pill.set_state("listening")
    pill.set_mic_level(0.45)
    pill.append_transcript("user", "Show me where settings is")
    pill.append_action("highlight_box(Settings)")
    app.processEvents()
    assert pill._drawer_open is True

    cfg = load_skydive_config()
    assert "model" in cfg and "fps" in cfg

    overlay.close()
    pill.close()
    print("✅ [Test] PySide6 Overlay & Skydive Pill UI instantiation passed.")


def run_all():
    print("==========================================================")
    print("Skydive for Windows — Verification Suite")
    print("==========================================================")
    test_coordinate_mapping()
    test_safety_interlocks()
    test_guide_mode_blocks_actions_allows_annotations()
    test_tool_declarations_and_prompts()
    test_screen_capture()
    test_qt_ui_components()
    print("\n✨ All Skydive for Windows checks passed!")


if __name__ == "__main__":
    run_all()
