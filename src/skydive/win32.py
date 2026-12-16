# -*- coding: utf-8 -*-
r"""
Skydive for Windows — DPI-Aware Win32 Screen Capture, Input Engine & Human Override
PACKAGE: skydive.win32
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import json
import logging
import math
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import mss
import numpy as np
from PIL import Image
from pynput import keyboard, mouse

from .paths import LOG_PATH
from .safety import StarkSafetyGuardrails

LOG_FILE = LOG_PATH

logger = logging.getLogger("SkydiveWin32")
if not logger.handlers:
    handler = logging.FileHandler(str(LOG_FILE), encoding="utf-8")
    handler.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

# Magic tag placed in SendInput dwExtraInfo to distinguish synthetic vs physical input
SKYDIVE_EXTRA_TAG = 0x534B5944  # 'SKYD'

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


VK_MAP: Dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "cmd": 0x5B,
    "super": 0x5B,
    "apps": 0x5D,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "volumemute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "playpause": 0xB3,
    "plus": 0xBB,
    "equal": 0xBB,
    "=": 0xBB,
    "comma": 0xBC,
    ",": 0xBC,
    "minus": 0xBD,
    "-": 0xBD,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "grave": 0xC0,
    "`": 0xC0,
}

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C}

APP_ALLOWLIST: Dict[str, List[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "terminal": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "edge": ["msedge.exe"],
    "chrome": ["chrome.exe"],
    "firefox": ["firefox.exe"],
    "vscode": ["code.cmd", "Code.exe"],
    "code": ["code.cmd", "Code.exe"],
    "settings": ["cmd.exe", "/c", "start", "ms-settings:"],
    "task manager": ["taskmgr.exe"],
    "snipping tool": ["snippingtool.exe"],
}

EXTRA_DESTRUCTIVE_PATTERNS = [
    r"\brm\s+-[rf]{1,2}\b",
    r"\bdel\s+/[sqf]",
    r"\brmdir\s+/s",
    r"\bformat\s+[a-z]:",
    r"\bshutdown\b",
    r"\breg\s+delete\b",
    r"\bremove-item\b.*-recurse",
    r"\bcipher\s+/w",
    r"\bdiskpart\b",
]


def enable_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness so capture, overlays, and SendInput share 1:1 coords."""
    if os.name != "nt":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


@dataclass(frozen=True)
class MonitorRect:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


def get_monitor_rect(monitor_index: int = 1) -> MonitorRect:
    """Return physical pixel rect for the target monitor (1 = primary)."""
    with mss.mss() as sct:
        idx = monitor_index if monitor_index < len(sct.monitors) else 0
        m = sct.monitors[idx]
        return MonitorRect(left=int(m["left"]), top=int(m["top"]), width=int(m["width"]), height=int(m["height"]))


def norm_to_screen(nx: float, ny: float, rect: MonitorRect) -> Tuple[int, int]:
    """Map normalized 0..1000 coordinates to clamped physical screen coordinates."""
    cx = max(0.0, min(1000.0, float(nx))) / 1000.0
    cy = max(0.0, min(1000.0, float(ny))) / 1000.0
    px = rect.left + int(round(cx * max(1, rect.width - 1)))
    py = rect.top + int(round(cy * max(1, rect.height - 1)))
    return px, py


def norm_box_to_screen(
    nx: float, ny: float, nw: float, nh: float, rect: MonitorRect
) -> Tuple[int, int, int, int]:
    """Map normalized 0..1000 box (x, y, w, h) to physical pixel box."""
    px, py = norm_to_screen(nx, ny, rect)
    pw = max(4, int(round((max(0.0, min(1000.0, float(nw))) / 1000.0) * rect.width)))
    ph = max(4, int(round((max(0.0, min(1000.0, float(nh))) / 1000.0) * rect.height)))
    return px, py, pw, ph


def capture_monitor_jpeg(
    monitor_index: int = 1, max_width: int = 1280, quality: int = 72
) -> Tuple[bytes, MonitorRect]:
    """Capture the target monitor as compressed JPEG bytes plus its physical pixel bounds."""
    with mss.mss() as sct:
        idx = monitor_index if monitor_index < len(sct.monitors) else 0
        m = sct.monitors[idx]
        rect = MonitorRect(left=int(m["left"]), top=int(m["top"]), width=int(m["width"]), height=int(m["height"]))
        raw = sct.grab(m)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if max_width > 0 and img.width > max_width:
            ratio = max_width / float(img.width)
            new_h = max(1, int(round(img.height * ratio)))
            img = img.resize((max_width, new_h), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        return buf.getvalue(), rect


def capture_thumb_gray(monitor_index: int = 1, width: int = 320, height: int = 180) -> Optional[np.ndarray]:
    """Capture a lightweight grayscale thumbnail for fast pre/post-action diff checks."""
    try:
        with mss.mss() as sct:
            idx = monitor_index if monitor_index < len(sct.monitors) else 0
            raw = sct.grab(sct.monitors[idx])
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            thumb = img.convert("L").resize((width, height), Image.Resampling.NEAREST)
            return np.asarray(thumb, dtype=np.float32)
    except Exception:
        return None


def compute_screen_diff(before: Optional[np.ndarray], after: Optional[np.ndarray]) -> float:
    """Return normalized mean absolute intensity delta [0.0 .. 1.0] between two thumbnails."""
    if before is None or after is None or before.shape != after.shape:
        return 1.0
    return float(np.mean(np.abs(before - after)) / 255.0)


def screen_box_to_norm(
    left: float, top: float, width: float, height: float, rect: MonitorRect
) -> Tuple[int, int, int, int, int, int]:
    """Convert physical pixel bounds to normalized 0..1000 (x, y, w, h, cx, cy)."""
    mw = max(1.0, float(rect.width))
    mh = max(1.0, float(rect.height))
    nx = int(round(max(0.0, min(1000.0, ((left - rect.left) / mw) * 1000.0))))
    ny = int(round(max(0.0, min(1000.0, ((top - rect.top) / mh) * 1000.0))))
    nw = max(1, int(round(max(0.0, min(1000.0, (width / mw) * 1000.0)))))
    nh = max(1, int(round(max(0.0, min(1000.0, (height / mh) * 1000.0)))))
    cx = max(0, min(1000, nx + nw // 2))
    cy = max(0, min(1000, ny + nh // 2))
    return nx, ny, nw, nh, cx, cy


def _build_uia_ps_script(hwnd_int: int, max_scan: int = 450) -> str:
    return rf"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$wpf = [IO.Path]::Combine([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory(), 'WPF')
foreach ($lib in 'WindowsBase', 'UIAutomationTypes', 'UIAutomationClient') {{
    [void][Reflection.Assembly]::LoadFrom([IO.Path]::Combine($wpf, $lib + '.dll'))
}}
$win = [System.Windows.Automation.AutomationElement]::FromHandle([System.IntPtr]{int(hwnd_int)})
if ($win -eq $null) {{ Write-Output '[]'; exit 0 }}
$cache = [System.Windows.Automation.CacheRequest]::new()
$cache.TreeScope = [System.Windows.Automation.TreeScope]::Element
$cache.Add([System.Windows.Automation.AutomationElement]::NameProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::ControlTypeProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::BoundingRectangleProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::IsOffscreenProperty)
$cache.Add([System.Windows.Automation.AutomationElement]::IsEnabledProperty)
$cache.Push()
try {{
    $all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
}} finally {{
    $cache.Pop()
}}
$allowed = @('Button','MenuItem','Edit','TabItem','Hyperlink','CheckBox','RadioButton','ComboBox','ListItem','TreeItem','Document','Slider')
$items = New-Object System.Collections.Generic.List[object]
$limit = [Math]::Min($all.Count, {int(max_scan)})
for ($i = 0; $i -lt $limit; $i++) {{
    $c = $all.Item($i).Cached
    if ($c.IsOffscreen -or -not $c.IsEnabled) {{ continue }}
    $role = $c.ControlType.ProgrammaticName -replace '^ControlType\.', ''
    if ($allowed -notcontains $role) {{ continue }}
    $r = $c.BoundingRectangle
    if ([double]::IsInfinity($r.Width) -or [double]::IsInfinity($r.Height) -or $r.Width -lt 6 -or $r.Height -lt 6) {{ continue }}
    $name = ($c.Name + '').Trim()
    if (-not $name -and $role -notin @('Edit','Document','ComboBox')) {{ continue }}
    $items.Add([pscustomobject]@{{
        role = $role
        name = $(if ($name.Length -gt 64) {{ $name.Substring(0, 64) }} else {{ $name }})
        left = [Math]::Round($r.Left, 1)
        top = [Math]::Round($r.Top, 1)
        width = [Math]::Round($r.Width, 1)
        height = [Math]::Round($r.Height, 1)
    }})
}}
if ($items.Count -eq 0) {{ Write-Output '[]' }} else {{ $items | ConvertTo-Json -Compress }}
"""


def inspect_foreground_ui(
    monitor_index: int = 1, filter_text: str = "", max_elements: int = 45, timeout: float = 3.5
) -> Dict[str, Any]:
    """Query Windows UIAutomation on the foreground window and return normalized 0..1000 elements."""
    if os.name != "nt":
        return {"ok": False, "error": "UIAutomation is only supported on Windows.", "elements": []}

    hwnd = int(ctypes.windll.user32.GetForegroundWindow())
    if not hwnd:
        return {"ok": False, "error": "No foreground window detected.", "elements": []}

    ln = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    title_buf = ctypes.create_unicode_buffer(max(1, ln + 1))
    if ln > 0:
        ctypes.windll.user32.GetWindowTextW(hwnd, title_buf, ln + 1)
    win_title = title_buf.value.strip()

    ps = _build_uia_ps_script(hwnd)
    enc = base64.b64encode(ps.encode("utf-16le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "window": win_title, "error": "UIAutomation query timed out.", "elements": []}
    except Exception as exc:
        return {"ok": False, "window": win_title, "error": str(exc), "elements": []}

    if proc.returncode != 0:
        return {"ok": False, "window": win_title, "error": proc.stderr.strip() or "UIAutomation failed.", "elements": []}

    raw_out = (proc.stdout or "").strip() or "[]"
    try:
        parsed = json.loads(raw_out)
    except json.JSONDecodeError:
        return {"ok": False, "window": win_title, "error": "Invalid UIAutomation JSON output.", "elements": []}

    if isinstance(parsed, dict):
        parsed = [parsed]

    rect = get_monitor_rect(monitor_index)
    q = filter_text.strip().lower()
    elements: List[Dict[str, Any]] = []
    for idx, item in enumerate(parsed, start=1):
        name = str(item.get("name", ""))
        role = str(item.get("role", ""))
        if q and q not in name.lower() and q not in role.lower():
            continue
        nx, ny, nw, nh, cx, cy = screen_box_to_norm(
            float(item.get("left", 0)),
            float(item.get("top", 0)),
            float(item.get("width", 0)),
            float(item.get("height", 0)),
            rect,
        )
        elements.append(
            {
                "id": len(elements) + 1,
                "role": role,
                "name": name,
                "cx": cx,
                "cy": cy,
                "box": [nx, ny, nw, nh],
            }
        )
        if len(elements) >= max_elements:
            break

    return {"ok": True, "window": win_title, "count": len(elements), "elements": elements}


def is_text_safe(text: str) -> Tuple[bool, str]:
    """Validate typed text or shell-like commands against safety interlocks."""
    if StarkSafetyGuardrails is not None:
        if not StarkSafetyGuardrails.inspect_action("type_text", {"text": text}):
            return False, "Blocked by StarkSafetyGuardrails."
    low = text.lower()
    for pat in EXTRA_DESTRUCTIVE_PATTERNS:
        if re.search(pat, low):
            return False, f"Blocked potentially destructive command matching pattern: {pat}"
    return True, "OK"


def _to_abs_virtual_coords(x: int, y: int) -> Tuple[int, int]:
    """Convert physical pixel (x, y) to Win32 0..65535 virtual-desktop coordinates."""
    vx = ctypes.windll.user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = ctypes.windll.user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, ctypes.windll.user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, ctypes.windll.user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    ax = int(round(((x - vx) * 65535) / max(1, vw - 1)))
    ay = int(round(((y - vy) * 65535) / max(1, vh - 1)))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def _resolve_vk(key_name: str) -> Optional[int]:
    k = key_name.strip().lower()
    if k in VK_MAP:
        return VK_MAP[k]
    if len(k) == 1:
        vk = ctypes.windll.user32.VkKeyScanW(ord(k))
        if vk != -1:
            return vk & 0xFF
    return None


class SkydiveInputController:
    """
    Executes smooth, DPI-accurate Windows desktop actions while exposing synthetic
    cursor state so HumanOverrideMonitor can immediately yield to the user.
    """

    def __init__(self, monitor_index: int = 1):
        self.monitor_index = monitor_index
        self._lock = threading.Lock()
        self.synthetic_active = False
        self.last_synthetic_pos: Optional[Tuple[int, int]] = None
        self.last_synthetic_ts: float = 0.0
        self.abort_event = threading.Event()
        self._ui_cache: Dict[int, Dict[str, Any]] = {}

    def request_abort(self) -> None:
        self.abort_event.set()

    def clear_abort(self) -> None:
        self.abort_event.clear()

    def get_cursor_pos(self) -> Tuple[int, int]:
        if os.name != "nt":
            return (0, 0)
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def _send_mouse(self, dx: int, dy: int, flags: int, mouse_data: int = 0) -> None:
        if os.name != "nt":
            return
        inp = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=dx,
                    dy=dy,
                    mouseData=mouse_data,
                    dwFlags=flags,
                    time=0,
                    dwExtraInfo=SKYDIVE_EXTRA_TAG,
                )
            ),
        )
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _smooth_move_to(self, target_x: int, target_y: int, duration: float = 0.16) -> None:
        """Minimum-jerk cursor interpolation so movements feel fluid and visible."""
        if os.name != "nt":
            return
        start_x, start_y = self.get_cursor_pos()
        dist = math.hypot(target_x - start_x, target_y - start_y)
        if dist < 4:
            ax, ay = _to_abs_virtual_coords(target_x, target_y)
            self.last_synthetic_pos = (target_x, target_y)
            self.last_synthetic_ts = time.monotonic()
            self._send_mouse(ax, ay, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
            return

        steps = max(6, min(20, int(dist / 35)))
        step_sleep = max(0.004, duration / steps)
        for i in range(1, steps + 1):
            if self.abort_event.is_set():
                return
            tau = i / float(steps)
            # Minimum-jerk polynomial s(tau) = 10*tau^3 - 15*tau^4 + 6*tau^5
            s = (10.0 * (tau ** 3)) - (15.0 * (tau ** 4)) + (6.0 * (tau ** 5))
            cx = int(round(start_x + (target_x - start_x) * s))
            cy = int(round(start_y + (target_y - start_y) * s))
            ax, ay = _to_abs_virtual_coords(cx, cy)
            self.last_synthetic_pos = (cx, cy)
            self.last_synthetic_ts = time.monotonic()
            self._send_mouse(ax, ay, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
            time.sleep(step_sleep)

    def move_cursor(self, nx: float, ny: float) -> Tuple[int, int]:
        rect = get_monitor_rect(self.monitor_index)
        px, py = norm_to_screen(nx, ny, rect)
        with self._lock:
            self.synthetic_active = True
            try:
                self._smooth_move_to(px, py)
            finally:
                if os.name == "nt" and not self.abort_event.is_set():
                    self.last_synthetic_pos = self.get_cursor_pos()
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        return px, py

    def click(self, nx: float, ny: float, button: str = "left", clicks: int = 1) -> Tuple[int, int]:
        rect = get_monitor_rect(self.monitor_index)
        px, py = norm_to_screen(nx, ny, rect)
        down_flag = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
        up_flag = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
        with self._lock:
            self.synthetic_active = True
            try:
                self._smooth_move_to(px, py)
                if self.abort_event.is_set():
                    return px, py
                for c in range(clicks):
                    if self.abort_event.is_set():
                        break
                    self.last_synthetic_ts = time.monotonic()
                    self._send_mouse(0, 0, down_flag)
                    time.sleep(0.03)
                    self._send_mouse(0, 0, up_flag)
                    if c + 1 < clicks:
                        time.sleep(0.07)
            finally:
                if os.name == "nt" and not self.abort_event.is_set():
                    self.last_synthetic_pos = self.get_cursor_pos()
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("click(%s, clicks=%d) at norm=(%s,%s) -> px=(%d,%d)", button, clicks, nx, ny, px, py)
        return px, py

    def drag(self, nx1: float, ny1: float, nx2: float, ny2: float) -> Tuple[Tuple[int, int], Tuple[int, int]]:
        rect = get_monitor_rect(self.monitor_index)
        p1 = norm_to_screen(nx1, ny1, rect)
        p2 = norm_to_screen(nx2, ny2, rect)
        with self._lock:
            self.synthetic_active = True
            try:
                self._smooth_move_to(p1[0], p1[1], duration=0.14)
                if self.abort_event.is_set():
                    return p1, p2
                self.last_synthetic_ts = time.monotonic()
                self._send_mouse(0, 0, MOUSEEVENTF_LEFTDOWN)
                time.sleep(0.05)
                self._smooth_move_to(p2[0], p2[1], duration=0.25)
                self.last_synthetic_ts = time.monotonic()
                self._send_mouse(0, 0, MOUSEEVENTF_LEFTUP)
            finally:
                if os.name == "nt" and not self.abort_event.is_set():
                    self.last_synthetic_pos = self.get_cursor_pos()
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("drag %s -> %s", p1, p2)
        return p1, p2

    def scroll(self, nx: float, ny: float, dy: int = -360, dx: int = 0) -> Tuple[int, int]:
        rect = get_monitor_rect(self.monitor_index)
        px, py = norm_to_screen(nx, ny, rect)
        with self._lock:
            self.synthetic_active = True
            try:
                self._smooth_move_to(px, py, duration=0.10)
                if self.abort_event.is_set():
                    return px, py
                if dy != 0:
                    self.last_synthetic_ts = time.monotonic()
                    self._send_mouse(0, 0, MOUSEEVENTF_WHEEL, mouse_data=int(dy) & 0xFFFFFFFF)
                if dx != 0:
                    self.last_synthetic_ts = time.monotonic()
                    self._send_mouse(0, 0, MOUSEEVENTF_HWHEEL, mouse_data=int(dx) & 0xFFFFFFFF)
            finally:
                if os.name == "nt" and not self.abort_event.is_set():
                    self.last_synthetic_pos = self.get_cursor_pos()
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("scroll at (%d,%d) dx=%d dy=%d", px, py, dx, dy)
        return px, py

    def type_text(self, text: str, press_enter: bool = False) -> Tuple[bool, str]:
        safe, reason = is_text_safe(text)
        if not safe:
            logger.warning("Blocked unsafe type_text: %s", reason)
            return False, reason

        if os.name != "nt":
            return True, "Simulated non-Windows type_text."

        with self._lock:
            self.synthetic_active = True
            try:
                for ch in text:
                    if self.abort_event.is_set():
                        return False, "Aborted by user."
                    self.last_synthetic_ts = time.monotonic()
                    if ch == "\n":
                        self._send_vk(0x0D)
                        continue
                    if ch == "\t":
                        self._send_vk(0x09)
                        continue
                    code = ord(ch)
                    down = INPUT(
                        type=INPUT_KEYBOARD,
                        union=_INPUT_UNION(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, SKYDIVE_EXTRA_TAG)),
                    )
                    up = INPUT(
                        type=INPUT_KEYBOARD,
                        union=_INPUT_UNION(
                            ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, SKYDIVE_EXTRA_TAG)
                        ),
                    )
                    arr = (INPUT * 2)(down, up)
                    ctypes.windll.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))
                    time.sleep(0.012)
                if press_enter and not self.abort_event.is_set():
                    self._send_vk(0x0D)
            finally:
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("type_text len=%d enter=%s", len(text), press_enter)
        return True, f"Typed {len(text)} characters."

    def _send_vk(self, vk: int, key_up: Optional[bool] = None) -> None:
        ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        if key_up is None:
            down = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, ext, 0, SKYDIVE_EXTRA_TAG)))
            up = INPUT(
                type=INPUT_KEYBOARD,
                union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, ext | KEYEVENTF_KEYUP, 0, SKYDIVE_EXTRA_TAG)),
            )
            arr = (INPUT * 2)(down, up)
            ctypes.windll.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))
        else:
            flags = ext | (KEYEVENTF_KEYUP if key_up else 0)
            inp = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(vk, 0, flags, 0, SKYDIVE_EXTRA_TAG)))
            ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def press_key(self, key: str) -> Tuple[bool, str]:
        vk = _resolve_vk(key)
        if vk is None:
            return False, f"Unknown key: {key!r}"
        with self._lock:
            self.synthetic_active = True
            try:
                self.last_synthetic_ts = time.monotonic()
                self._send_vk(vk)
            finally:
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("press_key %s (vk=0x%X)", key, vk)
        return True, f"Pressed {key}"

    def hotkey(self, keys: List[str]) -> Tuple[bool, str]:
        vks: List[int] = []
        for k in keys:
            vk = _resolve_vk(k)
            if vk is None:
                return False, f"Unknown key in hotkey: {k!r}"
            vks.append(vk)
        if not vks:
            return False, "Empty hotkey."

        combo_str = "+".join(k.lower() for k in keys)
        if combo_str in {"alt+f4", "ctrl+alt+del", "ctrl+alt+delete"}:
            return False, f"Safety interlock blocked sensitive hotkey: {combo_str}"

        with self._lock:
            self.synthetic_active = True
            try:
                self.last_synthetic_ts = time.monotonic()
                for vk in vks:
                    self._send_vk(vk, key_up=False)
                    time.sleep(0.02)
                for vk in reversed(vks):
                    self._send_vk(vk, key_up=True)
                    time.sleep(0.02)
            finally:
                self.last_synthetic_ts = time.monotonic()
                self.synthetic_active = False
        logger.info("hotkey %s", combo_str)
        return True, f"Pressed hotkey {combo_str}"

    def list_windows(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if os.name != "nt":
            return results
        EnumWindows = ctypes.windll.user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        GetWindowTextW = ctypes.windll.user32.GetWindowTextW
        GetWindowTextLengthW = ctypes.windll.user32.GetWindowTextLengthW
        IsWindowVisible = ctypes.windll.user32.IsWindowVisible

        def cb(hwnd, _lp):
            if IsWindowVisible(hwnd):
                ln = GetWindowTextLengthW(hwnd)
                if ln > 0:
                    buf = ctypes.create_unicode_buffer(ln + 1)
                    GetWindowTextW(hwnd, buf, ln + 1)
                    title = buf.value.strip()
                    if title:
                        r = wintypes.RECT()
                        ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(r))
                        results.append(
                            {"hwnd": int(hwnd), "title": title, "bbox": [r.left, r.top, r.right - r.left, r.bottom - r.top]}
                        )
            return True

        EnumWindows(EnumWindowsProc(cb), 0)
        return results

    def get_foreground_window_title(self) -> str:
        if os.name != "nt":
            return ""
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ""
        ln = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        if ln <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(ln + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, ln + 1)
        return buf.value.strip()

    def inspect_ui_elements(self, filter_text: str = "") -> Dict[str, Any]:
        res = inspect_foreground_ui(monitor_index=self.monitor_index, filter_text=filter_text)
        if res.get("ok"):
            self._ui_cache = {int(el["id"]): el for el in res.get("elements", [])}
        return res

    def get_cached_element(self, element_id: int) -> Optional[Dict[str, Any]]:
        return self._ui_cache.get(int(element_id))

    def focus_window(self, title_query: str) -> Tuple[bool, str]:
        if self.abort_event.is_set():
            return False, "Aborted by user."
        q = title_query.strip().lower()
        for win in self.list_windows():
            if self.abort_event.is_set():
                return False, "Aborted by user."
            if q in win["title"].lower():
                hwnd = win["hwnd"]
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                time.sleep(0.2)
                return True, f"Focused '{win['title']}'"
        return False, f"No visible window matching {title_query!r}"

    def open_app(self, app_name: str) -> Tuple[bool, str]:
        if self.abort_event.is_set():
            return False, "Aborted by user."
        key = app_name.strip().lower()
        # Try focusing an already-open window first
        ok, msg = self.focus_window(key)
        if ok:
            return True, msg

        cmd = APP_ALLOWLIST.get(key)
        if cmd:
            subprocess.Popen(cmd)
            time.sleep(0.5)
            return True, f"Launched {app_name}"

        # Fallback: Windows Start Search via Win key + typing
        self.press_key("win")
        time.sleep(0.28)
        ok_t, reason = self.type_text(app_name, press_enter=True)
        if not ok_t:
            return False, reason
        time.sleep(0.5)
        return True, f"Launched '{app_name}' via Start menu"


class HumanOverrideMonitor:
    """
    Monitors physical user mouse/keyboard input to deliver Skydive-style safety:
    - Double-Esc within 0.85s triggers emergency_stop()
    - Physical mouse movement (>32px) or key press while autonomous mode is active
      triggers user_override() so the user immediately regains control.
    """

    def __init__(
        self,
        controller: SkydiveInputController,
        on_emergency_stop: Callable[[], None],
        on_user_override: Callable[[str], None],
        on_toggle_pill: Optional[Callable[[], None]] = None,
    ):
        self.controller = controller
        self.on_emergency_stop = on_emergency_stop
        self.on_user_override = on_user_override
        self.on_toggle_pill = on_toggle_pill

        self.autonomous_acting = False
        self._override_lock = threading.Lock()
        self._last_esc_ts = 0.0
        self._ctrl_down = False
        self._kb_listener: Optional[keyboard.Listener] = None
        self._mouse_listener: Optional[mouse.Listener] = None
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._kb_listener = keyboard.Listener(on_press=self._on_key_press, on_release=self._on_key_release)
        self._mouse_listener = mouse.Listener(on_move=self._on_mouse_move, on_click=self._on_mouse_click)
        self._kb_listener.daemon = True
        self._mouse_listener.daemon = True
        self._kb_listener.start()
        self._mouse_listener.start()

    def stop(self) -> None:
        self._running = False
        if self._kb_listener:
            self._kb_listener.stop()
            self._kb_listener = None
        if self._mouse_listener:
            self._mouse_listener.stop()
            self._mouse_listener = None

    def _is_recent_synthetic(self, grace_sec: float = 0.22) -> bool:
        return self.controller.synthetic_active or ((time.monotonic() - self.controller.last_synthetic_ts) < grace_sec)

    def _trigger_override_once(self, reason: str) -> None:
        with self._override_lock:
            if not self.autonomous_acting:
                return
            self.autonomous_acting = False
        self.controller.request_abort()
        self.on_user_override(reason)

    def _on_key_press(self, key) -> None:
        now = time.monotonic()
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl_down = True
        elif key == keyboard.Key.space and self._ctrl_down and self.on_toggle_pill:
            self.on_toggle_pill()
            return

        if key == keyboard.Key.esc and not self._is_recent_synthetic(0.15):
            if (now - self._last_esc_ts) <= 0.85:
                self._last_esc_ts = 0.0
                self.autonomous_acting = False
                self.controller.request_abort()
                self.on_emergency_stop()
                return
            self._last_esc_ts = now

        if self.autonomous_acting and not self._is_recent_synthetic(0.25):
            # Ignore standalone modifier keys or Esc (handled above)
            if key not in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r, keyboard.Key.esc):
                self._trigger_override_once("Physical keyboard input detected")

    def _on_key_release(self, key) -> None:
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl_down = False

    def _on_mouse_move(self, x: int, y: int) -> None:
        if not self.autonomous_acting:
            return
        if self._is_recent_synthetic(0.22):
            return
        ref = self.controller.last_synthetic_pos
        if ref is not None:
            if math.hypot(x - ref[0], y - ref[1]) > 32.0:
                self._trigger_override_once("Physical mouse movement detected")

    def _on_mouse_click(self, x: int, y: int, button, pressed: bool) -> None:
        if not self.autonomous_acting or not pressed:
            return
        if self._is_recent_synthetic(0.25):
            return
        self._trigger_override_once("Physical mouse click detected")
